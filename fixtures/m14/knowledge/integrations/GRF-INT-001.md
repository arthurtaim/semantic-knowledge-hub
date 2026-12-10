---
id: GRF-INT-001
title: "WMS → ERP: остатки"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция WMS → ERP: остатки (INT-WMS-ERP)."
relations:
  consumes: [GRF-SRC-001]
  produces: [GRF-SRC-002]
entities:
  - key: INT-WMS-ERP
    kind: integration
    name: "WMS → ERP: остатки"
entity_relations:
  - subject: INT-WMS-ERP
    predicate: reads_from
    object: SYS-WMS
  - subject: INT-WMS-ERP
    predicate: writes_to
    object: SYS-ERP
---

# WMS → ERP: остатки

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Поток переносит остатки из складской системы в учётную систему каждый час. Данные идут только из WMS в ERP: учётная система ничего не возвращает складу этим потоком.
