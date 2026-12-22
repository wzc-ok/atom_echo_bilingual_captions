"""Protect spoken product names during translation and format subtitle numbers."""

import json
import re
import unicodedata
from pathlib import Path

import cn2an
from num2words import num2words

CONFIG = Path(__file__).resolve().parents[1] / "config"
DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")
DIGIT_WORDS = "zero one two three four five six seven eight nine".split()
EN_DIGITS = dict(zip(DIGIT_WORDS, "0123456789"))
ZH_NUMBER = r"[负]?[零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二三四五六七八九]+)?"
QUANTITY = re.compile(
    rf"(百分之)({ZH_NUMBER})|({ZH_NUMBER})(?=[个台块只颗件套根节路针脚段次组位秒分米伏瓦克度年月天张本倍])"
)
DEVICE_COUNT = r"(?:(\d{1,6})\s*[台块个只套颗]\s*)?"
CONNECTION = re.compile(
    r"\s*(请)?(不要|别)?(?:把|将)\s*" + DEVICE_COUNT + r"\x00\s*(?P<verb>连接到|接到|街道)\s*"
    + DEVICE_COUNT + r"\x00\s*(?:上|上面)?[。.!！]?\s*"
)
ORDINARY = set("basic gray grey fire tough paper atomic light color angle button unit "
               "can bus fan heart weight catch timer battery scale music calculator "
               "water watering servo thermal earth stamp core capsule relay switch".split())
EN_NUMBER = re.compile(
    r"(?<![\w.])(?P<sign>[-+−]?)(?P<currency>[$£€]?)"
    r"(?P<number>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
    r"(?P<ordinal>st|nd|rd|th)?"
    r"(?P<unit>\s?%|MHz|GHz|kHz|Hz|mAh|mA|mV|kW|mm|cm|km|kg|mg|ms|GB|MB|KB|V|A|W|g)?"
    r"(?!\w|\.[0-9])",
    re.ASCII,
)


def source_digits(match):
    raw = match[2] or match[3]
    if all(ord(c) in DIGITS for c in raw):
        number = raw.translate(DIGITS)
    else:
        try:
            number = str(cn2an.cn2an(raw, "smart"))
        except ValueError:
            return match[0]
    return number + ("%" if match[1] else "")


def characters(text):
    """Yield compact search characters and their original half-open spans."""
    for match in re.finditer(r"[A-Za-z]+|.", text, re.DOTALL):
        word = match[0].lower()
        if word in EN_DIGITS:
            yield EN_DIGITS[word], match.start(), match.end()
            continue
        for i, c in enumerate(match[0], match.start()):
            for ch in unicodedata.normalize("NFKC", c).casefold().translate(DIGITS):
                if not ch.isspace() and ch not in "-_‐‑–":
                    yield "." if ch == "点" else ch, i, i + 1


ESP32_SUFFIXES = ("", "-S2", "-S3", "-C2", "-C3", "-C5", "-C6", "-C61",
                  "-H2", "-P4", "-PICO-D4")
ESP32_BASES = tuple(letters + number for letters in ("ESP", "E.S.P", "E.S.P.")
                    for number in ("32", "三十二", " thirty two"))
CHIP_ALIASES = {"ESP32" + suffix: [base + suffix for base in ESP32_BASES]
                for suffix in ESP32_SUFFIXES}


def compact(text):
    return "".join(ch for ch, _, _ in characters(text))


def typing_instruction(text, start, end):
    return (re.search(r"\b(?:please|can you|could you|should|asked to)\s*$", text[:start], re.I)
            or re.match(r"\s+(?:to (?:continue|proceed)|into the|and press)\b", text[end:], re.I))


# Use the very same spellings for draft prefixes and for final product matching.
_chip_names = {compact(alias) for aliases in CHIP_ALIASES.values() for alias in aliases}
_chip_bases = {compact(base) for base in ESP32_BASES}
_chip_prefixes = {key[:n] for key in _chip_names for n in range(1, len(key))
                  if key[:n].startswith(("esp", "e.s.p"))} - _chip_names
_longest_prefix = max(map(len, _chip_prefixes))


