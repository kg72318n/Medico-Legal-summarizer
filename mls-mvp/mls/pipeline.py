"""Run a case through Reader -> Splitter -> Extractor -> Validator."""
import hashlib, shutil, threading, time, traceback
from pathlib import Path

from . import db, reader
from .config import DATA_DIR
from .extractor import extract_case
from .splitter import split_case
from .validator import validate_case


def set_status(case_id, status, message=""):
    with db.tx() as con:
        con.execute("UPDATE cases SET status=?, message=? WHERE id=?", (status, message, case_id))


def create_case(name, client, claimant, doi, uploads):
    """uploads: list of (file_name, bytes or source path)."""
    with db.tx() as con:
        cid = con.execute("INSERT INTO cases(name,client,claimant,date_of_injury,status,created_at) VALUES(?,?,?,?,?,?)",
                          (name, client, claimant, doi, "uploaded", time.time())).lastrowid
    folder = DATA_DIR / "cases" / str(cid) / "files"
    folder.mkdir(parents=True, exist_ok=True)
    for fname, data in uploads:
        dest = folder / Path(fname).name
        if isinstance(data, (bytes, bytearray)):
            dest.write_bytes(data)
        else:
            shutil.copy(data, dest)
        sha = hashlib.sha256(dest.read_bytes()).hexdigest()
        with db.tx() as con:
            con.execute("INSERT INTO source_files(case_id,file_name,path,sha256) VALUES(?,?,?,?)", (cid, dest.name, str(dest), sha))
    db.audit(cid, "case_created", {"files": [u[0] for u in uploads]})
    return cid


def process(case_id):
    try:
        set_status(case_id, "processing", "Reading pages")
        img_dir = DATA_DIR / "cases" / str(case_id) / "pages"
        for f in db.rows("SELECT * FROM source_files WHERE case_id=?", (case_id,)):
            n = reader.read_file(f["id"], f["path"], img_dir)
            with db.tx() as con:
                con.execute("UPDATE source_files SET page_count=? WHERE id=?", (n, f["id"]))
        set_status(case_id, "processing", "Splitting into reports")
        split_case(case_id)
        set_status(case_id, "processing", "Extracting sections")
        extract_case(case_id)
        validate_case(case_id)
        set_status(case_id, "in review", "")
        db.audit(case_id, "processed")
    except Exception as e:
        traceback.print_exc()
        set_status(case_id, "failed", str(e))


def process_async(case_id):
    threading.Thread(target=process, args=(case_id,), daemon=True).start()
