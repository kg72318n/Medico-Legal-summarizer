"""Generate a synthetic medical-record bundle (PDF) plus its ground truth (JSON).

All people, places and records here are invented test data. The report types
and section names follow the MLS solution tracker (config/rulebook.yaml).

Usage: python tools/make_synthetic.py data/demo_bundle.pdf
"""
import io, json, random, sys
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

W, H = letter
PATIENT = "Test Patient A"
MRN = "SYN-0001"

# Each report: type, title, date, doctor, kind (text | scan | handwritten), sections (heading -> text)
REPORTS = [
    dict(type="Cover letter", title="DECLARATION REGARDING RECORDS", date="06/28/2025", doctor="R. Lane, Records Custodian", kind="text",
         sections={"Declaration": "I declare that the records enclosed were provided to the evaluating physician in compliance with the applicable labor code. The total page count of the documents provided to the physician is listed on the index. I declare under penalty of perjury that the foregoing statements are true and correct."}),
    dict(type="Consultation Report", title="CONSULTATION REPORT", date="01/10/2025", doctor="Dr. Maya Chen, MD", kind="text",
         sections={"Chief Complaint": "Low back pain radiating to the left leg after lifting a heavy box at work on 01/05/2025.",
                   "History of Present Illness": "The patient reports sudden onset of low back pain while lifting at work. Pain is rated 7 out of 10 and worsens with sitting. There is numbness in the left foot. Conservative care with rest and over-the-counter medication gave little relief.",
                   "Past Medical History": "Hypertension, controlled with medication. No history of diabetes.",
                   "Medications": "Lisinopril 10 mg daily. Ibuprofen 400 mg as needed.",
                   "Diagnoses": "1. Lumbar radiculopathy, left. 2. Hypertension.",
                   "Plan": "MRI of the lumbar spine. Physical therapy twice weekly for six weeks. Follow up in four weeks."}),
    dict(type="X-ray", title="X-RAY REPORT: LUMBAR SPINE", date="01/08/2025", doctor="Dr. Omar Haddad, MD", kind="scan",
         sections={"Technique": "AP and lateral views of the lumbar spine.",
                   "Findings": "Mild loss of disc height at L4-L5. No fracture. Alignment is normal.",
                   "Conclusion": "Mild degenerative disc change at L4-L5. No acute osseous abnormality."}),
    dict(type="MRI", title="MRI LUMBAR SPINE WITHOUT CONTRAST", date="01/30/2025", doctor="Dr. Omar Haddad, MD", kind="text",
         sections={"Comparison": "Radiographs of the lumbar spine dated 01/08/2025.",
                   "Technique": "Multiplanar multisequence MRI of the lumbar spine without contrast.",
                   "Findings": "At L4-L5 there is a left paracentral disc herniation measuring 6 mm with contact of the traversing left L5 nerve root. Mild facet arthropathy at L4-L5 and L5-S1. The conus terminates normally at L1. No fracture or marrow lesion. The remaining levels show no significant canal or foraminal narrowing. Paraspinal soft tissues are unremarkable.",
                   "Impression": "1. Left paracentral disc herniation at L4-L5 contacting the left L5 nerve root. 2. Mild facet arthropathy at L4-L5 and L5-S1."}),
    dict(type="EKG", title="ELECTROCARDIOGRAM REPORT", date="02/13/2025", doctor="Dr. Priya Nair, MD", kind="scan",
         sections={"Indication": "Pre-operative evaluation.",
                   "Measurements": "Heart rate 72 bpm. PR interval 160 ms. QRS duration 88 ms. QTc 410 ms.",
                   "Impression": "Normal sinus rhythm. No acute ST or T wave changes. Normal tracing."}),
    dict(type="Operative report", title="OPERATIVE REPORT", date="02/14/2025", doctor="Dr. Samuel Ortiz, MD", kind="text",
         sections={"Preoperative Diagnoses": "Left L4-L5 disc herniation with left L5 radiculopathy.",
                   "Postoperative Diagnoses": "Left L4-L5 disc herniation with left L5 radiculopathy.",
                   "Procedure": "Left L4-L5 microdiscectomy.",
                   "Anesthesia": "General endotracheal anesthesia.",
                   "Description of Procedure": "The patient was placed prone on the operating table. A midline incision was made over L4-L5. The left lamina was exposed and a partial laminotomy was performed. The herniated disc fragment was identified compressing the L5 nerve root and was removed. The nerve root was decompressed and moved freely at the end of the procedure. The wound was irrigated and closed in layers. There were no complications. Estimated blood loss was 50 mL. The patient was taken to recovery in stable condition."}),
    dict(type="Discharge Summary", title="DISCHARGE SUMMARY", date="02/15/2025", doctor="Dr. Samuel Ortiz, MD", kind="text",
         sections={"Hospital course": "The patient underwent an uncomplicated left L4-L5 microdiscectomy on 02/14/2025. Leg pain improved after surgery. Blood pressure was monitored for hypertension and remained stable.",
                   "Diagnosis": "Left L4-L5 disc herniation, status post microdiscectomy.",
                   "Condition on Discharge": "Stable. Ambulating independently.",
                   "Disposition": "Discharged home with outpatient physical therapy."}),
    dict(type="Progress Note", title="PROGRESS NOTE", date="03/02/2025", doctor="Dr. Maya Chen, MD", kind="handwritten",
         sections={}),
    dict(type="Office Visit", title="OFFICE VISIT", date="04/22/2025", doctor="Dr. Maya Chen, MD", kind="text",
         sections={"Subjective": "Six weeks after surgery the patient reports leg pain has resolved. Mild low back stiffness remains. Snoring and daytime sleepiness reported by spouse.",
                   "Objective": "Blood pressure 138/86. Straight leg raise negative. Strength 5 out of 5 in both legs.",
                   "Diagnoses": "1. Status post lumbar microdiscectomy, improving. 2. Hypertension. 3. Suspected sleep apnea.",
                   "Plan": "Continue home exercise program. Refer for sleep study. Recheck blood pressure in three months."}),
    dict(type="Sleep Study", title="SLEEP STUDY REPORT", date="05/09/2025", doctor="Dr. Lena Brooks, MD", kind="scan",
         sections={"Technical": "Full overnight polysomnography with four channels of EEG, EOG, chin EMG, EKG and oximetry.",
                   "Comments": "Loud snoring was noted before CPAP. The patient tolerated CPAP well.",
                   "Conclusion": "1. Moderate obstructive sleep apnea with an apnea-hypopnea index of 22 events per hour. 2. Sleep apnea and snoring resolved with nasal CPAP at 10 cm H2O."}),
    dict(type="Medical-Legal Report", title="MEDICAL-LEGAL REPORT", date="06/18/2025", doctor="Dr. Henry Walsh, MD", kind="text",
         sections={"Job description": "The patient works as a warehouse associate. The job requires lifting boxes of up to 50 pounds, standing for most of an eight-hour shift, and frequent bending.",
                   "History of Present Illness": "On 01/05/2025 the patient felt sharp low back pain while lifting a box at work. Pain spread to the left leg. Imaging showed an L4-L5 disc herniation and the patient underwent microdiscectomy on 02/14/2025 with improvement of leg pain.",
                   "Prior Occupations": "Delivery driver for four years and retail stock clerk for three years.",
                   "Past Medical History": "Hypertension. Moderate obstructive sleep apnea treated with CPAP. No history of diabetes.",
                   "Past Surgical History": "Left L4-L5 microdiscectomy on 02/14/2025. Appendectomy in 2010.",
                   "Social History": "Married with two children. Does not smoke. Drinks alcohol socially on weekends.",
                   "Medications": "Lisinopril 10 mg daily.",
                   "Work History": "Employed with the current employer since 2019 without prior work injuries.",
                   "Diagnoses": "1. Lumbar disc herniation at L4-L5, status post microdiscectomy. 2. Hypertension, non-industrial. 3. Obstructive sleep apnea, non-industrial.",
                   "Discussion of Medical Causation and Apportionment": "The lifting event on 01/05/2025 is consistent with the mechanism of an acute disc herniation. Imaging before the injury is not available, but the mild degenerative change seen on X-ray suggests a pre-existing contribution. Within reasonable medical probability the injury is industrial, with a portion attributable to pre-existing degenerative disease.",
                   "Disability Status": "The patient has reached maximum medical improvement as of 06/18/2025.",
                   "Work Restrictions and Whole Person Impairment": "The patient should avoid lifting more than 25 pounds and avoid repetitive bending. Whole person impairment is rated at 10 percent under the applicable guides.",
                   "Apportionment": "Eighty percent of the permanent disability is apportioned to the industrial injury and twenty percent to pre-existing degenerative disease.",
                   "Future Medical Care": "The patient should have access to physician visits for flare-ups of low back pain, a course of physical therapy of up to twelve sessions per year, and anti-inflammatory medication as needed.",
                   "Vocational Rehabilitation": "The patient is a candidate for a supplemental job displacement benefit if the employer cannot accommodate the lifting restriction."}),
    dict(type="PQME Report", title="PANEL QUALIFIED MEDICAL EVALUATION", date="07/20/2025", doctor="Dr. Grace Kim, MD", kind="scan",
         sections={"DOI": "01/05/2025.",
                   "History of Injury and Presenting Condition": "Low back injury while lifting a box at work, followed by left leg pain and surgery on 02/14/2025.",
                   "Subjective Complaints": "Intermittent low back ache after prolonged standing. No leg pain.",
                   "Diagnoses": "Lumbar disc herniation at L4-L5, status post microdiscectomy.",
                   "Past Medical History": "Hypertension and obstructive sleep apnea.",
                   "Causation": "The mechanism of injury was reviewed with the patient. The records were reviewed in full. The injury arose out of and in the course of employment. Causation is industrial.",
                   "Whole-Person Impairment": "10 percent whole person impairment.",
                   "Apportionment": "80 percent industrial and 20 percent non-industrial.",
                   "Future Medical Treatment": "Physical therapy for flare-ups and anti-inflammatory medication as needed."}),
    # A second copy of the ECG, as often happens in real bundles.
    dict(type="EKG", title="ELECTROCARDIOGRAM REPORT", date="02/13/2025", doctor="Dr. Priya Nair, MD", kind="scan", duplicate_of=4,
         sections={"Indication": "Pre-operative evaluation.",
                   "Measurements": "Heart rate 72 bpm. PR interval 160 ms. QRS duration 88 ms. QTc 410 ms.",
                   "Impression": "Normal sinus rhythm. No acute ST or T wave changes. Normal tracing."}),
]


