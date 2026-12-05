# 01. Объект аудита, SHA и среда

**Дата:** 4 декабря 2026 года.
**Аудитор:** независимая сессия. Код M12 не писала. Отчёты разработчика прочитаны только на проходе D, после собственных проверок.
**Репозиторий:** `arthurtaim/semantic-knowledge-hub`.

## 1. Состояние PR (проверено GET-запросами к GitHub API, 2026-12-04 ~14:28 UTC)

| PR | Фаза | База | Голова | Состояние | Совпадает с картой комплекта |
|---|---|---|---|---|---|
| #20 | G0 | `main` | `c68725ae5dd726ffc5a2cbe5ed7a7ff371a29d4d` | open, Draft, не слит | да |
| #21 | G1 | `feature/m12-g0-baseline` | `1449204a3c131c8b6094647eb1fe3f90120654d5` | open, Draft | да |
| #22 | G2 | `feature/m12-g1-freshness` | `763ff2fed9c080e3251c3813170ec05ffb580bac` | open, Draft | да |
| #23 | G3 | `feature/m12-g2-impact` | `ab2147b4b87da311734b519633711ff1beef2cdd` | open, Draft | да |
| #24 | G5 | `feature/m12-g3-doc-reviewer` | `f90c8e793faf4fd0c388d64d50cfdf29ed66a95e` | open, Draft | да |
| #25 | G4 | `feature/m12-g5-decision-history` | `af0da2fc4c5e734e2889699923d406526769b0df` | open, Draft | да |

`main` = `ad390bec18077aa6f9c67064ba7a66895ec0c061` (merge PR #19), совпадает с `origin/main`.
Локальные ветки совпадают с `origin`, `refs/pull/20..25/head` совпадают с головами веток.

**Аудитируемая вершина:** `af0da2fc4c5e734e2889699923d406526769b0df`.

## 2. Линейность стопки и симуляция merge (A-G0-01)

- Цепочка предков подтверждена `git merge-base --is-ancestor` на каждой паре: `ad390be ≤ c68725a ≤ 1449204 ≤ 763ff2f ≤ ab2147b ≤ f90c8e7 ≤ af0da2f`.

| Шаг | Коммитов | Из них merge | Файлов |
|---|---|---|---|
| main → G0 | 2 | 0 | 21 |
| G0 → G1 | 8 | 0 | 51 |
| G1 → G2 | 10 | 0 | 29 |
| G2 → G3 | 8 | 0 | 37 |
| G3 → G5 | 14 | 1 | 28 |
| G5 → G4 | 21 | 4 | 49 |

- Merge-коммиты в G5/G4 — это интеграция параллельной разработки (описано в ADR §4).
- **Симуляция** в отдельном клоне `~/skh-m12-independent-audit/merge-sim`: от `main` подряд `git merge --no-ff` G0, G1, G2, G3, G5, G4.
  - Конфликтов нет.
  - После каждого шага дерево совпадает с деревом ветки фазы (`e791d7f`, `2a30525`, `69f48d3`, `165b49d`, `b049934`, `6ef834b`).
  - Финальное дерево совпадает с деревом `af0da2f`.
  - **A-G0-01: PASS.**

## 3. Изменения после заявленного протестированного SHA (A-G0-02)

- `cd7320308f1df69784bc0fb8cca8b2b1f0eebccb` — предок `af0da2f`.
- `cd73203..af0da2f` — 3 коммита: `f90c8e7` (отчёт G5), `1c6f7ad` (отчёт G4), `af0da2f` (merge G5 в G4).
- Изменены только `reports/m12/g4-tables/REPORT.md` и `reports/m12/g5-decisions/REPORT.md` (+40/−2).
- Кода после `cd73203` нет. Все проверки этого аудита выполнены непосредственно на `af0da2f`, а не на `cd73203`.
- **A-G0-02: PASS.**

## 4. Объём M12

- `ad390be..af0da2f`: 150 файлов, +19 073 / −183.
- Из них код и тесты: 86 файлов, +15 653 / −169.
- Зависимости (`frontend/package.json`, `backend/pyproject.toml`) не менялись.
- `backend/extensions/` (M11) не менялся.

## 5. Среда аудита (вне checkout пользователя)

| Путь | Что это |
|---|---|
| `~/skh-m12-independent-audit/input/` | архив комплекта: SHA-256 `f79b2eaa…d473`. Обе копии в Downloads идентичны и совпадают с неотслеживаемой папкой `SKH_M12_Independent_Auditor_Pack/` в репозитории. |
| `~/skh-m12-independent-audit/merge-sim` | собственный `git clone --no-local`. Worktree `tip` (af0da2f), `phase-main` (ad390be), `phase-g0`…`phase-g5`. |
| `~/skh-m12-independent-audit/e2e-on` | одноразовая APFS-копия `tip` для E2E разработчика и офлайн-стека. Код не изменён. |
| `~/skh-m12-independent-audit/e2e-off` | одноразовая копия. Изменено только `frontend/e2e/gitlab-stack.sh`: `STRUCTURED_TABLES_ENABLED=true` → `false` (diff в `evidence/g412_infra_change.diff`). Добавлены 4 собственных спека аудитора. `backend/` и `frontend/src` не изменены (`git diff --quiet` подтверждён). |

- **Python:** общий venv владельца (`.venv` → основной репозиторий), подключён через symlink. Импорт `app` проверен: `app.__file__` указывает в проверяемое дерево. Пакет `skh_tracker_sync` импортируется из основного репозитория, он в M12 не менялся.
- **Node:** `node_modules` клонирован `cp -cR`, без symlink.
- **Playwright:** chromium-1208, порты loopback 8929–8931, 8011, 5175, 8111, 5191. Все были свободны до запуска и освобождены после.

## 6. Ограничения среды

- Реальные GitLab, Confluence, Hetzner-стенд, живая модель и банковские данные **не использовались** (`LIVE_NOT_VERIFIED`).
- `make core-only-check` (отдельный venv с установкой пакетов) **не запускался** (`NOT_RUN`): нужна установка зависимостей. M12 не меняет `backend/extensions` и зависимости, тесты M11 вошли в `make check`.
