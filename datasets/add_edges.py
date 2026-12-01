"""Create the editable edges RHO and their alternatives CAND_RHO of each
workload in its Neo4j copy (and the labels its keys use). Idempotent: the
workload's edges and labels are removed first.

  wwc_squad   SQUAD_MEMBER = IN_SQUAD; CAND_SQUAD_MEMBER = 3 other squads of
              the same tournament per squad entry (seeded); label PGKN_NAME
              on every squad player except those sharing a name in a squad
  so_acc      ANSWERS = ANSWERED; CAND_ANSWERS = 3 questions sharing a tag
              with the answer's question (tags on more than half of the
              questions are ignored, unless the question has no other);
              label PGKN_ACC on accepted answers
  fincen_ben  BENEFICIARY = BENEFITS; CAND_BENEFICIARY = the other entities
              the filing CONCERNS (recorded)
  icij_dir    DIRECTOR = current directorships (officer_of edges of link
              "director (of)" without an end date); CAND_DIRECTOR = the
              former ones (with an end date)
  ilpg        CAND_HAS_ARTICLE: 3 laws within two hops of the article (not
              through another of its laws, each law with at most one
              legislature), filled with random laws when fewer exist; the
              editable edges are ILPG's own HAS_ARTICLE edges

Usage: python -m datasets.add_edges [wwc_squad so_acc fincen_ben icij_dir ilpg]
"""
import json
import random
import sys
from collections import defaultdict

from .db import driver, run

SEED = 20261019


def batched(xs, n=5000):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def reset(d, R, labels=()):
    run(d, f"MATCH ()-[r:{R}|CAND_{R}]->() CALL {{ WITH r DELETE r }} IN TRANSACTIONS OF 10000 ROWS")
    for lab in labels:
        run(d, f"MATCH (a:{lab}) CALL {{ WITH a REMOVE a:{lab} }} IN TRANSACTIONS OF 10000 ROWS")


def create(d, pairs, R):
    for b in batched(sorted(set(pairs))):
        run(d, f"UNWIND $ps AS p MATCH (a) WHERE elementId(a) = p[0] MATCH (c) WHERE elementId(c) = p[1] "
               f"CREATE (a)-[:{R}]->(c)", ps=[list(p) for p in b])


def label(d, ids, lab):
    for b in batched(sorted(set(ids))):
        run(d, f"UNWIND $ids AS x MATCH (a) WHERE elementId(a) = x SET a:{lab}", ids=b)


def wwc_squad():
    d = driver("wwc2019")
    R = "SQUAD_MEMBER"
    reset(d, R, ["PGKN_NAME"])
    cur = run(d, """MATCH (p:Person)-[:IN_SQUAD]->(s:Squad)-[:FOR]->(t:Tournament)
                    RETURN elementId(p) AS p, p.id AS pid, elementId(s) AS s, s.id AS sid, elementId(t) AS t""")
    squads_of_t, mine = defaultdict(set), defaultdict(set)
    for r in run(d, "MATCH (s:Squad)-[:FOR]->(t:Tournament) RETURN elementId(s) AS s, elementId(t) AS t"):
        squads_of_t[r["t"]].add(r["s"])
    for r in cur:
        mine[r["p"]].add(r["s"])
    alt = set()
    for r in cur:
        cands = sorted(squads_of_t[r["t"]] - mine[r["p"]])
        for s in random.Random(f"{SEED}-{r['pid']}-{r['sid']}").sample(cands, min(3, len(cands))):
            alt.add((r["p"], s))
    create(d, [(r["p"], r["s"]) for r in cur], R)
    create(d, sorted(alt), "CAND_" + R)
    dup = run(d, """MATCH (p:Person)-[:IN_SQUAD]->(s:Squad) WITH s, p.name AS nm, collect(elementId(p)) AS ps
                    WHERE size(ps) > 1 UNWIND ps AS p RETURN DISTINCT p""")
    out = {r["p"] for r in dup}
    players = {r["p"] for r in cur}
    label(d, players - out, "PGKN_NAME")
    d.close()
    return dict(edges=len(cur), alternatives=len(alt), players=len(players), left_out=len(out))


def so_acc():
    d = driver("stackoverflow")
    R = "ANSWERS"
    reset(d, R, ["PGKN_ACC"])
    cur = run(d, "MATCH (a:Answer)-[:ANSWERED]->(q:Question) RETURN elementId(a) AS a, a.uuid AS u, elementId(q) AS q")
    tags = defaultdict(set)
    for r in run(d, "MATCH (q:Question)-[:TAGGED]->(t:Tag) RETURN elementId(q) AS q, t.name AS t"):
        tags[r["q"]].add(r["t"])
    nq = run(d, "MATCH (q:Question) RETURN count(q) AS n")[0]["n"]
    freq = defaultdict(int)
    for ts in tags.values():
        for t in ts:
            freq[t] += 1
    common = {t for t, n in freq.items() if n > nq / 2}
    by_tag = defaultdict(set)
    for q, ts in tags.items():
        for t in ts:
            by_tag[t].add(q)
    alt = []
    for r in cur:
        ts = tags.get(r["q"], set())
        use = (ts - common) or ts
        cands = sorted(set().union(*(by_tag[t] for t in use)) - {r["q"]}) if use else []
        alt += [(r["a"], q) for q in random.Random(f"{SEED}-{r['u']}").sample(cands, min(3, len(cands)))]
    create(d, [(r["a"], r["q"]) for r in cur], R)
    create(d, alt, "CAND_" + R)
    label(d, [r["a"] for r in run(d, "MATCH (a:Answer) WHERE a.is_accepted = true RETURN elementId(a) AS a")], "PGKN_ACC")
    d.close()
    return dict(edges=len(cur), alternatives=len(alt), ignored_common_tags=sorted(common))


