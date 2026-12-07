"""Reader: page text from the PDF's own text layer, or OCR for scans.

For each page it stores the text, an OCR confidence, the words OCR was unsure
of, a handwriting/low-quality flag, a page image for the viewer and the
printed page label (e.g. a Bates number)."""
import hashlib, json, re
from pathlib import Path

import pypdfium2 as pdfium

from . import db
from .config import OCR_DPI, PAGE_CONF_THRESHOLD, WORD_CONF_FLAG

try:
    import pytesseract
    pytesseract.get_tesseract_version()
    HAVE_OCR = True
except Exception:  # Tesseract not installed: scanned pages become manual entry
    HAVE_OCR = False

LABEL_RE = re.compile(r"\b([A-Z]{2,6}-\d{4,})\s*$")


def usable_text(text):
    """A text layer is usable if it has a reasonable amount of real words."""
    words = re.findall(r"[A-Za-z]{3,}", text or "")
    return len(words) >= 8


def ocr_page(pil_img):
    data = pytesseract.image_to_data(pil_img, output_type=pytesseract.Output.DICT, config="--psm 4")
    lines, confs, low = {}, [], []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        confs.append(conf)
        if conf < WORD_CONF_FLAG and len(re.sub(r"[^A-Za-z]", "", word)) >= 4:
            low.append(word)
    text = "\n".join(" ".join(ws) for _, ws in sorted(lines.items()))
    mean = sum(confs) / len(confs) if confs else 0.0
    share_low = (len(low) / len(confs)) if confs else 1.0
    return text, mean, low, share_low


def read_file(file_id, pdf_path, img_dir):
    img_dir = Path(img_dir)
    img_dir.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    for idx in range(len(doc)):
        page = doc[idx]
        layer = page.get_textpage().get_text_range() or ""
        layer = layer.replace("\r\n", "\n").replace("\r", "\n")
        img = page.render(scale=OCR_DPI / 72).to_pil()
        thumb = img.copy()
        thumb.thumbnail((1100, 1500))
        img_path = img_dir / f"f{file_id}_p{idx + 1}.png"
        thumb.save(img_path)
        if usable_text(layer):
            text, ocr, conf, low, hand = layer.strip(), 0, 100.0, [], 0
        elif HAVE_OCR:
            text, conf, low, share_low = ocr_page(img.convert("L"))
            ocr = 1
            hand = int(conf < PAGE_CONF_THRESHOLD or share_low > 0.35)
        else:
            text, ocr, conf, low, hand = "", 1, 0.0, [], 1
        last = [l for l in text.splitlines() if l.strip()][-1:] or [""]
        m = LABEL_RE.search(last[0])
        label = m.group(1) if m else str(idx + 1)
        with db.tx() as con:
            con.execute(
                "INSERT OR REPLACE INTO pages(file_id,page_index,page_label,has_text_layer,ocr,text,ocr_confidence,"
                "low_conf_words,handwritten,image_path,text_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (file_id, idx + 1, label, int(not ocr), ocr, text, round(conf, 1), json.dumps(low), hand,
                 str(img_path), hashlib.sha256(text.encode()).hexdigest()[:16]))
    return len(doc)
