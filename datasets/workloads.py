"""The five workloads of Section 5: editable relationship, keys, and target
templates per dataset.

Each workload has one editable relationship RHO between objects (label OBJ)
and containers; the outcome policy may delete RHO edges and relabel the
alternative edges CAND_<RHO> to RHO (datasets/add_edges.py creates both).
Keys, compiled by datasets/compile.py (always in this order, so that a key
keeps its index even when a workload does not use it):

  K1  descriptor (a property of the object, its container), mode K1_MODE
      (default IDENTIFIER), over the objects with label K1_LABEL
  K2  EXCLUSIVE, descriptor = the container, over the objects with K2_LABEL
  K3  EXCLUSIVE MANDATORY, anchored scope (an object with a container keeps
      one), local descriptor (the object's UNIQUE property); every workload

Target templates bind one parameter $b ({R} is replaced by RHO|CAND_RHO,
so that witnesses through alternatives are found as well). A workload's
targets are sampled with a seed that includes its name, so ILPG's
templates T1-T3 (ilpg_art) and T4-T5 (ilpg_art_y) keep separate names.
"""

WORKLOADS = {}

# WWC 2019: player -> squad. Rule: inside one squad, no two players have the
# same name (EXCLUSIVE over (name, squad); the players of the 3 exceptions
# are left out: label PGKN_NAME marks the others). A player is in several
# squads (one per tournament). Alternatives: 3 other squads of the same
# tournament per squad entry.
WORKLOADS["wwc_squad"] = dict(
    DB="wwc2019", OBJ="Person", RHO="SQUAD_MEMBER", out=True,
    PROP="a.name", UNIQUE="id", KEYS=["K1"], K1_LABEL="PGKN_NAME", K1_MODE="E",
    targets={
        "T1": "MATCH (a:Person)-[r1:{R}]->(c:Squad {{id: $b}}) RETURN [r1] AS sup",
        "T2": "MATCH (a:Person)-[r1:{R}]->(c:Squad)<-[r2:NAMED]-(t:Team {{id: $b}}) RETURN [r1, r2] AS sup",
        "T3": "MATCH (a1:Person)-[r1:{R}]->(c:Squad)<-[r2:{R}]-(a2:Person), "
              "(c)<-[r3:NAMED]-(:Team)-[r4:PLAYED_IN]->(m:Match {{id: $b}}), (c)-[r5:FOR]->(:Tournament)<-[r6:IN_TOURNAMENT]-(m) "
              "WHERE elementId(a1) < elementId(a2) AND a1.dob.year = a2.dob.year RETURN [r1, r2, r3, r4, r5, r6] AS sup",
        "T4": "MATCH (a:Person)-[r1:{R}]->(c:Squad)<-[r2:NAMED]-(:Team)-[r3:PLAYED_IN]->(m:Match {{id: $b}}), "
              "(c)-[r4:FOR]->(:Tournament)<-[r5:IN_TOURNAMENT]-(m), (a)-[r6:SCORED_GOAL]->(m) "
              "RETURN [r1, r2, r3, r4, r5, r6] AS sup",
        "T5": "MATCH (a1:Person)-[r1:{R}]->(c:Squad)<-[r2:{R}]-(a2:Person), "
              "(a1)-[r3:SCORED_GOAL]->(m:Match {{id: $b}})<-[r4:SCORED_GOAL]-(a2), (c)-[r5:FOR]->(:Tournament)<-[r6:IN_TOURNAMENT]-(m) "
              "WHERE elementId(a1) < elementId(a2) RETURN [r1, r2, r3, r4, r5, r6] AS sup",
    },
    bind={"T1": "MATCH (c:Squad) RETURN c.id AS b",
          "T2": "MATCH (t:Team)-[:NAMED]->(:Squad) RETURN DISTINCT t.id AS b",
          "T3": "MATCH (m:Match) RETURN m.id AS b",
          "T4": "MATCH (:Person)-[:SCORED_GOAL]->(m:Match) RETURN DISTINCT m.id AS b",
          "T5": "MATCH (a1:Person)-[:SCORED_GOAL]->(m:Match)<-[:SCORED_GOAL]-(a2:Person) "
                "WHERE elementId(a1) < elementId(a2) RETURN DISTINCT m.id AS b"})

