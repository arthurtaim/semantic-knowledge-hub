# 02. Ветки и интеграция

## Итоговая ветка

`feature/m8-m10-audit-remediation-integration` (рабочее дерево `/Users/arturtaim/GitHub/skh-m8-m10-integration`).

- **Состояние:** локальная, **не опубликована**; в `main` ничего не сливалось, на Hetzner ничего не развёртывалось.
- **Метод интеграции:** только merge-коммитами (`--no-ff`). Rebase, cherry-pick и force push не использовались, поэтому каждый коммит подагента сохранил свой SHA. Дубликатов коммитов нет.

```
main be76afd
 └ feature/m8-ai-knowledge-onboarding af9551f (PR #6)
    └ feature/m9-m10-entity-graph-discovery b86da94 (Draft PR #7) — ревизия аудита
       ├ fix/m8-m10-release-remediation-phase1 798f02b (фаза 1, другая сессия; ветка не изменялась)
       └ feature/gitlab-write-target-guard 8a63517 (Draft PR #8; W1, D1–D5)
            ↓ 576a483 merge (база всех подагентов)
feature/m8-m10-audit-remediation-integration
   576a483  merge GitLab → фаза 1
   ad47e66  merge rem/m-feature-gates   (мастер: DEF-53, 40c1e11)
   6993735  документы фазы 0
   f8147f4  merge rem/g-m8-ui           (G: DEF-10…13, 51-M8)
   99e35a0  merge rem/h-graph-ui        (H: DEF-20…24, 33, 34, 35, 52, 51-M9/M10)
   9c3467c  merge rem/e-security        (E: DEF-36, 42; DEF-06 путь имени файла)
   5f66414  merge rem/a-entity-graph    (A: DEF-01, 17, 18, 19, 43, O-01, O-12, 51-M9; ids/predicate)
   cbc9145  фикстура DEMO-SEM-009 (O-12)
   8898c8f  маскирование секретов в тексте для ассистента (DEF-06, путь ассистента)
   49e3fa6  документация API черновиков
   eb02747  merge rem/c-discovery-quality (C: DEF-26, 27, 28, 29, 32, 49, 50)
   dd7419b  merge rem/b-onboarding      (B: DEF-02…05, 07, 08, 09, 37, 38, 39, 40; бэкенд DEF-14/15)
   b5eaa1a  отчёт E: синтетический пример без шаблона секрета (гигиена репозитория)
   76413f2  DEF-53, часть 2 (гипотезы импорта подчиняются флагу M10)
   75e7cbf  DEF-06: секрет в имени файла
   3e47694  статус передачи GitLab
   e2df15f  merge rem/g-m8-ui, этап 2   (DEF-14, DEF-15, DEF-39 UI)
   e71dfd2  merge rem/d-m10-lifecycle   (D: DEF-16, 25, 30, 31, 44–48)
   ae76bc9  merge rem/h-graph-ui, этап 2 (UI для DEF-16, 20, 24, 30, 31, 34, 44, 45)
   b2d0761  DEF-52: карта держится в стороне от кнопок управления (мастер, проверка в браузере)
   4e5336c  e2e: уникальные черновики после DEF-12   ← итоговый SHA кода
   (+ коммит с отчётами 02–10)
```

## Ветки подагентов

Все ветки локальные. Рабочие деревья лежат в `/Users/arturtaim/skh-remediation-workspace/wt/<X>`.

| Ветка | Агент | Коммитов | Состояние |
|---|---|---|---|
| `rem/a-entity-graph` | A | 13 | влита |
| `rem/b-onboarding` | B | 10 | влита |
| `rem/c-discovery-quality` | C | 5 | влита |
| `rem/d-m10-lifecycle` | D | 13 | влита |
| `rem/e-security` | E | 3 | влита |
| `rem/g-m8-ui` | G | 5 + 6 (этап 2; ветка получила интеграцию merge-коммитом) | влита |
| `rem/h-graph-ui` | H | 12 + 9 (этап 2, так же) | влита |
| `rem/m-feature-gates` | мастер | 1 | влита |

## Конфликты при слиянии

- **Текстовые конфликты: 0.** Все слияния прошли автоматически. Пересечения в `app.css`, `config.py`, `.env.example`, `docs/DEVELOPMENT.md` и `proposals.py` пришлись на разные участки.
- **Смысловые связки, проверенные тестами после слияния:**
  - проверка цитат M9 (A) использует функции разбора предложений M10 (C);
  - статус записи (GitLab) работает вместе с видимостью черновиков по читателю (E);
  - гипотезы связей импорта (B) работают с флагами M10 (мастер).

## Публикация

Не выполнялась: задание требует отдельного разрешения владельца.

**Предлагаемый порядок** (без squash и rebase, иначе SHA стека изменятся и коммиты задвоятся):
1. Push `feature/m8-m10-audit-remediation-integration`.
2. Draft PR в `feature/m9-m10-entity-graph-discovery` (PR #7).
3. PR #8 (ветка GitLab) закрыть как вошедший в интеграционную ветку — его 6 коммитов уже внутри неё — или слить в #7 первым; разница только в оформлении.
4. Повторная независимая проверка — на вершине #7.
5. После слияния #6 в `main` перенаправить #7 на `main`.