def partial_chip(text):
    """Return (raw start, completed base for display) for an unfinished ESP32 tail."""
    chars = list(characters(text))
    key = "".join(ch for ch, _, _ in chars)
    for i in range(max(0, len(chars) - _longest_prefix), len(chars)):
        tail = key[i:]
        if tail not in _chip_prefixes:
            continue
        start = chars[i][1]
        if start and text[start - 1].isascii() and text[start - 1].isalnum():
            continue
        base = "ESP32" if any(tail.startswith(b) for b in _chip_bases) else ""
        return start, base
    return None


class ProductCatalog:
    def __init__(self):
        names = json.loads((CONFIG / "m5-products.json").read_text("utf-8"))["names"]
        aliases = json.loads((CONFIG / "m5-product-aliases.json").read_text("utf-8"))
        for name, spellings in CHIP_ALIASES.items():
            aliases.setdefault(name, []).extend(spellings)
        self.trie = {}
        for name in dict.fromkeys([*names, *aliases]):
            for alias in [name, *aliases.get(name, [])]:
                node = self.trie
                for c, _, _ in characters(alias):
                    node = node.setdefault(c, {})
                if name not in node.setdefault("", []):
                    node[""].append(name)

    def mentions(self, text):
        chars = list(characters(text))
        i = 0
        while i < len(chars):
            _, start, _ = chars[i]
            if start and text[start - 1].isascii() and text[start - 1].isalnum():
                i += 1
                continue
            node = self.trie
            best = None
            for j in range(i, len(chars)):
                ch, _, end = chars[j]
                node = node.get(ch)
                if node is None:
                    break
                choices = node.get("")
                if not choices or (end < len(text) and text[end].isascii() and text[end].isalnum()):
                    continue
                raw = text[start:end]
                name = next((n for n in choices if n == raw), choices[0])
                if (name == "StopWatch" and raw != name and text.strip() != raw
                        and not re.search(r"M\s*(?:5|five)|主控|型号|这款|开发板|C152", text, re.I)):
                    continue
                if (name == "Type-C" and re.fullmatch(r"type\s+c", raw, re.I)
                        and typing_instruction(text, start, end)):
                    continue  # "Please type C" is a typing instruction.
                numeric_name = not any(c.isalpha() for c in name)
                if numeric_name or (name.casefold() in ORDINARY and text.strip() != raw):
                    context = text[max(0, start - 10):start] + text[end:end + 8]
                    if not re.search(r"m\s*(?:5|五)|模块|型号|控制器|开发板|传感器|产品|这款|介绍|演示", context, re.I):
                        continue
                best = j + 1, end, name
            if best is None:
                i += 1
            else:
                i, end, name = best
                yield start, end, name

    def display_chips(self, text):
        parts = []
        pos = 0
        for start, end, name in self.mentions(text):
            if name in CHIP_ALIASES:
                parts.extend((text[pos:start], name))
                pos = end
        return "".join(parts) + text[pos:]

    def canonicalize(self, text, *, spell_numbers=False):
        """Format product spans verbatim and, for English output, spell prose quantities."""
        prose = english_numbers if spell_numbers else str
        parts = []
        pos = 0
        for start, end, name in self.mentions(text):
            parts.extend((prose(text[pos:start]), name))
            pos = end
        return "".join(parts) + prose(text[pos:])


def english_numbers(text):
    """Spell quantities in translated prose. Product spans bypass this function."""
    def spell(match):
        integer, _, fraction = match["number"].replace(",", "").partition(".")
        integer = integer or "0"
        if (len(integer) > 1 and integer.startswith("0")) or len(integer) > 300:
            words = " ".join(DIGIT_WORDS[int(d)] for d in integer)
        else:
            form = "ordinal" if match["ordinal"] else "cardinal"
            words = num2words(int(integer), to=form)
        if fraction:
            words += " point " + " ".join(DIGIT_WORDS[int(d)] for d in fraction)
        if match["sign"]:
            words = ("plus " if match["sign"] == "+" else "minus ") + words
        if match["currency"]:
            currency = {"$": "dollar", "£": "pound", "€": "euro"}[match["currency"]]
            words += " " + currency + ("" if integer == "1" and not fraction.strip("0") else "s")
        if match["unit"]:
            unit = match["unit"].strip()
            words += " " + ("percent" if unit == "%" else unit)
        return words

    return EN_NUMBER.sub(spell, text)


