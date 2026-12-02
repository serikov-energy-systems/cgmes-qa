"""Run all studies and write the results to results/ (needs the ENTSO-E data in data/raw).

    python scripts/run_all.py            # everything
    python scripts/run_all.py quality    # one step
"""
import copy
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandapower as pp
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cgmesqa import cases, checks, export, inject, merge, pf, repairs
from cgmesqa.model import load

OUT = ROOT / "results"
OUT.mkdir(exist_ok=True)


def save(name, rows):
    frame = pd.DataFrame(rows)
    frame.to_csv(OUT / f"{name}.csv", index=False, float_format="%.6g")
    print(f"\n== {name}\n{frame.to_string(index=False)}", flush=True)


def quality():
    counts, details = [], []
    for name, patterns in list(cases.CASES.items()) + [("MicroGrid with errors", cases.ERROR_CASE)]:
        model = load(*cases.files(patterns))
        found = checks.run_all(model)
        counts.append({"case": name, "objects": len(model.objects), "files": len(model.headers),
                       "errors": sum(f.severity == "error" for f in found),
                       "warnings": sum(f.severity == "warning" for f in found)})
        for rule, n in sorted(Counter(f.rule for f in found).items()):
            details.append({"case": name, "rule": rule, "findings": n})
    save("quality_summary", counts)
    save("quality_by_rule", details)
    save("rules", [{"rule": r.rule_name, "severity": r.severity,
                    "description": r.description.split("\n")[0]} for r in checks.RULES])


# Error types of the assembled model in the ENTSO-E error test documentation:
# (documented issue, class, documented count, rule, text that the finding message contains)
DOCUMENTED = [
    ("DiagramObject name missing", "DiagramObject", 194, "required_attribute", "name"),
    ("TopologicalIsland angle reference missing", "TopologicalIsland", 1, "angle_reference", ""),
    ("rdf:ID not a valid name", "EnergyConsumer", 1, "id_format", ""),
    ("EnergyConsumer.p missing", "EnergyConsumer", 1, "required_attribute", "EnergyConsumer.p"),
    ("EnergyConsumer.q missing", "EnergyConsumer", 1, "required_attribute", "EnergyConsumer.q"),
    ("EnergyConsumer without container", "EnergyConsumer", 1, "equipment_container", ""),
    ("EnergyConsumer name missing", "EnergyConsumer", 1, "required_attribute", "name"),
    # the file writes these values under the misspelled class EquivalentInjections
    ("EquivalentInjection.p/q missing (misspelled class)", "EquivalentInjection", 1,
     "class_mismatch", "EquivalentInjections"),
    ("GeneratingUnit name missing", "GeneratingUnit", 1, "required_attribute", "name"),
    ("OperationalLimitType.limitType wrong or missing", "OperationalLimitType", 1,
     "namespace_consistency", "limitType"),
    ("referencePriority missing", "SynchronousMachine", 4, "required_attribute", "referencePriority"),
    ("TopologicalNode without base voltage", "TopologicalNode", 1, "base_voltage", ""),
    ("RegulatingControl.discrete invalid", "RegulatingControl", 1, "value_domain", "discrete"),
    ("GeneratingUnit in wrong container", "GeneratingUnit", 5, "generating_unit_container", ""),
    ("unit multiplier invalid", "TapChangerControl", 1, "value_domain", "Multiplier"),
    ("shortName too long", "EnergyConsumer", 1, "name_length", "shortName"),
    ("Substation name too long", "Substation", 1, "name_length", ".name"),
    ("Terminal.connected missing", "Terminal", 1, "terminal_connected_flag", ""),
    ("EnergyConsumer without base voltage", "EnergyConsumer", 1, "base_voltage", ""),
    ("EquivalentInjection without base voltage", "EquivalentInjection", 10, "base_voltage", ""),
    ("SV shunt sections above maximum", "SvShuntCompensatorSections", 1, "shunt_sections", ""),
    ("SV tap step above maximum", "SvTapStep", 1, "tap_range", ""),
    ("SvPowerFlow missing for shunt", "LinearShuntCompensator", 3, "sv_flow_missing", ""),
    ("EnergyConsumer without terminal", "EnergyConsumer", 1, "terminal_count", ""),
    ("line ends on different base voltages", "ACLineSegment", 5, "line_end_voltages", ""),
    ("transformer rated voltage differs", "PowerTransformerEnd", 2, "transformer_rated_voltage", ""),
]


def documented_errors():
    found = checks.run_all(load(*cases.files(cases.ERROR_CASE)))
    rows = []
    for issue, cls, expected, rule, text in DOCUMENTED:
        hits = [f for f in found if f.rule == rule and text in f.message
                and (f.cls == cls or rule == "namespace_consistency")]
        rows.append({"documented_issue": issue, "class": cls, "documented": expected,
                     "found": len(hits), "rule": rule})
    save("documented_errors", rows)


def power_flow():
    rows, log = [], []
    for name, patterns in cases.CASES.items():
        paths = cases.files(patterns)
        model = load(*paths)
        net = pf.import_net(paths)
        for label, with_repairs in (("as imported", False), ("with repairs", True)):
            trial = copy.deepcopy(net)
            if with_repairs:
                done = repairs.apply_all(trial, model)
                log += [{"case": name, "repair": d} for d in done]
                if not done:
                    continue
            how = pf.solve(trial)
            row = {"case": name, "import": label, "buses": len(trial.bus), "solved": how or "no"}
            if how:
                row.update(pf.compare(trial, model))
            rows.append(row)
    save("powerflow_vs_sv", rows)
    save("repairs", log)


