"""Medico-Legal Summarizer: Streamlit app.

Run:  streamlit run streamlit_app.py
"""
import html, subprocess, sys
from pathlib import Path

import pandas as pd
import streamlit as st

from mls import db, output, pipeline, review, rulebook
from mls.config import DATA_DIR, OUTPUT_SECTIONS
from mls.validator import validate_case

ROOT = Path(__file__).resolve().parent
st.set_page_config(page_title="Medico-Legal Summarizer", page_icon="⚖️", layout="wide")
db.init()

RULE_LABEL = {"copy": "CP", "copy_last_2_lines": "CP (last 2 lines)", "summary": "Summary",
              "concise_summary": "Concise summary", "manual": "Manual entry", "to_confirm": "To confirm"}

st.markdown("""<style>
.block-container {padding-top: 1.5rem;}
div[data-testid="stMetricValue"] {font-size: 1.4rem;}
.wordpage {background:#fff; border:1px solid #d0d5dd; box-shadow:0 1px 4px rgba(0,0,0,.08); padding:28px 34px;
  overflow-y:auto; font-family: Calibri, Carlito, "Segoe UI", sans-serif; font-size:15px; color:#111; border-radius:4px;}
.wordpage .wh1 {color:#1f3864; font-size:19px; font-weight:700; border-bottom:1px solid #8eaadb; padding-bottom:4px; margin-bottom:14px;}
.wordpage .entry {color:#1F4FBF; font-weight:700; text-decoration:underline; margin:0 0 8px;}
.wordpage ul {margin:0; padding-left:22px;} .wordpage li {margin-bottom:8px; line-height:1.45;}
.wordpage li.out {color:#8a94a3; text-decoration:line-through;}
.wordpage mark {background:#fde68a;} .wordpage .edited {font-size:11px; background:#dbeafe; color:#1e40af; padding:1px 5px; border-radius:3px;}
.wordpage .flag {font-size:11px; background:#fef3c7; color:#7c2d12; padding:1px 5px; border-radius:3px;}
div[data-testid="stSidebarContent"] {font-size: 0.95rem;}
[class*="st-key-nav_"] button {min-height: 0; padding: 3px 10px; justify-content: flex-start; text-align: left;}
[class*="st-key-nav_"] button p {font-size: 0.85rem;}
[class*="st-key-nav_"] {margin-bottom: -8px;}
</style>""", unsafe_allow_html=True)


# ---------------- Sidebar: who, cases, new case ----------------
with st.sidebar:
    st.title("⚖️ MLS")
    user = st.text_input("Reviewer name", value=st.session_state.get("user", "agent")).strip() or "agent"
    st.session_state.user = user

    if st.button("Load demo case (synthetic)", type="primary", use_container_width=True):
        with st.spinner("Generating a synthetic 16-page bundle and processing it…"):
            path = DATA_DIR / "demo_bundle.pdf"
            subprocess.run([sys.executable, str(ROOT / "tools" / "make_synthetic.py"), str(path)], check=True, cwd=ROOT)
            cid = pipeline.create_case("Demo case (synthetic)", "Test client", "Test Patient A", "01/05/2025",
                                       [("demo_bundle.pdf", path)])
            db.audit(cid, "upload", {"files": ["demo_bundle.pdf"]}, user)
            pipeline.process(cid)
        st.session_state.case_id = cid
        st.rerun()

    with st.expander("New case from PDFs"):
        with st.form("new_case", clear_on_submit=True):
            name = st.text_input("Case name", placeholder="WC-0143")
            client = st.text_input("Client")
            claimant = st.text_input("Claimant label", placeholder="Claimant A")
            doi = st.text_input("Date of injury", placeholder="MM/DD/YYYY")
            files = st.file_uploader("Record PDFs", type=["pdf"], accept_multiple_files=True)
            st.caption("Synthetic or de-identified files only.")
            if st.form_submit_button("Upload and process"):
                if not name or not files:
                    st.error("Add a case name and at least one PDF.")
                else:
                    uploads = [(f.name, f.getvalue()) for f in files]
                    bad = [n for n, b in uploads if not b.startswith(b"%PDF")]
                    if bad:
                        st.error(f"Not a PDF: {', '.join(bad)}")
                    else:
                        with st.spinner("Reading, splitting and extracting…"):
                            cid = pipeline.create_case(name, client, claimant, doi, uploads)
                            db.audit(cid, "upload", {"files": [n for n, _ in uploads]}, user)
                            pipeline.process(cid)
                        st.session_state.case_id = cid
                        st.rerun()

    cases = db.rows("SELECT id, name, status FROM cases ORDER BY id DESC")
    if cases:
        ids = [c["id"] for c in cases]
        cur = st.session_state.get("case_id", ids[0])
        st.session_state.case_id = st.radio("Cases", ids, index=ids.index(cur) if cur in ids else 0,
                                            format_func=lambda i: next(f"#{c['id']} {c['name']} · {c['status']}" for c in cases if c["id"] == i))

