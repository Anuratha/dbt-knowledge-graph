import csv
import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "target" / "manifest.json"
CATALOG_PATH = ROOT / "target" / "catalog.json"

load_dotenv(ROOT / ".env")
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")
DATABASE = os.getenv("NEO4J_DATABASE") or None
if not NEO4J_PASSWORD:
    raise ValueError("NEO4J_PASSWORD is missing from .env")

BATCH = 1000
IRREGULAR = {"people": "person"}
INT_TYPES = {"integer", "bigint", "smallint", "int", "int2", "int4", "int8"}
FLOAT_TYPES = {"real", "double precision", "float", "float4", "float8", "decimal"}

# Naming and type helpers

def label_for(seed_name):
    """movie_credits -> MovieCredit, people -> Person"""
    parts = seed_name.split("_")
    last = parts[-1]
    if last in IRREGULAR:
        last = IRREGULAR[last]
    elif last.endswith("s") and not last.endswith("ss"):
        last = last[:-1]
    parts[-1] = last
    return "".join(p.capitalize() for p in parts)


def rel_name(child_label):
    """MovieCredit -> HAS_MOVIE_CREDIT"""
    return "HAS_" + re.sub(r"(?<!^)(?=[A-Z])", "_", child_label).upper()


def kind_for(pg_type):
    t = (pg_type or "").lower()
    if t in INT_TYPES:
        return "int"
    if t in FLOAT_TYPES or t.startswith("numeric"):
        return "float"
    if t in ("boolean", "bool"):
        return "bool"
    return "str"


def convert(value, kind):
    if value is None or value == "":
        return None
    try:
        if kind == "int":
            return int(value)
        if kind == "float":
            return float(value)
    except ValueError:
        return value
    if kind == "bool":
        return value.strip().lower() in ("true", "t", "1", "yes", "y")
    return value


def q(name):
    """Backtick-quote a label or property name."""
    return "`" + name.replace("`", "``") + "`"

# Read dbt metadata and seed data

def read_json(path):
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def extract():
    manifest = read_json(MANIFEST_PATH)
    catalog = read_json(CATALOG_PATH)
    nodes = manifest.get("nodes", {})

    seeds = {u: n for u, n in nodes.items() if n.get("resource_type") == "seed"}

    # staging model -> the single seed it reads from (tests are attached to models)
    model_to_seed = {}
    for uid, n in nodes.items():
        if n.get("resource_type") != "model":
            continue
        deps = n.get("depends_on", {}).get("nodes", [])
        if len(deps) == 1 and deps[0] in seeds:
            model_to_seed[uid] = deps[0]

    def to_seed(uid):
        return uid if uid in seeds else model_to_seed.get(uid)

    # tables: label, column kinds, rows
    tables = {}
    for uid, n in seeds.items():
        path = ROOT / n.get("original_file_path", "")
        if not path.exists():
            path = ROOT / "seeds" / f"{n['name']}.csv"
        if not path.exists():
            print(f"WARNING: seed CSV not found for {n['name']}, skipped")
            continue

        cat_cols = catalog.get("nodes", {}).get(uid, {}).get("columns", {}).values()
        kinds = {c["name"].lower(): kind_for(c.get("type")) for c in cat_cols}

        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = []
            for raw in reader:
                rows.append({
                    col: convert(val, kinds.get(col.lower(), "str"))
                    for col, val in raw.items() if col
                })
        tables[uid] = {"name": n["name"], "label": label_for(n["name"]),
                       "columns": reader.fieldnames or [], "rows": rows,
                       "key": None, "file": path.name}

    # keys and relationships from dbt tests
    relationships = []  # (child_uid, child_col, parent_uid, parent_col)
    for n in nodes.values():
        if n.get("resource_type") != "test":
            continue
        tm = n.get("test_metadata")
        col = n.get("column_name")
        if not tm or not col:
            continue
        attached = to_seed(n.get("attached_node") or "")
        if attached not in tables:
            continue

        if tm["name"] == "unique" and tables[attached]["key"] is None:
            tables[attached]["key"] = col
        elif tm["name"] == "relationships":
            field = tm.get("kwargs", {}).get("field")
            targets = [to_seed(d) for d in n.get("depends_on", {}).get("nodes", [])]
            targets = [t for t in targets if t and t != attached and t in tables]
            if field and len(targets) == 1:
                relationships.append((attached, col, targets[0], field))

    return tables, relationships

# Load

def load(tables, relationships):
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    try:
        driver.verify_connectivity()
        with driver.session(database=DATABASE) as s:
            # clean slate for these labels
            for t in tables.values():
                s.run(f"MATCH (n:{q(t['label'])}) DETACH DELETE n").consume()

            # indexes: keys and foreign-key columns (makes the relationship step fast)
            for uid, t in tables.items():
                if t["key"]:
                    s.run(f"CREATE INDEX IF NOT EXISTS FOR (n:{q(t['label'])}) "
                          f"ON (n.{q(t['key'])})").consume()
            for child, ccol, parent, pcol in relationships:
                s.run(f"CREATE INDEX IF NOT EXISTS FOR (n:{q(tables[child]['label'])}) "
                      f"ON (n.{q(ccol)})").consume()
                s.run(f"CREATE INDEX IF NOT EXISTS FOR (n:{q(tables[parent]['label'])}) "
                      f"ON (n.{q(pcol)})").consume()

            # nodes: one per CSV row, columns as properties
            for t in tables.values():
                for i in range(0, len(t["rows"]), BATCH):
                    s.run(f"UNWIND $rows AS row CREATE (n:{q(t['label'])}) SET n = row",
                          rows=t["rows"][i:i + BATCH]).consume()
                print(f"  :{t['label']:<18} {len(t['rows']):>6} nodes   "
                      f"(from {t['file']}, key: {t['key'] or 'none'})")

            # relationships: parent -[:HAS_CHILD]-> child
            for child, ccol, parent, pcol in relationships:
                c_label, p_label = tables[child]["label"], tables[parent]["label"]
                rel = rel_name(c_label)
                counters = s.run(
                    f"MATCH (c:{q(c_label)}) WHERE c.{q(ccol)} IS NOT NULL "
                    f"MATCH (p:{q(p_label)} {{{q(pcol)}: c.{q(ccol)}}}) "
                    f"MERGE (p)-[:{q(rel)}]->(c)"
                ).consume().counters
                print(f"  (:{p_label})-[:{rel}]->(:{c_label})  "
                      f"{counters.relationships_created} relationships  "
                      f"[{ccol} -> {pcol}]")
        print("Entity graph loaded.")
    finally:
        driver.close()


def main():
    tables, relationships = extract()
    print(f"Node types: {len(tables)} | Relationship definitions: {len(relationships)}")
    load(tables, relationships)


if __name__ == "__main__":
    main()
