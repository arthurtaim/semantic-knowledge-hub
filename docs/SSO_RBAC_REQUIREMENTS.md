---
type: requirements
status: current
milestones: [M4]
components: [security]
tags: [sso, rbac]
---

# Требования к будущим SSO и RBAC

Сейчас реализованы только **точки применения** авторизации (`backend/app/authz.py`). Аутентификации
нет. Единственная рабочая политика — `LocalDemoPolicy`: один оператор на loopback.

## 1. Где принимается решение

Каждый маршрут `/api/*`, кроме `/api/health`, объявляет действие через `Depends(require(Action.X))`.
Тест `tests/test_authz.py` проверяет:
- у каждого маршрута ровно одно действие;
- действия на запись именно те, что указаны в таблице ниже (явная таблица в тесте пока охватывает маршруты
  M4.5; маршруты авторинга и публикации M4.6/M5 проверяются общими проверками «ровно одно действие» и
  `DenyAllPolicy`);
- `DenyAllPolicy` отказывает (403) на всех маршрутах;
- доступ к корпоративным источникам требует отдельного права, даже внутри поиска и ассистента.

| Action | Маршруты | Что должна проверять политика |
|---|---|---|
| `read_knowledge` | `GET /api/documents*` (включая `/publication`), `/api/knowledge/*`, `/api/search` (team), `GET /api/drafts*`, `GET /api/authoring/templates`, `GET /api/publications/jobs*` | право читать документы. После PB-03 — **по каждому документу**: результаты, поиск, цитаты, предложения, источники AI-черновика и задания публикации фильтруются по ACL GitLab пользователя (сейчас список заданий публикации не фильтруется по документам) |
| `read_corporate` | `GET /api/corporate/pages/*`, а также `search`/`ask` с `corporate` | Confluence ACL пользователя; при сервисном токене — недостижимо (PB-04) |
| `ask_assistant` | `POST /api/assistant/ask` | право пользоваться ассистентом; доказательства — только из документов, разрешённых по `read_knowledge` и `read_corporate` |
| `view_system` | `/api/session`, `/api/integrations/status`, `/api/index/status` | без чувствительных данных; детали интеграций — администраторам |
| `create_proposal` | `POST /api/drafts`, `POST /api/drafts/suggest`, `PUT`/`DELETE /api/drafts/{id}`, `POST /api/authoring/check`, `POST /api/authoring/ai-draft`, `POST /api/authoring/drafts` | роль «редактор» для раздела документа (для нового документа — для раздела его типа); править и удалять черновик — автор |
| `assess_actuality` | `PUT /api/documents/{id}/actuality` | оценка актуальности документа (`docs/DOCUMENT_ACTUALITY.md`): роль «аналитик» для раздела документа; читать оценку и историю — `read_knowledge` |
| `review_proposal` | `mark-ready`, `reject` | автор или редактор раздела; отклонение чужого — только владелец раздела |
| `submit_proposal` | `submit`, `open-mr`, `refresh-status` | право создавать ветки и MR в проекте знаний. Ветка и MR создаются **от имени пользователя** (или с атрибуцией), а не сервисной учётной записью |
| `sync_knowledge` | `POST /api/index/sync` | администратор или сервис |
| `prepare_publication` | `POST /api/documents/{id}/publication/prepare`, `POST /api/publications/jobs/{id}/dry-run`, `…/reconcile` | право готовить публикацию документа; в Confluence — только чтение |
| `publish_confluence` | `POST /api/publications/jobs/{id}/publish`, `…/acknowledge-manual-edit` | роль «публикатор» для целевого пространства; запись выполняется учётной записью публикации — нужна атрибуция пользователя в журнале событий (PB-18) |
| `view_templates` | `GET /api/templates*`, `GET /api/templates/{id}/studio*`, `POST /api/templates/studio/validate`, `GET /api/templates/studio/options` | читать каталог шаблонов, версии, черновики студии и проверки |
| `create_template` | `POST /api/templates/studio`; вместе с `create_proposal` — `POST /api/ai/proposals` с `kind: draft_template` | создавать новые шаблоны (черновик), в том числе из предложения ИИ |
| `edit_template` | `PUT`/`DELETE /api/templates/{id}/studio/draft`, `POST …/acknowledge-shipped` | менять черновик шаблона; на корпоративном стенде — владелец шаблона или методолог |
| `activate_template` | `POST /api/templates/{id}/studio/activate` | делать черновик или версию действующей — отдельная роль, чтобы правка и выпуск шаблона были разными шагами |
| `view_projects`, `view_tasks` | M6: `GET /api/projects*`, `GET /api/tasks*` (кроме activity), `GET /api/work/*`, Гант | глобальный допуск; дальше проектный gate (`docs/WORK_MANAGEMENT.md` §4): участник проекта (`ProjectMember`) или единственный локальный оператор; не участник — `404` без утечки названий и счётчиков |
| `manage_project`, `create_task`, `edit_task`, `schedule_task` | M6: создание/изменение проектов, задач, архив, зависимости, предпросмотр и применение расписания | роль проекта admin (`manage_project`) / member (остальные). При публичной экспозиции (`WORK_PUBLIC_EXPOSURE`, `X-SKH-Exposure`) запрещены всегда |
| `view_work_audit` | M6: `GET …/activity` | member/admin проекта; не публикуется по общей ссылке |
| `propose_work`, `apply_work_proposal` | M6 шаг 5: AI-предложения задач и их явное принятие | member/admin; модель сама ничего не пишет |

