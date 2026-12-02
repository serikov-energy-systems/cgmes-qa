"""Paths of the ENTSO-E CGMES 2.4.15 test configurations used here."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "raw" / "v2"
MICRO = "MicroGrid/BaseCase_BC/CGMES_v2.4.15_MicroGridTestConfiguration_"

CASES = {
    "MicroGrid BE": [MICRO + "BC_BE_v2.zip", MICRO + "BD_v2.zip"],
    "MicroGrid NL": [MICRO + "BC_NL_v2.zip", MICRO + "BD_v2.zip"],
    "MicroGrid assembled": [MICRO + "BC_Assembled_v2.zip"],
    "MiniGrid bus-branch": ["MiniGrid/BusBranch/*BaseCase_v3.zip", "MiniGrid/BusBranch/*Boundary_v3.zip"],
    "MiniGrid node-breaker": ["MiniGrid/NodeBreaker/*BaseCase_Complete_v3.zip",
                              "MiniGrid/NodeBreaker/*Boundary_v3.zip"],
    "SmallGrid bus-branch": ["SmallGrid/BusBranch/*BaseCase_Complete*.zip",
                             "SmallGrid/BusBranch/*Boundary*.zip"],
    "SmallGrid node-breaker": ["SmallGrid/NodeBreaker/*BaseCase_Complete*.zip",
                               "SmallGrid/NodeBreaker/*Boundary*.zip"],
    "RealGrid": ["RealGrid/*Configuration_v2.zip"],
}
ERROR_CASE = ["MicroGrid_Error/*.zip"]  # contains its own boundary files


def files(patterns) -> list:
    out = []
    for pattern in patterns:
        found = sorted(DATA.glob(pattern))
        if len(found) != 1:
            raise FileNotFoundError(f"{pattern}: {len(found)} matches under {DATA}")
        out.append(found[0])
    return out
