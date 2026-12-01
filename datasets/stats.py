"""Table 2: vertices, edges, vertex labels, and edge labels of each public
release, without what datasets/add_edges.py adds (the editable edges and
their alternatives, and the labels PGKN_*).

Usage: python -m datasets.stats"""
from .db import driver, run

ADDED_EDGES = {"SQUAD_MEMBER", "ANSWERS", "BENEFICIARY", "DIRECTOR"}
NAMES = {"wwc2019": "WWC", "stackoverflow": "SO", "fincen": "FinCEN", "ilpg": "ILPG", "icij": "ICIJ"}

for db, name in NAMES.items():
    d = driver(db)
    n = run(d, "MATCH (n) RETURN count(n) AS c")[0]["c"]
    vl = [r["l"] for r in run(d, "CALL db.labels() YIELD label AS l RETURN l")]
    vl = [x for x in vl if not x.startswith("PGK") and run(d, f"MATCH (n:`{x}`) RETURN count(n) > 0 AS c")[0]["c"]]
    el = {}
    for r in run(d, "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c"):
        if r["t"] not in ADDED_EDGES and not r["t"].startswith("CAND_"):
            el[r["t"]] = r["c"]
    d.close()
    print(f"{name:7s} |V| = {n:>9,}  |E| = {sum(el.values()):>9,}  vertex labels {len(vl)}  edge labels {len(el)}")
