import json, sys
import app
from app.orchestration.claims import claims_of
S = [
 "Вместо этого SYN-A обновляется ежечасно.",
 "Взамен этого SYN-A обновляется ежечасно.",
 "Вместо прежней схемы SYN-A обновляется ежечасно.",
 "В отличие от других SYN-A обновляется ежечасно.",
 "В отличие от прошлого года SYN-A обновляется ежечасно.",
 "Unlike others SYN-A is refreshed hourly.",
 "Instead of that SYN-A is refreshed hourly.",
 "Rather than weekly SYN-A is refreshed hourly.",
 "Противоречий нет: SYN-A обновляется ежечасно.",
 "Без противоречий SYN-A обновляется ежечасно.",
 "Без расхождений с планом SYN-A обновляется ежечасно.",
 "Отличается от прошлой версии: SYN-A обновляется ежечасно.",
 "См.: SYN-A обновляется ежечасно.",
 "See also: SYN-A is refreshed hourly.",
 "Согласно регламенту: SYN-A обновляется ежечасно.",
 "По данным мониторинга: SYN-A обновляется ежечасно.",
 "Смотрите также: SYN-A обновляется ежечасно.",
 "Смотрите также — SYN-A обновляется ежечасно.",
 "Как и в прошлом году SYN-A обновляется ежечасно.",
 "Ссылка на SYN-A обновляется ежечасно.",
 "Заменяет ручную выгрузку: SYN-A обновляется ежечасно.",
]
for s in S:
    print(json.dumps({"s": s, "out": sorted((c.subject or "", c.value) for c in claims_of(s))}, ensure_ascii=False))