def merge_study():
    be = cases.files(cases.CASES["MicroGrid BE"])
    nl = cases.files(cases.CASES["MicroGrid NL"])
    first, second, boundary = merge.load_parts(be, nl)
    info = merge.exchange_checks(first, second, boundary)
    table = merge.boundary_table(first, second, boundary)
    save("merge_boundary", [{k: v for k, v in r.items() if k != "node"} for r in table])

    files = merge.merged_files(be, nl)
    merged_model = load(*files)
    net = pf.import_net(files)
    ids = set()
    for side in (first, second):
        for _total, found in merge.boundary_injections(side, boundary).values():
            ids.update(found)
    opened = merge.open_boundary_injections(net, ids)
    repairs.apply_all(net, merged_model)
    how = pf.solve(net)
    if not how:
        raise SystemExit("merged model did not solve")
    nl_lines = {line.id for line in second.of("ACLineSegment")} - set(boundary.objects)
    save("merge_tie_flows", merge.tie_flows(net, table, nl_lines))

    assembled = load(*cases.files(cases.CASES["MicroGrid assembled"]))
    save("merge_comparison", [
        {"reference": "SV of ENTSO-E assembled model", **pf.compare(net, assembled)},
        {"reference": "SV of NL individual model", **pf.compare(net, second)}])

    depends = [h.id for m in (first, second) for h in m.headers
               if any("Topology" in p or "SteadyState" in p for p in h.profiles)
               and not any("Boundary" in p for p in h.profiles)]
    depends += [h.id for h in boundary.headers if any("Topology" in p for p in h.profiles)]
    target = OUT / "merged_SV.xml"
    counts = export.write_sv(net, target, depends, info["scenario_time"][0], "urn:cgmes-qa:merge")

    # read the written file back and compare it with the solution and the input objects
    reread = load(target)
    voltages = checks.voltages(reread)
    errors = [abs(abs(voltages[o]) - net.res_bus.at[b, "vm_pu"] * net.bus.at[b, "vn_kv"])
              for b, o in net.bus["origin_id"].items() if o in voltages]
    missing = [t for obj in reread.objects.values() for targets in obj.refs.values()
               for t in targets if t not in merged_model.objects]
    known = {h.id for m in (first, second, boundary) for h in m.headers}
    summary = {"problems_before_merge": info["problems"], "shared_ids": info["shared_ids"],
               "boundary_injections_opened": opened, "solved": how,
               "losses_mw": float(sum(net[t]["pl_mw"].sum() for t in
                                      ("res_line", "res_trafo", "res_trafo3w"))),
               "sv_written": counts, "reread_max_voltage_error_kv": float(np.max(errors)),
               "references_not_found_in_inputs": len(missing),
               "header_dependencies_not_found": len(set(reread.headers[0].dependencies) - known)}
    (OUT / "merge_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


def injection_study():
    rows = []
    for name in ("SmallGrid bus-branch", "MicroGrid assembled"):
        model = load(*cases.files(cases.CASES[name]))
        rows += [{"case": name, **r} for r in inject.run(model, trials=20, seed=1)]
    save("injected_defects", rows)


def parameter_errors():
    """Wrong line reactance: no rule can see it, only the comparison with a solved state can."""
    paths = cases.files(cases.CASES["SmallGrid bus-branch"])
    net = pf.import_net(paths)
    pf.solve(net)
    base_v, base_a = net.res_bus.vm_pu.copy(), net.res_bus.va_degree.copy()
    rows = []
    for factor in (1.1, 1.5, 2.0):
        dv, da, failed = [], [], 0
        for line in net.line.index[net.line.in_service]:
            trial = copy.deepcopy(net)
            trial.line.at[line, "x_ohm_per_km"] *= factor
            try:
                with pf.quiet():
                    pp.runpp(trial, init="results", calculate_voltage_angles=True)
            except pp.LoadflowNotConverged:
                failed += 1
                continue
            dv.append(float((trial.res_bus.vm_pu - base_v).abs().max()))
            da.append(float((trial.res_bus.va_degree - base_a).abs().max()))
        dv, da = np.array(dv), np.array(da)
        rows.append({"reactance_factor": factor, "lines": len(dv) + failed, "not_converged": failed,
                     "seen_dv_over_0_002pu": int((dv > 0.002).sum()),
                     "seen_angle_over_0_1deg": int((da > 0.1).sum()),
                     "seen_by_either": int(((dv > 0.002) | (da > 0.1)).sum())})
    save("parameter_errors", rows)


def cgmes3():
    """The rules on the merged CGMES 3.0 test sets (quality checks only)."""
    base = ROOT / "data" / "raw" / "v3"
    rows = []
    for folder in sorted(base.glob("*/v3.0/**/*-Merged")):
        model = load(folder)
        found = checks.run_all(model)
        rows.append({"set": folder.name, "objects": len(model.objects),
                     "errors": sum(f.severity == "error" for f in found),
                     "warnings": sum(f.severity == "warning" for f in found),
                     "top_rules": "; ".join(f"{r} {n}" for r, n in
                                            Counter(f.rule for f in found).most_common(3))})
    save("cgmes3_quality", rows)


if __name__ == "__main__":
    steps = [quality, documented_errors, power_flow, merge_study, injection_study,
             parameter_errors, cgmes3]
    wanted = sys.argv[1:]
    for step in steps:
        if not wanted or step.__name__ in wanted:
            step()
