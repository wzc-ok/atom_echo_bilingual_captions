"""Stabilize incomplete chip names across streaming drafts and short VAD pauses."""

import re

from .audio import RATE
from .caption_text import CHIP_ALIASES, partial_chip

HARDWARE_WORDS = ("芯片", "微控制器", "处理器", "开发板", "模组", "主控", "单片机", "系列")
HARDWARE = re.compile("|".join(HARDWARE_WORDS))
JOIN_GAP = int(1.2 * RATE)


class ChipCaptionBuffer:
    def __init__(self, catalog):
        self.catalog = catalog
        self.pending = None
        self.pending_reading = None
        self.following = False

    def flush(self):
        events = [self.pending] if self.pending else []
        self.pending = None
        self.pending_reading = None
        self.following = False
        return events

    def advance(self, audio_end, active_start):
        """Expire on the audio clock, even when the speaker stays silent."""
        if self.pending:
            deadline = self.pending[1] + JOIN_GAP
            if audio_end >= deadline and (
                active_start is None or active_start > deadline
                or (not self.following and audio_end - active_start >= 2 * RATE)
            ):
                return self.flush()
        return []

    def continuation(self, text, final):
        """Classify the next ASR hypothesis before joining two subtitle rows."""
        left = self.pending_reading
        start, _ = partial_chip(left)
        tail = left[start:] + " "
        joined = tail + text
        match = next(self.catalog.mentions(joined), None)
        if match and match[0] == 0 and match[1] > len(tail) and match[2] in CHIP_ALIASES:
            rest = joined[match[1]:].lstrip(" ，,。.!！?？")
            if HARDWARE.match(rest) or (not rest and match[2] != "ESP32"):
                return "join"
            # A bare "32" draft can still become "32个接口". Wait for its final.
            if not rest and final and (left == self.pending[2] or HARDWARE.search(left[:start])):
                return "join"
            if not final and any(word.startswith(rest) for word in HARDWARE_WORDS):
                return "wait"
        partial = partial_chip(joined)
        if not final and partial and partial[0] == 0:
            return "wait"
        return "separate"

    def acoustic_reading(self, text, offsets):
        """Keep the original final available when a candidate lacks corroboration."""
        tentative = None
        for i in offsets:
            if i and text[i - 1].isascii() and text[i - 1].isalnum():
                continue
            tail = "e" + text[i + 1:]
            match = next(self.catalog.mentions(tail), None)
            if match and match[0] == 0 and match[2] in CHIP_ALIASES:
                rest = tail[match[1]:].lstrip()
                if HARDWARE.match(rest) or match[2] != "ESP32" or (not rest and HARDWARE.search(text[:i])):
                    text = text[:i] + tail
                    continue
            partial = partial_chip(tail)
            if partial and partial[0] == 0 and (tail != "esp" or HARDWARE.search(text[:i])):
                tentative = text[:i] + tail
        return text, tentative or text

    def push(self, event, esp_offsets=()):
        start, end, text, final = event
        text, reading = self.acoustic_reading(text, esp_offsets)
        events = []
        if self.pending:
            decision = "separate"
            if start <= self.pending[1] + JOIN_GAP:
                decision = self.continuation(text, final)
            if decision == "wait":
                self.following = True
                return []
            if decision == "join":
                self.following = True
                start = self.pending[0]
                text = self.pending_reading + " " + text
                reading = self.pending_reading + " " + reading
                if final:
                    self.flush()
            else:
                events = self.flush()

        partial = partial_chip(reading)
        if partial:
            if final:
                self.pending = (start, end, text, True)
                self.pending_reading = reading
            cut, base = partial
            visible = (reading[:cut] + base).strip()
            if visible:
                events.append((start, end, visible, False))
        else:
            events.append((start, end, text, final))
        return events
