# dbt Knowledge Graph

A Proof of Concept (POC) exploring how a dbt project can be represented, visualized, and queried as a graph in Neo4j—covering both **column-level lineage** and **domain entity property graphs**.

## Visualizations

### 1. Column-Level & Model Lineage Graph (scripts/dbt_neo4j.py)
<img width="658" height="516" alt="image" src="https://github.com/user-attachments/assets/f2cac111-8dde-43d9-9953-88b8ab784338" />

### 2. Domain Entity Property Graph (scripts/dbt_entity_graph.py)
<img width="480" alt="Entity property graph schema in Neo4j Browser" src="https://github.com/user-attachments/assets/6481f968-0d1b-44d8-b74a-13fa4b9e242a" />

## What it does

- Reads dbt artifacts (target/manifest.json and target/catalog.json) and compiled SQL
- **scripts/dbt_neo4j.py**: Builds a Neo4j metadata graph of models, seeds, snapshots, sources, and their columns, parsing compiled SQL with [sqlglot](https://github.com/tobymao/sqlglot) to trace **column-level lineage** and test constraints
- **scripts/dbt_entity_graph.py**: Infers domain node labels, primary keys, and foreign-key relationships from dbt unique and relationships tests to load seed records as a **domain entity property graph**
- Supports visual exploration and impact analysis in Neo4j: *"what breaks downstream if I change this column or model?"*

## Features

- [x] Model-level lineage (DEPENDS_ON)
- [x] Column-level lineage and transformation classification (DERIVED_FROM)
- [x] Test metadata and foreign-key references (REFERENCES)
- [x] Column data types, positions, and comments via catalog.json
- [x] Uniqueness constraints (unique_id / id) and batched writes (UNWIND)
- [x] Domain entity property graph generation from seeds and dbt tests (:HAS_<ENTITY>)
- [ ] RDF / SPARQL representation and comparison with the property graph (planned)

## How it works

```text
dbt seed && dbt run && dbt docs generate
    ├── target/manifest.json   ──┬──► scripts/dbt_neo4j.py        ──► Metadata & Column Lineage Graph
    ├── target/catalog.json    ──┤
    └── seeds/*.csv            ──┴──► scripts/dbt_entity_graph.py ──► Domain Entity Property Graph
```

1. **Metadata & Column Lineage (scripts/dbt_neo4j.py)**:
   - Collects models, seeds, snapshots, and sources from manifest.json, enriching columns with data types and metadata from catalog.json.
   - Parses each model's compiled_code using sqlglot.lineage to map output columns to physical source columns and classify transformations (passthrough, rename, expression).
   - Extracts generic dbt tests (unique, not_null, accepted_values) and maps relationships tests as REFERENCES edges.
   - Loads entities, columns, and relationships into Neo4j using UNWIND and MERGE with uniqueness constraints.

2. **Entity Property Graph (scripts/dbt_entity_graph.py)**:
   - Reads seed definitions, column data types from catalog.json, and unique / relationships tests from manifest.json.
   - Converts seed names into singularized PascalCase node labels (e.g., movie_credits → :MovieCredit, people → :Person) and casts CSV values to native types.
   - Creates indexes on primary/foreign keys and loads rows as typed nodes connected by (:Parent)-[:HAS_<CHILD>]->(:Child) edges.

## Graph schema

### 1. Metadata & Column Lineage Graph (scripts/dbt_neo4j.py)

**Nodes**

| Label | Properties |
|---|---|
| DbtEntity | unique_id, name, resource_type (model, seed, snapshot, or source), database, schema |
| Column | id, name, data_type, resource_unique_id, description, tags, meta, position, comment, tests, is_unique, is_not_null, accepted_values |

**Relationships**

| Relationship | Meaning |
|---|---|
| (DbtEntity)-[:DEPENDS_ON]->(DbtEntity) | Downstream model → upstream dependency |
| (DbtEntity)-[:HAS_COLUMN]->(Column) | Columns belonging to a model, seed, snapshot, or source |
| (Column)-[:DERIVED_FROM]->(Column) | Output column → source column (transformation, expression) |
| (Column)-[:REFERENCES]->(Column) | Foreign-key relationship inferred from dbt relationships test (test) |

### 2. Domain Entity Property Graph (scripts/dbt_entity_graph.py)

**Nodes**

| Label | Properties |
|---|---|
| :<EntityName> (e.g., User, Movie, MovieCredit, Person) | Typed columns from the corresponding seed CSV (int, float, bool, str) |

**Relationships**

| Relationship | Meaning |
|---|---|
| (:Parent)-[:HAS_<CHILD>]->(:Child) | Parent-to-child domain link inferred from dbt relationships tests |

## Prerequisites

- Python 3.10 or newer
- A PostgreSQL database for dbt to build the models in
- A running Neo4j instance ([Neo4j Desktop](https://neo4j.com/download/), [Aura](https://neo4j.com/cloud/aura/), or Docker)

Tested with dbt-core==1.12.7, dbt-postgres==1.11.0, neo4j==6.3.1, python-dotenv==1.2.4, and sqlglot==30.33.0 (see requirements.txt).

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

```env
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=your-password-here
```

NEO4J_PASSWORD is required. Both scripts stop if it is missing. Never commit .env.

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

### 4. Build models and generate dbt artifacts

Both scripts require target/manifest.json and target/catalog.json:

```bash
dbt seed             # loads the seed CSVs
dbt run              # builds staging and mart models
dbt docs generate    # generates target/manifest.json and target/catalog.json
```

### 5. Load the graphs into Neo4j

Run either or both loader scripts depending on which graph you want to explore:

```bash
python scripts/dbt_neo4j.py          # loads metadata & column-level lineage
python scripts/dbt_entity_graph.py   # loads domain entity property graph
```

Then open Neo4j Browser (for a local install, usually http://localhost:7474) and run the queries below.

### Project layout the scripts expect

The scripts resolve paths relative to the project root (the parent of the scripts/ folder):

```text
<project root>/
├── .env
├── dbt_project.yml
├── models/                     # staging and mart SQL models + schema YAML tests
├── scripts/
│   ├── dbt_neo4j.py            # metadata & column-level lineage loader
│   └── dbt_entity_graph.py     # domain entity property graph loader
├── seeds/                      # seed CSVs
└── target/
    ├── manifest.json           # generated by dbt compile / run / docs generate
    └── catalog.json            # generated by dbt docs generate
```

## Example queries

Replace the names with models and columns from your own project.

```cypher
// 1. Column lineage: every column and where it comes from
MATCH (e:DbtEntity)-[h:HAS_COLUMN]->(c:Column)
OPTIONAL MATCH (c)-[d:DERIVED_FROM]->(s:Column)
RETURN e, h, c, d, s;

// 2. Downstream impact analysis for a specific column
MATCH path = (downstream:Column)-[:DERIVED_FROM*1..5]->(source:Column {name: "user_id"})
RETURN path;

// 3. Model dependency graph
MATCH p = (:DbtEntity)-[:DEPENDS_ON]->(:DbtEntity)
RETURN p;

// 4. Explore connected domain entities (from dbt_entity_graph.py)
MATCH p = (:User)-[:HAS_SUBSCRIPTION|HAS_VIEWING_SESSION|HAS_MOVIE_RATING]->()
RETURN p LIMIT 50;

// 5. Show the graph schema
CALL db.schema.visualization();
```

## Known limitations

- dbt_neo4j.py relies on sqlglot.lineage, so complex dialect-specific SQL constructs may occasionally fail to resolve and emit a warning.
- dbt_entity_graph.py infers entity nodes and relationships from seeds and staging models with unique and relationships dbt tests configured.
- Both scripts wipe existing graph nodes for their respective labels on run (wipe=True) to prevent stale nodes from deleted models.

## Tech stack

Python, dbt Core, PostgreSQL, Neo4j (Cypher), sqlglot

## Roadmap

- Command-line options (argparse) for project path and --no-wipe flags
- RDF representation and SPARQL queries, with a comparison against the property graph
- Incremental updates when manifest.json changes
- Unit tests for the SQL lineage and test extraction logic

## Contributing

Issues and pull requests are welcome. For larger changes, please open an issue first to discuss what you would like to change.

## License

MIT, see [LICENSE](LICENSE).
