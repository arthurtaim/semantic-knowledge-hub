import sys, time, asyncio, hashlib, resource
import app
from app.domain.schema import parse_document
from app.domain.markdown import render_html
from app.services.offload import off_loop
print(app.__file__)
FM = "---\nid: SYN-X-001\ntitle: T\ntype: process\nstatus: draft\nowner: team\ntags: [a]\n---\n# H\n\n"
N = 480_000
cases = {
  "brackets": "[" * N,
  "quotes": ">" * N,
  "lists": "".join("  " * i + "- x\n" for i in range(2000)),
  "emph": "*a " * (N // 3),
  "wikiopen": "[[" * (N // 2),
  "backticks": "`" * N,
  "nested_bq_lines": "".join(">" * i + " x\n" for i in range(1, 900)),
}
def digest(fn, *a, **k):
    t = time.perf_counter()
    try:
        r = fn(*a, **k)
        res = hashlib.sha1(repr((getattr(r, "issues", None), getattr(r, "markdown", None) and r.markdown.paragraphs[:3]) if not isinstance(r, str) else r).encode()).hexdigest()[:10]
    except BaseException as e:
        res = "EXC " + type(e).__name__ + ": " + str(e)[:80]
    return res, time.perf_counter() - t
async def main():
    for name, b in cases.items():
        text = FM + b
        d1, t1 = digest(parse_document, text)
        t = time.perf_counter()
        try:
            r = await off_loop(parse_document, text)
            d2 = hashlib.sha1(repr((r.issues, r.markdown and r.markdown.paragraphs[:3])).encode()).hexdigest()[:10]
        except BaseException as e:
            d2 = "EXC " + type(e).__name__ + ": " + str(e)[:80]
        t2 = time.perf_counter() - t
        print(f"{name:16s} len={len(text):7d} main={d1} {t1:5.2f}s pool={d2} {t2:5.2f}s same={d1==d2}")
asyncio.run(main())
print("maxrss MB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6)
