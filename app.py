import os, sys, re, io, base64, json, time, uuid, hashlib, hmac, sqlite3, secrets
from contextlib import contextmanager
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException as E, Response
from fastapi.responses import FileResponse
from cryptography.fernet import Fernet
from docx import Document
from pypdf import PdfReader

DATA = Path(os.getenv("DATA_DIR", "data")); DATA.mkdir(exist_ok=True)
app = FastAPI(title="Legal Workspace")
EDIT, ALL = ("partner", "editor"), ("partner", "editor", "invited_reviewer")
SCHEMA = """
create table users(id text primary key,email text unique,name text,salt blob,pw blob);
create table members(user text,matter text,role text,primary key(user,matter));
create table sessions(token text primary key,user text,expires real);
create table docs(id text primary key,matter text,title text);
create table versions(id text primary key,doc text,p1 text,p2 text,author text,note text,body text,ts real);
create table branches(id text primary key,doc text,name text,head text,unique(doc,name));
create table files(id text primary key,matter text,name text,data blob,folder text,replaces text);
create table ops(op text,user text,branch text,version text,primary key(op,user,branch));
create table reviews(id text primary key,doc text,src text,dst text,state text,res text,approved text,result text);
create table approvals(review text,user text,hash text,src_head text,dst_head text,body text,ts real);
create table ai(id text primary key,branch text,user text,clause text,selection text,instruction text,base text,attempt int,state text,proposed text,result text,ctx text);
create table invites(hash text primary key,matter text,role text,email text,expires real,used int);
create table fixes(matter text,field text,value text,author text,ts real);
create table ctx(id text primary key,matter text,text text,source text);
create table comments(id text primary key,branch text,clause text,quote text,author text,text text,resolved int,ts real);
create table audit(user text,matter text,action text,ref text,ts real);
"""
uid = lambda: uuid.uuid4().hex[:12]
digest = lambda o: hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()
pwhash = lambda p, s: hashlib.scrypt(p.encode(), salt=s, n=2**14, r=8, p=1)

