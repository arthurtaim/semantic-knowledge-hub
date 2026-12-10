---
id: EVD-INT-005
title: "Сверка платежей и расчёт задолженности"
type: integration
status: approved
owner: demo-billing
version: "1.0"
synthetic: true
reviewed_at: 2026-11-15
updated_at: 2026-11-15
tags: [расчёты, интеграция, сверка, задолженность]
aliases: ["payment reconciliation", "сверка платежей"]
summary: "INT-RECON-PAY (в переписке «Сверка»): ежедневно в 05:00 сопоставляет платежи с начислениями и записывает задолженность."
relations:
  depends_on: [EVD-INT-003]
entities:
  - key: INT-RECON-PAY
    kind: integration
    name: "Сверка платежей"
    aliases: ["Сверка"]
entity_relations:
  - subject: INT-RECON-PAY
    predicate: reads_from
    object: DS-PAYMENTS
  - subject: INT-RECON-PAY
    predicate: reads_from
    object: DS-CHARGES
  - subject: INT-RECON-PAY
    predicate: writes_to
    object: DS-DEBT
---

# Сверка платежей и расчёт задолженности

> Синтетический документ корпуса M14.1 (evidence): вымышленный расчётный контур коммунальных услуг, не системы банка.

## Назначение

В переписке группы платежей этот поток называют просто «Сверка». Ежедневно в 05:00 он сопоставляет набор «Платежи» (`DS-PAYMENTS`) с набором «Начисления» (`DS-CHARGES`) и записывает остаток долга по каждому лицевому счёту в набор «Задолженность» (`DS-DEBT`).

## Правила

1. Долг равен сумме начислений за вычетом суммы зачисленных платежей на дату сверки.
2. Платёж с неизвестным лицевым счётом не зачисляется и попадает в очередь невыясненных платежей `unmatched_payments`.
3. Невыясненные платежи в расчёт долга не входят.

## Связанные документы

Сверка зависит от потока зачисления платежей [[EVD-INT-003]] (`depends_on`).
