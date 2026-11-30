# 08. Матрица тестов: база → итог

- **База:** `576a483` — фаза 1 + GitLab.
- **Итог:** `4e5336c`; бэкенд не менялся с `e71dfd2`.
- **Журналы:** `~/skh-remediation-workspace/logs/`, вне репозитория.

| Проверка | Команда | База `576a483` | Итог |
|---|---|---|---|
| Линтеры и типы | `make check` (ruff, format, mypy strict, tsc, eslint) | чисто (178 файлов) | **чисто (182 файла)** |
| pytest | `make check` | 1829 passed, 6 skipped | **2051 passed, 6 skipped** (`4e5336c`) |
| vitest | `make check` | 777 passed, 1 failed (`workBoardWindow`, таймаут под нагрузкой; отдельно 7/7) | **847 passed** (`4e5336c`) |
| knowledge-eval | `make knowledge-eval` | 210/216, R@1 0,9487, R@5 0,9744, MRR 0,9647, утечек 0 | **то же до знака** (`e71dfd2`): те же 6 известных провалов |
| discovery-eval | `make discovery-eval` | holdout2 0,9231³; all 0,9649 / 0,873 / 0,9167; двойник 0/70, 0/9, 0/63, 56/63 | **без изменений** |
| work-eval | `make work-eval` | 17/17 (фаза 1) | **17/17** |
| mock-kb-validate | `make mock-kb-validate` | OK | **OK** (после правки DEMO-SEM-009) |
| Gold аудита, rules | `audit_tests/m10/gold_eval.py` (зеркало) | holdout 0,846 / 0,880 / 0,863; all 0,857 / 0,700 / 0,771 | **holdout 0,920 / 0,920 / 0,920; all 0,936 / 0,733 / 0,822** |
| Пробы `m8` (172) | `run_audit_tests.sh audit_tests/m8` | 2 failed (DEF-37, DEF-07) | **171 passed, 1 failed** — проба с архивом 203:1, теперь отклоняется по DEF-07 (`05`) |
| Пробы `m9` (44) | `… audit_tests/m9` | 2 failed (DEF-17, DEF-18) | **39 passed, 5 failed** — 4 пробы закрепляли дефект (O-01 ×2, DEF-19, DEF-43); Gate A с цитатой через два предложения отклоняется по O-12, есть адаптированная копия `test_gate_a_*` (`03`) |
| Пробы `m10` (42) | `… audit_tests/m10` | 21 passed, 7 strict-XPASS, 14 xfail | **20 passed, 21 strict-XPASS, 0 xfail, 1 failed** — отклонение без причины противоречит DEF-44 (`04`) |
| ACL in-process (10) | `… e2e/test_e2e08_acl_inprocess.py` | 9 / 1 | **9 / 1** — ссылка на черновик теперь 404 без утечек; остался собственный черновик гостя с ID скрытого документа (вопрос политики, `05`) |
| Живые сценарии аудита E2E-01…12 | `audit_tests/e2e/run_all.sh` (зеркало) | у аудита: 7 PASS, 5 PARTIAL | **12 PASS, E2E-06 12/13** — проверка закрепляла старое ограничение, `03` |
| Браузерные пробы аудита | `audit_tests/ui` (Playwright, стенды аудитора) | 12 дефектов UI воспроизводились | **11 из 12 не воспроизводятся**; UI-09 — критерий пробы устарел (`06`) |
| Playwright проекта | `npx playwright test --project=desktop,mobile,gitlab-mock,gitlab-mock-mobile` | — | **103 passed, 9 skipped, 0 failed** (`4e5336c`, свежий стенд) |
| Настоящий GitLab, 17 сценариев | драйвер `local-mac/artifacts/scripts/e2e.py` | 17/17 на `8a63517` (Mac и Hetzner) | **BLOCKED_EXTERNAL_DEPENDENCY** (`07`) |
| Неизменность папки аудита | манифест SHA256 (4729 файлов) | — | **побайтно совпадает** |

**Не запускалось:**
- сценарные проекты Playwright (`scripted`, нужен `E2E_SCRIPTED_URL`);
- живая модель — нужно разрешение;
- 17 сценариев на настоящем GitLab для кандидата — нужна передача и разрешение;
- нагрузка больше 1000 документов.

**Порядок запуска проб, найденный по ходу.** Ошибки окружения в моих первых запусках:
- стенд `entities` вместо `ent`;
- `RUN` по умолчанию «x» с маленькой буквой;
- `defects_repro` раньше `m10_review`;
- пустой `scratch/e2e`.

Все исправлены так, как запускал аудитор; приложение не менялось. Скрипт `make_replay.sh` теперь сам копирует `scratch/e2e/*.sh` и `gold_frozen.txt`.
