# Failures — recheck_old

- `KQ-PROV-07` (provenance, assistant, fail): no warning containing «deprecated»
- `KE-ADR-005` (synthesis, assistant, fail): facts missing from the grounded answer: ['revision_conflict', 'Черновик (draft) никогда не авторитетен']
- `KX-RAG-04` (external_rag, assistant, fail): not cited: ['200104'] (cited ['DEMO-SRC-007', 'DEMO-PROC-003', 'DEMO-INT-004', 'DEMO-INT-001'], confidence partial); facts missing from the grounded answer: ['internal']
- `KE-INTA-012` (synthesis, assistant, fail): not cited: ['DEMO-INT-002'] (cited ['DEMO-SRC-002', 'DEMO-INT-001', 'DEMO-SEM-002', 'DEMO-INT-001'], confidence partial)
- `KE-SRC-004` (synonym, search, fail): expected ['DEMO-SRC-008'] within top 3, got ['DEMO-SEM-003', 'DEMO-PROC-008', 'DEMO-GUIDE-001']
- `KE-SRC-012` (synthesis, assistant, fail): facts missing from the grounded answer: ['crm_card_id', 'mdm_match_score']
- `KE-SRC-013` (synthesis, assistant, fail): not cited: ['DEMO-SRC-011'] (cited [], confidence insufficient_evidence); facts missing from the grounded answer: ['DQ-COMP-001', '95 %', '24 ч', 'Average Daily Rows']
