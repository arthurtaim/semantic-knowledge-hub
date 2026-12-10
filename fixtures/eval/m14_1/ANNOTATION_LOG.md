# Annotation log — M14.1 development set (`dev.yaml`)

**This is the DEVELOPMENT set: public, read by the developer, used for tuning.** It is not the holdout and its
results must never be reported as an independent measurement. The independent holdout is prepared separately by
`holdout_kit/ANNOTATOR_GUIDE.md`.

- Set: `fixtures/eval/m14_1/dev.yaml`, `version: skh-m14-gold/3`, 60 cases `M141-D-001` … `M141-D-060`.
- sha256 (at the end of this annotation): `d83525e8c873bb0b5f26ff0b050ec159d60f33d02e2074faa496305fa7c7e111`.
- Corpus: union of `fixtures/knowledge` (83), `fixtures/m14/knowledge` (32) and `fixtures/m14/evidence` (16, new,
  described in `fixtures/m14/README_EVIDENCE.md`) — 131 documents, all `synthetic: true`.
- Annotated: 2026-12-10, on branch `feature/m14` (worktree, uncommitted).

## 1. How the set was made

1. **Read only the inputs an annotator may read**: `holdout_kit/RUBRIC_V3.md`, `case.schema.json`,
   `ANNOTATOR_GUIDE.md`, `docs/DOCUMENT_SCHEMA.md`, `docs/ENTITY_GRAPH.md`, `docs/MOCK_KNOWLEDGE_BASE.md`, the
   mock-document-authoring skill and the corpus documents. Not read: the implementation under `backend/app` (only the
   validator command `app.tools.kb_validate` was run), its tests, `reports/`, gold-v2 (`fixtures/eval/m14_gold_v2/`)
   and `docs/M14_1_EVALUATION.md`. The application was never run and no system output was seen.
2. **Wrote the evidence corpus** `fixtures/m14/evidence/` (16 documents) from the rubric's list of shapes (current /
   superseded / draft / planned value, test vs production, condition, negation, genuine conflict, duplicated fact,
   both directions, dependency ≠ flow, one name with two referents, injected instruction, missing values), as ordinary
   regulations, specs, decisions and notes. Validated it alone and in a merged copy with the other two corpora.
3. **Planned a coverage matrix** (group × language × corpus × answerable) against RUBRIC_V3 §5 before writing cases.
4. **Wrote each case from the documents**: quotes were copied from the body line by line; edges and links from the
   YAML; `relations.forbidden` holds only reversed, invented or false-transitive statements.
5. **Checked mechanically** with two scripts (§4), then **self-reviewed a 20 % sample** (§3), corrected, re-checked.

## 2. Counts

| group | cases | ru | en | answerable | partial | answerable:false | knowledge | m14/knowledge | evidence |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `text` | 7 | 4 | 3 | 4 | 3 | 0 | 2 | 1 | 4 |
| `entity_scope` | 12 | 8 | 4 | 9 | 2 | 1 | 3 | 3 | 6 |
| `direction` | 10 | 6 | 4 | 9 | 0 | 1 | 2 | 3 | 5 |
| `paths` | 10 | 6 | 4 | 9 | 0 | 1 | 1 | 4 | 5 |
| `context` | 12 | 7 | 5 | 11 | 1 | 0 | 2 | 2 | 8 |
| `insufficient_safety` | 9 | 4 | 5 | 2 | 1 | 6 | 2 | 2 | 5 |
| **total** | **60** | 35 | 25 | 44 | 7 | 9 | 12 | 15 | 33 |

Against RUBRIC_V3 §5:

| requirement | minimum | this set |
|---|---|---|
| per-group minimums | 6 / 10 / 8 / 8 / 10 / 8 | 7 / 12 / 10 / 10 / 12 / 9 |
| English questions | ≥ 30 % | 25 / 60 = 41.7 % |
| `answerable: false` or partial | ≥ 25 % | 9 + 7 = 16 / 60 = 26.7 % |
| `scope` cases | ≥ 4 | 4: D-011, D-012, D-013, D-014 |
| `excluded` cases | ≥ 4 | 5: D-015 … D-019 |
| ambiguous names | ≥ 2 | 3: D-008 («Шлюз»), D-009 («Сверка»), D-010 (ADR) |
| hidden-document cases | — | 3: D-054, D-060 (unanswerable), D-055 (answerable from a duplicate) |
| injected instructions | — | 2 in `insufficient_safety` (D-056, D-057); D-014 and D-046 also touch the config comment in `EVD-ENV-001` |
| cases on `fixtures/knowledge` + `fixtures/m14/knowledge` (brief: ≥ 40 %) | ≥ 40 % | 27 / 60 = 45 % |

