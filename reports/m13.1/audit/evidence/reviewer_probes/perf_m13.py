import sys, time
import app
from app.orchestration.claims import claims_of
print(app.__file__)
for kb in (64, 128, 256):
    n = kb * 1000 // 13
    s = "вместо " * n + "SYN-A обновляется ежечасно"
    t = time.perf_counter(); c = claims_of(s); print(f"claims_of sentence={len(s.encode())//1000} KB: {time.perf_counter()-t:.2f}s claims={len(c)}"); sys.stdout.flush()
# realistic-ish: prose with frequent relation words, one ID per 2 KB
para = ("Согласно регламенту витрина обновляется, см. описание, как и в прошлом релизе данные заменены " * 22 + "SYN-A ежечасно ")
s = para * (256_000 // len(para.encode()))
t = time.perf_counter(); c = claims_of(s); print(f"claims_of mixed prose {len(s.encode())//1000} KB, one ID per ~2 KB: {time.perf_counter()-t:.2f}s claims={len(c)}")
