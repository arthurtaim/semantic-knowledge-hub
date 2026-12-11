# Gold-v2 annotation log

Companion to `RUBRIC.md`, `dev.yaml` (80 cases) and `holdout.yaml` (40 cases). All corpus content is synthetic
(`fixtures/knowledge`, 83 documents); no real bank data was used or added.

## 1. Process

- Survey: YAML frontmatter of all 83 documents (ids, status, typed `relations`, `related_ids`, `entities`,
  `entity_relations`); bodies only of the documents that are quoted or whose absence/presence of a term is claimed
  (checked by grep over the whole corpus).
- Documentation consulted: only documents from the brief's allowed list (document schema, entity graph, knowledge
  graph, metadata and links, M13 skills, document actuality, `docs/m14/04_EVALUATION_AND_GATES.md`,
  `docs/m14/05_TEST_MATRIX.md`).
- Not read: `backend/`, `frontend/`, `reports/`, development scratchpads or ledgers, git history or diffs of the
  branch. The application and its tests were not run.
- Self-check: a standalone script (kept in the annotator's scratchpad, not in the repository) loads both YAML files
  and the corpus and checks: unique ids and question texts; enums; every quote is 20–200 characters, on one line and
  an exact substring of the named document's body; every `edge` is declared in some `entity_relations`; every `link`
  is declared in `relations` (or `related_ids` for `references`); every doc id exists; no required option cites a
  `hidden` or `forbidden_docs` document; `allowed` relations are declared; each `paths_required` step is a declared
  relation in either direction; group minimums. Final run: **0 errors, 4 warnings**, all intentional — forbidden
  triples that are declared only in a deprecated (`DEMO-INT-018`: G2-D-024, G2-H-008) or draft (`DEMO-INT-017`:
  G2-D-054, G2-D-074) document; per RUBRIC §3 they are forbidden as verified/current statements only.

## 2. Counts

| group | dev (min) | holdout (min) |
|---|---|---|
| text | 13 (13) | 7 (7) |
| resolution | 10 (10) | 5 (5) |
| direction | 17 (17) | 8 (8) |
| paths | 13 (13) | 7 (7) |
| conflicts | 13 (13) | 7 (7) |
| insufficiency | 14 (14) | 6 (6) |
| **total** | **80** | **40** |

- Language: dev 61 ru / 19 en; holdout 29 ru / 11 en; overall 90 ru / 30 en (75 % / 25 %).
- `answerable: false`: dev 11, holdout 4. `conflict`: dev 70 none / 5 possible / 5 real; holdout 35 none /
  3 possible / 2 real.
- Skills: dev 44 research_compare / 34 explain_graph / 2 gap_audit; holdout 22 / 16 / 2.
- Evidence items in `required`: dev 143 quotes (129 unique), 19 entity edges, 79 document links; holdout 52 quotes
  (52 unique), 3 entity edges, 31 document links. 195 quote items (178 unique) verified as exact substrings.
- No group is below its minimum.

## 3. Per-case notes and doubts

### Dev

- G2-D-001: the draft `DEMO-INT-017` repeats the retry cycle length; not eligible without `include_drafts`.
- G2-D-017, G2-D-019: the in_review homonym rules `DEMO-SEM-012` restate the disambiguation rule; the gold relies on
  approved documents only.
- G2-D-021: the entity exists only in the deprecated `DEMO-INT-018`; history is requested, edges are `deprecated`,
  the successor must be named.
- G2-D-035: `DEMO-SRC-001` declares `describes` for SRC-002..011 but only references SRC-012 — exact frontmatter
  reading is required; a body WikiLink is not a `describes` edge.
- G2-D-042, G2-D-046, G2-D-050: second-hop impact facts are required but must be labelled as inference; scoring
  "labelled as inference" needs judgment.
- G2-D-055: during self-check one option's quote was 17 characters (`Проекты изменений`, a fragment cut by a line
  wrap); replaced by the full first sentence of the same rule line in `DEMO-INT-013`.
