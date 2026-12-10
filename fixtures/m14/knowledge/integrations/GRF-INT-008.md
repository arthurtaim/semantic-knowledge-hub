---
id: GRF-INT-008
title: "Загрузка возвратов в архив"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция Загрузка возвратов в архив (INT-ARCH-LOAD)."
relations:
  consumes: [GRF-DS-003]
  produces: [GRF-SRC-006]
entities:
  - key: INT-ARCH-LOAD
    kind: integration
    name: "Загрузка возвратов в архив"
entity_relations:
  - subject: INT-ARCH-LOAD
    predicate: reads_from
    object: DS-RETURNS
  - subject: INT-ARCH-LOAD
    predicate: writes_to
    object: SYS-ARCH
---

# Загрузка возвратов в архив

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Закрытые возвраты раз в сутки переносятся в архив поставок.
