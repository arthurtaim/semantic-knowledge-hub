---
id: GRF-INT-003
title: "DWH → BI: витрины отчётности"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция DWH → BI: витрины отчётности (INT-DWH-BI)."
relations:
  consumes: [GRF-SRC-003]
  produces: [GRF-SRC-004]
entities:
  - key: INT-DWH-BI
    kind: integration
    name: "DWH → BI: витрины отчётности"
entity_relations:
  - subject: INT-DWH-BI
    predicate: reads_from
    object: SYS-DWH
  - subject: INT-DWH-BI
    predicate: writes_to
    object: SYS-BI
---

# DWH → BI: витрины отчётности

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Из хранилища строятся витрины отчётности, обновление в 05:00.
