# Documentation

| Document | For |
|---|---|
| [architecture.md](architecture.md) | how the system is put together and how a request moves through it (5 diagrams) |
| [pedagogy.md](pedagogy.md) | help ladder, theory packs, policy parameters, switching rules, learner model |
| [data.md](data.md) | event types, experiments, export files |
| [operations.md](operations.md) | configuration, deployment, Oracle, security, tests |
| `site/index.html` | the architecture as one interactive page (zoom and pan on every diagram) |

Diagrams are hand-drawn SVG in `diagrams/src/`. `python docs/build_docs.py` renders the standalone versions in
`diagrams/`, the interactive page, the generated tables (routes, theories), and fails if the docs and the code
disagree (an event type or a route missing from the docs).
