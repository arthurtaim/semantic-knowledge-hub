import io, shutil, sys, tempfile, time, zipfile
from pathlib import Path
import app
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
print(app.__file__)
FIX = Path("tree:m13.1@343a881(code 83ca477)/fixtures/knowledge")
tmp = Path(tempfile.mkdtemp()); k = tmp / "knowledge"; shutil.copytree(FIX, k)
s = Settings(_env_file=None, app_env="test", project_root=tmp, local_knowledge_dir=k, fixtures_dir=FIX, seed_fixtures=False,
             search_index_path=tmp/"s.sqlite3", app_state_path=tmp/"a.sqlite3", publication_state_path=tmp/"p.sqlite3",
             repository_refresh_seconds=0.0, ai_provider="mock", confluence_connector="disabled")
c = TestClient(create_app(s), base_url="http://localhost", headers={"X-SKH-Client": "test"}); c.__enter__()
for n in [int(x) for x in sys.argv[1:]]:
    md = "# Поток\n\nINT-RELM-DEMO пишет в датасет вместо DATASET-RELA-DEMO" + " " * n + "DATASET-RELB-DEMO.\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z: z.writestr("flow.md", md)
    t = time.perf_counter()
    r = c.post("/api/onboarding/batches", files=[("files", ("b.zip", buf.getvalue(), "application/zip"))], data={"source_kind": "zip"})
    print(f"POST /api/onboarding/batches, one {len(md)//1000} KB .md (whitespace gap {n}): HTTP {r.status_code} in {time.perf_counter()-t:.2f}s"); sys.stdout.flush()
