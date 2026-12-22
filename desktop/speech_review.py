"""Use short local audio probes for language and a full second read for selected terms."""

import json
import re
from collections import Counter
from difflib import SequenceMatcher

import numpy as np

from .audio import RATE
from .caption_text import (
    CONFIG, CONNECTION, QUANTITY, ProductCatalog, characters, compact, source_digits, typing_instruction,
)
from .keywords import KeywordSpotter


TECH_CONTEXT = re.compile(
    r"开发板|芯片|模块|设备|型号|演示|测试|传感器|接口|麦克风|"
    r"(?<![a-z])(?:boards?|devices?|models?|modules?|demo|test(?:ing)?|sensors?|microphones?|connect)(?![a-z])", re.I)
FAMILY_CLUE = re.compile(r"core|card|puter|atom|echo|stick|st[ai]ck|stamp|dial|paper|capsule|"
                         r"esp|nano|(?:^|[^a-z])m\s*(?:5|five|五)", re.I)
PRODUCT_FAMILY = re.compile(r"^(?:M5|Atom|Core|Cardputer|Stamp|ESP32|UnitV)", re.I)
NEGATION = re.compile(r"\b(?:not|never|without|no)\b|n't\b|[不没无别]", re.I)
SENSOR_CONTEXT = re.compile(
    r"开发板|传感器|引脚|\b(?:gpio|i2c|breadboards?|microcontrollers?|esp32)\b|"
    r"\b(?:connect|wire|plug)\b[^.!?。！？]{0,80}\b(?:boards?|pins?|modules?)\b", re.I)


def comparison_chars(text):
    # ASR punctuation and spaces may differ. Retain spoken Chinese characters
    # (including 点, represented by "." in the catalog) and original offsets.
    return [(ch, a, b) for ch, a, b in characters(text) if ch.isalnum() or text[a].isalnum()]


class PresentationTerms:
    def __init__(self, terms):
        if not isinstance(terms, dict) or any(
            not isinstance(term, str) or not compact(term) or not isinstance(aliases, list)
            or any(not isinstance(alias, str) or not compact(alias) for alias in aliases)
            for term, aliases in terms.items()
        ):
            raise ValueError("presentation-terms.json 请使用「正确写法 → 非空读法字符串的列表」。")
        self.suspects = sorted(
            ((compact(alias), term) for term, aliases in terms.items() for alias in aliases),
            key=lambda item: -len(item[0]),
        )

    @classmethod
    def load(cls):
        return cls(json.loads((CONFIG / "presentation-terms.json").read_text("utf-8")))

    def candidates(self, text, *, provisional=False):
        chars = list(characters(text))
        key = "".join(ch for ch, _, _ in chars)
        found = []
        for alias, term in self.suspects:
            for m in re.finditer(re.escape(alias), key):
                a, b = chars[m.start()][1], chars[m.end() - 1][2]
                if a and text[a-1].isascii() and text[a-1].isalnum():
                    continue
                if re.match(r"[A-Za-z0-9]|[-‐‑][A-Za-z0-9]", text[b:]):
                    continue
                if term == "Type-C" and typing_instruction(text, a, b):
                    continue
                if term in {"sensor", "sensors"} and not SENSOR_CONTEXT.search(text):
                    # The destination ("board") can arrive in the next audio chunk.
                    if not (provisional and re.search(r"\b(?:connect|wire|plug)\b[^.!?]{0,60}$", text[:a], re.I)
                            and re.fullmatch(r"\s*(?:to|into)?\s*(?:a|the|one)?[ .!?]*", text[b:], re.I)):
                        continue
                if (term == "Core2" and text[a:b].casefold() == "core to"
                        and re.match(r"\s+(?:the|a|an|my|your|its|our|this|that)\b", text[b:], re.I)):
                    continue
                if (term == "AiFlow" and text[a:b].casefold() == "i flow"
                        and not re.search(r"\b(?:project|app|code|model|tool|open|use|using|workshop)\b|编程|项目|打开", text, re.I)):
                    continue
                if all(b <= x or a >= y for x, y, _ in found):
                    found.append((a, b, term))
        return found