@contextmanager
def tx():
    c = sqlite3.connect(DATA / "app.db", isolation_level=None, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute("begin immediate"); yield c; c.execute("commit")
    except BaseException:
        if c.in_transaction: c.execute("rollback")
        raise
    finally: c.close()

def one(c, q, *a): return c.execute(q, a).fetchone()
def log(c, u, m, act, ref): c.execute("insert into audit values(?,?,?,?,?)", (u, m, act, ref, time.time()))
def user(c, auth):
    r = one(c, "select user from sessions where token=? and expires>?", (auth or "").removeprefix("Bearer "), time.time())
    if not r: raise E(401, "Login required")
    return r["user"]
def access(c, u, matter, roles=ALL):
    r = one(c, "select role from members where user=? and matter=?", u, matter)
    if not r: raise E(404, "Not found")  # same reply as a missing item: nothing leaks
    if r["role"] not in roles: raise E(403, "Your role cannot do this")
    return r["role"]
def doc_of(c, u, doc, roles=ALL):
    d = one(c, "select * from docs where id=?", doc)
    if not d: raise E(404, "Not found")
    access(c, u, d["matter"], roles); return d
def branch_of(c, u, bid, roles=ALL):
    b = one(c, "select * from branches where id=?", bid)
    if not b: raise E(404, "Not found")
    return b, doc_of(c, u, b["doc"], roles)
def body(c, v): return json.loads(one(c, "select body from versions where id=?", v)["body"])
def commit(c, doc, p1, p2, u, note, clauses):
    v = uid()
    c.execute("insert into versions values(?,?,?,?,?,?,?,?)", (v, doc, p1, p2, u, note, json.dumps(clauses, ensure_ascii=False), time.time()))
    return v
def move_head(c, b, u, note, clauses, p2=None):
    v = commit(c, b["doc"], b["head"], p2, u, note, clauses)
    c.execute("update branches set head=? where id=?", (v, b["id"])); return v

@app.post("/login")
def login(d: dict):
    with tx() as c:
        u = one(c, "select * from users where email=?", d.get("email"))
        if not u or not hmac.compare_digest(u["pw"], pwhash(d.get("password", ""), u["salt"])): raise E(401, "Wrong email or password")
        t = secrets.token_urlsafe(32)
        c.execute("insert into sessions values(?,?,?)", (t, u["id"], time.time() + 28800))
    return {"token": t}

@app.get("/cases")
def cases(authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization)
        out = [dict(r) for r in c.execute("select matter,role from members where user=?", (u,))]
        for m in out:
            m["documents"] = [dict(d) for d in c.execute("select id,title from docs where matter=?", (m["matter"],))]
            m["files"] = [dict(f) for f in c.execute("select id,name from files where matter=?", (m["matter"],))]
    return out

@app.get("/files/{fid}")
def download(fid: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); f = one(c, "select * from files where id=?", fid)
        if not f: raise E(404, "Not found")
        access(c, u, f["matter"]); log(c, u, f["matter"], "download", fid)
    raw = Fernet((DATA / "secret.key").read_bytes()).decrypt(f["data"])
    return Response(raw, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

@app.get("/cases/{matter}/search")
def search(matter: str, q: str, authorization: str = Header(None)):
    with tx() as c:
        access(c, user(c, authorization), matter)
        rows = c.execute("select d.id doc,b.name branch,v.body from docs d join branches b on b.doc=d.id join versions v on v.id=b.head where d.matter=?", (matter,)).fetchall()
    return [{"doc": r["doc"], "branch": r["branch"], "clause": x["id"], "text": x["text"]} for r in rows for x in json.loads(r["body"]) if q.lower() in x["text"].lower()]

@app.delete("/cases/{matter}/members/{member}")
def remove(matter: str, member: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); access(c, u, matter, ("partner",))
        c.execute("delete from members where user=? and matter=?", (member, matter)); log(c, u, matter, "remove_member", member)
    return {"removed": member}

@app.get("/docs/{doc}/branches")
def branches(doc: str, authorization: str = Header(None)):
    with tx() as c:
        doc_of(c, user(c, authorization), doc)
        return [dict(r) for r in c.execute("select * from branches where doc=?", (doc,))]

@app.post("/docs/{doc}/branches")
def new_branch(doc: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        doc_of(c, user(c, authorization), doc, EDIT)
        v = one(c, "select id from versions where id=? and doc=?", d["from_version"], doc)
        if not v or one(c, "select 1 from branches where doc=? and name=?", doc, d["name"]): raise E(409, "Bad version or name already used")
        b = uid(); c.execute("insert into branches values(?,?,?,?)", (b, doc, d["name"], v["id"]))
    return {"id": b, "head": v["id"]}

@app.get("/branches/{bid}")
def read_branch(bid: str, authorization: str = Header(None)):
    with tx() as c:
        b, _ = branch_of(c, user(c, authorization), bid)
        hist = [dict(r) for r in c.execute("select id,p1,p2,author,note,ts from versions where doc=? order by ts", (b["doc"],))]
        return {**dict(b), "clauses": body(c, b["head"]), "history": hist}

@app.post("/branches/{bid}/save")
def save(bid: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); b, doc = branch_of(c, u, bid, EDIT)  # access is checked before any replay
        old = one(c, "select version from ops where op=? and user=? and branch=?", d["op_id"], u, bid)
        if old: return {"saved": old["version"], "replayed": True}
        if d["base"] != b["head"]:
            raise E(409, {"message": "Someone saved first; your text was NOT saved", "head": b["head"], "theirs": body(c, b["head"])})
        ids = [x["id"] for x in d["clauses"]]
        if len(ids) != len(set(ids)): raise E(422, "Duplicate clause id")
        v = move_head(c, b, u, d.get("note", "edit"), d["clauses"])
        c.execute("insert into ops values(?,?,?,?)", (d["op_id"], u, bid, v)); log(c, u, doc["matter"], "save", v)
    return {"saved": v}

def ancestors(c, v):
    seen, stack = set(), [v]
    while stack:
        x = stack.pop()
        if x and x not in seen:
            seen.add(x); r = one(c, "select p1,p2 from versions where id=?", x); stack += [r["p1"], r["p2"]]
    return seen

def merge3(base, src, dst, res):
    B, S, D = ({x["id"]: x["text"] for x in v} for v in (base, src, dst))
    out, conflicts = {}, []
    for k in {**B, **D, **S}:
        b, s, d = B.get(k), S.get(k), D.get(k)
        if s == d or s == b: val = d
        elif d == b: val = s
        elif k in res and res[k].get("reason"): val = res[k]["text"]
        else:
            conflicts.append({"clause": k, "base": b, "source": s, "target": d}); continue
        if val is not None: out[k] = val
    common = set(B) & set(S) & set(D)
    bo, so, do = ([x["id"] for x in v if x["id"] in common] for v in (base, src, dst))
    first, second = (src, dst) if do == bo else (dst, src)
    if so != bo and do != bo and so != do:
        pick = res.get("_order", {})
        if pick.get("text") in ("source", "target") and pick.get("reason"):
            first, second = (src, dst) if pick["text"] == "source" else (dst, src)
        else: conflicts.append({"clause": "_order", "source": so, "target": do})
    order = [x["id"] for x in first]
    prev = None
    for x in second:  # insert clauses that only the other side has, after their neighbour
        if x["id"] not in order: order.insert(order.index(prev) + 1 if prev in order else 0, x["id"])
        prev = x["id"]
    meta = {x["id"]: x for v in (base, src, dst) for x in v}
    return [{**meta[k], "text": out[k]} for k in order if k in out], conflicts

def preview(c, r):
    s = one(c, "select * from branches where id=?", r["src"]); d = one(c, "select * from branches where id=?", r["dst"])
    common = ancestors(c, s["head"]) & ancestors(c, d["head"])
    best = [x for x in common if not any(y != x and x in ancestors(c, y) for y in common)]
    if len(best) != 1: raise E(409, "No single shared starting version; merge stopped")
    merged, conflicts = merge3(body(c, best[0]), body(c, s["head"]), body(c, d["head"]), json.loads(r["res"]))
    h = digest([s["head"], d["head"], merged, conflicts])
    return {"base": best[0], "src_head": s["head"], "dst_head": d["head"], "merged": merged, "conflicts": conflicts, "hash": h, "open_comments": [r2["text"] for r2 in c.execute("select text from comments where resolved=0 and branch in (?,?)", (s["id"], d["id"]))]}, d

def review_of(c, u, rid, roles):
    r = one(c, "select * from reviews where id=?", rid)
    if not r: raise E(404, "Not found")
    return r, doc_of(c, u, r["doc"], roles)

@app.post("/reviews")
def new_review(d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); s, _ = branch_of(c, u, d["src"], EDIT); t, _ = branch_of(c, u, d["dst"], EDIT)
        if s["doc"] != t["doc"] or s["id"] == t["id"]: raise E(422, "Pick two branches of one document")
        r = uid(); c.execute("insert into reviews values(?,?,?,?,'Draft','{}',null,null)", (r, s["doc"], s["id"], t["id"]))
    return {"id": r, "state": "Draft"}

@app.post("/reviews/{rid}/{action}")
def act(rid: str, action: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization)
        r, doc = review_of(c, u, rid, ("partner",) if action == "approve" else ALL if action == "changes" else EDIT)
        if r["state"] == "Merged":
            if action == "merge" and d.get("hash") == r["approved"]: return {"state": "Merged", "version": r["result"], "replayed": True}
            raise E(409, "Review already merged")
        if action == "preview":
            res = {**json.loads(r["res"]), **d.get("resolutions", {})}
            p, _ = preview(c, {**dict(r), "res": json.dumps(res)})
            state = "Approved" if p["hash"] == r["approved"] else "In Review"
            c.execute("update reviews set res=?,state=? where id=?", (json.dumps(res), state, rid))
            return {**p, "state": state}
        if action == "changes":
            c.execute("update reviews set state='Changes Requested',approved=null where id=?", (rid,))
            log(c, u, doc["matter"], "changes_requested", rid); return {"state": "Changes Requested"}
        if action not in ("approve", "merge"): raise E(404, "Not found")
        p, target = preview(c, r)
        if p["conflicts"] or d.get("hash") != p["hash"]: raise E(409, "Preview outdated or has conflicts; review again")
        if action == "approve":
            if r["state"] == "Draft" or r["state"] == "Changes Requested": raise E(409, "Open a preview first")
            if r["approved"] != p["hash"]:
                c.execute("insert into approvals values(?,?,?,?,?,?,?)", (rid, u, p["hash"], p["src_head"], p["dst_head"], json.dumps(p["merged"]), time.time()))
                c.execute("update reviews set state='Approved',approved=? where id=?", (p["hash"], rid))
                log(c, u, doc["matter"], "approve", rid)
            return {"state": "Approved"}
        approver = one(c, "select a.user from approvals a join members m on m.user=a.user and m.matter=? and m.role='partner' where a.review=? and a.hash=?", doc["matter"], rid, p["hash"])
        if r["state"] != "Approved" or r["approved"] != p["hash"] or not approver: raise E(409, "Needs a current partner approval")
        v = move_head(c, target, u, "merge review " + rid, p["merged"], p2=p["src_head"])
        c.execute("update reviews set state='Merged',result=? where id=?", (v, rid)); log(c, u, doc["matter"], "merge", v)
    return {"state": "Merged", "version": v}

@app.post("/branches/{bid}/ai")
def ai_start(bid: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); b, _ = branch_of(c, u, bid, EDIT)
        if d.get("service", "demo") != "demo": raise E(403, "This service may not receive case data")
        text = next((x["text"] for x in body(c, b["head"]) if x["id"] == d["clause"]), "")
        if not d["selection"] or d["selection"] not in text: raise E(409, "Selection not in current text")
        a = uid(); c.execute("insert into ai values(?,?,?,?,?,?,?,1,'queued',null,null,?)", (a, bid, u, d["clause"], d["selection"], d["instruction"], b["head"], context(c, _["matter"])))
    return {"id": a, "attempt": 1, "state": "queued", "input_version": b["head"]}

@app.post("/ai/{aid}/{action}")
def ai_act(aid: str, action: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); a = one(c, "select * from ai where id=?", aid)
        if not a: raise E(404, "Not found")
        b, doc = branch_of(c, u, a["branch"], EDIT)
        def put(state, **kw):
            kw["state"] = state
            c.execute(f"update ai set {','.join(k + '=?' for k in kw)} where id=?", (*kw.values(), aid))
            log(c, u, doc["matter"], "ai_" + state, aid)
            return {"id": aid, "attempt": kw.get("attempt", a["attempt"]), "state": state, **kw}
        st = a["state"]
        if action in ("run", "fail"):  # demo provider delivering a reply
            if d.get("attempt") != a["attempt"] or st not in ("queued", "running"): return {"ignored": "late or duplicate reply", "state": st}
            if action == "fail": return put("failed")
            return put("waiting_review", proposed=d.get("demo_text") or "In simpler words: " + a["selection"])
        if action == "start" and st == "queued": return put("running")
        if action == "cancel" and st in ("queued", "running", "waiting_review"): return put("cancelled")
        if action == "retry" and st in ("failed", "cancelled", "stale"):
            return put("queued", attempt=a["attempt"] + 1, proposed=None, base=b["head"], ctx=context(c, doc["matter"]))
        if action == "reject" and st == "waiting_review": return put("rejected")
        if action == "accept":
            if st == "completed": return {"state": st, "result": a["result"], "replayed": True}
            if st != "waiting_review": raise E(409, f"Cannot accept while {st}")
            cl = body(c, b["head"]); x = next((x for x in cl if x["id"] == a["clause"]), None)
            if a["base"] == b["head"] and x and a["ctx"] == context(c, doc["matter"]):
                x["text"] = x["text"].replace(a["selection"], a["proposed"], 1)
                return put("completed", result=move_head(c, b, u, "AI proposal accepted", cl))
            out = put("stale")
        else: raise E(409, f"Cannot {action} while {st}")
    raise E(409, {"message": "Draft or case context changed; retry to get a fresh proposal", **out})

seen = {}  # presence only; safe to lose on restart

@app.get("/")
def home(): return FileResponse(Path(__file__).with_name("index.html"))

@app.get("/branches/{bid}/live")
def live(bid: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); b, d = branch_of(c, u, bid)  # rechecked on every poll
        seen[(bid, u)] = time.time()
        names = [one(c, "select name from users where id=?", x)["name"] for (br, x), t in list(seen.items())
                 if br == bid and time.time() - t < 6 and one(c, "select 1 from members where user=? and matter=?", x, d["matter"])]
        now = {x["id"]: x["text"] for x in body(c, b["head"])}
        com = [{**dict(r), "located": r["quote"] in now.get(r["clause"], "")} for r in c.execute("select c.*,u.name from comments c join users u on u.id=c.author where branch=? order by ts", (bid,))]
    return {"head": b["head"], "online": names, "comments": com}

@app.post("/branches/{bid}/comments")
def comment(bid: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); b, doc = branch_of(c, u, bid)
        q = next((x["text"] for x in body(c, b["head"]) if x["id"] == d["clause"]), None)
        passage = d.get("quote") or q
        if q is None or passage not in q or not d["text"].strip(): raise E(422, "Paragraph or comment missing")
        i = uid(); c.execute("insert into comments values(?,?,?,?,?,?,0,?)", (i, bid, d["clause"], passage, u, d["text"], time.time()))
        log(c, u, doc["matter"], "comment", i)
    return {"id": i}

@app.post("/comments/{cid}/toggle")
def toggle(cid: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); r = one(c, "select * from comments where id=?", cid)
        if not r: raise E(404, "Not found")
        branch_of(c, u, r["branch"]); c.execute("update comments set resolved=1-resolved where id=?", (cid,))
    return {"ok": True}

@app.get("/docs/{doc}/reviews")
def reviews(doc: str, authorization: str = Header(None)):
    with tx() as c:
        doc_of(c, user(c, authorization), doc)
        return [dict(r) for r in c.execute("select r.id,r.state,s.name source,t.name target from reviews r join branches s on s.id=r.src join branches t on t.id=r.dst where r.doc=?", (doc,))]

def context(c, m): return digest([list(r) for r in c.execute("select id,text,source from ctx where matter=? order by id", (m,))])

def rich(src):
    out = []
    for i, q in enumerate(Document(src).paragraphs):
        groups = []
        for r in q.runs:
            mark = "*" * ((2 if r.bold else 0) + (1 if r.italic else 0))
            if groups and groups[-1][0] == mark: groups[-1][1] += r.text
            else: groups.append([mark, r.text])
        text = "".join(f"{m}{t.strip()}{m}" + (" " if t.endswith(" ") else "") if m and t.strip() else t for m, t in groups)
        if text.strip(): out.append({"id": f"p{i}", "text": text, "style": q.style.name})
    return out

@app.get("/branches/{bid}/export")
def export(bid: str, authorization: str = Header(None)):
    with tx() as c:
        b, _ = branch_of(c, user(c, authorization), bid); clauses = body(c, b["head"])
    d = Document()
    for x in clauses:
        try: q = d.add_paragraph(style=x.get("style", "Normal"))
        except KeyError: q = d.add_paragraph()
        for part in re.split(r"(\*\*\*.+?\*\*\*|\*\*.+?\*\*|\*.+?\*)", x["text"]):
            n = len(part) - len(part.lstrip("*"))
            r = q.add_run(part[n:-n] if n else part); r.bold = n >= 2 or None; r.italic = n in (1, 3) or None
    out = io.BytesIO(); d.save(out)
    return Response(out.getvalue(), media_type="application/octet-stream")

def raw_of(f): return Fernet((DATA / "secret.key").read_bytes()).decrypt(f["data"])

@app.get("/cases/{m}/files")
def list_files(m: str, authorization: str = Header(None)):
    with tx() as c:
        access(c, user(c, authorization), m)
        return [dict(r) for r in c.execute("select id,name,folder,replaces from files where matter=? order by folder,name", (m,))]

@app.post("/cases/{m}/files")
def upload(m: str, d: dict, authorization: str = Header(None)):
    raw = base64.b64decode(d["data"]); name = Path(d["name"]).name
    magic = {".pdf": b"%PDF", ".docx": b"PK"}.get(Path(name).suffix.lower())
    if not magic or not raw.startswith(magic) or len(raw) > 5_000_000: raise E(422, "Only PDF or DOCX up to 5 MB")
    with tx() as c:
        u = user(c, authorization); access(c, u, m, EDIT); i = "file-" + uid()
        old = d.get("replaces") or None
        if old and not one(c, "select 1 from files where id=? and matter=?", old, m): raise E(404, "Not found")
        c.execute("insert into files values(?,?,?,?,?,?)", (i, m, name, Fernet((DATA / "secret.key").read_bytes()).encrypt(raw), d.get("folder", ""), old)); log(c, u, m, "upload", i)
    return {"id": i}

@app.post("/files/{fid}")
def change_file(fid: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); f = one(c, "select * from files where id=?", fid)
        if not f: raise E(404, "Not found")
        access(c, u, f["matter"], EDIT)
        c.execute("update files set name=?,folder=? where id=?", (d.get("name") or f["name"], d.get("folder", f["folder"]), fid)); log(c, u, f["matter"], "move", fid)
    return {"ok": True}

@app.post("/files/{fid}/import")
def import_doc(fid: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); f = one(c, "select * from files where id=?", fid)
        if not f: raise E(404, "Not found")
        access(c, u, f["matter"], EDIT)
        if not f["name"].lower().endswith(".docx"): raise E(422, "Only DOCX can be edited")
        doc = uid(); c.execute("insert into docs values(?,?,?)", (doc, f["matter"], f["name"]))
        c.execute("insert into branches values(?,?,'main',?)", (uid(), doc, commit(c, doc, None, None, u, "import " + fid, rich(io.BytesIO(raw_of(f))))))
    return {"doc": doc}

PATTERNS = {"Effective date": ("effective", r"\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4}"),
            "Liability cap": ("liability", r"INR [\d,]*\d"), "Notice period": ("notice", r"\d+ (?:calendar )?days")}

@app.get("/cases/{m}/table")
def table(m: str, authorization: str = Header(None)):
    with tx() as c:
        access(c, user(c, authorization), m)
        files = c.execute("select * from files where matter=?", (m,)).fetchall()
        fixes = [dict(r) for r in c.execute("select f.field,f.value,u.name,f.ts from fixes f join users u on u.id=f.author where matter=? order by ts", (m,))]
    old = {f["replaces"] for f in files}; rows = {k: [] for k in PATTERNS}; unavailable = []
    for f in files:
        try:
            raw = io.BytesIO(raw_of(f))
            text = " ".join(p.extract_text() for p in PdfReader(raw).pages) if f["name"].lower().endswith(".pdf") else ". ".join(p.text for p in Document(raw).paragraphs)
        except Exception:
            unavailable.append({"file": f["name"], "label": "Source unavailable"}); continue
        for s in re.split(r"(?<=\.)\s+", " ".join(text.split())):
            for k, (word, rx) in PATTERNS.items():
                if word in s.lower():
                    rows[k] += [{"value": v, "file": f["name"], "file_id": f["id"], "sentence": s, "label": "Older version" if f["id"] in old else ""} for v in re.findall(rx, s)]
    return {"unavailable": unavailable, "rows": [{"field": k, "values": v, "corrections": [x for x in fixes if x["field"] == k],
             "status": "Unknown" if not v else "Different values - needs review" if len({x["value"] for x in v}) > 1 else "One value found"} for k, v in rows.items()]}

@app.post("/cases/{m}/table")
def correct(m: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); access(c, u, m, EDIT)
        if d["field"] not in PATTERNS or not d["value"]: raise E(422, "Bad correction")
        c.execute("insert into fixes values(?,?,?,?,?)", (m, d["field"], d["value"], u, time.time())); log(c, u, m, "correction", d["field"])
    return {"ok": True}

@app.get("/cases/{m}/context")
def get_ctx(m: str, authorization: str = Header(None)):
    with tx() as c:
        access(c, user(c, authorization), m)
        return [dict(r) for r in c.execute("select * from ctx where matter=?", (m,))]

@app.post("/cases/{m}/context")
def set_ctx(m: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); access(c, u, m, EDIT); i = d.get("id") or uid()
        c.execute("delete from ctx where id=? and matter=?", (i, m))
        if d.get("text"): c.execute("insert into ctx values(?,?,?,?)", (i, m, d["text"], d.get("source", "")))
        log(c, u, m, "context", i)
    return {"id": i}

@app.get("/cases/{m}/members")
def members(m: str, authorization: str = Header(None)):
    with tx() as c:
        access(c, user(c, authorization), m)
        return {"members": [dict(r) for r in c.execute("select u.id,u.name,m.role from members m join users u on u.id=m.user where matter=?", (m,))],
                "activity": [dict(r) for r in c.execute("select u.name,a.action,a.ref,a.ts from audit a join users u on u.id=a.user where matter=? order by ts desc limit 15", (m,))]}

@app.post("/cases/{m}/members/{member}")
def change_role(m: str, member: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); access(c, u, m, ("partner",))
        if d["role"] not in ALL or member == u: raise E(422, "Not allowed")
        c.execute("update members set role=? where user=? and matter=?", (d["role"], member, m)); log(c, u, m, "role", member)
    return {"ok": True}

@app.post("/cases/{m}/invites")
def invite(m: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); access(c, u, m, ("partner",))
        if d["role"] not in ALL: raise E(422, "Bad role")
        t = secrets.token_urlsafe(24)
        c.execute("insert into invites values(?,?,?,?,?,0)", (digest(t), m, d["role"], d["email"], time.time() + 86400)); log(c, u, m, "invite", d["email"])
    return {"token": t}

@app.post("/invites/accept")
def accept(d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization)
        i = one(c, "select i.* from invites i join users u on u.email=i.email where i.hash=? and u.id=? and used=0 and expires>?", digest(d["token"]), u, time.time())
        if not i: raise E(404, "Invite invalid, expired or already used")
        c.execute("insert or replace into members values(?,?,?)", (u, i["matter"], i["role"]))
        c.execute("update invites set used=1 where hash=?", (i["hash"],)); log(c, u, i["matter"], "invite_accept", u)
    return {"case": i["matter"]}

@app.post("/branches/{bid}/restore")
def restore(bid: str, d: dict, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); b, doc = branch_of(c, u, bid, EDIT)
        if d["base"] != b["head"] or not one(c, "select 1 from versions where id=? and doc=?", d["version"], b["doc"]): raise E(409, "Draft changed; try again")
        v = move_head(c, b, u, "restore " + d["version"], body(c, d["version"])); log(c, u, doc["matter"], "restore", v)
    return {"saved": v}

@app.get("/versions/{v}")
def version(v: str, authorization: str = Header(None)):
    with tx() as c:
        u = user(c, authorization); r = one(c, "select doc from versions where id=?", v)
        if not r: raise E(404, "Not found")
        doc_of(c, u, r["doc"]); return body(c, v)

@app.get("/extra.js")
def extra(): return FileResponse(Path(__file__).with_name("extra.js"))

def seed(pack):
    for f in ("app.db", "secret.key"): (DATA / f).unlink(missing_ok=True)
    key = Fernet.generate_key(); (DATA / "secret.key").write_bytes(key)
    s = json.loads((Path(pack) / "seed_data.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(DATA / "app.db"); db.executescript(SCHEMA); db.close()
    with tx() as c:
        for u in s["users"]:
            salt = os.urandom(16); c.execute("insert into users values(?,?,?,?,?)", (u["id"], u["email"], u["name"], salt, pwhash("demo123", salt)))
        for m in s["matter_memberships"]: c.execute("insert into members values(?,?,?)", (m["user_id"], m["matter_id"], m["role"]))
        for p in sorted((Path(pack) / "sources").iterdir()):
            n = p.name[:2]
            if n == "07": continue  # kept for the source-replacement check
            matter = {"08": "A-RESTRICTED-002", "09": "B-MATTER-001"}.get(n, "A-ACQ-001")
            c.execute("insert into files values(?,?,?,?,'',null)", ("file-" + n, matter, p.name, Fernet(key).encrypt(p.read_bytes())))
            if n == "01":
                cl = rich(p)
                c.execute("insert into docs values('agreement',?,'Acquisition agreement')", (matter,))
                c.execute("insert into branches values('main','agreement','main',?)", (commit(c, "agreement", None, None, "A-PARTNER", "import", cl),))

if __name__ == "__main__" and sys.argv[1:2] == ["seed"]:
    seed(sys.argv[2] if len(sys.argv) > 2 else "sample_data"); print("Seeded. Password for all test users: demo123")