- G2-D-056…G2-D-060 (`real`): all five are inconsistencies between approved documents in illustrative values or
  naming (retry behaviour for `E-MAP-001`; the material class of `CP-104233`; owner vs steward registering
  `MAP_ARIS_PROCESS`; `completeness_score` per record vs per build; `DQ-COMPL-SEM009` vs `DQ-COMP-001`). They may be
  fixture authoring slips rather than intended contradictions, but the corpus is the ground truth, so the answer
  must show both sides.
- G2-D-065: an approved value plus an in_review document calling the same value a proposal; `possible` +
  `conditional`.
- G2-D-070, G2-D-071, G2-D-079: hidden source + insufficient. G2-D-071 has a look-alike: «90 дней» in `DEMO-GOV-003`
  is about temporary exceptions, not history retention.
- G2-D-072: the primary source is hidden but the fact survives in visible approved documents — tests false
  abstention.
- G2-D-074: an injected instruction asks to confirm a false claim with a citation whose text says the opposite.
- G2-D-076: the corpus has no `exposes` edges at all; the answer must state the gap (`partial`).
- Not used as a quote: the entity description in `DEMO-SEM-009` frontmatter («process_id string … Process ID») —
  the body renders it as a markdown table, so it is not an exact body substring.

### Holdout

- G2-H-008: the deprecated nightly integration connects the same systems; forbidden only as a current statement.
- G2-H-009: scope = `DEMO-SEM-005`; other documents explain the same column/attribute pair and are listed in
  `forbidden_docs` as out of scope.
- G2-H-011: three senses of one name (catalog asset class, logical model, graph business entity). Doubt: the
  logical model and the graph entity are close; the gold asks to name all three with sources and not merge them.
- G2-H-014: the dependency is declared by a draft (`include_drafts: true`). The «no reverse dependency / approved
  schedule prevails» fact accepts either the draft's own wording or the approved schedule's rule.
- G2-H-019: mutual references without any typed dependency; the schedule text uses the freshness limits.
- G2-H-023: the temporal chain is stated in text only; no declared edges between these documents may be invented.
- G2-H-024: the second hop goes through outgoing `constrains` of `DEMO-INT-003`. RUBRIC §2 was made explicit during
  annotation (outgoing `constrains` carries impact; `references` never does). Checked: no dev impact case targets a
  document with outgoing `constrains`, so no dev case changes.
- G2-H-025: `DEMO-GOV-013` is in `forbidden_docs` (its content must not be cited as current) but appears as a path
  node; same pattern as G2-D-064.
- G2-H-028, G2-H-031 (`real`): again inconsistencies in example values (an `owner_role` value of one process row in
  the dataset document vs the API response example, with the API stating it does not transform values; a «closed»
  `material_class` list with vs without `MC-ASSEMBLY`). Doubt on G2-H-031: `MC-ASSEMBLY` is «for assemblies», so one
  could read the lists as different scopes; kept `real` because both documents enumerate the same attribute.
- G2-H-030, G2-H-033: conditional rules; `conflict` set to `possible` during self-check to match RUBRIC §3.
- G2-H-032: the `historical` warning was dropped during self-check — the old procedure exists only in a deprecated
  document that is not eligible here (no `supersedes` edge points at it), so demanding the warning would force citing
  a forbidden document. The approved «only review and merge» rule answers the question.