def draw_report(rep, bates_start):
    """Draw one report as text pages. Returns (pdf bytes, page count)."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    lines = []  # (font, size, text)
    for head, body in rep["sections"].items():
        lines.append(("Helvetica-Bold", 11, head.upper() + ":"))
        for ln in simpleSplit(body, "Helvetica", 11, W - 144):
            lines.append(("Helvetica", 11, ln))
        lines.append(None)
    per_page = 24
    pages = [lines[i:i + per_page] for i in range(0, max(len(lines), 1), per_page)] or [[]]
    n = len(pages)
    for pi, chunk in enumerate(pages):
        y = H - 54
        c.setFont("Helvetica-Bold", 10); c.drawString(72, y, "SYNTHETIC HEALTH SYSTEM - TEST DATA ONLY"); y -= 14
        c.setFont("Helvetica", 10)
        c.drawString(72, y, f"Patient: {PATIENT}    MRN: {MRN}    DOB: 01/01/1970"); y -= 14
        c.drawString(72, y, f"Date of Service: {rep['date']}    Physician: {rep['doctor']}"); y -= 24
        c.setFont("Helvetica-Bold", 14); c.drawString(72, y, rep["title"] + ("" if pi == 0 else " (continued)")); y -= 26
        for item in chunk:
            if item is None:
                y -= 8; continue
            font, size, text = item
            c.setFont(font, size); c.drawString(72, y, text); y -= 15
        c.setFont("Helvetica", 9)
        c.drawString(72, 36, f"Page {pi + 1} of {n}")
        c.drawRightString(W - 72, 36, f"SYN-{bates_start + pi:06d}")
        c.showPage()
    c.save()
    return buf.getvalue(), n


def draw_handwritten(rep, bates_start, rnd):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = H - 54
    c.setFont("Helvetica-Bold", 10); c.drawString(72, y, "SYNTHETIC HEALTH SYSTEM - TEST DATA ONLY"); y -= 14
    c.setFont("Helvetica", 10)
    c.drawString(72, y, f"Patient: {PATIENT}    MRN: {MRN}    DOB: 01/01/1970"); y -= 14
    c.drawString(72, y, f"Date of Service: {rep['date']}    Physician: {rep['doctor']}"); y -= 24
    c.setFont("Helvetica-Bold", 14); c.drawString(72, y, rep["title"]); y -= 30
    c.setLineWidth(1.3)
    for row in range(14):  # pen scribbles that look like handwriting lines
        x = 80; yy = y - row * 28
        p = c.beginPath(); p.moveTo(x, yy)
        while x < W - 120 - rnd.random() * 120:
            x2 = x + rnd.uniform(6, 14)
            p.curveTo(x + 3, yy + rnd.uniform(-9, 9), x2 - 3, yy + rnd.uniform(-9, 9), x2, yy + rnd.uniform(-2, 2))
            x = x2
            if rnd.random() < 0.12:
                x += rnd.uniform(6, 14); p.moveTo(x, yy)
        c.drawPath(p, stroke=1, fill=0)
    c.setFont("Helvetica", 9)
    c.drawString(72, 36, "Page 1 of 1"); c.drawRightString(W - 72, 36, f"SYN-{bates_start:06d}")
    c.showPage(); c.save()
    return buf.getvalue(), 1


def to_scan(pdf_bytes, rnd):
    """Rasterise each page and degrade it slightly, like a fax or scanner copy."""
    doc = pdfium.PdfDocument(pdf_bytes)
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=letter)
    for i in range(len(doc)):
        img = doc[i].render(scale=200 / 72).to_pil().convert("L")
        img = img.rotate(rnd.uniform(-1.2, 1.2), fillcolor=255, expand=False)
        img = img.filter(ImageFilter.GaussianBlur(0.6))
        px = img.load()
        for _ in range(4000):
            x, y = rnd.randrange(img.width), rnd.randrange(img.height)
            px[x, y] = 0 if rnd.random() < 0.5 else 255
        b = io.BytesIO(); img.save(b, "JPEG", quality=60); b.seek(0)
        from reportlab.lib.utils import ImageReader
        c.drawImage(ImageReader(b), 0, 0, W, H)
        c.showPage()
    c.save()
    return out.getvalue()


def main(out_pdf, seed=7):
    rnd = random.Random(seed)
    writer, truth, page = PdfWriter(), [], 1
    for idx, rep in enumerate(REPORTS):
        if rep["kind"] == "handwritten":
            data, n = draw_handwritten(rep, page, rnd)
            data = to_scan(data, rnd)
        else:
            data, n = draw_report(rep, page)
            if rep["kind"] == "scan":
                data = to_scan(data, rnd)
        for p in PdfReader(io.BytesIO(data)).pages:
            writer.add_page(p)
        truth.append({"index": idx, "type": rep["type"], "title": rep["title"], "date": rep["date"], "doctor": rep["doctor"],
                      "kind": rep["kind"], "start_page": page, "end_page": page + n - 1,
                      "duplicate_of": rep.get("duplicate_of"), "sections": rep["sections"]})
        page += n
    Path(out_pdf).parent.mkdir(parents=True, exist_ok=True)
    with open(out_pdf, "wb") as f:
        writer.write(f)
    Path(out_pdf).with_suffix(".truth.json").write_text(json.dumps({"patient": PATIENT, "date_of_injury": "01/05/2025", "pages": page - 1, "reports": truth}, indent=2))
    print(f"wrote {out_pdf} ({page - 1} pages, {len(truth)} reports) and its ground truth")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/demo_bundle.pdf")
