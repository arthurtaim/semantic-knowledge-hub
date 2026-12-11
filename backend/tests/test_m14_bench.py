"""The M14 load probe's stress corpus (§10) is valid synthetic knowledge of the intended shape: it loads without
issues, the hub has every declared reader, the cycle is a cycle, the large document fits the size limit."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.evaluation import m14_bench as bench
from app.main import create_app

KB = Path(__file__).resolve().parents[2] / "fixtures" / "knowledge"
H = {"X-SKH-Client": "test"}


def test_the_stress_corpus_loads_clean_with_a_hub_a_cycle_and_a_large_document(tmp_path: Path) -> None:
    sizes = bench.stress_corpus(KB, tmp_path / "kb")
    assert 480 * 1024 < sizes[bench.LARGE_DOC] <= 512 * 1024
    for text in (tmp_path / "kb" / "bench").iterdir():
        assert "synthetic: true" in text.read_text(encoding="utf-8")
    app = create_app(
        Settings(
            _env_file=None,
            app_env="test",
            project_root=tmp_path,
            local_knowledge_dir=tmp_path / "kb",
            fixtures_dir=tmp_path / "kb",
            seed_fixtures=False,
            repository_refresh_seconds=0.0,
            ai_provider="mock",
            entity_graph_enabled=True,
        )
    )
    with TestClient(app, base_url="http://localhost", headers=H) as client:
        issues = [
            i for i in client.get("/api/knowledge/issues").json() if "BENCH" in str(i.get("document_id"))
        ]
        assert issues == []
        assert client.get(f"/api/documents/{bench.LARGE_DOC}").status_code == 200
        hub = client.get(f"/api/entity-graph/entities/ent:system:{bench.HUB}").json()
        readers = [r for r in hub["relations"] if r.get("predicate") == "reads_from"]
        assert len(readers) == bench.HUB_INTEGRATIONS  # every declared reader of the hub, none lost
        around = client.get(
            "/api/entity-graph/path",
            params={"source": "ent:dataset:DS-BENCH-B", "target": "ent:dataset:DS-BENCH-A"},
        )
        back = client.get(
            "/api/entity-graph/path",
            params={"source": "ent:dataset:DS-BENCH-A", "target": "ent:dataset:DS-BENCH-B"},
        )
        assert around.json()["found"] and back.json()["found"]
        cycle = client.get(
            "/api/graph/path",
            params={"source": "doc:DEMO-BENCH-CYC-1", "target": "doc:DEMO-BENCH-CYC-2", "directed": True},
        )
        back_cycle = client.get(
            "/api/graph/path",
            params={"source": "doc:DEMO-BENCH-CYC-2", "target": "doc:DEMO-BENCH-CYC-1", "directed": True},
        )
        assert cycle.json()["found"] and back_cycle.json()["found"]  # depends_on both ways: a document cycle


# --- M14.1 PF-09: the bench's method (allowlisted environment, a real base column, cold cache, the audit's series) ---
def test_pf09_the_bench_server_gets_only_an_allowlisted_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.evaluation import loop_bench

    monkeypatch.setenv("SKH_BENCH_SENTINEL", "must-not-reach-the-server")
    monkeypatch.setenv("GITLAB_TOKEN", "glpat-synthetic-not-a-token")
    monkeypatch.setenv("AI_PROVIDER", "claude_cli")
    server = loop_bench.Server(tmp_path, 18999, env={"M13_ORCHESTRATION_ENABLED": "true"})
    try:
        env = server.environment()
    finally:
        server.stop()
    assert "SKH_BENCH_SENTINEL" not in env and "GITLAB_TOKEN" not in env
    assert env["AI_PROVIDER"] == "mock" and env["M13_ORCHESTRATION_ENABLED"] == "true"
    assert env["PATH"] == os.environ["PATH"]
    inherited = {k for k, v in env.items() if os.environ.get(k) == v} - set(loop_bench.ENV_ALLOWLIST)
    assert inherited == set(), inherited  # nothing else comes from the caller's environment


def test_pf09_the_scenarios_are_the_audit_series_s1_to_s6(tmp_path: Path) -> None:
    assert {"S1", "S2", "S3", "S4", "S5", "S6", "hub", "cycle"} <= set(bench.SCENARIOS)
    assert bench.SCENARIOS["S5"].cold and not bench.SCENARIOS["S4"].cold
    assert bench.SCENARIOS["S5"].corpus == bench.SCENARIOS["S4"].corpus == "hubmulti"
    assert bench.SCENARIOS["S6"].flags == {"M13_ORCHESTRATION_WALL_SECONDS": "1"}
    stress2 = bench.build_corpus("stress2", KB, tmp_path / "s2")
    large = sorted((stress2 / "bench2").glob("DEMO-BENCH-L*.md"))
    assert len(large) == 6 and all(480 * 1024 < p.stat().st_size <= 512 * 1024 for p in large)
    linked = (stress2 / "bench2" / "DEMO-BENCH-GL.md").read_text(encoding="utf-8")
    assert len(bench.GL_TARGETS) == 12 and all(target in linked for target in bench.GL_TARGETS)
    assert "[[" not in linked.split("\n---\n", 1)[1]  # the body never names the documents it is linked to
    hub = bench.build_corpus("hubmulti", KB, tmp_path / "s4", hub_integrations=96)
    docs = sorted((hub / "hubmulti").glob("*.md"))
    assert len(docs) == 2 and all(f"key: {bench.HUB}" in d.read_text(encoding="utf-8") for d in docs)  # P > 1


def test_pf09_the_base_column_runs_the_base_tree_and_is_never_faked(tmp_path: Path) -> None:
    dev, base = tmp_path / "dev", tmp_path / "base"
    runs = bench.plan(dev, base, ["S1", "S6"])
    assert {(r.mode, r.tree) for r in runs} == {("base", base), ("m14_off", dev), ("m14_on", dev)}
    for run in runs:
        assert (
            run.flags.get("M14_GRAPH_EVIDENCE_ENABLED")
            == {"base": None, "m14_off": "false", "m14_on": "true"}[run.mode]
        )
    assert {r.flags.get("M13_ORCHESTRATION_WALL_SECONDS") for r in runs if r.scenario == "S6"} == {"1"}
    assert {r.mode for r in bench.plan(dev, None, ["S1"])} == {
        "m14_off",
        "m14_on",
    }  # no «M13» column without a base


def test_pf09_the_summary_records_the_machine_load_and_the_cache() -> None:
    row = {
        "scenario": "S4",
        "mode": "m14_on",
        "cache": "cold",
        "concurrency": 1,
        "latencies_s": [1.0],
        "outcomes": ["200:completed"],
        "neighbour_max_s": 0.5,
        "server_cpu_s": 1.0,
        "server_rss_peak_mb": 100.0,
        "loadavg_before": [1.5, 1.0, 0.5],
        "loadavg_after": [1.7, 1.1, 0.5],
    }
    text = bench.summary([row])
    assert "cold" in text and "1.50/1.70" in text


def test_pf09_the_new_corpora_load_clean(tmp_path: Path) -> None:
    for kind, extra in (("stress2", {}), ("hubmulti", {"hub_integrations": 96})):
        root = bench.build_corpus(kind, KB, tmp_path / kind, **extra)
        app = create_app(
            Settings(
                _env_file=None,
                app_env="test",
                project_root=tmp_path / f"p-{kind}",
                local_knowledge_dir=root,
                fixtures_dir=root,
                seed_fixtures=False,
                repository_refresh_seconds=0.0,
                ai_provider="mock",
                entity_graph_enabled=True,
            )
        )
        with TestClient(app, base_url="http://localhost", headers=H) as client:
            issues = client.get("/api/knowledge/issues").json()
            assert [
                i
                for i in issues
                if "BENCH" in str(i.get("document_id")) or "-HM-" in str(i.get("document_id"))
            ] == []
            if kind == "stress2":
                assert client.get(f"/api/documents/{bench.GL_DOC}").status_code == 200
                around = client.get(f"/api/graph/nodes/doc:{bench.GL_DOC}/neighbors").json()
                assert {f"doc:{t}" for t in bench.GL_TARGETS} <= {n["id"] for n in around["nodes"]}
            else:
                hub = client.get(f"/api/entity-graph/entities/ent:system:{bench.HUB}").json()
                assert len([r for r in hub["relations"] if r.get("predicate") == "reads_from"]) == 96
