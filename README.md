# cgmes-qa: data quality checks and merging of CGMES grid models

Grid operators exchange network models in CGMES (CIM/XML). This repository asks three questions on the public ENTSO-E test configurations:

1. Which data defects can rules find before a load flow is run?
2. Does the model imported into pandapower reproduce the solved state (SV profile) that comes with the data?
3. Can two individual grid models be merged over their boundary set into one solvable model, and written back as an SV file?

A research study on public test models. It is not a conformity assessment, not a replacement for ENTSO-E validation tools and not an operational merging process.

![summary](figures/summary.png)

## What is in it

| Module | Content |
|---|---|
| `model.py` | own CIM/XML reader (lxml), nested zips, profiles joined into one object table |
| `checks.py` | 27 rules: references, headers, required attributes, topology, value domains, voltage levels, tap and shunt limits, SSH against SV |
| `pf.py` | pandapower import, load flow, comparison with SV voltages and angles |
| `repairs.py` | work-arounds for the import problems found |
| `merge.py` | pre-merge checks, boundary exchange table, merged model, tie flows |
| `export.py` | SV instance file of the merged state |
| `inject.py` | defect injection |

## Results

All numbers are in `results/*.csv`, produced by `python scripts/run_all.py`.

### Rules

- No findings of severity *error* on the eight CGMES 2.4.15 base cases. The warnings are mainly high x/r ratios (RealGrid, 59 lines), boundary lines between 220 and 225 kV, and small SSH against SV differences.
- On the merged CGMES 3.0 test sets there is one error: a `GeneratingUnit` reference in Svedala that does not resolve.
- On the ENTSO-E set with deliberate errors, the rules find 240 of 242 documented instances in 25 of 26 coded issue types (`documented_errors.csv`). The missed one is a transformer rated voltage about 5% off nominal, below the 20% threshold. Five further warning types of the documentation (empty region or node, undeclared properties) are not coded.
- **This is not an independent validation**: rules were written and corrected with that documentation at hand. The injection test (318 of 320 injected defects found) is also my own construction. Both missed cases are SSH load changes on MicroGrid, where the test counts only new findings and two loads are already flagged before injection.

### Load flow against the SV profile

| Test set | Largest voltage difference (p.u.) | Note |
|---|---|---|
| SmallGrid (both variants) | 0.00015 | angles within 0.006 degrees |
| MicroGrid NL | 0.00012 | |
| MiniGrid (both variants) | 0.0011 | only after the repairs below; the SV angles omit the 150 degree vector group shift, 0.011 degrees remain |
| RealGrid (7,359 buses) | 0.0098 | angles up to 7.5 degrees; converges only from the stored start values |
| MicroGrid assembled | 0.041 | cause not identified |
| MicroGrid BE alone | 0.073 | no reference machine in this model, I set one; not reproduced with either generator as slack |

### Two import problems in pandapower 3.5.6 (CGMES 2.4.15 converter)

1. **Sign of asynchronous machines.** `asynchronousMachinesCim16.py` sets `p_mw = -p`. In MiniGrid the three machines (5, 2 and 2 MW consumption in SSH and SV) arrive as generators.
2. **Zero star branch.** In the two MiniGrid three-winding transformers the medium voltage branch of the star equivalent is exactly zero, and the load flow does not converge. Moving `vk_mv_percent` by +0.1 points makes it converge. This changes the transformer slightly: a work-around, not a correction.

### Merging BE and NL

- Same boundary set, same scenario time, no id clashes outside the boundary; the scheduled exchanges at the five boundary nodes cancel exactly.
- After the equivalent injections are taken out, the physical flows at the boundary differ from the schedule by 3.3 to 7.7 MW (`merge_tie_flows.csv`).
- The merged solution differs from the SV of the ENTSO-E assembled model by up to 0.041 p.u., the same as the direct import of that assembled model.
- The written SV file (16 voltages, 14 power flows) reads back with all references resolved. The SSH profiles are not updated, so this is only a part of a real common grid model exchange.

### What rules cannot see

A wrong line reactance is formally valid data. Changing it on one SmallGrid line at a time and comparing with the reference state:

| Reactance factor | Visible in voltage (> 0.002 p.u.) | Visible in voltage or angle (> 0.1 degrees) |
|---|---|---|
| 1.1 | 1 of 176 | 59 of 176 |
| 1.5 | 66 of 176 | 146 of 176 |
| 2.0 | 105 of 176 | 167 of 176 |

The thresholds assume a reference state as exact as this synthetic one. Measured data would hide more.

## Run

```
pip install -r requirements.txt
pytest -q                      # synthetic model, no external data
python scripts/run_all.py      # needs the test configurations
python scripts/make_figure.py
```

Data are not included. Download the test configurations from the ENTSO-E CIM conformity page (https://www.entsoe.eu/data/cim/cim-conformity-and-interoperability/) and unpack:

- CGMES v2.4.15 test configurations (v4.0.3) into `data/raw/v2/`
- CGMES v3.0 test configurations (v3-0-3) into `data/raw/v3/`

The test models belong to ENTSO-E and carry their own terms (the v3.0 set is CC BY-NC-SA 4.0). The code here is MIT licensed.