def fincen_ben():
    d = driver("fincen")
    R = "BENEFICIARY"
    reset(d, R)
    cur = [(r["f"], r["e"]) for r in run(d, "MATCH (f:Filing)-[:BENEFITS]->(e:Entity) RETURN elementId(f) AS f, elementId(e) AS e")]
    alt = [(r["f"], r["e"]) for r in run(d, """MATCH (f:Filing)-[:BENEFITS]->(b:Entity) MATCH (f)-[:CONCERNS]->(e:Entity)
                                               WHERE e <> b RETURN DISTINCT elementId(f) AS f, elementId(e) AS e""")]
    create(d, cur, R)
    create(d, alt, "CAND_" + R)
    d.close()
    return dict(edges=len(cur), alternatives=len(alt))


def icij_dir():
    d = driver("icij")
    run(d, "MATCH ()-[r:DIRECTOR|CAND_DIRECTOR]->() CALL { WITH r DELETE r } IN TRANSACTIONS OF 10000 ROWS")
    run(d, """MATCH (o:Officer)-[r:officer_of]->(e:Entity)
              WHERE r.link IN ['director of', 'director'] AND (r.end_date IS NULL OR r.end_date = '')
              CALL { WITH o, e, r CREATE (o)-[:DIRECTOR {src: elementId(r)}]->(e) } IN TRANSACTIONS OF 50000 ROWS""")
    run(d, """MATCH (o:Officer)-[r:officer_of]->(e:Entity)
              WHERE r.link IN ['director of', 'director'] AND r.end_date IS NOT NULL AND r.end_date <> ''
              CALL { WITH o, e, r CREATE (o)-[:CAND_DIRECTOR {src: elementId(r), end_date: r.end_date}]->(e) } IN TRANSACTIONS OF 50000 ROWS""")
    n = run(d, "MATCH ()-[r:DIRECTOR]->() RETURN count(r) AS n")[0]["n"]
    m = run(d, "MATCH ()-[r:CAND_DIRECTOR]->() RETURN count(r) AS n")[0]["n"]
    d.close()
    return dict(edges=n, alternatives=m)


def ilpg(k=3):
    d = driver("ilpg")
    O, R, C, CR = "Article", "HAS_ARTICLE", "Law", "CAND_HAS_ARTICLE"
    rho = lambda a, c: f"({c})-[:{R}]->({a})"
    run(d, f"MATCH ()-[r:{CR}]->() CALL {{ WITH r DELETE r }} IN TRANSACTIONS OF 10000 ROWS")
    hub_ok = " AND COUNT { (c)-[:UNDER_LEGISLATURE]->(:Legislature) } <= 1"
    conts = [r["c"] for r in run(d, f"MATCH (c:{C}) WHERE true{hub_ok} RETURN elementId(c) AS c")]
    objs = [r["a"] for r in run(d, f"MATCH (a:{O}) WHERE EXISTS {{ {rho('a', '')} }} RETURN elementId(a) AS a ORDER BY a")]
    cur = {r["a"]: set(r["cs"]) for r in run(d, f"MATCH {rho('a', 'c')} WHERE a:{O} "
                                                f"RETURN elementId(a) AS a, collect(elementId(c)) AS cs")}
    pairs = []
    for b in batched(objs, 1000):
        res = run(d, f"""UNWIND $ids AS x MATCH (a) WHERE elementId(a) = x
            CALL (a) {{
              MATCH p = (a)-[*1..2]-(c:{C})
              WHERE NOT EXISTS {{ {rho('a', 'c')} }}
                AND NONE(n IN nodes(p)[1..-1] WHERE EXISTS {{ {rho('a', 'n')} }}){hub_ok}
              RETURN DISTINCT elementId(c) AS c LIMIT 30 }}
            RETURN x AS a, collect(c) AS cs""", ids=b)
        got = {r["a"]: r["cs"] for r in res}
        for a in b:
            cs = sorted(set(got.get(a, [])))
            r2 = random.Random(f"{SEED}-{a}")
            pick = r2.sample(cs, min(k, len(cs)))
            tries = 0
            while len(pick) < k and tries < 100:
                tries += 1
                c = conts[r2.randrange(len(conts))]
                if c not in cur.get(a, ()) and c not in pick:
                    pick.append(c)
            pairs += [(a, c) for c in pick]
    for b in batched(pairs, 5000):
        run(d, f"UNWIND $ps AS p MATCH (a) WHERE elementId(a) = p[0] MATCH (c) WHERE elementId(c) = p[1] "
               f"CREATE (c)-[:{CR}]->(a)", ps=[list(p) for p in b])
    d.close()
    return dict(alternatives=len(pairs))


if __name__ == "__main__":
    for w in sys.argv[1:] or ["wwc_squad", "so_acc", "fincen_ben", "icij_dir", "ilpg"]:
        print(w, json.dumps(globals()[w]()), flush=True)
