"""Build config/rulebook.yaml from the MLS solution tracker workbook.

Usage: python tools/build_rulebook.py path/to/MLS_Solution_Tracker.xlsx
Hyperlinks and status columns in the tracker are ignored.
"""
import sys, re, yaml, openpyxl
from pathlib import Path

SECTION_MAP = {
    "COVER LETTERS": "Cover letters",
    "DIAGNOSTIC REPORTS": "Diagnostic reports",
    "SURGERY/OPERATIVE REPORTS": "Surgery/operative reports",
    "MEDICAL RECORDS": "Medical records",
    "PANEL QUALIFIED MEDICAL EVALUATION": "Medical records",
    "DISABILITY RETIREMENT EVALUATION REPORT": "Miscellaneous reports",
    "VIDEO CONFERENCE DISPOSITION": "Miscellaneous reports",
}
RULE_MAP = {"copy": "copy", "summary": "summary", "concise summary": "concise_summary",
            "copy-last 2 lines": "copy_last_2_lines", "na": "manual"}
# How each report type is recognised on the page (titles seen in records).
TITLES = {
    "Cover letter": ["COVER LETTER", "DECLARATION"],
    "EKG": ["ELECTROCARDIOGRAM", "EKG REPORT", "ECG REPORT"],
    "X-ray": ["X-RAY", "RADIOGRAPH"],
    "2-D Echocardiogram": ["ECHOCARDIOGRAM"],
    "Ultrasound": ["ULTRASOUND"],
    "MRI": ["MRI", "MAGNETIC RESONANCE"],
    "Holter Monitoring Report": ["HOLTER"],
    "Sleep Study": ["SLEEP STUDY", "POLYSOMNOGRAPHY", "SLEEP SUMMARY REPORT"],
    "Imaging and Oncology": ["IMAGING AND ONCOLOGY"],
    "Operative report": ["OPERATIVE REPORT"],
    "Progress Note": ["PROGRESS NOTE"],
    "ENT Summary": ["ENT SUMMARY"],
    "Office Visit": ["OFFICE VISIT"],
    "Consultation Report": ["CONSULTATION REPORT"],
    "Medical-Legal Report": ["MEDICAL-LEGAL REPORT", "MEDICAL LEGAL EVALUATION"],
    "Discharge Summary": ["DISCHARGE SUMMARY"],
    "PQME Report": ["PANEL QUALIFIED MEDICAL EVALUATION", "PQME"],
    "Disability Retirement Evaluation": ["DISABILITY RETIREMENT EVALUATION"],
    "Video Conference Disposition": ["VIDEO CONFERENCE DISPOSITION"],
}
SYNONYMS = {
    "Impression": ["Interpretation", "Assessment"],
    "Conclusion": ["Conclusions"],
    "Findings": ["Finding"],
    "Diagnoses": ["Diagnosis"],
    "Diagnosis": ["Diagnoses"],
    "Chief Complaint": ["CC"],
    "History of Present Illness": ["HPI"],
}

class NoAlias(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True

def main(xlsx, out):
    ws = openpyxl.load_workbook(xlsx, data_only=True).worksheets[0]
    reports, cur_section, cur_report, cur_rule = {}, None, None, None
    for row in ws.iter_rows(min_row=2, values_only=True):
        sec, rep, content, complexity, rule = (row + (None,) * 5)[:5]
        sec = (sec or "").strip()
        if sec.upper().startswith("SUMMARY OF ALL"):
            break
        if sec and sec not in ("(PQME)",):
            key = sec.upper()
            if key.startswith("PANEL QUALIFIED"):
                cur_report = "PQME Report"
            elif key.startswith("DISABILITY RETIREMENT"):
                cur_report = "Disability Retirement Evaluation"
            elif key.startswith("VIDEO CONFERENCE"):
                cur_report = "Video Conference Disposition"
            cur_section = SECTION_MAP.get(key, cur_section)
        if rep == "Report Name":
            continue
        if rep:
            cur_report = rep.strip()
            cur_rule = None
        if cur_report is None:
            continue
        r = reports.setdefault(cur_report, {"output_section": cur_section, "titles": TITLES.get(cur_report, [cur_report.upper()]),
                                            "input": (complexity or "").strip().lower() or None, "sections": []})
        if complexity and r["input"] and complexity.strip().lower() not in r["input"]:
            r["input"] += " or " + complexity.strip().lower()
        rule_raw = (rule or "").strip().lower()
        to_confirm = False
        if rule_raw in RULE_MAP:
            cur_rule = RULE_MAP[rule_raw]
        elif rule_raw:
            to_confirm = True  # e.g. "Only page 1 available"
        elif cur_rule is None:
            to_confirm = True
        if content:
            for name in [n.strip() for n in re.split(r",|&", content) if n.strip()]:
                if any(x["name"] == name for x in r["sections"]):
                    continue
                item = {"name": name, "rule": cur_rule or "copy", "_explicit": bool(rule_raw in RULE_MAP)}
                syn = SYNONYMS.get(name)
                if syn:
                    item["synonyms"] = list(syn)
                if to_confirm:
                    item["to_confirm"] = True
                if (complexity or "").lower() == "handwritten" and rule_raw == "na":
                    item["rule"] = "manual"
                r["sections"].append(item)
    for r in reports.values():
        explicit = {x["rule"] for x in r["sections"] if x["_explicit"]}
        for x in r["sections"]:
            if not x.pop("_explicit") and len(explicit) > 1:
                x["to_confirm"] = True
    doc = {"version": "v0.1", "source": "MLS solution tracker", "report_types": reports,
           "summary_of_all_records": {"line_format": "{condition} was mentioned from {first} – {last}, a total of {count} times.",
                                       "single_format": "{condition} was mentioned on {first}, a total of 1 time."}}
    Path(out).write_text(yaml.dump(doc, Dumper=NoAlias, sort_keys=False, allow_unicode=True))
    print(f"wrote {out}: {len(reports)} report types")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "config/rulebook.yaml")