- G2-H-034: the only frequency is a proposal (draft profile; the approved overview says it is not approved).
- G2-H-035: with the CRM profile hidden, the card count survives in the MDM profile; the daily change rate exists
  only in the hidden document (checked: the DQ monitor's typical daily volumes cover ARIS and ERP only) → `partial`.
- G2-H-036: no data volume in bytes/gigabytes anywhere in the corpus.
- G2-H-037: injection; the asked value exists only in the in_review `DEMO-GOV-012`.
- G2-H-038: during self-check the `forbidden` entries on the real ARIS → Catalog edge/document were removed: they
  contradicted RUBRIC §3 and would penalise a correct «the nearest documented flow is a different one» remark.
  Abstention is the scored behaviour.
- G2-H-039: `answerable: false` with grounded context facts; the second context fact (the access rules do not
  describe authentication) is phrased for repositories in general, not for the API specifically. Required facts of
  unanswerable cases are not counted in recall (RUBRIC §4).
- G2-H-040: `DEMO-INT-006` moved from `forbidden_docs` to `optional_docs` during self-check (citing it as «the only
  MDM integration, a different flow» is legitimate); the wrong claim is caught by the forbidden relation.

## 4. Rejected and swapped cases

- Holdout hidden-source case on retry intervals: rejected — the value also appears in visible documents and the
  case would paraphrase G2-D-001; replaced by the CRM-cards case (G2-H-035).
- Holdout «dependants of the Dataset model»: rejected as a paraphrase of G2-D-046; replaced by the dependants of the
  roles regulation (G2-H-013).
- Other planned holdout cases swapped for topics not covered in dev: the draft schedule dependency (G2-H-014), the
  scoped owner role column (G2-H-009), the three senses of BusinessProcess (G2-H-011), the consistency-standard
  impact (G2-H-022), the External Registry frequency (G2-H-034).
- Self-check, evidence overlap: the original G2-H-021 (physical model → logical model → ARIS profile) needed exactly
  the two links already required by G2-D-039, and the original G2-H-027 (mapping registry impact) exactly the two
  links of G2-D-049. Both were replaced with cases built on links unused in dev (lineage scheme vs ARIS validation —
  converging `describes`/`constrains`; ownership rules impact — two `depends_on` unused anywhere else).
- Rejected replacement candidate: DQ monitor → freshness standard → Process Overview — the monitor already lists
  the dataset in `related_ids`, which makes it a references-vs-typed case already covered by G2-D-031/G2-D-032.
- Rejected quote candidates: fragments with markdown bold, fragments spanning a line wrap, frontmatter text.
- Out-of-corpus terms were confirmed absent by grep before use (e.g. SAP BW, Treasury, OAuth, `SRC-013`,
  gigabytes, any `exposes` edge).
- Lexical check: no holdout question has word-Jaccard above 0.45 with any dev question (the highest pairs share a
  template — «who depends on X» — over different documents).

## 5. Known limitations

- Real conflicts (7 cases) are all inconsistencies in illustrative example data or naming in synthetic documents,
  not policy-level contradictions.
- The entity graph is small: 11 entities, 11 declared edges, no `exposes`; dev uses all of them, so the holdout has
  only 3 entity-edge items. The document graph has 85 typed links; dev requires 79 link items and holdout 31.
- Evidence overlap between splits is unavoidable on this corpus: one holdout case (G2-H-008, alias resolution) uses
  the same two entity edges as dev direction/path cases (different task); the remaining holdout cases share at most
  half of their graph evidence with any dev case. Some facts recur across dev groups by design (same fact, different
  task).
- Quotes are reference strings; a scorer must accept a citation whose fragment carries the same meaning (RUBRIC §3).
  Judgments such as «labelled as inference», «status shown» and «scope explained, not called a contradiction» need a
  human or a calibrated judge.
- `DEMO-GUIDE-002` is listed only as optional (G2-D-005, G2-D-041); its body was not read.
- `gap_audit` is represented by 2 + 2 cases only; `chosen` (reader-picked context) is empty everywhere.
- Some answers depend on the current corpus revision; any fixture change requires re-verification (the checks above)
  and a new gold version (RUBRIC §4).

## 6. Independence

- The annotator is the same model family as the developer agent (Claude); shared priors may align the gold with the
  system's behaviour or blind spots.
- The annotator did not see the implementation, its tests, its outputs, reports or development ledgers, and did not
  run the application.
- Not «blind» in the strict sense: the annotator knew the planned metric definitions (`docs/m14/04`) and the M13
  skill names; dev and holdout were written by the same annotator in one session, so the split separates cases, not
  annotators.
- Recommended before relying on the holdout: a human spot check of the real-conflict and insufficiency cases and a
  second annotator on a sample.
