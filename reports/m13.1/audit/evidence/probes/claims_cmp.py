from app.orchestration.claims import claims_of
S = ["SYN-A обновляется ежечасно.",
     "По данным мониторинга SYN-A обновляется ежечасно.",
     "После замены источника SYN-A обновляется ежедневно.",
     "Заменённый набор SYN-A обновляется ежедневно.",
     "The replacement feed SYN-A is refreshed hourly.",
     "SYN-A обновляется каждый час вместо SYN-B."]
for s in S:
    print(f"{s!r:60} -> {[(c.subject, c.value) if hasattr(c,'subject') else c for c in claims_of(s)]}")
