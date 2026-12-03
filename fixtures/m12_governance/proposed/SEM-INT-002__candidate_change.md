---
id: SEM-INT-002
title: Демонстрационная спецификация интеграции A → B
type: integration
status: approved
importance: t2
owner: demo-integration-team
reviewed_at: 2026-08-15
tags: [demo, integration, metadata]
related_ids: [SEM-DATA-003]
source_refs: []
summary: Синтетический контракт передачи метаданных.
synthetic: true
---

# Демонстрационная интеграция A → B

> СИНТЕТИЧЕСКИЙ ПРИМЕР, ТОЛЬКО ПРЕДЛОЖЕННАЯ РЕВИЗИЯ; НЕ УТВЕРЖДЕНА.

## Общее описание

Модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.

## Поля

| Поле | Тип | Значение |
|---|---|---|
| process_id | string | Идентификатор записи |
| loaded_at | datetime | Время обработки |

## Обработка ошибок

Если запись не содержит process_id, модуль B помещает запись в тестовую очередь контроля.

## Связи

См. [[SEM-DATA-003|описание набора данных]].
