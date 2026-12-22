"""Review each completed local utterance with its original audio and the Doubao glossary."""

import queue
import re
import threading
from time import sleep

from .audio import RATE
from .bilingual import HAN
from .cloud_config import cloud_terms
from .cloud_engine import CloudEngine
from .translation import DEFAULT_DIRECTION, normalize_direction

# A voltage instruction can arrive in a separate clause from the device
# name. Let the same reviewer handle its value, unit and polarity together.
VOLTAGE = re.compile(r"(?:[零〇一二两三四五六七八九十百千万点\d]+(?:\.\d+)?)\s*(?:毫?伏|m?v(?:olts?)?(?![a-z]))", re.I)


class CloudReview:
    def __init__(self, caption, credentials, *, direction=DEFAULT_DIRECTION):
        self.caption = caption
        self.credentials = credentials
        self.direction = normalize_direction(direction)
        self.terms = cloud_terms(self.direction)
        patterns = []
        for term in set(self.terms) | set(self.terms.values()):
            # Latin identifiers need word boundaries even when adjacent to Han.
            left = r"(?<![a-z0-9])" if term[0].isascii() and term[0].isalnum() else ""
            right = r"(?![a-z0-9])" if term[-1].isascii() and term[-1].isalnum() else ""
            patterns.append(left + re.escape(term) + right)
        self.term_pattern = re.compile("|".join(patterns), re.I) if patterns else None
        self.jobs = queue.Queue(maxsize=10)
        self.worker = None
        self.error = None

    def contains_term(self, source):
        return bool(VOLTAGE.search(source) or (self.term_pattern and self.term_pattern.search(source)))

    def submit(self, start, end, pcm):
        self.check()
        if not pcm:
            raise RuntimeError("缺少本句原声，无法完成云端复核")
        if self.worker is None:
            self.worker = threading.Thread(target=self.run, name="doubao-review", daemon=True)
            self.worker.start()
        try:
            self.jobs.put_nowait((start, end, pcm))
        except queue.Full:
            raise RuntimeError("云端复核积压，本句尚未定稿") from None

    def run(self):
        try:
            self.review_sentences()
        except Exception as exc:  # Report failures on the session thread.
            self.error = exc

    def review_sentences(self):
        rows = {}

        def translation():
            ordered = [rows[onset] for onset in sorted(rows)]
            source = ordered[0][0]
            for fragment, _ in ordered[1:]:
                join_chinese = HAN.match(fragment) and (HAN.match(source[-1:]) or source.endswith(tuple("，。！？；：")))
                source += ("" if join_chinese else " ") + fragment
            return source, " ".join(en for _, en in ordered)

        def collect(onset, stop, source, english, final):
            if final:
                rows[onset] = (source, english)
                # AST sometimes finishes a subclause well before it finishes
                # the rest of the review. Use the same key as the eventual final.
                if (stop - preroll) * RATE < end - start - RATE * .6:
                    self.caption(start / RATE, end / RATE, *translation(), False)

        engine = CloudEngine(
            "doubao", collect, lambda _: None, self.credentials,
            terms=self.terms, direction=self.direction,
        )
        packet_bytes = RATE * 80 // 1000 * 2
        try:
            while (job := self.jobs.get()) is not None:
                start, end, pcm = job
                rows.clear()
                preroll = 0
                # Each local segment owns its AST session. The provider may
                # subdivide it; all returned finals refer to this one draft.
                for offset in range(0, len(pcm), packet_bytes):
                    engine.feed(offset // 2, pcm[offset:offset + packet_bytes])
                engine.boundary()
                if not rows:
                    # A rapid short upload can finish before AST detects speech.
                    # Retry an empty result once with silence at the edges and
                    # time between packets. Keep exported times on the device clock.
                    preroll = .5
                    retry_pcm = bytes(RATE) + pcm + bytes(2 * RATE)
                    for offset in range(0, len(retry_pcm), packet_bytes):
                        engine.feed(offset // 2, retry_pcm[offset:offset + packet_bytes])
                        sleep(.04)
                    engine.boundary()
                    if not rows:
                        raise RuntimeError(f"{start / RATE:.1f} 秒处的语句没有收到云端定稿")
                self.caption(start / RATE, end / RATE, *translation(), True)
        finally:
            engine.close()

    def check(self):
        if self.error is not None:
            raise RuntimeError(f"豆包云端复核失败：{self.error}") from self.error

    def close(self):
        # The local translation worker has finished submitting before close.
        if self.worker is not None:
            while self.worker.is_alive():
                try:
                    self.jobs.put(None, timeout=0.1)
                    break
                except queue.Full:
                    continue
            self.worker.join()
        self.check()
