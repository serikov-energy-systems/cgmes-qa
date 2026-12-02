"""Repairs that the pandapower 3.5.6 CGMES import needs for some test sets."""
from __future__ import annotations

from .model import Model


def fix_motor_sign(net, model: Model) -> list:
    """Asynchronous machines must have the sign of RotatingMachine.p (SSH, load convention).

    The 2.4.15 converter sets p_mw = -p, which turns a pandapower motor into a generator.
    """
    done = []
    for index, row in net.motor.iterrows():
        obj = model.get(row["origin_id"])
        p = obj.num("RotatingMachine.p") if obj else None
        if p and p * row["loading_percent"] < 0:
            net.motor.at[index, "loading_percent"] = -row["loading_percent"]
            done.append(f"motor {row['name']}: sign set to SSH p={p:g} MW")
    return done


def star_impedances(row) -> dict:
    """Star equivalent (percent, high voltage rating as base) of a three winding transformer."""
    hv, mv, lv = row["sn_hv_mva"], row["sn_mv_mva"], row["sn_lv_mva"]
    hm = row["vk_hv_percent"] * hv / min(hv, mv)
    ml = row["vk_mv_percent"] * hv / min(mv, lv)
    hl = row["vk_lv_percent"] * hv / min(hv, lv)
    return {"hv": (hm + hl - ml) / 2, "mv": (hm + ml - hl) / 2, "lv": (hl + ml - hm) / 2}


def fix_zero_star_branch(net, shift: float = 0.1, limit: float = 0.05) -> list:
    """Move vk_mv by `shift` percent points if one star branch is (numerically) zero.

    This changes the transformer slightly; it is a work-around, not a correction of data.
    """
    done = []
    for index, row in net.trafo3w.iterrows():
        branches = star_impedances(row)
        name, value = min(branches.items(), key=lambda item: abs(item[1]))
        if abs(value) < limit:
            net.trafo3w.at[index, "vk_mv_percent"] += shift
            done.append(f"trafo3w {row['name']}: {name} star branch {value:.4f} %, vk_mv +{shift}")
    return done


def ensure_slack(net) -> list:
    """An individual grid model may have no reference machine; take the largest generator."""
    if len(net.ext_grid) or (len(net.gen) and net.gen["slack"].any()) or not len(net.gen):
        return []
    size = net.gen["sn_mva"] if "sn_mva" in net.gen else net.gen["p_mw"].abs()
    index = size.fillna(0).idxmax()
    net.gen.at[index, "slack"] = True
    return [f"no reference machine: {net.gen.at[index, 'name']} used as slack"]


def apply_all(net, model: Model) -> list:
    return fix_motor_sign(net, model) + fix_zero_star_branch(net) + ensure_slack(net)
