# Демонстрационный структурированный блок таблицы

Синтетический пример формата `skh-table/1` (M12-G4, `docs/ADR_M12_STRUCTURED_TABLES.md`). SKH показывает и редактирует такой блок как таблицу при `STRUCTURED_TABLES_ENABLED=true`; при выключенном флаге — как блок кода. Исходный markdown хранится в GitLab, и GitLab покажет JSON как код.

```skh-table
{"schema":"skh-table/1","rows":3,"columns":3,"cells":[{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Параметр"},{"id":"h2","r":0,"c":2,"rowspan":1,"colspan":1,"header":true,"text":"Значение"},{"id":"a","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Модуль A"},{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота"},{"id":"c","r":1,"c":2,"rowspan":1,"colspan":1,"text":"Ежедневно"},{"id":"d","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Идентификатор"},{"id":"e","r":2,"c":2,"rowspan":1,"colspan":1,"text":"process_id"}]}
```
