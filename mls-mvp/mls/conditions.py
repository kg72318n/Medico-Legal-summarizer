"""Summary of all medical records: one line per condition with its first and
last date and number of mentions, in the tracker's format, e.g.
"Hypertension was mentioned from 01/10/25 – 06/18/25, a total of 5 times."

Counting unit: one mention per sentence that names the condition. Negated
sentences ("no history of", "denies", "negative for") are not counted.
The condition list and synonyms are a starting point for the SME to own."""
import re
from datetime import datetime

from . import db

CONDITIONS = {
    "Hypertension": ["hypertension", "high blood pressure", "htn"],
    "Lumbar disc herniation": ["disc herniation", "herniated disc", "herniation"],
    "Lumbar radiculopathy": ["radiculopathy"],
    "Obstructive sleep apnea": ["sleep apnea", "osa"],
    "Diabetes": ["diabetes", "diabetic"],
    "Degenerative disc disease": ["degenerative disc", "degenerative disease", "degenerative change"],
    "Low back pain": ["low back pain", "back pain"],
}
NEGATION = re.compile(r"\b(no history of|no evidence of|denies|negative for|without|no)\b[^.]{0,40}$", re.I)


def to_date(s):
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt)
        except (TypeError, ValueError):
            pass
    return None


def summarize_records(case_id):
    found = {}
    reports = db.rows("SELECT * FROM reports WHERE case_id=? AND duplicate_of IS NULL", (case_id,))
    for rep in reports:
        d = to_date(rep["service_date"])
        if not d:
            continue
        ps = db.rows("SELECT text FROM pages WHERE file_id=? AND page_index BETWEEN ? AND ? AND handwritten=0",
                     (rep["file_id"], rep["start_page"], rep["end_page"]))
        text = re.sub(r"\s+", " ", " ".join(p["text"] for p in ps))
        for sent in re.split(r"(?<=[.!?])\s+", text):
            low = sent.lower()
            for cond, terms in CONDITIONS.items():
                for t in terms:
                    m = re.search(r"\b" + re.escape(t) + r"\b", low)
                    if m:
                        if NEGATION.search(low[:m.start()]):
                            break
                        f = found.setdefault(cond, {"dates": [], "count": 0})
                        f["count"] += 1
                        f["dates"].append(d)
                        break
    lines = []
    for cond, f in sorted(found.items(), key=lambda kv: -kv[1]["count"]):
        first, last = min(f["dates"]), max(f["dates"])
        if f["count"] == 1 or first == last and f["count"] == 1:
            lines.append(f"{cond} was mentioned on {first:%m/%d/%y}, a total of 1 time.")
        elif first == last:
            lines.append(f"{cond} was mentioned on {first:%m/%d/%y}, a total of {f['count']} times.")
        else:
            lines.append(f"{cond} was mentioned from {first:%m/%d/%y} – {last:%m/%d/%y}, a total of {f['count']} times.")
    return lines
