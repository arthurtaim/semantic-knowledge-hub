"""M13 «Ассистент 2.0»: one bounded workflow orchestrator over the existing tool executor (docs/ADR_M13_ORCHESTRATION.md).

`engine.WorkflowOrchestrator` runs an explicit M13 skill as ≤ 4 steps (a model may propose the plan inside the skill's
task types; the server validates it, otherwise the skill's default plan runs). Every step reads ONE pinned reader
snapshot through `SystemToolExecutor` (narrowed to the skill's read-only tools); the validator re-checks every quote
before the server composes the answer. Off by default (`M13_ORCHESTRATION_ENABLED`).
"""
