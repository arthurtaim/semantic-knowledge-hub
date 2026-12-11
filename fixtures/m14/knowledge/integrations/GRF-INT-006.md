---
id: GRF-INT-006
title: "BI → ERP: обратная загрузка планов"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция BI → ERP: обратная загрузка планов (INT-BI-ERP)."
relations:
  consumes: [GRF-SRC-004]
  produces: [GRF-SRC-002]
entities:
  - key: INT-BI-ERP
    kind: integration
    name: "BI → ERP: обратная загрузка планов"
entity_relations:
  - subject: INT-BI-ERP
    predicate: reads_from
    object: SYS-BI
  - subject: INT-BI-ERP
    predicate: writes_to
    object: SYS-ERP
---

# BI → ERP: обратная загрузка планов

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Утверждённые в отчётности планы закупок загружаются обратно в учётную систему раз в неделю. Это встречный поток: данные идут из BI в ERP.