# Stack Overflow: answer -> question. Rules: every answer answers exactly one
# question (IDENTIFIER over the answer's uuid), and a question has at most
# one accepted answer (EXCLUSIVE over the accepted answers, label PGKN_ACC).
# Alternatives: 3 questions that share a tag with the answer's question.
WORKLOADS["so_acc"] = dict(
    DB="stackoverflow", OBJ="Answer", RHO="ANSWERS", out=True,
    PROP="a.uuid", UNIQUE="uuid", KEYS=["K1", "K2"], K1_LABEL="Answer", K2_LABEL="PGKN_ACC",
    targets={
        "T1": "MATCH (a:Answer)-[r1:{R}]->(c:Question {{uuid: $b}}) RETURN [r1] AS sup",
        "T2": "MATCH (a:Answer)-[r1:{R}]->(c:Question)-[r2:TAGGED]->(t:Tag {{name: $b}}) RETURN [r1, r2] AS sup",
        "T3": "MATCH (a1:Answer)-[r1:{R}]->(c:Question)<-[r2:{R}]-(a2:Answer), (c)-[r3:TAGGED]->(t:Tag {{name: $b}}) "
              "WHERE elementId(a1) < elementId(a2) RETURN [r1, r2, r3] AS sup",
        "T4": "MATCH (u:User)-[r2:PROVIDED]->(a:Answer)-[r1:{R}]->(q:Question)<-[r3:ASKED]-(u), "
              "(q)-[r4:TAGGED]->(t:Tag {{name: $b}}) RETURN [r1, r2, r3, r4] AS sup",
        "T5": "MATCH (u:User {{uuid: $b}})-[r2:ASKED]->(q:Question)<-[r1:{R}]-(a:Answer) RETURN [r1, r2] AS sup",
    },
    bind={"T1": "MATCH (c:Question) RETURN c.uuid AS b",
          "T2": "MATCH (t:Tag) RETURN t.name AS b",
          "T3": "MATCH (t:Tag) RETURN t.name AS b",
          "T4": "MATCH (t:Tag) RETURN t.name AS b",
          "T5": "MATCH (u:User)-[:ASKED]->(:Question)<-[:ANSWERED]-(:Answer) RETURN DISTINCT u.uuid AS b"})

# FinCEN: filing -> beneficiary entity. Rule: every filing has exactly one
# beneficiary (IDENTIFIER over the filing's id). Alternatives are recorded:
# the other entities that the filing concerns.
WORKLOADS["fincen_ben"] = dict(
    DB="fincen", OBJ="Filing", RHO="BENEFICIARY", out=True,
    PROP="a.id", UNIQUE="id", KEYS=["K1"], K1_LABEL="Filing",
    targets={
        "T1": "MATCH (a:Filing)-[r1:{R}]->(c:Entity {{id: $b}}) RETURN [r1] AS sup",
        "T2": "MATCH (a:Filing)-[r1:{R}]->(c:Entity)-[r2:COUNTRY]->(t:Country {{code: $b}}) RETURN [r1, r2] AS sup",
        "T3": "MATCH (a1:Filing)-[r1:{R}]->(c:Entity)<-[r2:{R}]-(a2:Filing), (c)-[r3:COUNTRY]->(t:Country {{code: $b}}) "
              "WHERE elementId(a1) < elementId(a2) AND a1.originator_iso = a2.originator_iso RETURN [r1, r2, r3] AS sup",
        "T4": "MATCH (a:Filing)-[r1:{R}]->(c:Entity)-[r2:COUNTRY]->(t:Country {{code: $b}}), "
              "(a)-[r3:CONCERNS]->(e:Entity)-[r4:COUNTRY]->(t) RETURN [r1, r2, r3, r4] AS sup",
        "T5": "MATCH (a1:Filing)-[r1:{R}]->(c:Entity)<-[r2:{R}]-(a2:Filing) "
              "WHERE elementId(a1) < elementId(a2) AND a1.originator_bank_id = $b AND a2.originator_bank_id = $b "
              "RETURN [r1, r2] AS sup",
    },
    bind={"T1": "MATCH (c:Entity) RETURN c.id AS b",
          "T2": "MATCH (t:Country) RETURN t.code AS b",
          "T3": "MATCH (t:Country) RETURN t.code AS b",
          "T4": "MATCH (:Filing)-[:CONCERNS]->(:Entity)-[:COUNTRY]->(t:Country) RETURN DISTINCT t.code AS b",
          "T5": "MATCH (f:Filing) RETURN DISTINCT f.originator_bank_id AS b"})

