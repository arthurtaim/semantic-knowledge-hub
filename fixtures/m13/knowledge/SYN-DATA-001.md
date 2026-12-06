---
id: SYN-DATA-001
title: Паспорт набора SYN-DATASET
type: dataset
status: approved
owner: synthetic-team
tags: [m13, synthetic]
importance: t2
reviewed_at: 2026-12-01
synthetic: true
---

## Определение
SYN-DATASET — вымышленный набор записей, используемый в тестах.

## Атрибуты
| Атрибут | Значение |
| --- | --- |
| item_id | Идентификатор записи |
| source_code | Код источника |
| payload_text | Текстовое значение |

## Правило отсутствующих значений
Требует уточнения: обработка NULL для payload_text не определена в текущем паспорте.

## Связи
[[SYN-MAP-001]]
