---
id: GRF-INT-010
title: "Продажи магазинов → DWH"
type: integration
status: approved
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция, продажи]
summary: "Восемь загрузок продаж магазинов в хранилище."
relations:
  consumes: [GRF-SRC-008]
  produces: [GRF-SRC-003]
entities:
  - key: INT-SHOP-01
    kind: integration
    name: "Продажи магазина 1"
  - key: INT-SHOP-02
    kind: integration
    name: "Продажи магазина 2"
  - key: INT-SHOP-03
    kind: integration
    name: "Продажи магазина 3"
  - key: INT-SHOP-04
    kind: integration
    name: "Продажи магазина 4"
  - key: INT-SHOP-05
    kind: integration
    name: "Продажи магазина 5"
  - key: INT-SHOP-06
    kind: integration
    name: "Продажи магазина 6"
  - key: INT-SHOP-07
    kind: integration
    name: "Продажи магазина 7"
  - key: INT-SHOP-08
    kind: integration
    name: "Продажи магазина 8"
entity_relations:
  - subject: INT-SHOP-01
    predicate: reads_from
    object: SYS-SHOP-01
  - subject: INT-SHOP-01
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-02
    predicate: reads_from
    object: SYS-SHOP-02
  - subject: INT-SHOP-02
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-03
    predicate: reads_from
    object: SYS-SHOP-03
  - subject: INT-SHOP-03
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-04
    predicate: reads_from
    object: SYS-SHOP-04
  - subject: INT-SHOP-04
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-05
    predicate: reads_from
    object: SYS-SHOP-05
  - subject: INT-SHOP-05
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-06
    predicate: reads_from
    object: SYS-SHOP-06
  - subject: INT-SHOP-06
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-07
    predicate: reads_from
    object: SYS-SHOP-07
  - subject: INT-SHOP-07
    predicate: writes_to
    object: SYS-DWH
  - subject: INT-SHOP-08
    predicate: reads_from
    object: SYS-SHOP-08
  - subject: INT-SHOP-08
    predicate: writes_to
    object: SYS-DWH
---

# Продажи магазинов → DWH

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Каждый магазин отдельно загружает продажи за день в хранилище; восемь загрузок идут параллельно после закрытия смен.
