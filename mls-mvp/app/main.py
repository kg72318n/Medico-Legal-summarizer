"""MLS review app: FastAPI backend serving a plain HTML/JS review screen.

Run:  uvicorn app.main:app --reload   then open http://localhost:8000
"""
import json, time
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from mls import db, output, pipeline
from mls.config import DATA_DIR, IDLE_MINUTES, OUTPUT_SECTIONS
from mls.extractor import extract_case
from mls.validator import validate_case

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="Medico-Legal Summarizer MVP")
db.init()
MAX_UPLOAD_MB = 500


def user_of(x_user):
    return (x_user or "agent").strip()[:40] or "agent"


@app.get("/")
def index():
    return FileResponse(ROOT / "app" / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")


@app.get("/api/cases")
def list_cases():
    cases = db.rows("SELECT * FROM cases ORDER BY id DESC")
    for c in cases:
        c.update(progress(c["id"]))
    return cases


def progress(case_id):
    r = db.one("SELECT COUNT(*) n, SUM(review_complete) done, SUM(CASE WHEN extraction_complete=0 AND include_flag=1 THEN 1 ELSE 0 END) incomplete "
               "FROM review_rows WHERE case_id=? AND include_flag=1", (case_id,))
    pages = db.one("SELECT SUM(page_count) p FROM source_files WHERE case_id=?", (case_id,))
    return {"rows_included": r["n"] or 0, "rows_reviewed": r["done"] or 0, "rows_incomplete": r["incomplete"] or 0,
            "pages": pages["p"] or 0}


@app.post("/api/cases")
async def create_case(name: str = Form(...), client: str = Form(""), claimant: str = Form(""),
                      date_of_injury: str = Form(""), files: list[UploadFile] = File(...),
                      x_user: str | None = Header(None)):
    uploads = []
    for f in files:
        data = await f.read()
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, f"{f.filename}: not a PDF file")
        if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(400, f"{f.filename}: larger than {MAX_UPLOAD_MB} MB")
        try:
            from pypdf import PdfReader
            import io
            rd = PdfReader(io.BytesIO(data))
            if rd.is_encrypted:
                raise HTTPException(400, f"{f.filename}: encrypted PDF, please upload an unlocked copy")
            len(rd.pages)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, f"{f.filename}: the PDF could not be read (corrupt?)")
        uploads.append((f.filename, data))
    cid = pipeline.create_case(name, client, claimant, date_of_injury, uploads)
    db.audit(cid, "upload", {"files": [u[0] for u in uploads]}, user_of(x_user))
    pipeline.process_async(cid)
    return {"id": cid}


@app.post("/api/cases/demo")
def demo_case(x_user: str | None = Header(None)):
    """Create a case from a freshly generated synthetic bundle."""
    import subprocess, sys
    path = DATA_DIR / "demo_bundle.pdf"
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_synthetic.py"), str(path)], check=True, cwd=ROOT)
    cid = pipeline.create_case("Demo case (synthetic)", "Test client", "Test Patient A", "01/05/2025", [("demo_bundle.pdf", path)])
    db.audit(cid, "upload", {"files": ["demo_bundle.pdf"]}, user_of(x_user))
    pipeline.process_async(cid)
    return {"id": cid}


@app.get("/api/cases/{case_id}")
def get_case(case_id: int, x_user: str | None = Header(None)):
    case = db.one("SELECT * FROM cases WHERE id=?", (case_id,))
    if not case:
        raise HTTPException(404)
    reports = db.rows("SELECT * FROM reports WHERE case_id=? ORDER BY file_id, start_page", (case_id,))
    rows = db.rows("SELECT * FROM review_rows WHERE case_id=? ORDER BY ord", (case_id,))
    pages = db.rows("SELECT p.file_id, p.page_index, p.page_label, p.handwritten, p.ocr, p.ocr_confidence FROM pages p "
                    "JOIN source_files f ON f.id=p.file_id WHERE f.case_id=?", (case_id,))
    for r in rows:
        r["flags"] = json.loads(r["flags"] or "[]")
        r["low_conf_words"] = json.loads(r["low_conf_words"] or "[]")
    db.audit(case_id, "view", None, user_of(x_user))
    return {"case": case, "sections": OUTPUT_SECTIONS, "reports": reports, "rows": rows, "pages": pages,
            "progress": progress(case_id), "time": work_time(case_id)}


class RowPatch(BaseModel):
    version: int
    edited_output: str | None = None
    clear_edit: bool = False
    include_flag: bool | None = None
    exclude_reason: str | None = None
    review_complete: bool | None = None