## 2. Аутентификация (SSO)
- Корпоративный IdP по OIDC или SAML, терминируемый на reverse proxy или в приложении. Решение за ИБ.
- Идентичность пользователя: стабильный ID, отображаемое имя, группы. Заголовки от прокси принимаются только
  с доверенного адреса и с подписью или mTLS.
- Сессии: короткоживущие, `Secure`, `HttpOnly`, `SameSite=Strict`, выход и отзыв. Сохраняется CSRF-защита
  (`X-SKH-Client` + проверка `Origin`).
- Отказ IdP → отказ в доступе (fail closed). Анонимного или «гостевого» режима нет.

## 3. Модель ролей (предложение для согласования)

| Роль | Права |
|---|---|
| Читатель | `read_knowledge`, `ask_assistant`, `view_system` (без деталей), `view_templates` |
| Читатель корпоративных источников | + `read_corporate` (при наличии пользовательского ACL Confluence) |
| Редактор раздела | + `create_proposal`, `review_proposal` для своих разделов |
| Аналитик | + `assess_actuality` для своих разделов (оценка без MR) |
| Публикатор | + `submit_proposal`, `prepare_publication`, `publish_confluence` |
| Администратор | + `sync_knowledge`, детали интеграций |
| Методолог шаблонов | + `create_template`, `edit_template` (просмотр `view_templates` есть у читателя) |
| Владелец шаблонов | + `activate_template` |
| Участник проекта M6 (viewer / member / admin) | проектные роли `ProjectMember` поверх глобальных `view_projects`…`apply_work_proposal`; проверяются на каждом запросе только при настоящей серверной идентичности (режим `membership`) |

Права на разделы берутся из GitLab: CODEOWNERS или участники проекта. Приложение не должно стать вторым,
расходящимся источником прав.

## 4. Данные и индекс
- Общий поисковый индекс, построенный сервисной учётной записью, нельзя показывать пользователям с разными
  правами. Возможные варианты: фильтрация результатов по ACL на запрос, отдельные индексы по группам
  доступа, проверка права на каждый документ перед выдачей. Вариант выбирается вместе с ИБ.
- Цитаты и выдержки в ответах ассистента — тоже данные: их фильтрация обязательна до передачи модели.
- Предложения содержат текст документа и видны только тем, кто может читать документ.

## 5. Аудит (минимум)
Вход и выход, отказ в доступе (403), чтение документа и страницы Confluence, вопрос ассистенту
(без текста — по решению ИБ), создание, сохранение, удаление, отклонение и отправка предложения, создание MR,
ручная синхронизация, подготовка и выполнение публикации, подтверждение ручной правки страницы. Хранение и
доставка — по требованиям ИБ (PB-07, PB-15).

## 6. Обязательные тесты при внедрении
- Каждое действие: разрешено нужной роли и запрещено остальным (матрица из раздела 3).
- Пользователь без доступа к документу не видит его в списке, поиске, цитатах, предложениях и через `/api/documents/{id}`.
- Отзыв прав в GitLab или Confluence действует не позже TTL кэша.
- Подделка заголовков идентичности напрямую (в обход прокси) отклоняется.
