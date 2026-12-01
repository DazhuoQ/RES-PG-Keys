"""Key discovery on the editable relationships (Section 5.1, Datasets).

For each relationship between objects and containers, the table of its
current edges (object properties, the container, container properties,
and hubs one fixed edge beyond the container) is searched for minimal
unique column combinations of up to three columns (exact keys, and
approximate ones whose violation rate g3, the share of rows to drop for
uniqueness, is at most 5%). Also reported: whether every object has the
relationship (mandatory) and at most one edge of it (singleton), and the
collision potential of a key with the container: the mean number of
containers that hold an object with the same remaining descriptor value;
above 1, moving an object can clash at its new container. Columns with
(almost) only distinct values are listed as near-identifiers.
datasets/workloads.py states the keys used, chosen from these results;
identifier keys over an object's own id need no search.

Usage: python -m datasets.discover_keys OUT.json   (after datasets.add_edges)"""
import itertools
import json
import sys
import time

import pandas as pd

from .db import driver, run

# (database, object label, relationship, container label, object is the source,
#  object properties, container properties, hubs {name: pattern from c to h})
ROLES = [
    ("wwc2019", "Person", "IN_SQUAD", "Squad", True, ["name", "dob"], [],
     {"tournament": "(c)-[:FOR]->(h:Tournament)", "team": "(c)<-[:NAMED]-(h:Team)"}),
    ("stackoverflow", "Answer", "ANSWERED", "Question", True, ["score", "is_accepted", "title"],
     ["answer_count", "view_count"], {"asker": "(c)<-[:ASKED]-(h:User)"}),
    ("fincen", "Filing", "BENEFITS", "Entity", True,
     ["originator_bank_id", "beneficiary_bank_id", "originator_iso", "filer_org_name_id", "sar_id",
      "beneficiary_bank_country", "originator_bank_country"], ["location", "country"],
     {"country": "(c)-[:COUNTRY]->(h:Country)"}),
    ("ilpg", "Article", "HAS_ARTICLE", "Law", False, ["number", "title"], ["typeLaw", "year"],
     {"legislature": "(c)-[:UNDER_LEGISLATURE]->(h:Legislature)", "government": "(c)-[:UNDER_GOVERNMENT]->(h:Government)"}),
    ("icij", "Entity", "DIRECTOR", "Officer", False, ["name", "jurisdiction", "incorporation_date", "status"],
     ["country_codes"], {}),
]

MAXK, G3_MAX = 3, 0.05


def table(d, o, rel, c, out, oprops, cprops, hubs):
    pat = f"(a:{o})-[r:{rel}]->(c:{c})" if out else f"(a:{o})<-[r:{rel}]-(c:{c})"
    sel = ["elementId(a) AS obj", "elementId(c) AS cont"] + [f"a.`{p}` AS `o.{p}`" for p in oprops] + \
          [f"c.`{p}` AS `c.{p}`" for p in cprops]
    # hubs: collected per row (an aggregation keyed on the other columns,
    # i.e. per role edge); kept only when unique for the container
    hub = "".join(f"OPTIONAL MATCH {pt.replace('(h:', f'(h_{n}:')} " for n, pt in hubs.items())
    sel += [f"collect(DISTINCT elementId(h_{n})) AS `h.{n}`" for n in hubs]
    q = f"MATCH {pat} {hub}RETURN elementId(r) AS rid, {', '.join(sel)}"
    T = pd.DataFrame(run(d, q)).drop(columns=["rid"])
    for n in hubs:     # a hub must be unique per container to be a descriptor
        T[f"h.{n}"] = T[f"h.{n}"].map(lambda x: x[0] if isinstance(x, list) and len(x) == 1 else None)
    for col in T.columns:
        T[col] = T[col].map(lambda x: None if x is None or x == "" else (str(x) if not isinstance(x, (int, float, bool)) else x))
    return T


def g3(T, cols):
    sub = T[cols].dropna()
    if sub.empty:
        return None, 0.0
    return 1 - len(sub.drop_duplicates()) / len(sub), len(sub) / len(T)


def collision(T, cols, anchor):
    rest = [x for x in cols if x != anchor]
    if not rest:
        return None
    sub = T[cols].dropna()
    return round(sub.groupby(rest)[anchor].nunique().mean(), 2)


def analyse(role):
    ds, o, rel, c, out, oprops, cprops, hubs = role
    d = driver(ds); t0 = time.time()
    T = table(d, o, rel, c, out, oprops, cprops, hubs)
    nobj = run(d, f"MATCH (a:{o}) RETURN count(a) AS n")[0]["n"]
    d.close()
    per = T.groupby("obj").size()
    res = dict(role=f"{o}-[:{rel}]-{c}", rows=len(T), objects=nobj, with_role=int(per.size),
               mandatory=round(per.size / nobj, 4), max_per_object=int(per.max()), singleton=bool(per.max() == 1))
    cols = [x for x in T.columns if x != "obj"]
    nearid = [x for x in cols if x.startswith("o.") and T[x].notna().mean() > 0.5 and T[x].nunique() >= 0.99 * T[x].notna().sum()]
    res["near_identifiers"] = nearid
    cand = [x for x in cols if x not in nearid]
    found = []
    for k in range(1, MAXK + 1):
        for comb in itertools.combinations(cand, k):
            comb = list(comb)
            if any(set(f["cols"]) <= set(comb) and f["g3"] <= 0 for f in found):
                continue
            if any(set(f["cols"]) < set(comb) for f in found):
                continue
            e, cov = g3(T, comb)
            if e is None or e > G3_MAX or cov < 0.5:
                continue
            anchor = "cont" if "cont" in comb else next((x for x in comb if x[:2] in ("h.", "c.")), None)
            found.append(dict(cols=comb, g3=round(e, 4), coverage=round(cov, 4), exact=e == 0,
                              via_role=anchor is not None,
                              collision=collision(T, comb, anchor) if anchor else None))
    res["keys"] = sorted(found, key=lambda f: (not f["via_role"], f["g3"], len(f["cols"])))
    res["seconds"] = round(time.time() - t0, 1)
    return ds, res


if __name__ == "__main__":
    out = {}
    for role in ROLES:
        ds, res = analyse(role)
        out.setdefault(ds, []).append(res)
        print(ds, res["role"], f"rows {res['rows']} mandatory {res['mandatory']} max/obj {res['max_per_object']} "
              f"near-ids {res['near_identifiers']} {res['seconds']}s", flush=True)
        for f in res["keys"][:12]:
            print("   ", "EXACT" if f["exact"] else f"g3={f['g3']}", f["cols"], "cov", f["coverage"],
                  "role" if f["via_role"] else "local", "collision", f["collision"], flush=True)
        json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)
