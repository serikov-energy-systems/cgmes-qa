"""Merge two individual grid models (IGM) that share one boundary set into one grid model."""
from __future__ import annotations

from pathlib import Path

from .model import Model, load


def exchange_checks(first: Model, second: Model, boundary: Model) -> dict:
    """Checks that run before two IGMs are combined."""
    problems = []
    clash = (set(first.objects) & set(second.objects)) - set(boundary.objects)
    if clash:
        problems.append(f"{len(clash)} object ids used by both models outside the boundary set")
    times = {h.scenario_time for m in (first, second) for h in m.headers
             if any("StateVariables" in p or "SteadyState" in p for p in h.profiles)}
    if len(times) != 1:
        problems.append(f"different scenario times: {sorted(map(str, times))}")
    boundary_ids = {h.id for h in boundary.headers}
    for label, m in (("first", first), ("second", second)):
        if not boundary_ids <= {h.id for h in m.headers}:
            problems.append(f"{label} model was not read with this boundary set")
    return {"problems": problems, "shared_ids": len(set(first.objects) & set(second.objects)),
            "scenario_time": sorted(map(str, times))}


def boundary_injections(model: Model, boundary: Model) -> dict:
    """Scheduled exchange per boundary node from the equivalent injections (SSH, MVA)."""
    out = {}
    for injection in model.of("EquivalentInjection"):
        for terminal in model.terminals(injection.id):
            node = terminal.ref("Terminal.TopologicalNode")
            if node in boundary.objects:
                value = complex(injection.num("EquivalentInjection.p", 0.0),
                                injection.num("EquivalentInjection.q", 0.0))
                total, ids = out.get(node, (0j, []))
                out[node] = (total + value, ids + [injection.id])
    return out


def boundary_table(first: Model, second: Model, boundary: Model) -> list:
    a, b = boundary_injections(first, boundary), boundary_injections(second, boundary)
    rows = []
    for node in sorted(set(a) | set(b)):
        name = boundary.objects[node].attrs.get("IdentifiedObject.name", node)
        first_value = a[node][0] if node in a else None
        second_value = b[node][0] if node in b else None
        both = first_value is not None and second_value is not None
        rows.append({"node": node, "name": name,
                     "p_first_mw": None if first_value is None else first_value.real,
                     "p_second_mw": None if second_value is None else second_value.real,
                     "mismatch_mva": abs(first_value + second_value) if both else None})
    return rows


def tie_flows(net, rows: list, area_line_ids: set) -> list:
    """Flow leaving each boundary node over the lines of one area, from the solved merged model."""
    bus_of = {origin: bus for bus, origin in net.bus["origin_id"].items()}
    out = []
    for row in rows:
        bus = bus_of.get(row["node"])
        if bus is None:
            continue
        flow, lines = 0.0, 0
        for index, line in net.line.iterrows():
            if line["origin_id"] not in area_line_ids or not line["in_service"]:
                continue
            if line["from_bus"] == bus:
                flow += net.res_line.at[index, "p_from_mw"]
                lines += 1
            elif line["to_bus"] == bus:
                flow += net.res_line.at[index, "p_to_mw"]
                lines += 1
        out.append({"name": row["name"], "lines": lines, "scheduled_mw": row["p_second_mw"],
                    "computed_mw": float(flow),
                    # flow into the area's line should be the negative of its injection
                    "deviation_mw": float(flow + row["p_second_mw"])})
    return out


def open_boundary_injections(net, ids: set) -> int:
    """Take the equivalent injections (stand-ins for the neighbour) out of the merged model."""
    count = 0
    for table in ("ward", "xward", "sgen", "load"):
        if len(net[table]):
            mask = net[table]["origin_id"].isin(ids)
            net[table].loc[mask, "in_service"] = False
            count += int(mask.sum())
    return count


def merged_files(first: list, second: list) -> list:
    """File list for the importer; the boundary set (last entry) appears once."""
    if Path(first[-1]).name != Path(second[-1]).name:
        raise ValueError("the two models refer to different boundary sets")
    return [first[0], second[0], first[-1]]


def load_parts(files_a: list, files_b: list):
    return load(*files_a), load(*files_b), load(files_a[-1])
