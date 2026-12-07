import time, sys
import app
from app.domain.attribution import governed, _JOIN_RE, clauses
from app.services.quality_review import _KEY_RE
print(app.__file__)
for n in (5000, 10000, 20000):
    text = "вместо SYN-A" + " " * n + "x SYN-B"
    names = [m.span() for m in _KEY_RE.finditer(text)]
    t = time.perf_counter(); r = governed(text, names); print(f"governed whitespace gap {n}: {time.perf_counter()-t:.2f}s {r}"); sys.stdout.flush()
for n in (5000, 10000, 20000):
    text = "SYN-A" + " " * n + "x"
    t = time.perf_counter(); r = clauses(text); print(f"clauses whitespace run {n}: {time.perf_counter()-t:.2f}s"); sys.stdout.flush()
