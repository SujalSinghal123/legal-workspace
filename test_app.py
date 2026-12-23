import os, tempfile
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import app
from fastapi.testclient import TestClient
t = TestClient(app.app)

def login(n):
    d = "iyermenon" if n == "leena" else "reviewer" if n == "kabir" else "mehtarao"
    return {"Authorization": "Bearer " + t.post("/login", json={"email": f"{n}@{d}.example", "password": "demo123"}).json()["token"]}
def post(url, h, **j): return t.post(url, headers=h, json=j)

def test_flow():
    app.seed("sample_data")
    maya, arjun, nisha, leena = map(login, ["maya", "arjun", "nisha", "leena"])
    assert t.get("/files/file-08", headers=maya).status_code == 200
    assert t.get("/files/file-08", headers=nisha).status_code == 404
    assert t.get("/branches/main", headers=leena).status_code == 404
    main = t.get("/branches/main", headers=arjun).json()
    other = post("/docs/agreement/branches", nisha, name="nisha", from_version=main["head"]).json()
    k = next(x["id"] for x in main["clauses"] if "3,000,000" in x["text"])
    change = lambda v: [{**x, "text": v if x["id"] == k else x["text"]} for x in main["clauses"]]
    args = dict(base=main["head"], op_id="1", clauses=change("Cap INR 4,000,000"))
    a = post("/branches/main/save", arjun, **args).json()
    assert post("/branches/main/save", arjun, **args).json()["saved"] == a["saved"]
    assert post("/branches/main/save", nisha, **args).status_code == 409
    post(f"/branches/{other['id']}/save", nisha, base=main["head"], op_id="2", clauses=change("Cap INR 5,000,000"))
    r = post("/reviews", arjun, src=other["id"], dst="main").json()["id"]
    p = post(f"/reviews/{r}/preview", arjun, resolutions={}).json()
    assert p["conflicts"]
    p = post(f"/reviews/{r}/preview", arjun, resolutions={k: {"text": "Cap INR 4,500,000", "reason": "agreed"}}).json()
    assert post(f"/reviews/{r}/approve", arjun, hash=p["hash"]).status_code == 403
    assert post(f"/reviews/{r}/approve", maya, hash=p["hash"]).status_code == 200
    q = post(f"/reviews/{r}/preview", arjun, resolutions={k: {"text": "Changed", "reason": "x"}}).json()
    assert post(f"/reviews/{r}/merge", arjun, hash=p["hash"]).status_code == 409
    post(f"/reviews/{r}/approve", maya, hash=q["hash"])
    m = post(f"/reviews/{r}/merge", arjun, hash=q["hash"]).json()
    assert post(f"/reviews/{r}/merge", arjun, hash=q["hash"]).json()["version"] == m["version"]
    ai = post("/branches/main/ai", nisha, clause=k, selection="Changed", instruction="clearer").json()["id"]
    post(f"/ai/{ai}/cancel", nisha); post(f"/ai/{ai}/retry", nisha)
    assert "ignored" in post(f"/ai/{ai}/run", nisha, attempt=1).json()
    post(f"/ai/{ai}/run", nisha, attempt=2)
    post("/branches/main/save", arjun, base=m["version"], op_id="3", clauses=change("Newer"))
    assert post(f"/ai/{ai}/accept", nisha).status_code == 409
    t.delete("/cases/A-ACQ-001/members/A-EDITOR-2", headers=maya)
    assert post("/branches/main/save", nisha, **args).status_code == 404

def test_comments_and_revoke():
    app.seed("sample_data")
    maya, nisha, kabir = map(login, ["maya", "nisha", "kabir"])
    main = t.get("/branches/main", headers=nisha).json()
    k = main["clauses"][-1]["id"]
    assert post("/branches/main/comments", kabir, clause=k, text="check").status_code == 200
    assert post("/branches/main/save", kabir, base=main["head"], op_id="k", clauses=[]).status_code == 403
    post("/branches/main/save", nisha, base=main["head"], op_id="d", clauses=main["clauses"][:-1])
    assert t.get("/branches/main/live", headers=nisha).json()["comments"][0]["located"] is False
    t.delete("/cases/A-ACQ-001/members/A-EDITOR-2", headers=maya)
    assert t.get("/branches/main/live", headers=nisha).status_code == 404

def test_table_docx_invite():
    app.seed("sample_data")
    maya, leena, arjun = map(login, ["maya", "leena", "arjun"])
    rows = {r["field"]: r for r in t.get("/cases/A-ACQ-001/table", headers=arjun).json()["rows"]}
    assert rows["Liability cap"]["status"].startswith("Different") and rows["Notice period"]["status"] == "Unknown"
    doc = post("/files/file-03/import", arjun).json()["doc"]
    b = t.get(f"/docs/{doc}/branches", headers=arjun).json()[0]["id"]
    before = t.get(f"/branches/{b}", headers=arjun).json()["clauses"]
    out = app.rich(app.io.BytesIO(t.get(f"/branches/{b}/export", headers=arjun).content))
    assert [(x["text"], x["style"]) for x in out] == [(x["text"], x["style"]) for x in before]
    tok = post("/cases/A-ACQ-001/invites", maya, email="leena@iyermenon.example", role="invited_reviewer").json()["token"]
    assert post("/invites/accept", arjun, token=tok).status_code == 404
    assert post("/invites/accept", leena, token=tok).status_code == 200
    assert post("/invites/accept", leena, token=tok).status_code == 404

def test_failed_merge_leaves_nothing(monkeypatch):
    app.seed("sample_data")
    maya, arjun = map(login, ["maya", "arjun"])
    main = t.get("/branches/main", headers=arjun).json()
    b = post("/docs/agreement/branches", arjun, name="x", from_version=main["head"]).json()["id"]
    post(f"/branches/{b}/save", arjun, base=main["head"], op_id="x", clauses=main["clauses"][:-1])
    r = post("/reviews", arjun, src=b, dst="main").json()["id"]
    h = post(f"/reviews/{r}/preview", arjun).json()["hash"]
    post(f"/reviews/{r}/approve", maya, hash=h)
    real = app.log
    def crash(c, u, m, action, ref):
        if action == "merge": raise RuntimeError("crash before commit")
        real(c, u, m, action, ref)
    monkeypatch.setattr(app, "log", crash)
    try: post(f"/reviews/{r}/merge", arjun, hash=h)
    except RuntimeError: pass
    assert t.get("/branches/main", headers=arjun).json()["head"] == main["head"]
    assert t.get("/docs/agreement/reviews", headers=arjun).json()[0]["state"] == "Approved"
    monkeypatch.setattr(app, "log", real)
    assert post(f"/reviews/{r}/merge", arjun, hash=h).json()["state"] == "Merged"
