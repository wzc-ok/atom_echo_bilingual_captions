"""Route spoken clauses and decide which provisional words are ready for projection."""

import re
from os.path import commonprefix
from difflib import SequenceMatcher

from .speech_review import PresentationTerms
from .caption_text import ProductCatalog
from .translation import DEFAULT_DIRECTION, normalize_direction

HAN_RANGE = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
HAN = re.compile(f"[{HAN_RANGE}]")
LATIN_RUN = re.compile(f"[^{HAN_RANGE}]+")
HAN_RUN = re.compile(f"[{HAN_RANGE}]+")
LATIN = re.compile(r"[A-Za-z]")
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
CLAUSE_CUES = set(("a an the i we you he she it they this that is are was were be do does "
                   "have can will please let turn try thank press connect use start stop "
                   "open close run look keep works ready").split())
OPEN_ENDS = set("a an the to of for with from by via into and or at on in".split())
NEGATIONS = {"not", "no", "never", "don't", "can't", "cannot", "won't", "without", "unless"}
FUNCTION_WORDS = OPEN_ENDS | CLAUSE_CUES | {"me", "him", "her", "them", "my", "your", "our", "their", "of"}
QUALIFIED = re.compile(r"\b(?:not|no|never|without|unless|if|only|before|after)\b|n['’]t\b|\?", re.I)


def direct_english(text, catalog):
    text = catalog.canonicalize(text.strip(), spell_numbers=True)
    text = re.sub(r"\bi\b", "I", text)
    first = next(catalog.mentions(text), None)
    if first and first[0] == 0:
        return text
    return text[:1].upper() + text[1:]


def english_clause(run, catalog, language):
    # Exclude entire product names, even multi-word titles, from the word count.
    words = []
    pos = 0
    for start, end, _ in catalog.mentions(run):
        words.extend(WORD.findall(run[pos:start].lower()))
        pos = end
    words.extend(WORD.findall(run[pos:].lower()))
    return (len(words) == 1 and pos > 0 and words[0] in {"use", "connect", "open", "start", "stop"}
            or len(words) >= 2 and bool(CLAUSE_CUES.intersection(words))
            or len(words) >= 2 and language == "en" and " " in run.strip())


def _join_chunks(chunks):
    chunks = [chunk.strip() for chunk in chunks if chunk and chunk.strip()]
    result = ""
    punctuation = "，。！？；,.;!?"
    for chunk in chunks:
        if not result:
            result = chunk
        elif chunk[0] in punctuation or result[-1] in punctuation:
            result += chunk
        elif HAN.search(result[-1:]) and HAN.search(chunk[:1]):
            result += chunk
        else:
            result += " " + chunk
    return re.sub(r"\s+([，。！？；,.;!?])", r"\1", result)


def bilingual_target(text, catalog, translate_source, language="", direction=DEFAULT_DIRECTION):
    """Translate source-language parts while preserving target-language speech."""
    direction = normalize_direction(direction)
    source = catalog.canonicalize(text)
    if direction == "zh-en":
        if not HAN.search(source):
            return direct_english(source, catalog)
        chunks = []
        pos = 0
        for run in LATIN_RUN.finditer(source):
            # Leave punctuation with the preceding clause, including a Chinese clause
            # ending in a product name ("请使用 Core2。Please turn on the microphone").
            for phrase in re.finditer(r"[^，。！？；,;!?\n]+(?:[，。！？；,;!?]+|$)", run[0]):
                if not english_clause(phrase[0], catalog, language):
                    continue
                start, end = run.start() + phrase.start(), run.start() + phrase.end()
                chinese = source[pos:start].strip()
                if chinese:
                    chunks.append(translate_source(chinese))
                clause = phrase[0].strip().translate(str.maketrans("，。！？；", ",.!?;"))
                chunks.append(direct_english(clause, catalog))
                pos = end
        if not chunks:
            return translate_source(text)
        if source[pos:].strip():
            chunks.append(translate_source(source[pos:].strip()))
        return " ".join(c + "." if i < len(chunks) - 1 and c[-1].isalnum() else c
                        for i, c in enumerate(c.strip() for c in chunks if c.strip()))

    if not LATIN.search(source):
        return source.strip()
    chunks = []
    pos = 0
    for run in HAN_RUN.finditer(source):
        english = source[pos:run.start()]
        if english.strip():
            chunks.append(translate_source(english.strip()) if LATIN.search(english) else english.strip())
        chunks.append(run[0])
        pos = run.end()
    if source[pos:].strip():
        tail = source[pos:].strip()
        chunks.append(translate_source(tail) if LATIN.search(tail) else tail)
    return _join_chunks(chunks)


