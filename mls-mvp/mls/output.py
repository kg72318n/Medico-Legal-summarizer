"""Output: the medico-legal summary as Word (and PDF where LibreOffice is
installed), packaged in a zip with one PDF per report under Sources/. Every
entry links by relative path to its source report, so links still work after
the zip is delivered. A link checker runs before the zip is released."""
import hashlib, json, re, shutil, subprocess, time, zipfile
from datetime import datetime
from pathlib import Path

import pypdfium2 as pdfium
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from pypdf import PdfReader, PdfWriter

from . import db
from .conditions import summarize_records
from .config import DATA_DIR, OUTPUT_SECTIONS


def add_link(paragraph, target, text):
    r_id = paragraph.part.relate_to(target, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink"); link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r"); rpr = OxmlElement("w:rPr")
    color = OxmlElement("w:color"); color.set(qn("w:val"), "1F4FBF"); rpr.append(color)
    u = OxmlElement("w:u"); u.set(qn("w:val"), "single"); rpr.append(u)
    b = OxmlElement("w:b"); rpr.append(b)
    run.append(rpr)
    t = OxmlElement("w:t"); t.text = text; t.set(qn("xml:space"), "preserve"); run.append(t)
    link.append(run); paragraph._p.append(link)


def short_date(s):
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%m/%d/%y")
        except (TypeError, ValueError):
            pass
    return s or "[date missing]"


def sort_key(rep):
    try:
        return datetime.strptime(rep["service_date"], "%m/%d/%Y")
    except (TypeError, ValueError):
        return datetime.max


def row_text(r):
    if r["edited_output"] is not None and r["edited_output"].strip():
        return r["edited_output"].strip()
    if r["rule"] in ("summary", "concise_summary") and r["output_summary"]:
        return re.sub(r"\s*\(p\.\d+\)", "", r["output_summary"]).replace("\n", " ")
    return r["output_total"]


