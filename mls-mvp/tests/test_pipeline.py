"""End-to-end check on the synthetic bundle: splitting, copy fidelity, output links."""
import json, os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MLS_DATA_DIR", tempfile.mkdtemp())

from mls import db, pipeline, output  # noqa: E402
from mls.config import DATA_DIR  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))
import make_synthetic  # noqa: E402


def test_demo_bundle_end_to_end():
    db.init()
    pdf = Path(DATA_DIR) / "bundle.pdf"
    make_synthetic.main(str(pdf))
    truth = json.loads(pdf.with_suffix(".truth.json").read_text())
    cid = pipeline.create_case("test", "c", "Test Patient A", "01/05/2025", [("bundle.pdf", pdf)])
    pipeline.process(cid)

    reps = db.rows("SELECT * FROM reports WHERE case_id=? ORDER BY start_page", (cid,))
    got = [(r["start_page"], r["report_type"]) for r in reps]
    want = [(t["start_page"], t["type"]) for t in truth["reports"]]
    assert got == want, f"report boundaries differ:\n{got}\n{want}"
    assert sum(1 for r in reps if r["duplicate_of"]) == 1

    rows = db.rows("SELECT * FROM review_rows WHERE case_id=?", (cid,))
    copy_flags = [r for r in rows if "copy text differs" in (r["flags"] or "")]
    assert not copy_flags, "copy rows must match page text exactly"
    assert any(r["rule"] == "manual" for r in rows), "handwritten page should need manual entry"

    with db.tx() as con:
        con.execute("UPDATE review_rows SET review_complete=1, edited_output=COALESCE(edited_output,'typed by reviewer') "
                    "WHERE case_id=? AND (extraction_complete=0)", (cid,))
        con.execute("UPDATE review_rows SET review_complete=1 WHERE case_id=?", (cid,))
    res = output.generate(cid)
    assert res["links_ok"] and res["links_checked"] >= 10