def bilingual_english(text, catalog, translate_chinese, language=""):
    """Preserve standalone English and English clauses on either side of Mandarin."""
    return bilingual_target(text, catalog, translate_chinese, language, "zh-en")


def agreed_words(left, right):
    """Return the original spelling of the English prefix shared by two updates."""
    end = 0
    for a, b in zip(left.split(), re.finditer(r"\S+", right)):
        if a.strip(".,!?;:").casefold() != b[0].strip(".,!?;:").casefold():
            break
        end = b.end()
    return right[:end].rstrip(".,!?;:")


class ProjectionDraft:
    def __init__(self, direction=DEFAULT_DIRECTION):
        self.direction = normalize_direction(direction)
        self.start = None
        self.previous = ("", "")
        self.shown = ""
        self.terms = PresentationTerms.load()
        self.catalog = ProductCatalog()

    def confirmed_translation(self, previous, current, source):
        prefix = agreed_words(previous, current)
        if not source:
            return ""
        if not previous or QUALIFIED.search(previous) or QUALIFIED.search(current):
            return prefix
        # Mandarin and English can put a time, subject or device at opposite
        # ends. Recover a whole phrase attested by both translations.
        old_words = previous.split()
        old = [w.strip(".,!?;:").casefold() for w in old_words]
        words = current.split()
        new = [w.strip(".,!?;:").casefold() for w in words]
        best = prefix
        for a, b, n in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks():
            if n < 2 or n <= len(best.split()) or not any(w not in FUNCTION_WORDS for w in new[b:b+n]):
                continue
            phrase = " ".join(words[b:b+n]).strip(".,!?;:")
            if (a and b) or any(c.isdigit() for c in phrase):
                # Never lift an isolated instruction out of its context. A
                # product can stand on its own if its spelling is also in the ASR.
                if not any(name.casefold() == phrase.casefold() for _, _, name in self.catalog.mentions(source)):
                    continue
            best = " ".join(old_words[:n]).strip(".,!?;:") if a == 0 and b else phrase
        return best

    def update(self, start, source, english, final):
        if final or self.start != start:
            self.start = start
            self.previous = ("", "")
            self.shown = ""
        if final:
            return source, english

        if self.direction == "en-zh":
            previous_source, previous_target = self.previous
            stable_source = commonprefix((previous_source, source))
            candidate = commonprefix((previous_target, english)).strip()
            self.previous = source, english
            if len(candidate) < 2 or candidate == self.shown:
                return None
            self.shown = candidate
            return stable_source, candidate

        prev_source, prev_english = self.previous
        self.previous = source, english
        chinese = bool(HAN.search(source))
        if chinese:
            stable_source = commonprefix((prev_source, source))
            candidate = self.confirmed_translation(prev_english, english, stable_source)
        else:
            candidate, stable_source = english, source
            if self.shown:
                shared = agreed_words(self.shown, candidate)
                if shared.casefold() != self.shown.casefold():
                    # Only project the confirmed part of a revised spelling.
                    candidate = agreed_words(prev_english, candidate)
                    if len(candidate.split()) <= len(shared.split()):
                        return None

        suspects = self.terms.candidates(candidate, provisional=True)
        if suspects:
            cut = min(a for a, _, _ in suspects)
            candidate = candidate[:cut].rstrip()
        words = candidate.split()
        while words and words[-1].lower().strip(".,!?") in OPEN_ENDS:
            if len(words) >= 2 and words[-1].lower() == "on" and words[-2].lower() in {"turn", "switch", "power"}:
                break
            words.pop()
        if not words or words[-1].lower().strip(".,!?") in NEGATIONS:
            return None
        if len(words) == 1 and not (chinese and stable_source and len(prev_english.split()) == 1
                                    and words[0].casefold().strip(".,!?") not in FUNCTION_WORDS):
            return None
        candidate = " ".join(words).rstrip(".,!?;:")
        if self.shown:
            shared = agreed_words(self.shown, candidate)
            if shared.casefold() == candidate.casefold():
                return None
            if not shared and len(words) < len(self.shown.split()) and not QUALIFIED.search(candidate):
                return None
        self.shown = candidate
        return stable_source, candidate
