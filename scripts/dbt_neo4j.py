"""
dbt -> Neo4j column-level lineage + column metadata (POC)

Prereqs (run in your dbt project):
    dbt compile
    dbt docs generate      # produces target/catalog.json

Graph model:
    (:DbtEntity {unique_id, name, resource_type, database, schema})
    (:Column    {id, name, data_type, description, tags, meta, position,
                 comment, tests, is_unique, is_not_null, accepted_values,
                 resource_unique_id})
    (DbtEntity)-[:HAS_COLUMN]->(Column)
    (DbtEntity)-[:DEPENDS_ON]->(DbtEntity)      downstream -> upstream
    (Column)-[:DERIVED_FROM {transformation, expression}]->(Column)
    (Column)-[:REFERENCES {test}]->(Column)     from dbt `relationships` tests
"""
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase
from sqlglot import exp
from sqlglot.lineage import lineage

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "target" / "manifest.json"
CATALOG_PATH = ROOT / "target" / "catalog.json"

load_dotenv(ROOT / ".env")
NEO4J_URI = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")
if not NEO4J_PASSWORD:
    raise ValueError("NEO4J_PASSWORD is missing from .env")

RESOURCE_TYPES = ("model", "seed", "snapshot", "source")
DIALECT_MAP = {"databricks": "databricks", "redshift": "redshift"}  # default: same name


def read_json(path):
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def rel_key(database, schema, name):
    return tuple(str(x).lower() if x else None for x in (database, schema, name))


# --------------------------------------------------
# Lineage helpers
# --------------------------------------------------
RANK = {"passthrough": 0, "rename": 1, "expression": 2}


def leaf_paths(node, path=()):
    """Yield every root -> leaf chain of lineage nodes."""
    path = path + (node,)
    if not node.downstream:
        yield path
    for child in node.downstream:
        yield from leaf_paths(child, path)


def classify(path):
    """Strongest transformation along one root -> leaf path."""
    kind = "passthrough"
    for step in path[:-1]:  # last node is the physical source column
        e = step.expression
        inner = e.this if isinstance(e, exp.Alias) else e
        if not isinstance(inner, exp.Column):
            step_kind = "expression"
        elif inner.name.lower() != e.alias_or_name.lower():
            step_kind = "rename"
        else:
            step_kind = "passthrough"
        if RANK[step_kind] > RANK[kind]:
            kind = step_kind
    return kind


