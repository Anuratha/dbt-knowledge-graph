# dbt Knowledge Graph

Load dbt project metadata into Neo4j and explore model- and column-level lineage with Cypher.

<img width="385" height="248" alt="Lineage graph of a dbt project in Neo4j Browser" src="https://github.com/user-attachments/assets/6481f968-0d1b-44d8-b74a-13fa4b9e242a" />

## What it does

- Reads dbt artifacts (`target/manifest.json`) and compiled SQL (`target/compiled/`)
- Builds a Neo4j property graph of models, seeds, sources, and their columns
- Parses compiled SQL with [sqlglot](https://github.com/tobymao/sqlglot) to trace **column-level lineage**
- Discovers JOIN keys between tables
- Supports impact analysis: "what breaks downstream if I change this model?"

## Features

- [x] Model-level lineage (DEPENDS_ON)
- [x] Column-level lineage from compiled SQL (DERIVED_FROM)
- [x] JOIN key discovery (JOINS_TO, JOINED_ON)
- [x] Seed columns read from CSV headers
- [ ] Test metadata (planned)
- [ ] Column data types via catalog.json (planned)
- [ ] RDF / SPARQL representation and comparison with the property graph (planned)

## How it works

```
dbt compile
    ├── target/manifest.json     → models, seeds, sources, dependencies
    └── target/compiled/*.sql    → parsed with sqlglot → column lineage and joins
                                        │
                                        ▼
                                  Neo4j graph
```

1. Collects models, seeds, and sources from the manifest.
2. Builds a column list per resource from dbt column metadata and seed CSV headers.
3. Parses each model's compiled SQL to map output columns to their source columns. Passes repeat so downstream models can use column lists inferred from upstream models.
4. Writes entities, columns, and relationships to Neo4j using MERGE, so re-running the script is safe.

## Graph schema

**Nodes**

| Label | Properties |
|---|---|
| DbtEntity | unique_id, name, resource_type (model, seed, or source) |
| Column | name, model, resource_unique_id |

**Relationships**

| Relationship | Meaning |
|---|---|
| (DbtEntity)-[:DEPENDS_ON]->(DbtEntity) | Downstream model → upstream dependency |
| (DbtEntity)-[:HAS_COLUMN]->(Column) | Columns of a model, seed, or source |
| (Column)-[:DERIVED_FROM]->(Column) | Output column → the source column it comes from |
| (DbtEntity)-[:JOINS_TO]->(DbtEntity) | A join between two entities. Properties: defined_in, left_column, right_column, join_type, join_condition |
| (Column)-[:JOINED_ON]->(Column) | The key pair used in a join. Properties: defined_in, join_type, join_condition |

> JOIN relationships are derived from ON equality conditions in SQL. They are inferred, not verified foreign keys.

## Prerequisites

- Python 3.10 or newer
- A PostgreSQL database for dbt to build the models in
- A running Neo4j instance ([Neo4j Desktop](https://neo4j.com/download/), [Aura](https://neo4j.com/cloud/aura/), or Docker)

Tested with dbt-core 1.12.7, dbt-postgres 1.11.0, neo4j 6.3.1, and sqlglot 30.33.0 (see requirements.txt). Column lineage depends on sqlglot's parse tree, so other sqlglot versions may behave differently.

## Quickstart

### 1. Install

```bash
git clone https://github.com/Anuratha/dbt-knowledge-graph
cd dbt-knowledge-graph

python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configure Neo4j

```bash
cp .env.example .env             # Windows PowerShell: Copy-Item .env.example .env
```

Edit .env with your connection details:

```
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=your-password-here
```

NEO4J_PASSWORD is required. The script stops if it is missing. Never commit .env.

### 3. Configure dbt

dbt needs a PostgreSQL connection. Create ~/.dbt/profiles.yml (on Windows: C:\Users\<you>\.dbt\profiles.yml):

```yaml
dbt_kg:                # must match profile: in dbt_project.yml
  target: dev
  outputs:
    dev:
      type: postgres
      host: localhost
      port: 5432
      user: your-user
      password: your-password
      dbname: your-database
      schema: public
      threads: 1
```

Check the connection:

```bash
dbt debug
```

### 4. Build and compile the dbt project

```bash
dbt seed       # loads the seed CSVs
dbt compile    # generates target/manifest.json and target/compiled/
```

### 5. Load the graph into Neo4j

```bash
python scripts/build_full_lineage_with_joins.py
```

Then open Neo4j Browser (for a local install, usually http://localhost:7474) and run the queries below.

### Project layout the script expects

The script resolves paths relative to the project root (the parent of the scripts/ folder):

```
<project root>/
├── .env
├── dbt_project.yml
├── scripts/                    # the loader script
├── seeds/                      # seed CSVs, used to read column headers
└── target/
    ├── manifest.json
    └── compiled/<package>/...  # compiled SQL from dbt compile
```

## Example queries

Replace the names with models and columns from your own project.

```cypher
// Column lineage: every column and where it comes from
MATCH (e:DbtEntity)-[h:HAS_COLUMN]->(c:Column)
OPTIONAL MATCH (c)-[d:DERIVED_FROM]->(s:Column)
RETURN e, h, c, d, s;

// Model dependency graph
MATCH p = (:DbtEntity)-[:DEPENDS_ON]->(:DbtEntity)
RETURN p;

// Show the graph schema
CALL db.schema.visualization();
```

## Known limitations

- Column lineage is parsed from the outer SELECT only, so lineage through CTEs and subqueries may be incomplete.
- SELECT * is expanded only when a model has a single source.
- Source columns must be documented in dbt YAML to appear in column lineage.
- Only the PostgreSQL SQL dialect is configured.
- Entities are matched by name, so resources that share a name may be merged. Keying on unique_id is on the roadmap.
- Re-running adds and updates data but does not remove models that were deleted from dbt.

## Tech stack

Python, dbt Core, PostgreSQL, Neo4j (Cypher), sqlglot

## Roadmap

- Key entities and columns by unique_id and add Neo4j uniqueness constraints
- Batch writes with UNWIND for large projects
- Command-line options for project path and a --reset flag
- Test metadata and catalog.json support (column data types)
- RDF representation and SPARQL queries, with a comparison against the property graph
- Incremental updates when the manifest changes
- Unit tests for the SQL lineage parsing

## Contributing

Issues and pull requests are welcome. For larger changes, please open an issue first to discuss what you would like to change.

## License

MIT, see [LICENSE](LICENSE).
