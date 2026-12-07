"""Reviewer actions shared by the Streamlit app: save a row, fix a report, check progress."""
import json, time

from . import db, rulebook
from .extractor import extract_case
from .validator import validate_case


class Conflict(Exception):
    """Someone else saved this row after it was loaded."""


def progress(case_id):
    r = db.one("SELECT COUNT(*) n, SUM(review_complete) done, "
               "SUM(CASE WHEN extraction_complete=0 AND (edited_output IS NULL OR edited_output='') THEN 1 ELSE 0 END) incomplete "
               "FROM review_rows WHERE case_id=? AND include_flag=1", (case_id,))
    p = db.one("SELECT SUM(page_count) p FROM source_files WHERE case_id=?", (case_id,))
    return {"included": r["n"] or 0, "reviewed": r["done"] or 0, "incomplete": r["incomplete"] or 0, "pages": p["p"] or 0}


def save_row(row_id, version, user, edited_output=None, include=None, exclude_reason=None, reviewed=None):
    """Apply a reviewer's changes to one row. Raises Conflict on a stale version, ValueError on a bad change."""
    with db.tx() as con:
        r = dict(con.execute("SELECT * FROM review_rows WHERE id=?", (row_id,)).fetchone())
        if r["version"] != version:
            raise Conflict(f"changed by {r['reviewed_by'] or 'someone else'} since you opened it. Reload to see their version.")
        ch = {}
        if edited_output is not None and edited_output != (r["edited_output"] or ""):
            ch["edited_output"] = edited_output or None
            if r["review_complete"] and reviewed is None:
                ch["review_complete"] = 0  # an edit after review needs a fresh review
        if include is not None and int(include) != r["include_flag"]:
            if not include and not (exclude_reason or "").strip():
                raise ValueError("give a reason for leaving it out.")
            ch["include_flag"] = int(include)
            ch["exclude_reason"] = None if include else exclude_reason.strip()
        elif include is False and exclude_reason is not None and exclude_reason != (r["exclude_reason"] or ""):
            ch["exclude_reason"] = exclude_reason.strip() or r["exclude_reason"]
        if reviewed is not None and int(reviewed) != r["review_complete"]:
            if reviewed and r["include_flag"] and not r["extraction_complete"] and not (ch.get("edited_output") or r["edited_output"]):
                raise ValueError("type the text from the page before approving.")
            ch["review_complete"] = int(reviewed)
            ch["reviewed_by"] = user if reviewed else None
            ch["reviewed_at"] = time.time() if reviewed else None
        if not ch:
            return False
        ch["version"] = r["version"] + 1
        con.execute("UPDATE review_rows SET " + ",".join(f"{k}=?" for k in ch) + " WHERE id=?", (*ch.values(), row_id))
        for k, v in ch.items():
            if k in ("edited_output", "include_flag", "exclude_reason", "review_complete"):
                con.execute("INSERT INTO edit_log(row_id,field,old_value,new_value,user,ts) VALUES(?,?,?,?,?,?)",
                            (row_id, k, str(r[k]), str(v), user, time.time()))
    db.audit(r["case_id"], "edit_row", {"row": row_id, "fields": list(ch)}, user)
    return True


def fix_report(report_id, user, report_type=None, doctor=None, service_date=None):
    rep = db.one("SELECT * FROM reports WHERE id=?", (report_id,))
    ch = {}
    if report_type and report_type != rep["report_type"]:
        spec = rulebook.report_types().get(report_type)
        if spec is None:
            raise ValueError("Unknown report type")
        ch.update(report_type=report_type, output_section=spec["output_section"])
    if doctor is not None and doctor != (rep["doctor"] or ""):
        ch["doctor"] = doctor
    if service_date is not None and service_date != (rep["service_date"] or ""):
        ch["service_date"] = service_date
    if not ch:
        return False
    ch["boundary_confirmed"] = 1
    with db.tx() as con:
        con.execute("UPDATE reports SET " + ",".join(f"{k}=?" for k in ch) + " WHERE id=?", (*ch.values(), report_id))
    db.audit(rep["case_id"], "edit_report", ch, user)
    if "report_type" in ch:
        extract_case(rep["case_id"])  # re-extract under the new type's rules
    validate_case(rep["case_id"])
    return True


def load_rows(case_id):
    rows = db.rows("SELECT r.*, p.report_no, p.report_type, p.doctor, p.service_date, p.output_section, p.start_page, "
                   "p.end_page, p.file_id, p.duplicate_of FROM review_rows r JOIN reports p ON p.id=r.report_id "
                   "WHERE r.case_id=? ORDER BY r.ord", (case_id,))
    for r in rows:
        r["flags"] = json.loads(r["flags"] or "[]")
        r["low_conf_words"] = json.loads(r["low_conf_words"] or "[]")
    return rows


def pipeline_text(r):
    """What the summary would say for this row without any reviewer edit."""
    from .output import row_text
    return row_text(dict(r, edited_output=None)) or ""


def report_docx(report_id):
    """This one report's entry, in the same Word format as the final summary. Returns bytes."""
    import io, re
    from docx import Document
    from docx.shared import Pt
    from .output import row_text, short_date
    rep = db.one("SELECT * FROM reports WHERE id=?", (report_id,))
    rows = db.rows("SELECT * FROM review_rows WHERE report_id=? ORDER BY ord", (report_id,))
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"; doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(rep["output_section"].upper(), level=1)
    p = doc.add_paragraph()
    run = p.add_run(f"{short_date(rep['service_date'])}. {rep['doctor'] or '[doctor missing]'}. {rep['report_type']}.")
    run.bold = True; run.underline = True
    for r in rows:
        if r["include_flag"] and (row_text(r) or "").strip():
            q = doc.add_paragraph(style="List Bullet")
            q.add_run(f"{r['rulebook_section']}: ").bold = True
            q.add_run(row_text(r))
    buf = io.BytesIO(); doc.save(buf)
    return buf.getvalue()