class CaptionFormatter:
    def __init__(self):
        self.catalog = ProductCatalog()

    def translate(self, text, translate_sentence, glossary=None):
        def ordinary(english):
            for source, replacement in (glossary or {}).items():
                english = english.replace(source, replacement)
            return english_numbers(english)

        fragments, products = [], []
        end = 0
        for start, stop, name in self.catalog.mentions(text):
            fragments.append(QUANTITY.sub(source_digits, text[end:start]))
            products.append(name)
            end = stop
        fragments.append(QUANTITY.sub(source_digits, text[end:]))
        if not products:
            return ordinary(translate_sentence(fragments[0]))
        if len(products) == 2:
            command = CONNECTION.fullmatch("\x00".join(fragments))
            if command and command["verb"] != "街道":
                please, negative, first, _, second = command.groups()
                verb = "do not connect" if negative else "connect"
                words = ["please" if please else "", verb, english_numbers(first or ""), products[0],
                         "to", english_numbers(second or ""), products[1]]
                english = " ".join(word for word in words if word)
                return english[:1].upper() + english[1:] + "."

        # Each occurrence has its own marker, so reordered translations can
        # restore both names correctly, even when a product is mentioned twice.
        if not any(part.strip() for part in fragments):
            return " ".join(products)
        prefix = "ZXQ"
        while prefix.lower() in text.lower():
            prefix += "X"
        by_id = dict(enumerate(products, 7100))
        markers = [prefix + str(key) for key in by_id]
        template = "".join(part + marker for part, marker in zip(fragments, markers)) + fragments[-1]
        translated = translate_sentence(template)
        pattern = re.compile(r"(?<![a-z0-9])" + prefix + r"[ -]*(\d+)s?(?![a-z0-9])", re.I)
        matches = list(pattern.finditer(translated))
        if (sorted(int(m[1]) for m in matches) == list(by_id)
                and prefix.casefold() not in pattern.sub("", translated).casefold()):
            chunks = []
            end = 0
            for match in matches:
                chunks.extend([ordinary(translated[end:match.start()]), by_id[int(match[1])]])
                end = match.end()
            return "".join(chunks) + ordinary(translated[end:])

        # The model occasionally drops, changes or duplicates a marker. Keep
        # the spoken names in source order and translate only the intervening text.
        chunks = []
        for i, part in enumerate(fragments):
            if part.strip():
                if re.search(r"\w", part):
                    fragment = ordinary(translate_sentence(part)).strip()
                    if i < len(products) and part.rstrip()[-1] not in ".!?。！？":
                        fragment = fragment.removesuffix(".")
                    chunks.append(fragment)
                else:
                    chunks.append(unicodedata.normalize("NFKC", part).replace("。", ".").replace("、", ","))
            if i < len(products):
                chunks.append(products[i])
        return re.sub(r"\s+([,.;:!?])", r"\1", " ".join(chunks)).strip()

    def translate_reverse(self, text, translate_sentence):
        """Translate English to Chinese while protecting known product names."""
        fragments, products = [], []
        end = 0
        for start, stop, name in self.catalog.mentions(text):
            fragments.append(text[end:start])
            products.append(name)
            end = stop
        fragments.append(text[end:])
        if not products:
            return translate_sentence(text).strip()
        prefix = "ZXQ"
        while prefix.lower() in text.lower():
            prefix += "X"
        by_id = dict(enumerate(products, 7100))
        markers = [prefix + str(key) for key in by_id]
        template = "".join(part + marker for part, marker in zip(fragments, markers)) + fragments[-1]
        translated = translate_sentence(template)
        pattern = re.compile(r"(?<![a-z0-9])" + prefix + r"[ -]*(\d+)s?(?![a-z0-9])", re.I)
        matches = list(pattern.finditer(translated))
        if sorted(int(m[1]) for m in matches) == list(by_id):
            chunks = []
            end = 0
            for match in matches:
                chunks.extend([translated[end:match.start()], by_id[int(match[1])]])
                end = match.end()
            chunks.append(translated[end:])
            return "".join(chunks).strip()
        return translated.strip()
