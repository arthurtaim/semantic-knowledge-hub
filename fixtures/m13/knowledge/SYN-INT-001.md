---
id: SYN-INT-001
title: Поток SYN-SOURCE в каталог SYN-CAT
type: integration
status: approved
owner: synthetic-team
tags: [m13, synthetic]
importance: t2
reviewed_at: 2026-12-01
synthetic: true
---

## Описание
Интеграция SYN-INT-001 передаёт объект SYN-DATASET в SYN-CAT.

## Частота
Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.

## Ограничения
При недоступности SYN-CAT загрузка откладывается. Максимальное время восстановления в этом документе не определено.

## См. также
[[SYN-DEC-001]] и [[SYN-MAP-001]].
