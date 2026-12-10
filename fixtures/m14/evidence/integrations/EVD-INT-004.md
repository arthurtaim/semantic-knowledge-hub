---
id: EVD-INT-004
title: "Обмен данными с личным кабинетом абонента"
type: integration
status: approved
owner: demo-billing
version: "1.1"
synthetic: true
reviewed_at: 2026-11-12
updated_at: 2026-11-12
tags: [расчёты, интеграция, личный-кабинет, показания]
aliases: ["personal account exchange", "обмен с ЛК"]
summary: "Два потока: INT-BILL-LK (начисления и долг в личный кабинет, ежедневно в 07:00) и INT-LK-MRH (показания абонента из личного кабинета в сбор показаний, каждые 15 минут)."
relations:
  depends_on: [EVD-INT-005]
entities:
  - key: INT-BILL-LK
    kind: integration
    name: "Начисления и долг в личный кабинет"
  - key: INT-LK-MRH
    kind: integration
    name: "Показания из личного кабинета"
entity_relations:
  - subject: SYS-BILLCORE
    predicate: exposes
    object: INT-BILL-LK
  - subject: INT-BILL-LK
    predicate: reads_from
    object: DS-CHARGES
  - subject: INT-BILL-LK
    predicate: reads_from
    object: DS-DEBT
  - subject: INT-BILL-LK
    predicate: writes_to
    object: SYS-LK
  - subject: INT-LK-MRH
    predicate: reads_from
    object: SYS-LK
  - subject: INT-LK-MRH
    predicate: writes_to
    object: SYS-MRH
---

# Обмен данными с личным кабинетом абонента

> Синтетический документ корпуса M14.1 (evidence): вымышленный расчётный контур коммунальных услуг, не системы банка.

## Назначение

Личный кабинет абонента и расчётный контур обмениваются данными в обе стороны двумя отдельными потоками.

## Поток в личный кабинет (INT-BILL-LK)

Ежедневно в 07:00 поток читает наборы «Начисления» (`DS-CHARGES`) и «Задолженность» (`DS-DEBT`) и записывает в личный кабинет (`SYS-LK`) суммы начислений и долга по каждому лицевому счёту. Интерфейс потока предоставляет расчётное ядро.

## Поток из личного кабинета (INT-LK-MRH)

Каждые 15 минут поток забирает показания, которые абонент ввёл в личном кабинете, и передаёт их в сбор показаний (`SYS-MRH`). В расчётное ядро личный кабинет показания напрямую не передаёт: они попадают туда только через сбор показаний и поток [[EVD-INT-001]].

## Правила

Если абонент передал показание в личном кабинете после 23-го числа, оно учитывается в расчёте следующего месяца.

## Связанные документы

Сумму долга поток в личный кабинет берёт из результата сверки платежей [[EVD-INT-005]] (`depends_on`).
