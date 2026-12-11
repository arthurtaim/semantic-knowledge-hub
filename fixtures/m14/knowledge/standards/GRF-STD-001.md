---
id: GRF-STD-001
title: "Правило хранения отгрузок и возвратов"
type: standard
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, правило, хранение]
summary: "Срок хранения отгрузок и возвратов — пять лет."
relations:
  constrains: [GRF-INT-007, GRF-INT-008]
entities:
  - key: RULE-RETENTION
    kind: constraint
    name: "Правило хранения пять лет"
entity_relations:
  - subject: RULE-RETENTION
    predicate: applies_to
    object: INT-TMS-EXPORT
  - subject: RULE-RETENTION
    predicate: applies_to
    object: INT-ARCH-LOAD
---

# Правило хранения отгрузок и возвратов

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Правило

Отгрузки и возвраты хранятся не менее пяти лет. Правило применяется к выгрузке отгрузок из TMS и к загрузке возвратов в архив; данные между этими потоками не передаются.
