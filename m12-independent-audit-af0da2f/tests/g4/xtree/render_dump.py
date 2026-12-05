"""Dumps render_html / render_storage (flag OFF = default call) of a fixed body set, for a cross-tree byte comparison.
Usage: python -I render_dump.py <tree> <out.json>"""
import json, sys
from pathlib import Path
tree = Path(sys.argv[1])
sys.path.insert(0, str(tree / "backend"))
import app
assert str(tree) in app.__file__
from app.domain.markdown import render_html
from app.domain.confluence_storage import render_storage
from app.domain.schema import split_frontmatter
bodies = {}
for p in sorted((tree / "fixtures" / "knowledge").rglob("*.md")):
    try:
        _, body = split_frontmatter(p.read_text(encoding="utf-8"))
    except Exception:
        continue
    bodies[str(p.relative_to(tree))] = body
extra = {
 "valid": '# T\n\nA.\n\n```skh-table\n{"schema":"skh-table/1","rows":1,"columns":2,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":2,"text":"<b>x</b> [l](javascript:x)"}]}\n```\n',
 "invalid": "# T\n\nA.\n\n```skh-table\nне json <script>\n```\n",
 "tilde": "# T\n\n~~~~skh-table x\n{}\n~~~~\n",
 "gfm": "# T\n\n| a | [[SEM-ARCH-001]] |\n|:-|-:|\n| x \\| y | `z` |\n",
}
bodies.update(extra)
out = {}
for k, b in bodies.items():
    out[k] = {"html": render_html(b, lambda t: (t, "T") if t.startswith("SEM-") else None),
              "storage": render_storage(b, title="T", document_id="AUD", status="approved", owner="o").storage}
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
print(len(out))
