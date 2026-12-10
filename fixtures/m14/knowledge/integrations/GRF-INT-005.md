---
id: GRF-INT-005
title: "TMS → WMS: план поставок (устарел)"
type: integration
status: deprecated
owner: demo-logistics
version: "1.0"
synthetic: true
reviewed_at: 2026-12-10
updated_at: 2026-12-10
tags: [логистика, интеграция]
summary: "Интеграция TMS → WMS: план поставок (устарел) (INT-TMS-WMS)."
entities:
  - key: INT-TMS-WMS
    kind: integration
    name: "TMS → WMS: план поставок (устарел)"
entity_relations:
  - subject: INT-TMS-WMS
    predicate: reads_from
    object: SYS-TMS
  - subject: INT-TMS-WMS
    predicate: writes_to
    object: SYS-WMS
---

# TMS → WMS: план поставок (устарел)

> Синтетический документ корпуса M14.1: вымышленный контур складской логистики, не системы банка.

## Назначение

Раньше план поставок передавался из транспортной системы на склад. Поток выведен из эксплуатации.