# --------------------------------------------------
# Extract
# --------------------------------------------------
def extract():
    manifest = read_json(MANIFEST_PATH)
    catalog = read_json(CATALOG_PATH)
    adapter = manifest["metadata"]["adapter_type"]
    dialect = DIALECT_MAP.get(adapter, adapter)

    # 1. dbt resources
    resources = {}
    for section in ("nodes", "sources"):
        for uid, node in manifest.get(section, {}).items():
            if node.get("resource_type") in RESOURCE_TYPES:
                resources[uid] = node

    # 2. columns + types from catalog.json (original case is preserved)
    cat_nodes = {**catalog.get("nodes", {}), **catalog.get("sources", {})}
    columns = {uid: {} for uid in resources}  # uid -> {col_name: type}
    for uid in resources:
        for col in cat_nodes.get(uid, {}).get("columns", {}).values():
            columns[uid][col["name"]] = col.get("type", "unknown")
        if not columns[uid]:  # fallback: columns declared in dbt YAML
            for name in resources[uid].get("columns", {}):
                columns[uid][name] = "unknown"
        if not columns[uid]:
            r = resources[uid]
            print(f"WARNING: no columns known for {r['name']} ({r['resource_type']})")

    def canon(uid, name):
        """Match a column name to the catalog's spelling (case-insensitive)."""
        return next((c for c in columns[uid] if c.lower() == name.lower()), name)

    # 3. column metadata: descriptions/tags/meta (manifest) + position/comment (catalog)
    col_meta = {}  # (uid, lower name) -> props
    for uid, node in resources.items():
        for name, c in node.get("columns", {}).items():
            meta = c.get("meta") or {}
            col_meta[(uid, name.lower())] = {
                "description": c.get("description") or None,
                "tags": list(c.get("tags") or []),
                "meta": json.dumps(meta) if meta else None,
            }
        for c in cat_nodes.get(uid, {}).get("columns", {}).values():
            m = col_meta.setdefault(
                (uid, c["name"].lower()),
                {"description": None, "tags": [], "meta": None},
            )
            m["position"] = c.get("index")
            m["comment"] = c.get("comment")

    # 4. physical relation -> unique_id, and the sqlglot schema dict
    rel_to_uid, name_to_uids, schema = {}, {}, {}
    for uid, node in resources.items():
        if node["resource_type"] == "source":
            table = node.get("identifier") or node["name"]
        else:
            table = node.get("alias") or node["name"]
        key = rel_key(node.get("database"), node.get("schema"), table)
        rel_to_uid[key] = uid
        name_to_uids.setdefault((key[1], key[2]), []).append(uid)

        if not columns[uid]:
            continue  # sqlglot rejects tables with zero columns
        db, sch, tbl = key
        schema.setdefault(db, {}).setdefault(sch, {})[tbl] = {
            c.lower(): "unknown" for c in columns[uid]  # types don't matter for lineage
        }

    def resolve(table_expr):
        key = rel_key(table_expr.catalog, table_expr.db, table_expr.name)
        if key in rel_to_uid:
            return rel_to_uid[key]
        hits = name_to_uids.get((key[1], key[2]), [])
        return hits[0] if len(hits) == 1 else None

    # 5. column-level lineage per model
    edges = {}  # (out_uid, out_col, src_uid, src_col) -> {transformation, expression}
    for uid, node in resources.items():
        if node["resource_type"] != "model":
            continue
        sql = node.get("compiled_code")
        if not sql:
            print(f"WARNING: no compiled_code for {node['name']} (run dbt compile)")
            continue

        for out_col in list(columns[uid]):
            try:
                target = exp.Column(this=exp.to_identifier(out_col, quoted=True))
                root = lineage(target, sql, schema=schema, dialect=dialect)
            except Exception as exc:  # one bad model/column must not kill the run
                print(f"WARNING: lineage failed for {node['name']}.{out_col}: {exc}")
                continue

            expr_sql = root.expression.sql(dialect=dialect)
            for path in leaf_paths(root):
                leaf = path[-1]
                if not isinstance(leaf.source, exp.Table):
                    continue  # only physical source columns
                src_uid = resolve(leaf.source)
                if src_uid is None:
                    continue
                raw = leaf.name.split(".")[-1].strip('"`')
                src_col = canon(src_uid, raw)
                columns[src_uid].setdefault(src_col, "unknown")

                kind = classify(path)
                key = (uid, out_col, src_uid, src_col)
                # if several paths reach the same source column, keep the strongest
                if key not in edges or RANK[kind] > RANK[edges[key]["transformation"]]:
                    edges[key] = {"transformation": kind, "expression": expr_sql}

    # 6. dbt generic tests -> per-column test flags + REFERENCES edges
    col_tests = {}   # (uid, lower name) -> {"tests": set, "accepted_values": list|None}
    references = set()  # (from_uid, from_col, to_uid, to_col, test_name)
    for tuid, n in manifest.get("nodes", {}).items():
        if n.get("resource_type") != "test":
            continue
        tm = n.get("test_metadata")
        if not tm:
            continue  # singular tests have no column target
        col = n.get("column_name")
        deps = [d for d in n.get("depends_on", {}).get("nodes", []) if d in resources]
        attached = n.get("attached_node")
        if attached not in resources:
            attached = deps[0] if len(deps) == 1 else None
        if not col or attached is None:
            continue

        col = canon(attached, col)
        columns[attached].setdefault(col, "unknown")
        t = col_tests.setdefault(
            (attached, col.lower()), {"tests": set(), "accepted_values": None}
        )
        t["tests"].add(tm["name"])
        kwargs = tm.get("kwargs", {})

        if tm["name"] == "accepted_values" and kwargs.get("values") is not None:
            t["accepted_values"] = [str(v) for v in kwargs["values"]]

        if tm["name"] == "relationships":
            targets = [d for d in deps if d != attached]
            field = kwargs.get("field")
            if len(targets) == 1 and field:
                tgt = targets[0]
                field = canon(tgt, field)
                columns[tgt].setdefault(field, "unknown")
                references.add((attached, col, tgt, field, n["name"]))

    print(f"Resources: {len(resources)} | Columns: {sum(map(len, columns.values()))} "
          f"| Column lineage edges: {len(edges)}")
    print(f"Columns with description: "
          f"{sum(1 for m in col_meta.values() if m.get('description'))} "
          f"| Columns with tests: {len(col_tests)} | REFERENCES edges: {len(references)}")

    extras = {"col_meta": col_meta, "col_tests": col_tests, "references": references}
    return resources, columns, edges, extras