def generate(case_id):
    case = db.one("SELECT * FROM cases WHERE id=?", (case_id,))
    reports = db.rows("SELECT * FROM reports WHERE case_id=?", (case_id,))
    rows = db.rows("SELECT * FROM review_rows WHERE case_id=? ORDER BY ord", (case_id,))
    files = {f["id"]: f for f in db.rows("SELECT * FROM source_files WHERE case_id=?", (case_id,))}
    out_dir = DATA_DIR / "cases" / str(case_id) / "output"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "Sources").mkdir(parents=True)

    # one PDF per report, named so the folder reads in order
    src_name, n = {}, 0
    for rep in sorted(reports, key=lambda r: (OUTPUT_SECTIONS.index(r["output_section"]) if r["output_section"] in OUTPUT_SECTIONS else 99, sort_key(r))):
        if rep["duplicate_of"]:
            continue
        n += 1
        slug = re.sub(r"[^A-Za-z0-9]+", "_", rep["report_type"]).strip("_")
        name = f"{n:03d}_{slug}_{(rep['service_date'] or 'nodate').replace('/', '-')}.pdf"
        w, reader = PdfWriter(), PdfReader(files[rep["file_id"]]["path"])
        for i in range(rep["start_page"] - 1, rep["end_page"]):
            w.add_page(reader.pages[i])
        with open(out_dir / "Sources" / name, "wb") as fh:
            w.write(fh)
        src_name[rep["id"]] = name

    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(11)
    doc.add_heading("Medico-Legal Summary", 0)
    total_pages = sum(f["page_count"] for f in files.values())
    tbl = doc.add_table(rows=0, cols=2); tbl.style = "Light Grid Accent 1"
    for k, v in [("Case", case["name"]), ("Client", case["client"] or ""), ("Claimant", case["claimant"] or ""),
                 ("Date of injury", case["date_of_injury"] or ""), ("Record pages reviewed", str(total_pages)),
                 ("Generated", datetime.now().strftime("%m/%d/%Y"))]:
        c = tbl.add_row().cells; c[0].text = k; c[1].text = v

    by_report = {}
    for r in rows:
        by_report.setdefault(r["report_id"], []).append(r)
    left_out = []
    links = []
    for section in OUTPUT_SECTIONS:
        reps = sorted([r for r in reports if r["output_section"] == section and not r["duplicate_of"]], key=sort_key)
        doc.add_heading(section.upper(), level=1)
        wrote = False
        for rep in reps:
            inc = [r for r in by_report.get(rep["id"], []) if r["include_flag"] and (row_text(r) or "").strip()]
            for r in by_report.get(rep["id"], []):
                if not r["include_flag"] or not (row_text(r) or "").strip():
                    left_out.append((rep, r))
            if not inc:
                continue
            p = doc.add_paragraph()
            label = f"{short_date(rep['service_date'])}. {rep['doctor'] or '[doctor missing]'}. {rep['report_type']}."
            target = f"Sources/{src_name[rep['id']]}"
            add_link(p, target, label)
            links.append({"report_id": rep["id"], "target": target, "pages": rep["end_page"] - rep["start_page"] + 1})
            for r in inc:
                q = doc.add_paragraph(style="List Bullet")
                q.add_run(f"{r['rulebook_section']}: ").bold = True
                q.add_run(row_text(r))
            wrote = True
        if not wrote:
            doc.add_paragraph("No records in this section.").italic = True

    doc.add_heading("SUMMARY OF ALL MEDICAL RECORDS", level=1)
    for line in summarize_records(case_id) or ["No conditions found."]:
        doc.add_paragraph(line, style="List Bullet")

    doc.add_heading("APPENDIX: ITEMS LEFT OUT", level=1)
    if left_out:
        for rep, r in left_out:
            reason = r["exclude_reason"] or r["incomplete_reason"] or "no text"
            doc.add_paragraph(f"{rep['report_type']} ({short_date(rep['service_date'])}), {r['rulebook_section']}: {reason}",
                              style="List Bullet")
    dups = [r for r in reports if r["duplicate_of"]]
    for rep in dups:
        doc.add_paragraph(f"{rep['report_type']} ({short_date(rep['service_date'])}), pages {rep['start_page']}-{rep['end_page']}: duplicate copy, not repeated",
                          style="List Bullet")
    if not left_out and not dups:
        doc.add_paragraph("Nothing was left out.")

    docx_path = out_dir / "Medico_Legal_Summary.docx"
    doc.save(docx_path)
    pdf_note = to_pdf(docx_path)
    check = check_links(out_dir, links, reports)
    (out_dir / "link_check.json").write_text(json.dumps(check, indent=2))
    zip_path = DATA_DIR / "cases" / str(case_id) / f"MLS_case_{case_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in out_dir.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(out_dir))
    with db.tx() as con:
        con.execute("UPDATE cases SET output_path=?, status='generated' WHERE id=?", (str(zip_path), case_id))
    return {"zip": str(zip_path), "links_ok": check["ok"], "links_checked": check["checked"], "pdf": pdf_note}


def to_pdf(docx_path):
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return "skipped: LibreOffice not installed"
    try:
        subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(docx_path.parent), str(docx_path)],
                       check=True, capture_output=True, timeout=180)
        return "ok"
    except Exception as e:
        return f"failed: {e}"


def check_links(out_dir, links, reports):
    """Every link must point at a file in the package with the right page count,
    and the first page's text must match what was reviewed."""
    reps = {r["id"]: r for r in reports}
    problems = []
    for l in links:
        f = out_dir / l["target"]
        if not f.exists():
            problems.append({"target": l["target"], "problem": "file missing"}); continue
        pdf = pdfium.PdfDocument(str(f))
        if len(pdf) != l["pages"]:
            problems.append({"target": l["target"], "problem": "page count differs"}); continue
        rep = reps[l["report_id"]]
        stored = db.one("SELECT has_text_layer, text_hash FROM pages WHERE file_id=? AND page_index=?", (rep["file_id"], rep["start_page"]))
        if stored and stored["has_text_layer"]:
            t = (pdf[0].get_textpage().get_text_range() or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            if hashlib.sha256(t.encode()).hexdigest()[:16] != stored["text_hash"]:
                problems.append({"target": l["target"], "problem": "page text differs"})
    return {"checked": len(links), "ok": not problems, "problems": problems, "at": time.time()}
