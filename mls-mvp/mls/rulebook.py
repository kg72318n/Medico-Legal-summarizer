"""Load the extraction rulebook (built from the MLS solution tracker)."""
import re
from functools import lru_cache

import yaml

from .config import RULEBOOK


@lru_cache
def load():
    return yaml.safe_load(RULEBOOK.read_text())


def version():
    return load().get("version", "v0")


def report_types():
    return load()["report_types"]


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def match_title(line):
    """Return the report type whose title appears in this line, or None."""
    n = " " + norm(line) + " "
    best = None
    for rtype, spec in report_types().items():
        for t in spec.get("titles", []):
            tn = " " + norm(t) + " "
            if tn in n and (best is None or len(tn) > best[1]):
                best = (rtype, len(tn))
    return best[0] if best else None


def section_names(spec):
    """Map of normalised heading -> rulebook section name, including synonyms."""
    out = {}
    for s in spec.get("sections", []):
        out[norm(s["name"])] = s["name"]
        for syn in s.get("synonyms", []) or []:
            out.setdefault(norm(syn), s["name"])
    return out
