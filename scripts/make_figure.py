"""Figure: load flow accuracy per test set and visibility of a wrong line reactance."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
pf = pd.read_csv(ROOT / "results" / "powerflow_vs_sv.csv")
pf = pf[pf.solved != "no"]
pe = pd.read_csv(ROOT / "results" / "parameter_errors.csv")
fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.2))
labels = [c + (" (repaired)" if i == "with repairs" else "") for c, i in zip(pf.case, pf["import"])]
a.barh(labels, pf.dv_max_pu, color="#2a6f97")
a.set_xscale("log")
a.invert_yaxis()
a.set_xlabel("largest voltage difference to SV (p.u.)")
a.set_title("pandapower solution against the SV profile")
x = range(len(pe))
b.bar([i - 0.2 for i in x], pe.seen_dv_over_0_002pu / pe.lines * 100, 0.4, label="voltage only")
b.bar([i + 0.2 for i in x], pe.seen_by_either / pe.lines * 100, 0.4, label="voltage or angle")
b.set_xticks(list(x), [f"x times {f}" for f in pe.reactance_factor])
b.set_ylabel("lines where the error is visible (%)")
b.set_title("Wrong reactance on one line (SmallGrid)")
b.legend()
fig.tight_layout()
(ROOT / "figures").mkdir(exist_ok=True)
fig.savefig(ROOT / "figures" / "summary.png", dpi=150)
