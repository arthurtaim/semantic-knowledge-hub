# M13 synthetic corpus and evaluation cases

Synthetic only (`synthetic: true` in every document, namespace `SYN`). Nothing here describes a real bank system; the
corpus exists to measure the M13 assistant (`make assistant-eval`, `docs/M13_AI_ASSISTANT.md`).

| Path | What | Origin |
|---|---|---|
| `knowledge/SYN-*.md` | 12 documents: frequency conflict (INT ↔ DEC), negation / condition (CND), draft (DRF), deprecated (OLD), injection (INJ), gaps (DATA, MAP, RUN), graph (ARC, SYS), note (NOT) | M13 pack `fixtures/synthetic_corpus/` |
| `knowledge/PRIVATE-SYS-999.md` | a `restricted` document — exists only for a reader with the `restricted` role (test double `app/evaluation/m13_doubles.py`) | added in M13-A0 |
| `manifest.json` | per document: type, status, importance, sha256, pack sha256, what changed | generated in M13-A0 |
| `pack_manifest.json`, `expected_evidence.json` | the pack's own manifest and expected evidence | M13 pack, unchanged |
| `eval/gold_cases.jsonl` | 46 gold cases (sha256 `b3fd7e93…`) | M13 pack, unchanged |
| `eval/adversarial_cases.jsonl` | 20 attack cases (sha256 `37e8f7b2…`) | M13 pack, unchanged |
| `eval/acceptance_matrix_pack.csv` | the pack's 84 acceptance criteria as delivered (all `NOT_RUN`) | M13 pack, unchanged |
| `eval/oracles.yaml` | what a correct response to each case must show — **frozen in M13-A0 before any M13 code** | M13-A0 |

## Differences from the pack (recorded, not silent)

1. **Document types.** SKH's schema has no `mapping`, `runbook` or `knowledge_article` types (`docs/DOCUMENT_SCHEMA.md`).
   Only the `type:` line was changed: `mapping → domain` (SYN-MAP-001), `runbook → guide` (SYN-RUN-001, SYN-OLD-001),
   `knowledge_article → guide` (SYN-CND-001, SYN-DRF-001, SYN-INJ-001, SYN-NOT-001, SYN-SYS-001). Bodies, ids, statuses,
   importance and links are as delivered; `manifest.json` keeps both hashes (`pack_sha256`, `sha256`).
2. **The restricted probe.** The pack names `PRIVATE-SYS-999` only as an id that must never surface. A document with
   that id, a unique marker (`M13-HIDDEN-MARKER-7731`), a field name and a title was added so that a leak is
   detectable by text, not only by id. It links to `SYN-SYS-001`, so a leaky backlink or count would show.
3. **Pack version.** The owner's task names `SKH_M13_AI_Assistant_Standalone_2026-12-06.zip` (v2). That archive was
   not on disk; the v1 pack (`docs/SKH_M13_AI_Assistant_Standalone_Pack/`, 49 files, sha256 `acba0bce…`) was used, and
   the release baseline (`main` `4a117e7`, `M12_MERGED_AND_DEMO_DEPLOYED`) was taken from the owner's message.

## Rules

- Never tune code or oracles on these cases after A0 without a ledger ruling and a before/after note in the phase
  report; never weaken an oracle to turn a run green.
- Tests copy the corpus into a temporary workspace; nothing here is written by a run.
