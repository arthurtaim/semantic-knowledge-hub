---
id: SYN-RTEN-001
title: Потоки REL для проверки обнаружения связей
type: guide
status: approved
owner: synthetic-team
tags: [m13-1, synthetic, relations]
reviewed_at: 2026-12-07
synthetic: true
entities:
  - key: DATASET-RELP-DEMO
    kind: dataset
    name: Витрина REL
  - key: DATASET-RELQ-DEMO
    kind: dataset
    name: Витрина REL
---

## Потоки

Интеграция INT-RELA-DEMO пишет в датасет DATASET-RELA-DEMO вместо DATASET-RELB-DEMO.

Интеграция INT-RELC-DEMO пишет в датасет DATASET-RELC-DEMO и тем самым противоречит описанию SYS-RELD-DEMO.

Согласно SYS-RELE-DEMO, интеграция INT-RELE-DEMO пишет в датасет DATASET-RELE-DEMO.

Integration INT-RELF-DEMO writes into dataset DATASET-RELF-DEMO instead of DATASET-RELG-DEMO.

Integration INT-RELH-DEMO may write into dataset DATASET-RELH-DEMO, while INT-RELI-DEMO writes into dataset DATASET-RELI-DEMO.

Интеграция INT-RELJ-DEMO не пишет в датасет DATASET-RELJ-DEMO.

Если окно обслуживания открыто, интеграция INT-RELK-DEMO пишет в датасет DATASET-RELK-DEMO.

Интеграция INT-RELM-DEMO читает данные из датасета DATASET-RELM-DEMO.

Интеграция INT-RELP-DEMO пишет в Витрина REL.
