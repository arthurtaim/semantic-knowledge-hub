# M13.1 R6.3: synthetic corpus for typed relations

Synthetic only (`synthetic: true` in every document). Nothing here describes a real bank system. The corpus is
separate from `fixtures/knowledge` (knowledge eval) and `fixtures/m13` (frozen M13 gold set) and changes neither.

| Document | Declares | Text that must NOT become a relation |
|---|---|---|
| `SYN-RINT-001` integration | `consumes` RSRC-001, `produces` RDS-001, `depends_on` RSTD-001; `related_ids` RADR-001; WikiLink `[[SYN-RGLO-001]]` (line 8) | «не зависит от SYN-RSRC-002», «может читать SYN-RSRC-002», «вместо SYN-RSRC-002», «зависит от словаря [[SYN-RGLO-001]]» (a WikiLink is `references`) |
| `SYN-RDS-001` dataset | `maps_to` RGLO-001, `depends_on` SYN-RMISSING-001 (missing: a dangling edge) | «Согласно SYN-RSTD-001», «… противоречит прежней схеме SYN-ROLD-001» (missing, named only) |
| `SYN-RMAP-001` domain | `maps_to` RDS-001 | a plain mention of SYN-RSRC-001 |
| `SYN-RADR-001` decision | `related_ids` RINT-001; WikiLink `[[SYN-RDS-001]]` | — |
| `SYN-RSTD-001` standard | — | «instead of SYN-RSTD-002», «while dataset SYN-RDS-001 …» |
| `SYN-RGLO-001` glossary, `SYN-RSRC-001`, `SYN-RSRC-002` sources | — | a plain mention of SYN-RSRC-001 |
| `SYN-RTEN-001` guide | `entities:` two datasets named «Витрина REL» | M10 sentences: «вместо», «противоречит», «согласно», «instead of», «while», a negation, a condition, a direction, an ambiguous name |

Ids follow the `SYN-XXX-NNN` form the assistant eval harness recognises (`DOC_ID` in `app/evaluation/assistant_eval.py`).

- `backend/tests/test_m131_r6_typed_relations.py` — the knowledge graph through the API (exactly the declared edges,
  direction, provenance, WikiLink = `references`, no edge from text, a typed path across documents, a dangling edge)
  and the M10 rules on `SYN-RTEN-001`.
- `eval/` — five assistant cases for the `explain_graph` skill (not frozen gold; oracles written before the first run):
  `cd backend && ../.venv/bin/python -m app.evaluation.assistant_eval --kb ../fixtures/m13_1_relations/knowledge
  --cases ../fixtures/m13_1_relations/eval --mode m13 --provider mock --label r63 --out <dir>`. Results:
  `reports/m13.1/r6/`.
