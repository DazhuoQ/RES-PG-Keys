"""Connections to the five Neo4j copies created by datasets/setup_neo4j.sh.

NEO4J_DIR (default ./neo4j) holds the copies and the password file
.neo4j_pw; each copy listens on localhost on its own Bolt port."""
import os
from pathlib import Path

from neo4j import GraphDatabase

NEO4J_DIR = Path(os.environ.get("NEO4J_DIR", "neo4j"))
PORTS = {"wwc2019": 7701, "stackoverflow": 7702, "fincen": 7703, "ilpg": 7704, "icij": 7705}


def driver(name):
    """Driver for a database ("wwc2019", ...) or for a workload's database."""
    from .workloads import WORKLOADS
    name = WORKLOADS.get(name, {}).get("DB", name)
    pw = (NEO4J_DIR / ".neo4j_pw").read_text().strip()
    return GraphDatabase.driver(f"bolt://127.0.0.1:{PORTS[name]}", auth=("neo4j", pw),
                                notifications_min_severity="OFF")


def run(drv, query, **params):
    with drv.session(database="neo4j") as s:
        return [r.data() for r in s.run(query, **params)]
