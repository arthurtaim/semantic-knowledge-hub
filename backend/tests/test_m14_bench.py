"""The M14 load probe's stress corpus (§10) is valid synthetic knowledge of the intended shape: it loads without
issues, the hub has every declared reader, the cycle is a cycle, the large document fits the size limit."""

from __future__ import annotations

from pathlib import Path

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
