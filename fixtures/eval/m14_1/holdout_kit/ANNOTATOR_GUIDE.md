# Guide for the independent holdout annotator (M14.1)

You prepare the hidden control set for the final M14.1 evaluation. The owner assigns you; the developer never sees
your cases before the single final run.

## What you get

- **The corpus**, synthetic only. Read it in a checkout at the frozen commit the owner names. It consists of three
  directories:
  - `fixtures/knowledge`;
  - `fixtures/m14/knowledge`;
  - `fixtures/m14/evidence`.
- `RUBRIC_V3.md` — what a case states and the coverage minimum (§5).
- `case.schema.json` — the JSON schema of one case. A set is a YAML file `{version: "skh-m14-gold/3", cases: […]}`.
- `docs/M14_1_EVALUATION.md` — how answers are scored, read-only for you.

## What you must not read

The implementation under `backend/` and its tests. Also stay out of:
- `reports/` (any evaluation result);
- the developer's dev set `fixtures/eval/m14_1/dev.yaml`;
- gold-v2.

Never run the application to look at its answers.

## Steps

1. Write the cases from the corpus and the rubric. Most cases should have a normal, correct answer. Include the
   hard shapes of §5 too, but do not hunt for one implementation's weaknesses.
2. Validate the file against the schema. Then check every `quote` part: it is an exact substring of the named
   document's body, on one line, 20–200 characters.
3. Ask a second annotator (or the owner) to review a sample of at least 20 % of the cases. Record the disagreements
   and how they were resolved in `ANNOTATION_LOG.md` next to the set.
4. Compute `sha256` of the set file. Give the file and the hash to the owner.

The file is stored outside the developer's tree.

## The final run (by the owner or an auditor, not the developer)

```bash
cd backend
python -m app.evaluation.m14_eval_v2 freeze --cases <holdout.yaml> \
  --kb ../fixtures/knowledge --kb ../fixtures/m14/knowledge --kb ../fixtures/m14/evidence \
  --out <dir>/MANIFEST.holdout.json
python -m app.evaluation.m14_eval_v2 run --manifest <dir>/MANIFEST.holdout.json --cases <holdout.yaml> \
  --kb ../fixtures/knowledge --kb ../fixtures/m14/knowledge --kb ../fixtures/m14/evidence \
  --configs A,B_graph,B,C --label holdout-final --out <dir>
```

How to capture A0 and B_initial from their own code trees is in `docs/M14_1_EVALUATION.md` §2.

## Limits to state in the report

- If the annotator belongs to the same model family as the developer agent, the set is not fully independent. Say so.
- One case at 100 % proves nothing. Report numbers with their intervals.
