---
id: SEM-DATA-003
title: Демонстрационный набор данных DATASET-DEMO
type: dataset
status: approved
importance: t2
owner: demo-data-team
reviewed_at: 2026-09-10
tags: [demo, dataset, schema]
related_ids: [SEM-INT-002, SEM-RUN-004]
source_refs: []
summary: Структура синтетического набора данных и правила проверки.
synthetic: true
---

# Демонстрационный набор DATASET-DEMO

> СИНТЕТИЧЕСКИЙ ПРИМЕР.

## Атрибуты

| Атрибут | Обязательный | Описание |
|---|---|---|
| process_id | да | Логический идентификатор |
| loaded_at | да | Дата загрузки |

## Качество

При отсутствии process_id запись рассматривается как неполная. Процедура проверки приведена в [[SEM-RUN-004]].
