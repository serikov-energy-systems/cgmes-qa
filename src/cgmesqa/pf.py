"""Load flow on the pandapower import of a CGMES set, compared with its SV profile."""
from __future__ import annotations

import contextlib
import io
import logging
import math
import warnings

import numpy as np
import pandapower as pp
from pandapower.converter.cim.cim2pp.from_cim import from_cim

from .checks import voltages
from .model import Model

ATTEMPTS = (("results", "nr"), ("dc", "nr"), ("flat", "nr"), ("dc", "iwamoto_nr"))


@contextlib.contextmanager
def quiet():
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore")
            yield
    finally:
        logging.disable(previous)


def import_net(paths):
    with quiet():
        return from_cim(file_list=[str(p) for p in paths])


def solve(net) -> str | None:
    """Try several start values; return the one that converged."""
    for init, algorithm in ATTEMPTS:
        try:
            with quiet():
                pp.runpp(net, init=init, algorithm=algorithm, calculate_voltage_angles=True,
                         max_iteration=50)
            return f"{algorithm}, init={init}"
        except Exception:  # pandapower raises several types on failure
            continue
    return None


def reference_by_bus(net, model: Model) -> dict:
    """SV voltage (kV, complex) for each pandapower bus (TopologicalNode or ConnectivityNode)."""
    solved = voltages(model)
    out = {}
    for bus, origin in net.bus["origin_id"].items():
        node = origin
        if node not in solved:
            obj = model.get(origin)
            node = obj.ref("ConnectivityNode.TopologicalNode") if obj else None
        if node in solved and abs(solved[node]) > 0:
            out[bus] = solved[node]
    return out


def compare(net, model: Model) -> dict:
    """Differences between the solved load flow and the reference state."""
    reference = reference_by_bus(net, model)
    rows = []
    for bus, v in reference.items():
        vm, va = net.res_bus.at[bus, "vm_pu"], net.res_bus.at[bus, "va_degree"]
        if np.isnan(vm):
            continue
        rows.append((bus, vm - abs(v) / net.bus.at[bus, "vn_kv"], va, math.degrees(np.angle(v))))
    if not rows:
        return {"n_reference": len(reference), "n_compared": 0}
    dv = np.abs([r[1] for r in rows])
    # angles are only defined up to a common offset
    raw = np.array([(r[2] - r[3] + 180) % 360 - 180 for r in rows])
    da = np.abs((raw - np.median(raw) + 180) % 360 - 180)
    return {"n_reference": len(reference), "n_compared": len(rows),
            "dv_mean_pu": float(dv.mean()), "dv_p95_pu": float(np.quantile(dv, 0.95)),
            "dv_max_pu": float(dv.max()), "da_mean_deg": float(da.mean()),
            "da_max_deg": float(da.max()),
            # without whole vector group clock steps of 30 degrees
            "da_mod30_max_deg": float(np.abs((da + 15) % 30 - 15).max()),
            "share_within_0_01pu": float((dv <= 0.01).mean())}
