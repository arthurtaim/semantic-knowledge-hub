---
name: project-documentation
description: Keep SKH project documentation in step with a code change — find the affected docs with `make docs-impact`, update them (or state why not) in the PR «Документация» section, refresh `reviewed_at`/`reviewed_commit` only after comparing with code, and keep `make docs-check` green. Use before opening or finishing a PR, for a release, or when asked where something is documented.
---

# Project documentation

**Purpose.** Every significant code change leaves the project documentation true
(`docs/DOCUMENTATION_GOVERNANCE.md`). Not for knowledge-base documents in `fixtures/knowledge` or GitLab — those follow
`docs/DOCUMENT_SCHEMA.md` and the `mock-document-authoring` / `document-update-and-sync` skills.

**When to use.** A change of behaviour, API, schema or enumerations, flags or configuration, UI labels or flows,
deployment or agent rules; preparing a PR or a release; a question «where is X documented / what is released».

## Procedure
1. **Start from the map.** `docs/README.md` — «Состояние выпуска» and the index; a document's front matter says its
   `status` (`current` = describes `main`) and `components`.
2. **Find what to review.** `make docs-impact BASE=main` lists components, the current documents of those components,
   contracts (API, schema, configuration, templates, user guide) and agent instructions.
3. **Update or explain.** Edit the affected documents briefly; link instead of copying. If nothing changes, write why
   in the PR «Документация» section (`.github/pull_request_template.md`).
4. **Mark what you compared.** Set `reviewed_at` (today) and `reviewed_commit` (the commit you compared against) only in
   documents you actually checked against the code.
5. **Check.** `make docs-check` (also part of `make check`).

## Constraints
Never rewrite `reports/**` or audit material, never move or rename files without need (links break), never invent
requirements (M14 ones are `docs/M14_REQUIREMENTS.md` + the unmodified package `docs/m14/`), never put hosts, credentials or personal data in docs. Importance
T1–T4, approvals, plan-check confirmations and «Актуальность» are people's decisions — documents describe them, agents
do not make them.

## Validation commands
```bash
make docs-impact BASE=main
make docs-check
```

## Expected outputs
A PR with a filled «Документация» section, updated documents with fresh `reviewed_at`/`reviewed_commit`, and
`docs-check: 0 issue(s)`.