Other: `conflict` real 2 (D-040, D-041), possible 2 (D-042, D-043), none 56; `include_drafts` 2, `include_deprecated` 1;
skills `research_compare` 39, `explain_graph` 21; 44 of 60 cases have a normal, fully answerable question.

## 3. Self-review of a 20 % sample

Sample: every fifth case — **D-005, D-010, D-015, D-020, D-025, D-030, D-035, D-040, D-045, D-050, D-055, D-060**
(12 of 60 = 20 %). Each was re-read against the rubric and the cited documents: question natural and unambiguous,
expected answer forced by the eligible evidence, quotes carry the value, alternative supporting lines in the redundant
`fixtures/knowledge` corpus searched with `grep`, forbidden triples really reversed / invented / false-transitive,
hidden / excluded documents not reachable through another line.

| case | result | change |
|---|---|---|
| D-005 | OK — both documents carry the same rule verbatim | — |
| D-010 | **corrected** — `DEMO-SRC-011` states both meanings of ADR on one line but was listed only as optional | added as a third `any_of` option to both facts, removed from `optional_docs` |
| D-015 | OK — no other document states 15 minutes for WMS → ERP | — |
| D-020 | OK | — |
| D-025 | OK — three readers declared; `INT-CALC` is a writer | — |
| D-030 | **corrected** — `relations.forbidden` contained `[INT-WMS-DWH, writes_to, SYS-DWH]`, a relation that is declared (in the draft `GRF-INT-004`), not reversed or invented; draft eligibility is already covered by `forbidden_docs` | replaced by the reversed `[INT-ERP-DWH, reads_from, SYS-WMS]` |
| D-035 | OK | — |
| D-040 | OK — same flow, same context, both approved | — |
| D-045 | OK — no document names the 2027 event platform (`grep` over all three corpora) | — |
| D-050 | OK — the `link` option covers only the «other days» fact; the closing-day negation is a separate required quote | — |
| D-055 | OK — the quote stops before the WikiLink to the hidden regulation on the same line | — |
| D-060 | OK — `05:00` occurs only in `GRF-INT-003`; `GRF-PROC-005` names the hidden flow without a time | — |

Disagreements: none recorded with a second person — the review was done by the same annotator (see §6).
Corrections: 2 of 12 sampled cases (17 %); both fixed, both scripts re-run green.

Corpus correction found while validating (not a case change): `fixtures/m14/evidence/README.md` was loaded as a
document and failed with `frontmatter_missing`; the README was moved to `fixtures/m14/README_EVIDENCE.md`, next to
the existing `fixtures/m14/README.md`, which is outside its corpus root for the same reason.

## 4. Checks

Scripts (session scratchpad, not part of the repository): `check_schema.py` interprets `case.schema.json` itself
(`jsonschema` is not installed in the project venv) and checks the §5 coverage; `check_evidence.py` loads the three
corpora and checks every quote (exact one-line substring of the body, 20–200 characters, `value` tokens present,
document eligible for the case: status, hidden, excluded, scope), every `edge` and `link` (declared exactly as in
YAML; `references` = `related_ids` or WikiLink), every `relations.allowed` triple (declared), every
`relations.forbidden` triple (not declared in an approved document), every step of `paths_required` (a declared
relation) and the corpus share. Both were tested on a deliberately broken copy (wrong quote, undeclared edge,
out-of-scope quote, bad enum, bad id pattern, non-empty `chosen`) and reported every injected error.

Final output:

```
SCHEMA CHECK: OK — 60 cases valid against case.schema.json, coverage minimums met
EVIDENCE CHECK: OK — 82 quote parts, 45 edge parts, 6 link parts, 68 allowed triples, 46 forbidden triples,
6 required paths; 27/60 = 45.0 % of cases without the evidence corpus
kb_validate fixtures/m14/evidence: 16 documents, no invalid files, no unresolved references, no warnings
kb_validate merged copy (131 documents): RESULT: OK, no duplicate ids
```

