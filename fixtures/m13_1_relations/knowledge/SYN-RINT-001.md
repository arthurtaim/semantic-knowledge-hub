---
id: SYN-RINT-001
title: Поток записей REL-A в набор REL
type: integration
status: approved
owner: synthetic-team
tags: [m13-1, synthetic, relations]
reviewed_at: 2026-12-07
synthetic: true
related_ids: [SYN-RADR-001]
relations:
  consumes: [SYN-RSRC-001]
  produces: [SYN-RDS-001]
  depends_on: [SYN-RSTD-001]
---

## Назначение
Поток SYN-RINT-001 читает записи источника SYN-RSRC-001 и записывает их в набор SYN-RDS-001.

## Чего здесь нет
Поток не зависит от SYN-RSRC-002. Если SYN-RSRC-001 недоступен, поток может читать SYN-RSRC-002, но такая связь не объявлена. Поток загружает данные из SYN-RSRC-001 вместо SYN-RSRC-002.

## Ссылки
Поток зависит от словаря [[SYN-RGLO-001]] только как от справки: это ссылка, а не объявленная зависимость.
