"""M14.1 stabilization report — its numbers are computed from their sources, never typed by hand (audit TS-14, EV-19).

- TS-14: the T/E coverage counts of the report and of the matrix summary equal the verdicts of the matrix rows.
- EV-19: the corrected citation numbers of the historical M14 report (`reports/m14/eval/dev.json`) are the data's.
- The ledger summary of the report equals the statuses of `REMEDIATION_LEDGER.yaml`.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
M141 = REPO / "reports" / "m14.1"
REPORT = M141 / "M14_1_STABILIZATION_REPORT.md"
MATRIX = M141 / "TE_MATRIX.md"
LEDGER = M141 / "REMEDIATION_LEDGER.yaml"
M14_DEV = REPO / "reports" / "m14" / "eval" / "dev.json"
VERDICTS = ("TESTED", "PARTIAL", "NOT_RUN", "NOT_TESTED")


def _section(text: str, head: str) -> str:
    start = text.index(head)
    end = text.find("\n## ", start + len(head))
    return text[start : end if end >= 0 else len(text)]


def _row_counts(prefix: str) -> Counter[str]:
    text = MATRIX.read_text(encoding="utf-8")
    rows = _section(text, "## T01–T56") + _section(text, "## E01–E24")
    found = re.findall(rf"^\| {prefix}\d\d \| ([A-Z_]+) \|", rows, flags=re.M)
    return Counter(found)


def _summary_v3(prefix: str) -> dict[str, int]:
    summary = _section(MATRIX.read_text(encoding="utf-8"), "## Итог")
    block = summary[summary.index(f"**{prefix} (") :]
    values = {}
    for verdict in VERDICTS:
        match = re.search(rf"^\| {verdict} \| [^|]+ \| [^|]+ \| \*\*(\d+)\*\* \|", block, flags=re.M)
        assert match, (prefix, verdict)
        values[verdict] = int(match.group(1))
    return values


def test_ts14_the_matrix_summary_counts_its_own_rows() -> None:
    t_rows, e_rows = _row_counts("T"), _row_counts("E")
    assert sum(t_rows.values()) == 56 and sum(e_rows.values()) == 24, (t_rows, e_rows)
    assert set(t_rows) | set(e_rows) <= set(VERDICTS)
    assert _summary_v3("T") == {v: t_rows[v] for v in VERDICTS}
    assert _summary_v3("E") == {v: e_rows[v] for v in VERDICTS}


def test_ts14_the_report_states_the_matrix_counts() -> None:
    section = _section(REPORT.read_text(encoding="utf-8"), "## 4.")
    line = next(ln for ln in section.splitlines() if ln.startswith("| **M14.1 v3** |"))
    cells = [cell.strip().strip("*") for cell in line.strip().strip("|").split("|")]
    assert cells[1] == " / ".join(VERDICTS), line
    for prefix, stated in (("T", cells[2]), ("E", cells[3])):
        rows = _row_counts(prefix)
        assert stated == " / ".join(str(rows[v]) for v in VERDICTS), (prefix, line)


def test_ev19_the_corrected_citation_numbers_are_the_data_of_the_m14_run() -> None:
    metrics = json.loads(M14_DEV.read_text(encoding="utf-8"))["metrics"]
    b_graph, b = metrics["B_graph"]["irrelevant_citation_rate"], metrics["B"]["irrelevant_citation_rate"]
    section = _section(REPORT.read_text(encoding="utf-8"), "## 9.")
    assert f"{b_graph['den']} → {b['den']}" in section  # all citations, which the M14 report called «лишние»
    assert f"{b_graph['num']} → {b['num']}" in section  # the irrelevant ones
    assert f"{b['num']} из {b['den']}" in section
    assert all(
        m["irrelevant_citation_rate"]["den"] != 274 for m in metrics.values()
    )  # «274» matches no configuration


def test_the_ledger_summary_of_the_report_is_the_ledgers() -> None:
    cards = yaml.safe_load(LEDGER.read_text(encoding="utf-8"))["cards"]
    counts = Counter(card["status"] for card in cards)
    section = _section(REPORT.read_text(encoding="utf-8"), "## 2.")
    for status, count in counts.items():
        line = next(ln for ln in section.splitlines() if ln.startswith(f"| `{status}` |"))
        assert line.rstrip(" |").rsplit("|", 1)[1].strip() == str(count), (status, line)
    total = next(ln for ln in section.splitlines() if ln.startswith("| **Всего** |"))
    assert total.rstrip(" |").rsplit("|", 1)[1].strip() == str(len(cards)) == "90"
