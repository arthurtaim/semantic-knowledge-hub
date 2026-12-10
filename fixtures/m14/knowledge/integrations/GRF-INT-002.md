---
id: GRF-INT-002
title: "ERP → DWH: ежедневная загрузка"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция ERP → DWH: ежедневная загрузка (INT-ERP-DWH)."
relations:
  consumes: [GRF-SRC-002]
  produces: [GRF-SRC-003]
entities:
  - key: INT-ERP-DWH
    kind: integration
    name: "ERP → DWH: ежедневная загрузка"
entity_relations:
  - subject: INT-ERP-DWH
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-ERP-DWH
    predicate: writes_to
    object: SYS-DWH
---

# ERP → DWH: ежедневная загрузка

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Ежедневно в 02:00 учётные данные загружаются в хранилище.