# --------------------------------------------------
# Load
# --------------------------------------------------
def load(resources, columns, edges, extras, wipe=True):
    col_meta, col_tests = extras["col_meta"], extras["col_tests"]

    entity_rows = [
        {
            "uid": uid,
            "name": n["name"],
            "resource_type": n["resource_type"],
            "database": n.get("database"),
            "schema": n.get("schema"),
        }
        for uid, n in resources.items()
    ]
    depends_rows = [
        {"uid": uid, "dep": dep}
        for uid, n in resources.items()
        if n["resource_type"] != "source"
        for dep in n.get("depends_on", {}).get("nodes", [])
        if dep in resources
    ]

    column_rows = []
    for uid, cols in columns.items():
        for col, dtype in cols.items():
            m = col_meta.get((uid, col.lower()), {})
            t = col_tests.get((uid, col.lower()), {})
            tests = sorted(t.get("tests", []))
            column_rows.append({
                "id": f"{uid}.{col}",
                "uid": uid,
                "name": col,
                "type": dtype,
                "description": m.get("description"),
                "tags": m.get("tags", []),
                "meta": m.get("meta"),
                "position": m.get("position"),
                "comment": m.get("comment"),
                "tests": tests,
                "is_unique": "unique" in tests,
                "is_not_null": "not_null" in tests,
                "accepted_values": t.get("accepted_values"),
            })

    derived_rows = [
        {
            "out": f"{o_uid}.{o_col}",
            "src": f"{s_uid}.{s_col}",
            "transformation": meta["transformation"],
            "expression": meta["expression"],
        }
        for (o_uid, o_col, s_uid, s_col), meta in edges.items()
    ]
    reference_rows = [
        {"a": f"{a_uid}.{a_col}", "b": f"{b_uid}.{b_col}", "test": test}
        for a_uid, a_col, b_uid, b_col, test in extras["references"]
    ]

    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    try:
        driver.verify_connectivity()
        with driver.session() as s:
            s.run("CREATE CONSTRAINT entity_id IF NOT EXISTS "
                  "FOR (n:DbtEntity) REQUIRE n.unique_id IS UNIQUE").consume()
            s.run("CREATE CONSTRAINT column_id IF NOT EXISTS "
                  "FOR (c:Column) REQUIRE c.id IS UNIQUE").consume()

            if wipe:  # fine for a POC; avoids stale nodes from deleted models
                s.run("MATCH (n) WHERE n:DbtEntity OR n:Column DETACH DELETE n").consume()

            s.run("""
                UNWIND $rows AS r
                MERGE (n:DbtEntity {unique_id: r.uid})
                SET n.name = r.name, n.resource_type = r.resource_type,
                    n.database = r.database, n.schema = r.schema
            """, rows=entity_rows).consume()

            s.run("""
                UNWIND $rows AS r
                MATCH (a:DbtEntity {unique_id: r.uid})
                MATCH (b:DbtEntity {unique_id: r.dep})
                MERGE (a)-[:DEPENDS_ON]->(b)
            """, rows=depends_rows).consume()

            s.run("""
                UNWIND $rows AS r
                MATCH (n:DbtEntity {unique_id: r.uid})
                MERGE (c:Column {id: r.id})
                SET c.name = r.name, c.data_type = r.type,
                    c.resource_unique_id = r.uid,
                    c.description = r.description, c.tags = r.tags,
                    c.meta = r.meta, c.position = r.position,
                    c.comment = r.comment, c.tests = r.tests,
                    c.is_unique = r.is_unique, c.is_not_null = r.is_not_null,
                    c.accepted_values = r.accepted_values
                MERGE (n)-[:HAS_COLUMN]->(c)
            """, rows=column_rows).consume()

            s.run("""
                UNWIND $rows AS r
                MATCH (o:Column {id: r.out})
                MATCH (src:Column {id: r.src})
                MERGE (o)-[d:DERIVED_FROM]->(src)
                SET d.transformation = r.transformation,
                    d.expression = r.expression
            """, rows=derived_rows).consume()

            s.run("""
                UNWIND $rows AS r
                MATCH (a:Column {id: r.a})
                MATCH (b:Column {id: r.b})
                MERGE (a)-[x:REFERENCES {test: r.test}]->(b)
            """, rows=reference_rows).consume()
        print("Neo4j graph updated successfully.")
    finally:
        driver.close()


def main():
    resources, columns, edges, extras = extract()
    load(resources, columns, edges, extras)


if __name__ == "__main__":
    main()