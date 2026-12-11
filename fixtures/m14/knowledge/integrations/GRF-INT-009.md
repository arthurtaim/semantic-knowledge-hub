---
id: GRF-INT-009
title: "Пять отчётных выгрузок ERP → BI"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция, отчётность]
summary: "Пять параллельных выгрузок ERP → BI."
relations:
  supersedes: [GRF-OLD-001]
entities:
  - key: INT-REP-1
    kind: integration
    name: "Отчётная выгрузка 1"
  - key: INT-REP-2
    kind: integration
    name: "Отчётная выгрузка 2"
  - key: INT-REP-3
    kind: integration
    name: "Отчётная выгрузка 3"
  - key: INT-REP-4
    kind: integration
    name: "Отчётная выгрузка 4"
  - key: INT-REP-5
    kind: integration
    name: "Отчётная выгрузка 5"
entity_relations:
  - subject: INT-REP-1
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-REP-1
    predicate: writes_to
    object: SYS-BI
  - subject: INT-REP-2
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-REP-2
    predicate: writes_to
    object: SYS-BI
  - subject: INT-REP-3
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-REP-3
    predicate: writes_to
    object: SYS-BI
  - subject: INT-REP-4
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-REP-4
    predicate: writes_to
    object: SYS-BI
  - subject: INT-REP-5
    predicate: reads_from
    object: SYS-ERP
  - subject: INT-REP-5
    predicate: writes_to
    object: SYS-BI
---

# Пять отчётных выгрузок ERP → BI

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Пять независимых выгрузок переносят из учётной системы в отчётность закупки, запасы, оплаты, возвраты и бюджеты. Они заменяют старую единую выгрузку GRF-OLD-001.
