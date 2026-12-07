"""Extractor: turn each report into review rows using the rulebook.

Copy rows are cut from the stored page text by code. The model never writes
copy text. Summary rows go through the summarizer, one section at a time."""
import json, re

from . import db, rulebook
from .config import SUMMARY_LINES
from .summarizer import last_lines, summarize

HEADER_RES = [re.compile(p, re.I) for p in [
    r"^SYNTHETIC HEALTH SYSTEM", r"^Patient:", r"^Date of Service:", r"^Page\s+\d+\s+of\s+\d+", r"^[A-Z]{2,6}-\d{4,}$"]]
HEADING_RE = re.compile(r"^([A-Z][A-Za-z0-9 ,&\-/()']{1,70}?):\s*(.*)$")


def norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def body_lines(pages):
    """(line, page_index) for every non-header line of a report."""
    out = []
    for p in pages:
        for i, line in enumerate(p["text"].splitlines()):
            l = line.strip()
            if not l or any(r.search(l) for r in HEADER_RES):
                continue
            if i < 8 and rulebook.match_title(l):
                continue  # the report title
            l = re.sub(r"\s*\b[A-Z]{2,6}-\d{4,}$", "", l)  # Bates label on the footer line
            l = re.sub(r"^Page\s+\d+\s+of\s+\d+\s*", "", l, flags=re.I)
            if l:
                out.append((l, p["page_index"]))
    return out


EXTRA_HEADINGS = ["Technique", "Indication", "Measurements", "Objective", "Anesthesia", "Description of Procedure",
                  "Comments", "Technical", "Assessment", "Suggestions", "Declaration"]


def known_headings():
    out = {rulebook.norm(h) for h in EXTRA_HEADINGS}
    for spec in rulebook.report_types().values():
        out.update(rulebook.section_names(spec).keys())
    return out


def segments(lines):
    """Split body lines into (heading, text, first_page, pages) by HEADING: lines."""
    segs, cur = [], None
    for l, pg in lines:
        m = HEADING_RE.match(l)
        if m and (m.group(1).upper() == m.group(1) or rulebook.norm(m.group(1)) in known_headings()):
            cur = {"heading": m.group(1), "lines": [m.group(2)] if m.group(2) else [], "page": pg, "pages": {pg}}
            segs.append(cur)
        elif cur is not None:
            cur["lines"].append(l)
            cur["pages"].add(pg)
        else:
            cur = {"heading": "", "lines": [l], "page": pg, "pages": {pg}}
            segs.append(cur)
    for s in segs:
        s["text"] = norm_ws(" ".join(s["lines"]))
    return segs


def extract_case(case_id):
    rb_ver = rulebook.version()
    types = rulebook.report_types()
    reports = db.rows("SELECT * FROM reports WHERE case_id=? ORDER BY file_id, start_page", (case_id,))
    out_rows = []
    for rep in reports:
        pages = db.rows("SELECT * FROM pages WHERE file_id=? AND page_index BETWEEN ? AND ? ORDER BY page_index",
                        (rep["file_id"], rep["start_page"], rep["end_page"]))
        low_words = set()
        for p in pages:
            low_words.update(w.strip(".,:;()").lower() for w in json.loads(p["low_conf_words"] or "[]"))
        handwritten = any(p["handwritten"] for p in pages)
        lines = body_lines(pages)
        segs = segments(lines)
        spec = types.get(rep["report_type"])
        page_span = f"{rep['start_page']}-{rep['end_page']}" if rep["end_page"] != rep["start_page"] else str(rep["start_page"])

        def row(section, rule, complete, reason, total="", summary="", pages_=None, flags=None, model="none"):
            words = set(re.findall(r"[a-z0-9]+", (total + " " + summary).lower()))
            out_rows.append({"report_id": rep["id"], "rulebook_section": section, "rule": rule,
                             "extraction_complete": int(complete), "incomplete_reason": reason,
                             "output_total": total, "output_summary": summary,
                             "source_pages": pages_ or page_span, "flags": json.dumps(flags or []),
                             "low_conf_words": json.dumps(sorted(w for w in low_words if w in words)),
                             "include_flag": 0 if rep["duplicate_of"] else 1,
                             "exclude_reason": "duplicate" if rep["duplicate_of"] else None,
                             "model_version": model})

        if spec is None:
            row("Unclassified report", "to_confirm", 0, "report type not recognised", norm_ws(" ".join(l for l, _ in lines))[:1500])
            continue
        if not spec.get("sections"):
            row("Whole report", "to_confirm", 0, "rule to confirm with SME", norm_ws(" ".join(l for l, _ in lines))[:1500])
            continue
        names = rulebook.section_names(spec)
        by_name = {}
        for s in segs:
            key = names.get(rulebook.norm(s["heading"]))
            if key and key not in by_name:
                by_name[key] = s
        for sec in spec["sections"]:
            name, rule = sec["name"], sec["rule"]
            flags = ["rule to confirm"] if sec.get("to_confirm") else []
            if handwritten or rule == "manual":
                row(name, "manual", 0, "handwritten - manual entry required", flags=flags)
                continue
            if name.lower() == "full":
                text = norm_ws(" ".join(l for l, _ in lines))
                row(name, rule, bool(text), None if text else "no text found", total=text, flags=flags)
                continue
            seg = by_name.get(name)
            if not seg or not seg["text"]:
                row(name, rule, 0, "section not found", flags=flags)
                continue
            pg = ",".join(str(x) for x in sorted(seg["pages"]))
            if rule == "copy":
                row(name, rule, 1, None, total=seg["text"], pages_=pg, flags=flags)
            elif rule == "copy_last_2_lines":
                row(name, rule, 1, None, total=" ".join(last_lines(seg["text"], 2)), pages_=pg, flags=flags)
            else:
                lines_, model = summarize(name, seg["text"], SUMMARY_LINES.get(rule, 3))
                summary = "\n".join(f"{l} (p.{seg['page']})" for l in lines_)
                row(name, rule, bool(lines_), None if lines_ else "summary failed", total=seg["text"],
                    summary=summary, pages_=pg, flags=flags, model=model)
    with db.tx() as con:
        con.execute("DELETE FROM review_rows WHERE case_id=?", (case_id,))
        for i, r in enumerate(out_rows):
            con.execute(
                "INSERT INTO review_rows(report_id,case_id,rulebook_section,rule,extraction_complete,incomplete_reason,"
                "output_total,output_summary,source_pages,flags,low_conf_words,include_flag,exclude_reason,"
                "rulebook_version,model_version,ord) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["report_id"], case_id, r["rulebook_section"], r["rule"], r["extraction_complete"], r["incomplete_reason"],
                 r["output_total"], r["output_summary"], r["source_pages"], r["flags"], r["low_conf_words"],
                 r["include_flag"], r["exclude_reason"], rb_ver, r["model_version"], i))
    return len(out_rows)