@app.patch("/api/rows/{row_id}")
def patch_row(row_id: int, body: RowPatch, x_user: str | None = Header(None)):
    user = user_of(x_user)
    with db.tx() as con:
        r = con.execute("SELECT * FROM review_rows WHERE id=?", (row_id,)).fetchone()
        if not r:
            raise HTTPException(404)
        r = dict(r)
        if r["version"] != body.version:
            return JSONResponse(status_code=409, content={"error": "This row was changed by someone else. Reload to see the newer text.",
                                                          "row": r})
        changes = {}
        if body.clear_edit:
            changes["edited_output"] = None
        elif body.edited_output is not None and body.edited_output != (r["edited_output"] or ""):
            changes["edited_output"] = body.edited_output
            if r["review_complete"] and body.review_complete is None:
                changes["review_complete"] = 0  # an edit after review needs a fresh review
        if body.include_flag is not None and int(body.include_flag) != r["include_flag"]:
            if not body.include_flag and not (body.exclude_reason or "").strip():
                raise HTTPException(400, "Give a reason for leaving this row out.")
            changes["include_flag"] = int(body.include_flag)
            changes["exclude_reason"] = None if body.include_flag else body.exclude_reason.strip()
        if body.review_complete is not None:
            changes["review_complete"] = int(body.review_complete)
            changes["reviewed_by"] = user if body.review_complete else None
            changes["reviewed_at"] = time.time() if body.review_complete else None
        if not changes:
            return {"row": r}
        changes["version"] = r["version"] + 1
        con.execute("UPDATE review_rows SET " + ",".join(f"{k}=?" for k in changes) + " WHERE id=?",
                    (*changes.values(), row_id))
        for k, v in changes.items():
            if k in ("edited_output", "include_flag", "exclude_reason", "review_complete"):
                con.execute("INSERT INTO edit_log(row_id,field,old_value,new_value,user,ts) VALUES(?,?,?,?,?,?)",
                            (row_id, k, str(r[k]), str(v), user, time.time()))
        r.update(changes)
    db.audit(r["case_id"], "edit_row", {"row": row_id, "fields": list(changes)}, user)
    validate_case(r["case_id"])
    r = db.one("SELECT * FROM review_rows WHERE id=?", (row_id,))
    r["flags"] = json.loads(r["flags"] or "[]"); r["low_conf_words"] = json.loads(r["low_conf_words"] or "[]")
    return {"row": r}


class ReportPatch(BaseModel):
    report_type: str | None = None
    doctor: str | None = None
    service_date: str | None = None


@app.patch("/api/reports/{report_id}")
def patch_report(report_id: int, body: ReportPatch, x_user: str | None = Header(None)):
    from mls import rulebook
    rep = db.one("SELECT * FROM reports WHERE id=?", (report_id,))
    if not rep:
        raise HTTPException(404)
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    if "report_type" in changes:
        spec = rulebook.report_types().get(changes["report_type"])
        if spec is None:
            raise HTTPException(400, "Unknown report type")
        changes["output_section"] = spec["output_section"]
    changes["boundary_confirmed"] = 1
    with db.tx() as con:
        con.execute("UPDATE reports SET " + ",".join(f"{k}=?" for k in changes) + " WHERE id=?", (*changes.values(), report_id))
    db.audit(rep["case_id"], "edit_report", changes, user_of(x_user))
    if "report_type" in changes:
        extract_case(rep["case_id"])  # re-extract under the new type
    validate_case(rep["case_id"])
    return {"ok": True}


@app.get("/api/report-types")
def report_types():
    from mls import rulebook
    return sorted(rulebook.report_types().keys())


@app.get("/api/pages/{file_id}/{page_index}.png")
def page_image(file_id: int, page_index: int):
    p = db.one("SELECT image_path FROM pages WHERE file_id=? AND page_index=?", (file_id, page_index))
    if not p:
        raise HTTPException(404)
    return FileResponse(p["image_path"], media_type="image/png")


@app.post("/api/cases/{case_id}/generate")
def generate(case_id: int, x_user: str | None = Header(None)):
    validate_case(case_id)  # re-check before building
    pr = progress(case_id)
    if pr["rows_reviewed"] < pr["rows_included"]:
        raise HTTPException(400, f"{pr['rows_included'] - pr['rows_reviewed']} included rows still need review.")
    res = output.generate(case_id)
    db.audit(case_id, "generate", res, user_of(x_user))
    if not res["links_ok"]:
        raise HTTPException(500, "Link check failed; see link_check.json in the package.")
    return res


@app.get("/api/cases/{case_id}/download")
def download(case_id: int, x_user: str | None = Header(None)):
    c = db.one("SELECT output_path FROM cases WHERE id=?", (case_id,))
    if not c or not c["output_path"]:
        raise HTTPException(404, "Generate the summary first.")
    db.audit(case_id, "download", None, user_of(x_user))
    return FileResponse(c["output_path"], filename=Path(c["output_path"]).name)


def work_time(case_id):
    """Active minutes per user, from the audit trail (gaps over the idle limit don't count)."""
    ev = db.rows("SELECT user, ts FROM audit WHERE case_id=? AND action IN ('view','edit_row','edit_report','generate','heartbeat') ORDER BY user, ts", (case_id,))
    out, last = {}, {}
    for e in ev:
        u, t = e["user"], e["ts"]
        if u in last and t - last[u] <= IDLE_MINUTES * 60:
            out[u] = out.get(u, 0) + (t - last[u])
        last[u] = t
    return {u: round(s / 60, 1) for u, s in out.items()}


@app.post("/api/cases/{case_id}/heartbeat")
def heartbeat(case_id: int, x_user: str | None = Header(None)):
    db.audit(case_id, "heartbeat", None, user_of(x_user))
    return {"ok": True}
