# Medico-Legal Summarizer: MVP

A working prototype of the MLS workflow: upload a records PDF, let the pipeline split it into reports and pull out each rulebook section, review every row on one screen next to the source page, then generate a hyperlinked Word/PDF summary package.

The extraction rules come from the solution tracker (`config/rulebook.yaml`, built by `tools/build_rulebook.py`). The review screen follows the wireframe columns. The output follows the tracker's formats.

**Use synthetic or de-identified records only.** The demo case is fully synthetic.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then open http://localhost:8000 and click **Load demo case (synthetic records)**.

Optional system tools:
- **Tesseract OCR** reads scanned pages (`brew install tesseract`, `apt install tesseract-ocr`, or the Windows installer). Without it, scanned pages become manual-entry rows.
- **LibreOffice** gives the PDF copy of the summary (`soffice` on PATH). Without it you still get the .docx.
- **A local LLM** writes the summary-type rows. Without one, those rows use an extractive fallback labelled `extractive-fallback`. To use Ollama:
  ```bash
  ollama pull qwen2.5:7b-instruct
  export MLS_LLM_URL=http://localhost:11434/v1
  ```
  Any OpenAI-compatible endpoint works (`MLS_LLM_MODEL`, `MLS_LLM_API_KEY`).

## Run the Streamlit version

The same pipeline also has a Streamlit front end (`streamlit_app.py`):

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Then open http://localhost:8501 and click **Load demo case (synthetic)** in the sidebar. There are three tabs:
- **Review rows**: section picker, filter, and an editable grid. The grid has columns for *Manually edited output*, *Include*, *Exclude reason* and *Reviewed*, and you press **Save changes** to save. Beside it is a panel showing the full text of a row next to its source page.
- **Reports**: how the bundle was split. You can fix a report's type, doctor or date here; changing the type re-runs extraction.
- **Generate summary**: unlocks once every included row is reviewed, then gives you a download button.

**Deploy to Streamlit Community Cloud (free):**
1. Push this folder to a GitHub repo.
2. On share.streamlit.io, choose *New app* and pick the repo and `streamlit_app.py`.
3. `packages.txt` installs Tesseract, so OCR works there.

Two limits on the cloud version:
- The PDF copy of the summary is skipped there, because LibreOffice isn't installed. The Word file is still produced.
- The app's storage is temporary, so cases are lost when the app restarts. That is fine for a demo; use Postgres for anything real.

## The demo, step by step

1. **Load demo case.** It generates a 16-page bundle with 13 reports. The bundle mixes text pages, scans, a handwritten note and a duplicate EKG. Processing takes a few seconds.
2. **Review by section.** The tabs follow the six output sections. Each row shows:
   - the rulebook section and rule (CP = copy, Summary, Manual entry)
   - the extracted text, with low-confidence OCR words highlighted
   - a link that opens the source page on the right
3. **Fix what's wrong.** You can:
   - type into *Manually edited output*
   - untick *Include* (you must give a reason)
   - change a report's type, which re-extracts it under the new rules

   Use the *Show* filter to jump to rows that aren't reviewed yet, rows needing manual entry, or flagged rows.
4. **Tick Reviewed** on every included row. **Generate summary** unlocks once all are done.
5. **Download package.** The zip contains:
   - `Medico_Legal_Summary.docx` and `.pdf`
   - `Sources/` (one PDF per report, linked from the summary)
   - `link_check.json`

## What the pipeline does

| Step | File | What it does |
|---|---|---|
| Read | `mls/reader.py` | Uses the text layer when the page has one, otherwise Tesseract OCR. Flags handwritten or low-quality pages, and keeps a page image and the Bates label. |
| Split | `mls/splitter.py` | Finds report boundaries from title lines. Pulls the date of service and doctor. Flags near-duplicate reports. |
| Extract | `mls/extractor.py` | Applies the rulebook section by section. Copy rows are cut from the page text by code, never rewritten by the model. |
| Validate | `mls/validator.py` | Checks that copy text matches the page exactly, and flags missing dates or doctors, empty rows, unsure OCR words and rules still to confirm. |
| Summarise records | `mls/conditions.py` | Writes "X was mentioned from first – last, a total of N times" lines. Negated mentions don't count. |
| Output | `mls/output.py` | Builds the Word summary with relative links to each report's PDF, a PDF copy, a link check and a zip. |

Every edit is versioned. If two people save the same row, the second one gets a conflict instead of overwriting. Every change is written to `edit_log`, and every action to `audit`. Active review time per user is worked out from the audit trail (idle gaps over 5 minutes don't count).

## Test

```bash
pytest -q
```

The test runs the whole pipeline on the synthetic bundle and checks it against `demo_bundle.truth.json`. It covers:
- report boundaries and types
- the duplicate EKG
- exact copy fidelity
- the handwritten page becoming manual entry
- every link in the generated summary

## Not in the MVP

The following come next:
- login and roles
- encryption at rest
- Postgres
- a job queue
- per-client templates
- the evaluator dashboard
- handwriting recognition

The rules marked `to_confirm` in the rulebook still need sign-off from the operations lead.
