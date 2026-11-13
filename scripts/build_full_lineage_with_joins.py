
import csv
import json
import os
from pathlib import Path

import sqlglot
from sqlglot import exp
from dotenv import load_dotenv
from neo4j import GraphDatabase

# --------------------------------------------------
# 1. Project configuration
# --------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "target" / "manifest.json"
COMPILED_DIR = ROOT / "target" / "compiled"

load_dotenv(ROOT / ".env")

NEO4J_URI = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

if not NEO4J_PASSWORD:
    raise ValueError("NEO4J_PASSWORD is missing from .env")

# --------------------------------------------------
# 2. Load dbt metadata
# --------------------------------------------------

with MANIFEST_PATH.open("r", encoding="utf-8") as file:
    manifest = json.load(file)

resources = {}

for section in ("nodes", "sources"):
    for unique_id, node in manifest.get(section, {}).items():
        if node.get("resource_type") in ("model", "seed", "source"):
            resources[unique_id] = node

models = {
    uid: node
    for uid, node in resources.items()
    if node.get("resource_type") == "model"
}

print(f"Models found: {len(models)}")

# Store known column names for each resource.
schemas = {uid: set() for uid in resources}

# Store output-column -> source-column mappings.
lineage = set()
join_relationships = set()  # (model_id, left_id, right_id, left_col, right_col, join_type, condition)


# --------------------------------------------------
# 3. Read seed columns from CSV headers
# --------------------------------------------------

for uid, node in resources.items():
    if node.get("resource_type") != "seed":
        continue

    relative_path = node.get("original_file_path", "")
    csv_path = ROOT / relative_path

    # Fallback for standard dbt seed folder layouts.
    if not csv_path.exists():
        csv_path = ROOT / "seeds" / f"{node['name']}.csv"

    if not csv_path.exists():
        print(f"WARNING: Seed CSV not found: {node['name']}")
        continue

    with csv_path.open(
        "r", encoding="utf-8-sig", newline=""
    ) as file:
        schemas[uid] = set(next(csv.reader(file), []))

    print(f"Seed {node['name']}: {len(schemas[uid])} columns")


# Use column metadata when dbt has it.
for uid, node in resources.items():
    for column_name in node.get("columns", {}):
        schemas[uid].add(column_name)


# --------------------------------------------------
# 4. Resolve SQL tables to dbt resources
# --------------------------------------------------

def resolve_resource(table_name, dependency_ids):
    """Resolve a SQL table name to a known dbt resource."""
    candidates = [
        uid for uid in dependency_ids
        if uid in resources
        and table_name.lower() in {str(resources[uid].get(k) or "").lower() for k in ("name", "alias", "identifier")}
    ]

    if len(candidates) == 1:
        return candidates[0]

    # Fallback to a unique resource-name match.
    candidates = [
        uid for uid, node in resources.items()
        if table_name.lower() in {str(node.get(k) or "").lower() for k in ("name", "alias", "identifier")}
    ]

    if len(candidates) == 1:
        return candidates[0]

    return None


# --------------------------------------------------
# 5. Parse compiled SQL and extract column lineage
# --------------------------------------------------

def compiled_path(node):
    package = node.get("package_name", "dbt_kg")
    relative_path = node.get("original_file_path", "")
    return COMPILED_DIR / package / Path(relative_path).with_suffix(".sql")


