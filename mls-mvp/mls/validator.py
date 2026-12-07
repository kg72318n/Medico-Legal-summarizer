"""Validator: checks that run after extraction and again before Generate."""
import json, re

from . import db


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def validate_case(case_id):
    reports = {r["id"]: r for r in db.rows("SELECT * FROM reports WHERE case_id=?", (case_id,))}
    page_text = {}
    for rep in reports.values():
        ps = db.rows("SELECT text FROM pages WHERE file_id=? AND page_index BETWEEN ? AND ?",
                     (rep["file_id"], rep["start_page"], rep["end_page"]))
        page_text[rep["id"]] = norm(" ".join(p["text"] for p in ps))
    issues = 0
    with db.tx() as con:
        for r in db.rows("SELECT * FROM review_rows WHERE case_id=?", (case_id,)):
            flags = [f for f in json.loads(r["flags"] or "[]") if f == "rule to confirm"]
            rep = reports[r["report_id"]]
            text = r["edited_output"] if r["edited_output"] is not None else (r["output_summary"] or r["output_total"])
            if r["include_flag"] and r["extraction_complete"] and not (text or "").strip():
                flags.append("included row has no text")
            if not rep["service_date"]:
                flags.append("date of service missing")
            if not rep["doctor"]:
                flags.append("doctor missing")
            # Copy fidelity: an unedited copy row must appear word for word in its pages.
            if r["rule"] in ("copy", "copy_last_2_lines") and r["output_total"] and r["edited_output"] is None:
                if norm(r["output_total"]) not in page_text[rep["id"]]:
                    flags.append("copy text differs from page text")
            if json.loads(r["low_conf_words"] or "[]"):
                flags.append("OCR unsure of some words")
            issues += len(flags)
            con.execute("UPDATE review_rows SET flags=? WHERE id=?", (json.dumps(flags), r["id"]))
    return issues