case_id = st.session_state.get("case_id")
if not case_id:
    st.title("Medico-Legal Summarizer")
    st.info("Click **Load demo case** in the sidebar to try it on synthetic records, or upload your own PDFs.")
    st.stop()

case = db.one("SELECT * FROM cases WHERE id=?", (case_id,))
if case["status"] == "failed":
    st.error(f"Processing failed: {case['message']}")
    st.stop()

# ---------------- Header ----------------
prog = review.progress(case_id)
reports = db.rows("SELECT * FROM reports WHERE case_id=? ORDER BY file_id, start_page", (case_id,))
st.title(case["name"])
st.caption(f"{case['client'] or ''} · Claimant: {case['claimant'] or '—'} · Date of injury: {case['date_of_injury'] or '—'}")
m = st.columns(5)
m[0].metric("Pages", prog["pages"])
m[1].metric("Reports", len(reports))
m[2].metric("Rows reviewed", f"{prog['reviewed']} / {prog['included']}")
m[3].metric("Need manual entry", prog["incomplete"])
m[4].metric("Duplicates found", sum(1 for r in reports if r["duplicate_of"]))
st.progress(prog["reviewed"] / prog["included"] if prog["included"] else 0.0)

tab_review, tab_reports, tab_output = st.tabs(["📝 Review", "📄 How the bundle was split", "📦 Generate summary"])

