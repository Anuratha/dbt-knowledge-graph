# dbt Knowledge Graph

Load dbt project metadata into Neo4j and explore model- and column-level lineage with Cypher.

![<img width="385" height="248" alt="image" src="https://github.com/user-attachments/assets/6481f968-0d1b-44d8-b74a-13fa4b9e242a" />
]

## What it does

- Parses dbt artifacts (`manifest.json`, `catalog.json`) into a Neo4j property graph
- Models sources, models, columns, and tests as nodes, with lineage as relationships
- Supports impact analysis: "what breaks downstream if I change this model?"

## Features

-  Model-level lineage
-  Source, test, and column metadata
-  Column-level lineage

## Graph schema

| Node label | Key properties |
|---|---|
| `Source` | `unique_id`, `name`, `schema` |
| `Model` | `unique_id`, `name`, `materialization` |
| `Column` | `name`, `data_type` |
| `Test` | `name`, `status` |

| Relationship | Meaning |
|---|---|
| `(Model)-[:DEPENDS_ON]->(Model/Source)` | Model lineage |
| `(Model)-[:HAS_COLUMN]->(Column)` | Model columns |
| `(Test)-[:TESTS]->(Model/Column)` | Test coverage |

## Quickstart

```bash
git clone https://github.com/Anuratha/dbt-knowledge-graph
cd dbt-knowledge-graph
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # set NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
docker compose up -d        # starts Neo4j (if you add this)
python <your_loader_script>.py --manifest <path/to/manifest.json>
```

Open http://localhost:7474 and run the queries below.

## Tech stack

Python, dbt Core, PostgreSQL, Neo4j (Cypher)

## Roadmap

- RDF representation and SPARQL queries, and a comparison with the property graph
- Incremental updates when the manifest changes

## License

MIT, see [LICENSE](LICENSE).
