import sys, time
import app
from app.domain import attribution as A
from app.services import quality_review as q
from app.adapters.knowledge.records import build_record
print(app.__file__)
def t(label, fn):
    s = time.perf_counter(); r = fn(); print(f"{label:55s} {time.perf_counter()-s:8.2f}s  -> {r}"); sys.stdout.flush()
for nbytes in (32_000, 64_000, 128_000):
    n = nbytes // 13  # "вместо " = 13 UTF-8 bytes
    text = "вместо " * n + "SYN-A ежечасно"
    names = [(m.start(), m.end()) for m in q._KEY_RE.finditer(text)]
    t(f"governed(): {n} x 'вместо' then one ID ({len(text.encode())//1000} KB)", lambda: len(A.governed(text, names)))
