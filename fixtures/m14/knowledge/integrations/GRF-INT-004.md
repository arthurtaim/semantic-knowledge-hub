---
id: GRF-INT-004
title: "WMS → DWH напрямую (черновик)"
type: integration
status: draft
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция WMS → DWH напрямую (черновик) (INT-WMS-DWH)."
relations:
  consumes: [GRF-SRC-001]
  produces: [GRF-SRC-003]
entities:
  - key: INT-WMS-DWH
    kind: integration
    name: "WMS → DWH напрямую (черновик)"
entity_relations:
  - subject: INT-WMS-DWH
    predicate: reads_from
    object: SYS-WMS
  - subject: INT-WMS-DWH
    predicate: writes_to
    object: SYS-DWH
---

# WMS → DWH напрямую (черновик)

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Предлагается загружать остатки из складской системы прямо в хранилище, минуя ERP. Это черновик: схема не согласована.
