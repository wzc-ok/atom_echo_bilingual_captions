"""Mask English profanity in presentation text, including mixed Chinese/English."""

import re
from functools import lru_cache
from pathlib import Path

SETTING = "subtitle/filterEnglishProfanity"
WORD_LIST = Path(__file__).resolve().parents[1] / "config" / "english-profanity.txt"


@lru_cache(maxsize=1)
def _pattern():
    terms = {
        line.strip().lower()
        for line in WORD_LIST.read_text("utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    phrases = [
        r"[\s‐‑–-]+".join(re.escape(word) for word in term.split())
        for term in sorted(terms, key=len, reverse=True)
    ]
    # ASCII boundaries allow an English match next to Chinese text.
    alternatives = "|".join(phrases) or r"(?!)"
    return re.compile(r"(?<![a-z0-9])(?:" + alternatives + r")(?![a-z0-9])", re.I | re.ASCII)


def caption_text(zh, en, enabled):
    if not enabled:
        return zh, en
    pattern = _pattern()
    return pattern.sub("***", zh), pattern.sub("***", en)
