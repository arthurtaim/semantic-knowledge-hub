"""P1: what is a 'claim' in M14 — run claims_of / analyse on crafted synthetic RU/EN inputs.
Run: cd <worktree>/backend && PYTHONPATH=. ../.venv/bin/python <this file>"""
import app
from app.orchestration.claims import claims_of, analyse
from app.domain.workflow import EvidenceItem

print("app from:", app.__file__)

def q(eid, doc, text, status="approved"):
    return EvidenceItem(id=eid, kind="verified_fact" if status == "approved" else "unapproved_quote",
                        step_id="s1", statement=text, document_id=doc, status=status, revision=f"r-{doc}", quote=text)

SENTENCES = [
    # non-frequency natural-language claims: no claim at all
    "SYN-FEED читает данные из SYN-CRM.",
    "SYN-FEED хранит данные 5 лет.",
    "SYN-FEED retains data for 30 days.",
    "Владелец SYN-FEED — команда SYN-TEAM-A.",
    "SYN-FEED передаёт данные в SYN-DWH без повторной попытки.",
    # frequency: the only predicate
    "SYN-FEED обновляется ежедневно.",
    # temporal / planned / historical frequency statements
    "До 2024 года SYN-FEED обновлялся ежедневно.",
    "С 2027 года SYN-FEED будет обновляться ежечасно.",
    "SYN-FEED обновлялся еженедельно до миграции в 2023 году.",
    "Since 2025 SYN-FEED is updated hourly; before that it was updated daily.",
    # reported/rejected proposal
    "В проекте предлагалось обновлять SYN-FEED ежечасно, но предложение отклонено.",
    "Утверждение, что SYN-FEED обновляется ежечасно, отклонено архитектурным комитетом.",
    # restricted scope
    "В тестовой среде SYN-FEED обновляется ежечасно.",
    # negation forms
    "SYN-FEED is not updated daily.",
    "SYN-FEED больше не обновляется ежедневно.",
    "Неверно, что SYN-FEED не обновляется ежедневно.",
    "SYN-FEED отменил ежедневную загрузку.",
    # Russian business term without identifier
    "Витрина клиентов обновляется ежедневно.",
]
for s in SENTENCES:
    print(repr(s), "->", [(c.subject, c.predicate, c.value, "neg" if c.negated else "", "cond" if c.conditional else "", c.candidates) for c in claims_of(s)])

print("\n=== analyse: prose contradictions (non-frequency) ===")
items = [q("E1", "SYN-A", "SYN-FEED передаёт данные в SYN-DWH с повторной попыткой при сбое."),
         q("E2", "SYN-B", "SYN-FEED передаёт данные в SYN-DWH без повторной попытки.")]
c, k, inf = analyse(items, negation_conflicts=True); print("retry vs no-retry: claims", len(c), "conflicts", k)
items = [q("E1", "SYN-A", "SYN-FEED хранит данные 5 лет."), q("E2", "SYN-B", "SYN-FEED хранит данные 3 года.")]
c, k, inf = analyse(items, negation_conflicts=True); print("retention 5y vs 3y: claims", len(c), "conflicts", k)
items = [q("E1", "SYN-A", "SYN-FEED is the system of record for clients."), q("E2", "SYN-B", "SYN-FEED is not the system of record for clients.")]
c, k, inf = analyse(items, negation_conflicts=True); print("EN P vs not-P (non-frequency): claims", len(c), "conflicts", k)

print("\n=== analyse: temporal context ignored -> false 'real' conflict ===")
items = [q("E1", "SYN-A", "До 2024 года SYN-FEED обновлялся ежедневно."), q("E2", "SYN-B", "SYN-FEED обновляется ежечасно.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
print("\n=== analyse: planned future vs current -> 'real' conflict? ===")
items = [q("E1", "SYN-A", "С 2027 года SYN-FEED будет обновляться ежечасно."), q("E2", "SYN-B", "SYN-FEED обновляется ежедневно.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
print("\n=== analyse: rejected proposal vs current ===")
items = [q("E1", "SYN-A", "Утверждение, что SYN-FEED обновляется ежечасно, отклонено архитектурным комитетом."), q("E2", "SYN-B", "SYN-FEED обновляется ежедневно.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
print("\n=== analyse: test-environment scope vs production ===")
items = [q("E1", "SYN-A", "В тестовой среде SYN-FEED обновляется ежечасно."), q("E2", "SYN-B", "SYN-FEED обновляется ежедневно.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
print("\n=== T20 EN negation (frequency) ===")
items = [q("E1", "SYN-A", "SYN-FEED is updated daily."), q("E2", "SYN-B", "SYN-FEED is not updated daily.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
print("\n=== T20: 'больше не' (temporal cessation) vs old statement -> real conflict ===")
items = [q("E1", "SYN-A", "SYN-FEED обновляется ежедневно."), q("E2", "SYN-B", "С 2025 года SYN-FEED больше не обновляется ежедневно.")]
c, k, inf = analyse(items, negation_conflicts=True)
for x in k: print(" ", x.classification, "|", x.explanation)