class SpeechReview:
    def __init__(self, decode, terms, catalog=None, spot=None):
        self.decode = decode
        self.spot = spot
        self.terms = terms
        self.catalog = catalog
        self.start = None
        self.language = ""

    @classmethod
    def from_models(cls, folder, catalog=None):
        import sherpa_onnx

        model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(folder / "model.int8.onnx"), tokens=str(folder / "tokens.txt"),
            num_threads=2, language="auto", use_itn=True, provider="cpu",
        )

        def decode(pcm):
            stream = model.create_stream()
            stream.accept_waveform(RATE, np.frombuffer(pcm, "<i2").astype(np.float32) / 32768)
            model.decode_stream(stream)
            result = stream.result
            return result.lang.removeprefix("<|").removesuffix("|>"), result.text

        keywords = folder.parent / "keywords"
        spot = KeywordSpotter.from_folder(keywords)
        return cls(decode, PresentationTerms.load(), catalog or ProductCatalog(), spot)

    def needs_product_review(self, text):
        if self.catalog is None or not TECH_CONTEXT.search(text):
            return False
        # Only cues outside already recognised products can request another decode.
        start = 0
        for a, b, _ in self.catalog.mentions(text):
            if FAMILY_CLUE.search(text[start:a]):
                return True
            start = b
        return bool(FAMILY_CLUE.search(text[start:]))

    def aligned_product(self, primary, second, hits=()):
        if NEGATION.findall(primary.lower()) != NEGATION.findall(second.lower()):
            return primary
        chars = comparison_chars(primary)
        key = "".join(ch for ch, _, _ in chars)
        other_chars = comparison_chars(second)
        other = "".join(ch for ch, _, _ in other_chars)
        aligned = {}
        for p, s, size in SequenceMatcher(None, key, other, autojunk=False).get_matching_blocks():
            aligned.update((s + i, p + i) for i in range(size))
        replacements = []
        previous_end = 0
        mentions = list(self.catalog.mentions(second))
        for index, (a, b, name) in enumerate(mentions):
            if not PRODUCT_FAMILY.match(name) and name not in hits:
                continue
            begin = next(i for i, (_, left, _) in enumerate(other_chars) if left >= a)
            stop = next((i for i, (_, left, _) in enumerate(other_chars) if left >= b), len(other))
            # Use matching words/characters immediately beside this occurrence.
            # A second product elsewhere in the sentence may also need repair.
            prior = mentions[index - 1][1] if index else 0
            following = mentions[index + 1][0] if index + 1 < len(mentions) else len(second)
            left_width = min(3, len(comparison_chars(second[prior:a])))
            right_width = min(3, len(comparison_chars(second[b:following])))
            left_anchor = range(begin - left_width, begin)
            right_anchor = range(stop, stop + right_width)
            if (begin and not left_anchor) or (stop < len(other) and not right_anchor):
                continue
            if not (left_anchor or right_anchor) or any(i not in aligned for i in (*left_anchor, *right_anchor)):
                continue
            start = aligned[begin - 1] + 1 if begin else 0
            end = aligned[stop] if stop < len(other) else len(key)
            span = key[start:end]
            target = compact(name)
            if (not span or span == target or re.findall(r"\d+", span) != re.findall(r"\d+", target)
                    or SequenceMatcher(None, span, target, autojunk=False).ratio() < .74):
                continue
            # "core as two" can represent Core S2. Do not collapse its spoken S
            # into a base model number even if the second decoder writes Core2.
            spelled_core = re.fullmatch(r"core(as|ess|see|sea)(\d+)", span)
            if spelled_core:
                letter = "s" if spelled_core[1] in {"as", "ess"} else "c"
                if target != "core" + letter + spelled_core[2]:
                    continue
            left, right = chars[start][1], chars[end - 1][2]
            raw = primary[left:right]
            if name == "Type-C" and typing_instruction(primary, left, right):
                continue
            if ((left and re.match(r"[a-z0-9]", primary[left - 1], re.I))
                    or re.match(r"[a-z0-9]|[-‐‑][a-z0-9]", primary[right:], re.I)
                    or re.fullmatch(r"core[a-z]?\d+[a-z]*|esp\d+(?:[a-z]\d+)?", span)
                    or re.fullmatch(r"[a-z]+[a-z0-9-]*\d[a-z0-9-]*", raw, re.I)
                    or any(PRODUCT_FAMILY.match(n) for _, _, n in self.catalog.mentions(raw))):
                continue  # A competing name or an explicit model number wins.
            if left >= previous_end:
                replacements.append((left, right, name))
                previous_end = right
        for left, right, name in reversed(replacements):
            primary = primary[:left] + name + primary[right:]
        return primary

    def acoustic_terms(self, text, hits, suspects):
        # A hit can come from anywhere in the utterance. Require a unique
        # position in the text, and preserve the order heard in the audio.
        occurrences = Counter(term for _, _, term in suspects)
        for mention in self.catalog.mentions(text):
            if mention not in suspects:
                occurrences[mention[2]] += 1
        supported = sorted((a, b, term) for a, b, term in suspects
                           if hits.count(term) == occurrences[term] == 1)
        positions = [hits.index(term) for _, _, term in supported]
        if positions == sorted(positions):
            for a, b, term in reversed(supported):
                text = text[:a] + term + text[b:]
        return text

    def suspect_connector(self, text):
        if not self.catalog or "街道" not in text:
            return None
        names = list(self.catalog.mentions(text))
        if len(names) == 2:
            a, b, _ = names[0]
            c, d, _ = names[1]
            fragments = "\x00".join((text[:a], text[b:c], text[d:]))
            cmd = CONNECTION.fullmatch(QUANTITY.sub(source_digits, fragments))
            if cmd and cmd["verb"] == "街道":
                return text.index("街道", b, c)
        return None

    def inspect(self, start, text, final, pcm):
        if start != self.start:
            self.start, self.language = start, ""
        second = ""
        suspects = self.terms.candidates(text) if final and pcm else []
        hits = self.spot(pcm) if final and pcm and self.spot else []
        if hits and suspects:
            text = self.acoustic_terms(text, hits, suspects)
            suspects = self.terms.candidates(text)
        connector = self.suspect_connector(text) if final and pcm else None
        product_review = final and pcm and self.needs_product_review(text)
        if hits:
            written = {term for _, _, term in self.catalog.mentions(text)}
            product_review = product_review or bool(set(hits) - written)
        if suspects or product_review or connector is not None:
            lang, second = self.decode(pcm)
            self.language = lang
            if (connector is not None and second.count("接到") == 1
                    and NEGATION.findall(text) == NEGATION.findall(second)):
                text = text[:connector] + "接到" + text[connector + 2:]
        elif not self.language and pcm and (final or len(pcm) >= int(.8 * RATE) * 2):
            self.language, _ = self.decode(pcm[:2 * RATE])

        # Accept only the configured span at an aligned position in the second read.
        # All other words, quantities and negations stay with the streaming decoder.
        other_chars = list(characters(second))
        other = "".join(ch for ch, _, _ in other_chars)
        for a, b, term in sorted(suspects, reverse=True):
            target = compact(term)
            offset = len(compact(text[:a]))
            expected = compact(text[:a] + term + text[b:])
            for block in SequenceMatcher(None, expected, other, autojunk=False).get_matching_blocks():
                if block.a > offset or block.a + block.size < offset + len(target):
                    continue
                if block.size == len(target) and (expected != target or other.strip(".,!?，。！？") != target):
                    continue  # Same name elsewhere, without any aligned context.
                other_begin = block.b + offset - block.a
                other_end = other_begin + len(target)
                raw_begin = other_chars[other_begin][1]
                raw_end = other_chars[other_end - 1][2]
                if ((raw_begin and re.match(r"[A-Za-z0-9]", second[raw_begin - 1]))
                        or re.match(r"[A-Za-z0-9]|[-‐‑][A-Za-z0-9]", second[raw_end:])):
                    continue
                if target[-1].isdigit() and re.match(r"[schp]\d", other[other_end:]):
                    continue  # An additional spoken suffix identifies a different chip.
                text = text[:a] + term + text[b:]
                break
        if product_review:
            text = self.aligned_product(text, second, hits)
        lang = self.language
        if final:
            self.start, self.language = None, ""
        return text, lang
