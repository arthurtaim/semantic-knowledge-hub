"""fixtures + DEMO-BENCH-X (research target) + DEMO-BENCH-GX (12 typed relations, never mentioned) at SIZE KB, SHAPE."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import AUDIT, S, bench_module
from make_corpora import TARGETS

sys.path.insert(0, str(AUDIT / "backend"))
mb = bench_module()


def body(shape: str, size: int, mention: bool) -> str:
    if shape == "md":
        sec = ("## Раздел {i}\n\nСистема SYS-BENCH-HUB ежедневно выгружает пакет {i} в каталог; см. раздел {i}.\n\n"
               "- пункт про поле bench_field_{i}\n- ещё пункт\n\n| поле | значение |\n|---|---|\n| b{i} | c |\n\n")
        out, i = [], 0
        total = 0
        while total < size:
            s = sec.format(i=i)
            out.append(s); total += len(s.encode()); i += 1
        return "## Назначение\n\n" + "".join(out)
    if shape == "longline":  # one line, no sentence end: a single "sentence" of SIZE bytes
        unit = "система SYS-BENCH-HUB ежедневно выгружает пакет в каталог и "
        return "## Назначение\n\n" + unit * max(1, size // len(unit.encode())) + "\n"
    raise SystemExit(shape)


def build(dest: Path, shape: str, kb: int) -> Path:
    if dest.exists():
        return dest
    shutil.copytree(AUDIT / "fixtures" / "knowledge", dest)
    folder = dest / "sz"
    folder.mkdir()
    size = kb * 1024 - 2048
    (folder / "DEMO-BENCH-X.md").write_text(mb._front("DEMO-BENCH-X", "Документ размера", "integration", "") + body(shape, size, True), encoding="utf-8")
    rel = "relations:\n  depends_on: [" + ", ".join(TARGETS) + "]\n"
    (folder / "DEMO-BENCH-GX.md").write_text(mb._front("DEMO-BENCH-GX", "Документ связей", "integration", rel) + body(shape, size, False), encoding="utf-8")
    return dest


if __name__ == "__main__":
    print(build(S / "corpus" / f"size_{sys.argv[1]}_{sys.argv[2]}", sys.argv[1], int(sys.argv[2])))