# ILPG: law -> article. Rule: (article number, law) identifies every article
# (IDENTIFIER; datasets/ilpg_sweep.py restricts it to the laws of the most
# recent legislatures). Alternatives: 3 laws within two hops of the article
# (datasets/add_edges.py, ilpg_reserves). Templates T1-T3 here, T4-T5 below.
WORKLOADS["ilpg_art"] = dict(
    DB="ilpg", OBJ="Article", RHO="HAS_ARTICLE", out=False,
    PROP="a.number", UNIQUE="id", KEYS=["K1"], K1_LABEL="Article",
    targets={
        "T1": "MATCH (c:Law {{id: $b}})-[r1:{R}]->(a:Article) RETURN [r1] AS sup",
        "T2": "MATCH (t:Government {{name: $b}})<-[r2:UNDER_GOVERNMENT]-(c:Law)-[r1:{R}]->(a:Article) RETURN [r1, r2] AS sup",
        "T3": "MATCH (c:Law {{id: $b}})-[r1:{R}]->(a1:Article)-[r3:CITATION]->(a2:Article)<-[r2:{R}]-(c) RETURN [r1, r2, r3] AS sup",
    },
    bind={"T1": "MATCH (c:Law) RETURN c.id AS b",
          "T2": "MATCH (t:Government) RETURN t.name AS b",
          "T3": "MATCH (c:Law)-[:HAS_ARTICLE]->(:Article)-[:CITATION]->(:Article)<-[:HAS_ARTICLE]-(c) RETURN DISTINCT c.id AS b"})
WORKLOADS["ilpg_art_y"] = dict(
    WORKLOADS["ilpg_art"],
    targets={
        "T4": "MATCH (h:Legislature {{name: $b}})<-[r2:UNDER_LEGISLATURE]-(c:Law)-[r1:{R}]->(a:Article) "
              "WHERE a.number = '1' RETURN [r1, r2] AS sup",
        "T5": "MATCH (c1:Law {{id: $b}})-[r1:{R}]->(a1:Article)-[r3:CITATION]->(a2:Article)<-[r2:{R}]-(c2:Law) "
              "WHERE elementId(c1) <> elementId(c2) RETURN [r1, r2, r3] AS sup",
    },
    bind={"T4": "MATCH (h:Legislature) RETURN h.name AS b",
          "T5": "MATCH (c:Law)-[:HAS_ARTICLE]->(:Article)-[:CITATION]->(:Article)<-[:HAS_ARTICLE]-(c2:Law) "
                "WHERE elementId(c) <> elementId(c2) RETURN DISTINCT c.id AS b"})

# ICIJ: officer -> company (current directorships). Rule: a company with a
# current director keeps one (K3 only; discovery finds no total key among
# the companies' properties). Alternatives are recorded: former
# directorships. Templates: two directors of one company based in country $b
# (T1), an officer directing two companies of jurisdiction $b (T2, the case
# study), two directors of one company of jurisdiction $b sharing an address (T3).
WORKLOADS["icij_dir"] = dict(
    DB="icij", OBJ="Entity", RHO="DIRECTOR", out=False,
    PROP=None, UNIQUE="node_id", KEYS=["K3"],
    targets={
        "T1": "MATCH (c1:Officer)-[r1:{R}]->(a:Entity)<-[r2:{R}]-(c2:Officer) "
              "WHERE elementId(c1) < elementId(c2) AND c1.country_codes = $b AND c2.country_codes = $b "
              "RETURN [r1, r2] AS sup",
        "T2": "MATCH (a1:Entity)<-[r1:{R}]-(c:Officer)-[r2:{R}]->(a2:Entity) "
              "WHERE elementId(a1) < elementId(a2) AND a1.jurisdiction = $b AND a2.jurisdiction = $b "
              "RETURN [r1, r2] AS sup",
        "T3": "MATCH (c1:Officer)-[r1:{R}]->(a:Entity)<-[r2:{R}]-(c2:Officer), "
              "(c1)-[r3:registered_address]->(ad:Address)<-[r4:registered_address]-(c2) "
              "WHERE elementId(c1) < elementId(c2) AND a.jurisdiction = $b RETURN [r1, r2, r3, r4] AS sup",
    },
    bind={"T1": "MATCH (o:Officer)-[:DIRECTOR]->(:Entity) WHERE o.country_codes IS NOT NULL RETURN DISTINCT o.country_codes AS b",
          "T2": "MATCH (:Officer)-[:DIRECTOR]->(e:Entity) RETURN DISTINCT e.jurisdiction AS b",
          "T3": "MATCH (:Officer)-[:DIRECTOR]->(e:Entity) RETURN DISTINCT e.jurisdiction AS b"})


def rho_pattern(w, a="a", c="c", r="r", types=None):
    """Pattern of an editable edge between object a and container c."""
    t = types or w["RHO"]
    return f"({a})-[{r}:{t}]->({c})" if w["out"] else f"({c})-[{r}:{t}]->({a})"
