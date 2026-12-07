"""Summarizer for rulebook rows marked Summary / Concise summary.

Uses any OpenAI-compatible endpoint (a local Ollama server by default) when
MLS_LLM_URL is set. Otherwise falls back to the section's first sentences,
labelled "extractive-fallback" so nobody mistakes it for an AI summary.
The model only ever sees one section's text."""
import json, re

import httpx

from .config import LLM_API_KEY, LLM_MODEL, LLM_TIMEOUT, LLM_URL

PROMPT = """You summarize one section of a medical record for a medico-legal summary.
Rules:
- Use ONLY the text below. Do not add facts, opinions or diagnoses that are not in it.
- Write at most {n} short lines, plain sentences, no bullets.
- If the text does not support a summary, reply with exactly: INSUFFICIENT EVIDENCE
Section: {section}
Text:
\"\"\"{text}\"\"\""""


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    return [p for p in parts if p]


def extractive(text, n):
    return sentences(text)[:n]


def summarize(section, text, n):
    """Return (lines, model_version)."""
    if not text.strip():
        return [], "none"
    if LLM_URL:
        try:
            r = httpx.post(LLM_URL.rstrip("/") + "/chat/completions", timeout=LLM_TIMEOUT,
                           headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                           json={"model": LLM_MODEL, "temperature": 0,
                                 "messages": [{"role": "user", "content": PROMPT.format(n=n, section=section, text=text[:12000])}]})
            r.raise_for_status()
            out = r.json()["choices"][0]["message"]["content"].strip()
            lines = [l.strip(" -•\t") for l in out.splitlines() if l.strip()][:n]
            if lines:
                return lines, f"llm:{LLM_MODEL}"
        except Exception:
            pass  # fall through to the labelled fallback
    return extractive(text, n), "extractive-fallback"


def last_lines(text, n=2):
    return sentences(text)[-n:]