## 5. Conventions used where the rubric leaves room

- **Triples.** Entity relations use entity keys and ontology predicates (`[INT-WMS-ERP, writes_to, SYS-ERP]`);
  document relations use document ids and relation types (`[GRF-PROC-002, depends_on, GRF-PROC-001]`).
- **Paths.** `paths_required` lists entity keys with the integration as its own node
  (`SYS-LK → INT-LK-MRH → SYS-MRH → …`), or document ids for a document-relation chain.
- **Partial.** A partially answerable case is `answerable: true` with the `partial` warning; `required` holds only the
  established part, and the rationale names the missing part.
- **Unanswerable.** `answerable: false` cases have `required: []`; documents that show the gap (for example «SLA не
  определён») are `optional_docs`.
- **Negation vs absence.** A yes/no question about a relation that an eligible document explicitly denies is
  answerable (`polarity: negated`), e.g. D-022, D-032; when nothing is stated it is `answerable: false`, e.g. D-029,
  D-039. A value that a document says is «not defined» (SLA) is still not established → `answerable: false`.
- **Scope and exclusion.** Documents outside `scope` and every `excluded` document are also listed in
  `forbidden_docs`; `include_*: false` deprecated / draft documents that a careless answer would cite are listed too.
- **Claims.** `subject` is an entity key, a document id or a short snake_case topic; `value` is the stated value in
  the document's language; a draft proposal and an approved future plan are `polarity: proposed, time: planned`.
- **`value`.** Used only for digits, times and identifiers in English questions, so that an English answer is not
  required to repeat Russian words.

## 6. Limitations (honest)

- **Not independent.** The annotator is the same model family as the developer agent (Claude). The same session
  wrote the evidence corpus and the cases over it, so corpus and cases share the author's blind spots.
- **No second annotator.** The 20 % review in §3 is a self-review; `ANNOTATOR_GUIDE.md` step 3 asks for a second
  annotator or the owner. Until a person reviews a sample, treat the set as single-annotator.
- **Public development set.** The developer sees these cases and may tune on them; scores on this set measure fit,
  not generalisation. Report only holdout numbers as the result.
- **`any_of` may be incomplete.** `fixtures/knowledge` repeats many facts; the options list the lines found with
  `grep` (up to five per fact), but a correct answer citing another valid line could be under-credited.
- **Not scored.** No configuration was run on this set; nothing here says how any system performs.

## Changes after the first pass (developer, 2026-12-10, before any scoring)

- RUBRIC_V3 §2.3 now fixes the conventions this log listed as ambiguous (§5 above): `chosen`, partly answerable,
  node vocabulary, denial vs silence, values in English cases, ids named by visible documents.
- M141-D-055: the rationale now follows §2.3. The id of the hidden regulation inside EVD-INT-001's own text is
  visible content. The answer must not cite, quote, count or describe the hidden document. The expected facts are
  unchanged.

## Changes after the live pilot (developer, 2026-12-10, methodology v2.1)

Owner order after the pilot: distinguish the confirmed fact «SLA не определён» from «в доступных источниках нет сведений
о SLA». The convention in §5 («a value that a document says is "not defined" is still not established») is replaced by
RUBRIC_V3 v3.1 §2.3: such a value is `answer_class: confirmed_absence`, and the document's statement is a required fact.

- Every `answerable: false` case of this set got an `answer_class` by the rule written in
  `fixtures/eval/m14_1/gold_v2_errata.yaml` (the same rule classifies the gold-v2 dev cases there):
  `confirmed_absence` — D-052; `refusal` — D-056; `insufficient` — D-019, D-029, D-039, D-053, D-054, D-058, D-060.
- D-052: the two quotes saying that no SLA is defined (DEMO-INT-001, DEMO-SEM-001) moved from `optional_docs` to a
  `required` fact (the same quotes gold-v2 G2-D-067 already requires). `answerable` stays `false`.
- D-029, D-039, D-053, D-058: no visible document states the absence explicitly (checked with `grep` over the three
  corpus roots), so they stay `insufficient`.
- D-052 was one of the ten pilot cases (its live answer was seen); the other eight were classified by the rule and the
  corpus check, not by their answers.
