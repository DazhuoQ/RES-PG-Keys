"""Q4 (Section 5.5, Table 3): the ablation of GF. GF-base, then one
component added per variant, up to GF, on every target of WWC, SO (all
alternatives), FinCEN, and ICIJ (edge operations only), with a four-hour
limit.

Usage: python -m experiments.q4_ablation DATA JOBS
"""
import sys

from respg.methods import ABLATION

from . import settings as S

DATASETS = ["wwc_squad", "so_acc", "fincen_ben", "icij_dir"]
METHODS = ["GF-base"] + [f"GF+{c}" for c in ABLATION] + ["GF"]
LIMIT = 4 * 3600

if __name__ == "__main__":
    data, path = sys.argv[1:3]
    S.jobs([(ds, t, m, LIMIT) for ds in DATASETS for t in range(len(S.load(data, ds)[1])) for m in METHODS], path)
