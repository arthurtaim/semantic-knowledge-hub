---
id: GRF-OLD-001
title: "ERP → BI: единая выгрузка (устарела)"
type: integration
status: deprecated
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция ERP → BI: единая выгрузка (устарела) (INT-ERP-BI-OLD)."
entities:
  - key: INT-ERP-BI-OLD
    kind: integration
    name: "ERP → BI: единая выгрузка (устарела)"
entity_relations:
  - subject: INT-ERP-BI-OLD
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-ERP-BI-OLD
    predicate: writes_to
    object: SYS-BI
---

# ERP → BI: единая выгрузка (устарела)

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Единая ночная выгрузка всех данных учёта в отчётность. Заменена пятью выгрузками GRF-INT-009.
