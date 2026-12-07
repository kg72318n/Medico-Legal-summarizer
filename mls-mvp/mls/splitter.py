"""Splitter: group pages into reports using page features.

Each page is tagged with: a report title it matches in the rulebook, a
"continued" marker, "Page x of y", date of service and physician. A new
report starts where a title appears on a page that isn't a continuation.
Near-duplicate reports (same type, date, doctor and very similar text) are
grouped so the summary doesn't repeat them."""
import difflib, re

from . import db, rulebook

DATE_RE = re.compile(r"Date of Service:\s*(\d{1,2}/\d{1,2}/\d{2,4})", re.I)
DOC_RE = re.compile(r"Physician:\s*([^\n]+?)\s*$", re.I | re.M)
PAGEOF_RE = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.I)


def page_features(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    head = lines[:8]
    title, continued = None, False
    for l in head:
        t = rulebook.match_title(l)
        if t:
            title = t
            continued = "continued" in l.lower()
            break
    m = PAGEOF_RE.search(text)
    page_no = int(m.group(1)) if m else None
    d = DATE_RE.search(text)
    dr = DOC_RE.search(text)
    return {"title": title, "continued": continued, "page_no": page_no,
            "date": d.group(1) if d else None, "doctor": dr.group(1).strip() if dr else None}


def split_case(case_id):
    files = db.rows("SELECT * FROM source_files WHERE case_id=? ORDER BY id", (case_id,))
    types = rulebook.report_types()
    reports = []
    for f in files:
        pages = db.rows("SELECT * FROM pages WHERE file_id=? ORDER BY page_index", (f["id"],))
        cur = None
        for p in pages:
            ft = page_features(p["text"])
            starts = (ft["title"] and not ft["continued"]) or (ft["page_no"] == 1 and cur is not None and not ft["continued"])
            if cur is None or starts:
                conf = 0.95 if ft["title"] and ft["page_no"] in (1, None) else 0.7 if ft["title"] else 0.4
                cur = {"file_id": f["id"], "report_type": ft["title"] or "Unclassified",
                       "doctor": ft["doctor"], "service_date": ft["date"], "start_page": p["page_index"],
                       "end_page": p["page_index"], "boundary_confidence": conf, "texts": [p["text"]]}
                reports.append(cur)
            else:
                cur["end_page"] = p["page_index"]
                cur["texts"].append(p["text"])
                cur["doctor"] = cur["doctor"] or ft["doctor"]
                cur["service_date"] = cur["service_date"] or ft["date"]
    # near-duplicates
    for i, r in enumerate(reports):
        r["duplicate_of"] = None
        for j in range(i):
            q = reports[j]
            if (q["report_type"], q["service_date"], q["doctor"]) == (r["report_type"], r["service_date"], r["doctor"]) \
                    and q.get("duplicate_of") is None:
                ratio = difflib.SequenceMatcher(None, "\n".join(q["texts"]), "\n".join(r["texts"])).ratio()
                if ratio > 0.85:
                    r["duplicate_of"] = j
                    break
    counters, ids = {}, []
    with db.tx() as con:
        con.execute("DELETE FROM reports WHERE case_id=?", (case_id,))
        for r in reports:
            section = types.get(r["report_type"], {}).get("output_section") or "Miscellaneous reports"
            counters[section] = counters.get(section, 0) + 1
            cur = con.execute(
                "INSERT INTO reports(case_id,file_id,output_section,report_no,report_type,doctor,service_date,start_page,"
                "end_page,boundary_confidence,duplicate_of) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (case_id, r["file_id"], section, counters[section], r["report_type"], r["doctor"], r["service_date"],
                 r["start_page"], r["end_page"], r["boundary_confidence"], None))
            ids.append(cur.lastrowid)
        for r, rid in zip(reports, ids):
            if r["duplicate_of"] is not None:
                con.execute("UPDATE reports SET duplicate_of=? WHERE id=?", (ids[r["duplicate_of"]], rid))
    return len(reports)