def analyze_model(model_id, node):
    sql_path = compiled_path(node)

    if not sql_path.exists():
        print(f"WARNING: Compiled SQL missing: {node['name']}")
        return set(), set(), set()

    sql = sql_path.read_text(encoding="utf-8")
    tree = sqlglot.parse_one(sql, read="postgres")

    if not isinstance(tree, exp.Select):
        select = tree.find(exp.Select)
    else:
        select = tree

    if select is None:
        print(f"WARNING: No SELECT found: {node['name']}")
        return set(), set(), set()

    dependency_ids = node.get("depends_on", {}).get("nodes", [])

    # Map SQL table aliases to dbt resource IDs.
    table_aliases = {}
    table_ids = []

    for table in select.find_all(exp.Table):
        table_name = table.name
        source_id = resolve_resource(table_name, dependency_ids)

        if source_id is None:
            continue

        alias = table.alias_or_name.lower()
        table_aliases[alias] = source_id

        if source_id not in table_ids:
            table_ids.append(source_id)

    # Extract direct JOIN equality conditions from the outer SELECT.
    # Do not treat JOIN predicates as verified foreign keys.
    model_joins = set()
    for join in select.args.get("joins") or []:
        joined_table = join.this
        if not isinstance(joined_table, exp.Table):
            print(f"INFO: Skipping non-table JOIN in {node['name']}")
            continue
        right_id = table_aliases.get(joined_table.alias_or_name.lower())
        on = join.args.get("on")
        if right_id is None or on is None:
            continue
        join_type = " ".join(
            str(join.args.get(k) or "").upper()
            for k in ("side", "kind")
        ).strip() or "INNER"
        condition = on.sql(dialect="postgres")
        for eq in on.find_all(exp.EQ):
            left_expr, right_expr = eq.left, eq.right
            if not isinstance(left_expr, exp.Column) or not isinstance(right_expr, exp.Column):
                continue
            if not left_expr.table or not right_expr.table:
                continue
            left_id = table_aliases.get(left_expr.table.lower())
            other_id = table_aliases.get(right_expr.table.lower())
            # Normalize direction so the newly joined table is the target.
            if other_id == right_id and left_id and left_id != right_id:
                source_id, source_col, target_col = left_id, left_expr.name, right_expr.name
            elif left_id == right_id and other_id and other_id != right_id:
                source_id, source_col, target_col = other_id, right_expr.name, left_expr.name
            else:
                continue
            model_joins.add((model_id, source_id, right_id, source_col, target_col, join_type, condition))

    output_columns = set()
    model_lineage = set()

    for projection in select.expressions:
        # SELECT * can be expanded safely for one known source.
        is_star = (
            isinstance(projection, exp.Star)
            or (
                isinstance(projection, exp.Column)
                and projection.name == "*"
            )
        )

        if is_star:
            if len(table_ids) != 1:
                print(
                    f"INFO: Skipping ambiguous SELECT * "
                    f"in {node['name']}"
                )
                continue

            source_id = table_ids[0]

            for column_name in schemas[source_id]:
                output_columns.add(column_name)
                model_lineage.add(
                    (column_name, source_id, column_name)
                )
            continue

        output_name = projection.alias_or_name

        if not output_name:
            continue

        output_columns.add(output_name)

        # Extract columns referenced by this projection.
        for column in projection.find_all(exp.Column):
            if column.name == "*":
                continue

            source_id = None

            # Qualified column: alias.column
            if column.table:
                source_id = table_aliases.get(
                    column.table.lower()
                )

            # Unqualified column: resolve only when unambiguous.
            else:
                matching_sources = [
                    uid for uid in table_ids
                    if column.name.lower()
                    in {c.lower() for c in schemas[uid]}
                ]

                if len(matching_sources) == 1:
                    source_id = matching_sources[0]
                elif len(table_ids) == 1:
                    source_id = table_ids[0]

            if source_id is None:
                continue

            known_columns = {
                c.lower() for c in schemas[source_id]
            }

            if column.name.lower() not in known_columns:
                continue

            model_lineage.add(
                (output_name, source_id, column.name)
            )

    return output_columns, model_lineage, model_joins


# Repeated passes let downstream models use schemas inferred
# from upstream models, regardless of manifest ordering.
for _ in range(len(models) + 1):
    changed = False

    for model_id, node in models.items():
        output_columns, model_lineage, model_joins = analyze_model(
            model_id, node
        )

        join_relationships.update(model_joins)

        before = len(schemas[model_id])
        schemas[model_id].update(output_columns)

        if len(schemas[model_id]) > before:
            changed = True

        for output_name, source_id, source_name in model_lineage:
            lineage.add(
                (model_id, output_name, source_id, source_name)
            )

    if not changed:
        break

print(f"Column lineage mappings found: {len(lineage)}")
print(f"JOIN key mappings found: {len(join_relationships)}")


# --------------------------------------------------
# 6. Create graph nodes and relationships in Neo4j
# --------------------------------------------------

driver = GraphDatabase.driver(
    NEO4J_URI,
    auth=(NEO4J_USER, NEO4J_PASSWORD),
)

