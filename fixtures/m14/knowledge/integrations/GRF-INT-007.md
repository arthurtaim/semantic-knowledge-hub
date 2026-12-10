---
id: GRF-INT-007
title: "Выгрузка отгрузок из TMS"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция Выгрузка отгрузок из TMS (INT-TMS-EXPORT)."
relations:
  consumes: [GRF-SRC-005]
  produces: [GRF-DS-002]
entities:
  - key: INT-TMS-EXPORT
    kind: integration
    name: "Выгрузка отгрузок из TMS"
entity_relations:
  - subject: INT-TMS-EXPORT
    predicate: reads_from
    object: SYS-TMS
  - subject: INT-TMS-EXPORT
    predicate: writes_to
    object: DS-SHIP
---

# Выгрузка отгрузок из TMS

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Транспортная система выгружает отгрузки в набор «Отгрузки» каждые 30 минут.