# ---------------- Review: index | source report | AI summary, editor below ----------------
with tab_review:
    rows = review.load_rows(case_id)
    rows_by_rep = {}
    for r in rows:
        rows_by_rep.setdefault(r["report_id"], []).append(r)
    order = [rep for s in OUTPUT_SECTIONS for rep in sorted((x for x in reports if x["output_section"] == s),
                                                            key=lambda x: (x["start_page"]))]

    def status(rep):
        rs = [r for r in rows_by_rep.get(rep["id"], []) if r["include_flag"]]
        if rs and all(r["review_complete"] for r in rs):
            return "✅"
        if any(not r["extraction_complete"] and not r["edited_output"] for r in rs):
            return "✍️"
        if any(r["flags"] for r in rs):
            return "⚠️"
        return "⬜"

    if order and st.session_state.get("report_id") not in {r["id"] for r in order}:
        st.session_state.report_id = order[0]["id"]
    rep = next((r for r in order if r["id"] == st.session_state.get("report_id")), None)

    PANE_H = 540
    c_index, c_src, c_ai = st.columns([1.05, 1.6, 1.6], gap="small")

    # ---- 1. Index ----
    with c_index:
        st.markdown("**Index**")
        st.caption("✅ approved · ✍️ needs typing · ⚠️ check flags · ⬜ to review")
        with st.container(height=PANE_H):
            for si, section in enumerate(OUTPUT_SECTIONS, 1):
                reps = [r for r in order if r["output_section"] == section]
                done = sum(1 for r in reps if status(r) == "✅")
                st.markdown(f"**{si}. {section}** <span style='color:#6b7280'>({done}/{len(reps)})</span>", unsafe_allow_html=True)
                if not reps:
                    st.caption("No reports")
                for x in reps:
                    label = f"{status(x)} {x['service_date'] or 'no date'} · {x['report_type']}" + (" (dup)" if x["duplicate_of"] else "")
                    if st.button(label, key=f"nav_{x['id']}", use_container_width=True,
                                 type="primary" if rep and x["id"] == rep["id"] else "secondary"):
                        st.session_state.report_id = x["id"]
                        st.rerun()

    if not rep:
        st.info("No reports in this case yet.")
        st.stop()
    rep_rows = rows_by_rep.get(rep["id"], [])

    # ---- 2. Original report ----
    with c_src:
        st.markdown(f"**Original report** · pages {rep['start_page']}–{rep['end_page']}")
        st.caption(f"{rep['report_type']} · {rep['doctor'] or 'doctor missing'} · {rep['service_date'] or 'date missing'}"
                   f" · split confidence {round(rep['boundary_confidence'] * 100)}%")
        with st.container(height=PANE_H):
            for page in range(rep["start_page"], rep["end_page"] + 1):
                pg = db.one("SELECT * FROM pages WHERE file_id=? AND page_index=?", (rep["file_id"], page))
                if pg and pg["image_path"] and Path(pg["image_path"]).exists():
                    note = f"Page {page} · Bates {pg['page_label']} · " + (f"scanned, OCR {pg['ocr_confidence']}%" if pg["ocr"] else "text page")
                    if pg["handwritten"]:
                        note += " · handwritten: type it in below"
                    st.caption(note)
                    st.image(pg["image_path"], use_container_width=True)

    # ---- 3. AI summary, as it will look in the Word file ----
    with c_ai:
        st.markdown("**AI-generated summary** · Word preview")
        from mls.output import row_text, short_date
        def hl(text, words):
            t = html.escape(text)
            for w in words:
                t = t.replace(html.escape(w), f"<mark title='OCR unsure: check the page'>{html.escape(w)}</mark>")
            return t
        bullets = []
        for r in rep_rows:
            txt = row_text(r) or ""
            if r["include_flag"] and txt.strip():
                tag = " <span class='edited'>edited</span>" if r["edited_output"] else ""
                flag = "".join(f" <span class='flag'>⚠ {html.escape(f)}</span>" for f in r["flags"])
                bullets.append(f"<li><b>{html.escape(r['rulebook_section'])}:</b> {hl(txt, r['low_conf_words'])}{tag}{flag}</li>")
            else:
                why = r["exclude_reason"] or r["incomplete_reason"] or "no text"
                bullets.append(f"<li class='out'><b>{html.escape(r['rulebook_section'])}:</b> left out ({html.escape(why)})</li>")
        if rep["duplicate_of"]:
            bullets.insert(0, "<li class='out'>Duplicate of an earlier report: listed in the appendix only.</li>")
        entry = f"{short_date(rep['service_date'])}. {rep['doctor'] or '[doctor missing]'}. {rep['report_type']}."
        st.markdown(f"""
<div class="wordpage" style="height:{PANE_H}px">
  <div class="wh1">{html.escape(rep['output_section'].upper())}</div>
  <p class="entry">{html.escape(entry)}</p>
  <ul>{''.join(bullets)}</ul>
</div>""", unsafe_allow_html=True)
        st.download_button("⬇ This report as .docx", review.report_docx(rep["id"]), use_container_width=True,
                           file_name=f"{rep['report_type'].replace(' ', '_')}_{(rep['service_date'] or 'nodate').replace('/', '-')}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")

    # ---- 4. Reviewer: edit / approve ----
    st.divider()
    idx = [r["id"] for r in order].index(rep["id"])
    h1, h2, h3 = st.columns([4, 1, 1])
    h1.markdown(f"### Review · #{rep['report_no']} {rep['report_type']} {status(rep)}")
    if h2.button("◀ Previous report", use_container_width=True, disabled=idx == 0):
        st.session_state.report_id = order[idx - 1]["id"]; st.rerun()
    if h3.button("Next report ▶", use_container_width=True, disabled=idx == len(order) - 1):
        st.session_state.report_id = order[idx + 1]["id"]; st.rerun()

    with st.form(f"edit_{rep['id']}"):
        inputs = {}
        for r in rep_rows:
            a, b, c = st.columns([1.3, 5, 1.6])
            with a:
                st.markdown(f"**{r['rulebook_section']}**")
                st.caption(RULE_LABEL.get(r["rule"], r["rule"]) + (" · ✅ reviewed" if r["review_complete"] else ""))
                for f in r["flags"]:
                    st.caption(f"⚠ {f}")
            current = r["edited_output"] if r["edited_output"] else review.pipeline_text(r)
            text = b.text_area("Text", value=current, key=f"t_{r['id']}", label_visibility="collapsed",
                               height=max(68, min(220, 22 * (len(current) // 95 + 2))),
                               placeholder="Type the text from the page" if r["rule"] == "manual" else "")
            inc = c.checkbox("Include", value=bool(r["include_flag"]), key=f"i_{r['id']}")
            why = c.text_input("Reason if left out", value=r["exclude_reason"] or "", key=f"w_{r['id']}",
                               placeholder="Reason if left out", label_visibility="collapsed")
            inputs[r["id"]] = (r, text, inc, why)
        f1, f2, _ = st.columns([1, 1.3, 3])
        save = f1.form_submit_button("💾 Save draft", use_container_width=True)
        approve = f2.form_submit_button("✅ Approve report", type="primary", use_container_width=True)

    if save or approve:
        errors, changed = [], 0
        for rid, (r, text, inc, why) in inputs.items():
            base = review.pipeline_text(r)
            edit = "" if text.strip() == base.strip() else text  # unchanged text means no edit
            try:
                if review.save_row(rid, r["version"], user, edited_output=edit, include=inc,
                                   exclude_reason=why, reviewed=True if (approve and inc) else None):
                    changed += 1
            except (review.Conflict, ValueError) as e:
                errors.append(f"**{r['rulebook_section']}**: {e}")
        validate_case(case_id)
        if errors:
            for e in errors:
                st.error(e)
        else:
            if approve:
                nxt = next((x for x in order[idx + 1:] + order[:idx] if status(x) != "✅" and x["id"] != rep["id"]), None)
                if nxt:
                    st.session_state.report_id = nxt["id"]
                st.session_state.flash = f"Approved {rep['report_type']}." + (" Moved to the next report to review." if nxt else " Every report is approved.")
            else:
                st.session_state.flash = f"Saved {changed} change(s)."
            st.rerun()
    if msg := st.session_state.pop("flash", None):
        st.toast(msg)

# ---------------- Reports ----------------
with tab_reports:
    st.caption("Check how the bundle was split. Changing a report's type re-runs extraction with that type's rules.")
    st.dataframe(pd.DataFrame([{
        "Report #": r["report_no"], "Pages": f"{r['start_page']}–{r['end_page']}", "Type": r["report_type"],
        "Output section": r["output_section"], "Date of service": r["service_date"], "Doctor": r["doctor"],
        "Split confidence": f"{round(r['boundary_confidence'] * 100)}%",
        "Duplicate of": next((f"#{x['report_no']}" for x in reports if x["id"] == r["duplicate_of"]), ""),
    } for r in reports]), use_container_width=True, hide_index=True)

    with st.form("fix_report"):
        st.markdown("**Fix a report**")
        rep = st.selectbox("Report", reports, format_func=lambda r: f"#{r['report_no']} {r['report_type']} (p.{r['start_page']})")
        types = sorted(rulebook.report_types().keys())
        c1, c2, c3 = st.columns(3)
        new_type = c1.selectbox("Type", types, index=types.index(rep["report_type"]) if rep["report_type"] in types else 0)
        new_doc = c2.text_input("Doctor", value=rep["doctor"] or "")
        new_date = c3.text_input("Date of service", value=rep["service_date"] or "")
        if st.form_submit_button("Apply"):
            if review.fix_report(rep["id"], user, new_type, new_doc, new_date):
                st.success("Report updated.")
                st.rerun()

# ---------------- Generate ----------------
with tab_output:
    remaining = prog["included"] - prog["reviewed"]
    if remaining:
        st.warning(f"{remaining} included row(s) still need review before the summary can be generated.")
    if st.button("Generate summary", type="primary", disabled=bool(remaining) or not prog["included"]):
        with st.spinner("Building the Word summary, PDF copy and linked source files…"):
            validate_case(case_id)
            res = output.generate(case_id)
            db.audit(case_id, "generate", res, user)
        if res["links_ok"]:
            st.success(f"Summary ready. {res['links_checked']} source links checked, PDF copy: {res['pdf']}.")
        else:
            st.error("Link check failed; see link_check.json in the package.")
        case = db.one("SELECT * FROM cases WHERE id=?", (case_id,))
    if case["output_path"] and Path(case["output_path"]).exists():
        st.download_button("⬇ Download package (.zip)", Path(case["output_path"]).read_bytes(),
                           file_name=Path(case["output_path"]).name, mime="application/zip")
        st.caption("Contains Medico_Legal_Summary.docx and .pdf, a Sources/ folder with one PDF per report, and link_check.json.")

    with st.expander("Summary of all medical records (preview)"):
        from mls.conditions import summarize_records
        for line in summarize_records(case_id):
            st.write("• " + line)
