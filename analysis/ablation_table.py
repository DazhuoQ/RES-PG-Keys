"""Table 3 (Q4): median time of each ablation variant per dataset, in ms,
from the collected runs of experiments/q4_ablation.py.

Usage: python -m analysis.ablation_table RESULTS/q4_runs.json.gz"""
import statistics
import sys

from experiments.collect import load
from experiments.q4_ablation import DATASETS, METHODS

ROWS = {"GF-base": r"\textsf{GF-base}", "GF+cone": r"\quad+ target cone", "GF+filtering": r"\quad+ flow filtering",
        "GF+coarsening": r"\quad+ coarsening", "GF+incremental": r"\quad+ incremental pricing",
        "GF+lazy-rows": r"\quad+ lazy rows", "GF+witness-classes": r"\quad+ witness classes",
        "GF+decomposition": r"\quad+ decomposed selection", "GF": r"\quad+ trunc.\ cones (\textsf{GF})"}

runs = load(sys.argv[1])
for m in METHODS:
    cells = []
    for ds in DATASETS:
        ts = [r["time"] for r in runs if r["ds"] == ds and r["m"] == m]
        bad = sum(1 for r in runs if r["ds"] == ds and r["m"] == m and r["status"] not in ("optimal", "infeasible"))
        v = 1000 * statistics.median(ts)
        c = f"{v:.2f}" if v < 10 else f"{v:.1f}"
        cells.append((rf"\textbf{{{c}}}" if m == "GF" else c) + (f" ({bad} unsolved)" if bad else ""))
    print(f"{ROWS[m]} & " + " & ".join(cells) + r"\\")
