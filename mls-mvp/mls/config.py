"""Settings. Override any of these with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("MLS_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("MLS_DB", DATA_DIR / "mls.db"))
RULEBOOK = Path(os.getenv("MLS_RULEBOOK", ROOT / "config" / "rulebook.yaml"))

# OCR: a page whose mean word confidence is below this is "low quality";
# words below WORD_CONF_FLAG are highlighted for the agent.
OCR_DPI = int(os.getenv("MLS_OCR_DPI", 200))
PAGE_CONF_THRESHOLD = float(os.getenv("MLS_PAGE_CONF", 60))
WORD_CONF_FLAG = float(os.getenv("MLS_WORD_CONF", 70))

# Optional LLM for Summary rows: any OpenAI-compatible endpoint, e.g. a local
# Ollama server at http://localhost:11434/v1 . Leave unset to use the
# extractive fallback (first sentences of the section, clearly labelled).
LLM_URL = os.getenv("MLS_LLM_URL", "")
LLM_MODEL = os.getenv("MLS_LLM_MODEL", "qwen2.5:7b-instruct")
LLM_API_KEY = os.getenv("MLS_LLM_API_KEY", "ollama")
LLM_TIMEOUT = float(os.getenv("MLS_LLM_TIMEOUT", 120))

SUMMARY_LINES = {"summary": 3, "concise_summary": 2}
IDLE_MINUTES = 5  # gaps longer than this don't count as working time

OUTPUT_SECTIONS = [
    "Cover letters",
    "Diagnostic reports",
    "Surgery/operative reports",
    "Medical records",
    "Non-medical records",
    "Miscellaneous reports",
]

DATA_DIR.mkdir(parents=True, exist_ok=True)
