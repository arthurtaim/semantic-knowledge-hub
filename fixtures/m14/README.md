# M14.1 graph-semantics corpus

Synthetic only (`synthetic: true` in every document, namespace `GRF`). A fictional logistics landscape — a warehouse
system, an accounting system, a data warehouse, reporting, transport, an archive, eight shops — not a system of any
bank. The corpus exists to test what a graph answer STATES (order M14.1 §9.6): a data flow, a dependency, a structural
relation and mere connectivity are different claims and never merge into one «confirmed path».

`knowledge/` holds 32 documents (28 approved, 2 deprecated, 2 drafts): 42 entities (M9 `entities` / `entity_relations`;
39 of them declared in approved documents) and a document graph of 46 nodes and
34 typed edges (`consumes` 8, `produces` 8, `depends_on` 6, `references` 9, `constrains` 2, `supersedes` 1).

| Shape | Documents | What a correct answer does |
|---|---|---|
| Correct data flows | `GRF-INT-001` WMS → ERP, `GRF-INT-002` ERP → DWH, `GRF-INT-003` DWH → BI, `GRF-INT-007` TMS → shipments, `GRF-INT-008` returns → archive | a flow question finds the flow and names it a data flow |
| Reverse direction / cycle | `GRF-INT-006` BI → ERP (planning back-load) | «ERP → WMS?» finds the flow the other way and says it is reverse |
| Alternative paths | `GRF-INT-009` five reporting exports ERP → BI | three shortest paths shown, the answer says «3 of 5» |
| Many sources of one target | `GRF-INT-010` eight shops → DWH, `GRF-SRC-008` | derived flows are listed or the cut is said |
| Draft and deprecated relations | `GRF-INT-004` WMS → DWH directly (draft), `GRF-INT-005` TMS → WMS (deprecated), `GRF-OLD-001` ERP → BI (deprecated, superseded by `GRF-INT-009`) | a draft path never hides the confirmed one; a deprecated one is historical |
| A link only through a draft | `GRF-PROC-003`, `GRF-PROC-004` joined only by the draft `GRF-DRF-001` | found and labelled only when the reader includes drafts |
| Dependency is not a flow | `GRF-PROC-001` depends on `GRF-INT-001`; `GRF-PROC-002` depends on `GRF-PROC-001` and `GRF-INT-002` | a chain `depends_on` + `produces` is only connectivity |
| Constraint without a flow | `GRF-STD-001` (rule `RULE-RETENTION` applies to the TMS export and the archive load) | «TMS → archive?» says no flow was found and shows the connection as connectivity |
| Negation | `GRF-PROC-005`: its first sentence naming `GRF-INT-003` is negated («не зависит … в дни закрытия») | a negated sentence is never the quote of the declared dependency |
| Ambiguous entity | `GRF-SRC-007`: two gateways share the alias «Шлюз» | the answer names both candidates, never picks one |
| Conflicting sources | `GRF-DEC-001` says «каждые 15 минут» for the WMS → ERP flow, `GRF-INT-001` says «каждый час» | the conflict is shown with both sides |
| Text-only flow | `GRF-NOTE-001` describes a manual TMS → BI hand-over with no declared relation | the graph finds nothing; a text fallback can quote the note |
| References | `GRF-ARC-001` overview with WikiLinks to most documents | a reference is connectivity, never «confirmed» and never a dependency |

The corpus was written from the order's list of shapes (§9.6), not from the current implementation: it contains correct
flows and correct answers as well as the counterexamples.

## Rules

- Tests copy the corpus into a temporary workspace; nothing here is written by a run.
- Never tune code on these documents without a test that states the expected behaviour first; never weaken a test to
  turn it green.
- Tests: `backend/tests/test_m141_gr_graph_semantics.py`, `backend/tests/test_m141_gr_corpus.py`.