try:
    driver.verify_connectivity()

    with driver.session() as session:

        # Create model, seed and source nodes.
        for uid, node in resources.items():
            session.run(
                """
                MERGE (n:DbtEntity {name: $name})
                SET n.unique_id = $uid,
                    n.resource_type = $resource_type
                """,
                name=node["name"],
                uid=uid,
                resource_type=node["resource_type"],
            ).consume()

        # Model-level lineage follows dbt's dependency direction:
        # downstream model -> upstream dependency.
        for model_id, node in models.items():
            for dependency_id in node.get(
                "depends_on", {}
            ).get("nodes", []):

                if dependency_id not in resources:
                    continue

                dependency = resources[dependency_id]

                session.run(
                    """
                    MATCH (m:DbtEntity {name: $model_name})
                    MATCH (d:DbtEntity {name: $dependency_name})
                    MERGE (m)-[:DEPENDS_ON]->(d)
                    """,
                    model_name=node["name"],
                    dependency_name=dependency["name"],
                ).consume()

        # Create column nodes and attach them to resources.
        for uid, columns in schemas.items():
            node = resources[uid]
            resource_name = node["name"]

            for column_name in columns:
                session.run(
                    """
                    MATCH (n:DbtEntity {name: $resource_name})
                    MERGE (c:Column {
                        model: $resource_name,
                        name: $column_name
                    })
                    SET c.resource_unique_id = $uid
                    MERGE (n)-[:HAS_COLUMN]->(c)
                    """,
                    resource_name=resource_name,
                    column_name=column_name,
                    uid=uid,
                ).consume()

        # Output column -> source column.
        for model_id, output_name, source_id, source_name in lineage:
            model_name = resources[model_id]["name"]
            source_model_name = resources[source_id]["name"]

            session.run(
                """
                MATCH (out:Column {
                    model: $model_name,
                    name: $output_name
                })
                MATCH (src:Column {
                    model: $source_model_name,
                    name: $source_name
                })
                MERGE (out)-[:DERIVED_FROM]->(src)
                """,
                model_name=model_name,
                output_name=output_name,
                source_model_name=source_model_name,
                source_name=source_name,
            ).consume()

        # JOIN relationships carry the model where the join was defined.
        # A separate edge per defining model and key pair avoids collapsing evidence.
        for defining_id, left_id, right_id, left_col, right_col, join_type, condition in join_relationships:
            session.run(
                """
                MATCH (a:DbtEntity {name: $left_name})
                MATCH (b:DbtEntity {name: $right_name})
                MERGE (a)-[r:JOINS_TO {
                    defined_in: $defined_in,
                    left_column: $left_col,
                    right_column: $right_col
                }]->(b)
                SET r.join_type = $join_type,
                    r.join_condition = $condition
                """,
                left_name=resources[left_id]["name"],
                right_name=resources[right_id]["name"],
                defined_in=resources[defining_id]["name"],
                left_col=left_col,
                right_col=right_col,
                join_type=join_type,
                condition=condition,
            ).consume()

            # Join keys may not be selected in the final mart output.
            # Ensure the input columns exist before connecting them.
            for resource_id, col in ((left_id, left_col), (right_id, right_col)):
                session.run(
                    """
                    MATCH (e:DbtEntity {name: $model})
                    MERGE (c:Column {model: $model, name: $column})
                    SET c.resource_unique_id = $uid
                    MERGE (e)-[:HAS_COLUMN]->(c)
                    """,
                    model=resources[resource_id]["name"],
                    column=col,
                    uid=resource_id,
                ).consume()
            session.run(
                """
                MATCH (a:Column {model: $left_name, name: $left_col})
                MATCH (b:Column {model: $right_name, name: $right_col})
                MERGE (a)-[r:JOINED_ON {defined_in: $defined_in}]->(b)
                SET r.join_type = $join_type,
                    r.join_condition = $condition
                """,
                left_name=resources[left_id]["name"],
                right_name=resources[right_id]["name"],
                left_col=left_col,
                right_col=right_col,
                defined_in=resources[defining_id]["name"],
                join_type=join_type,
                condition=condition,
            ).consume()

    print("Neo4j graph updated successfully.")
    print(f"Resources processed: {len(resources)}")
    print(f"Models processed: {len(models)}")
    print(
        "Columns processed:",
        sum(len(columns) for columns in schemas.values()),
    )
    print(f"Column lineage mappings: {len(lineage)}")
    print(f"JOIN key mappings: {len(join_relationships)}")

finally:
    driver.close()
