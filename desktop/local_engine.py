"""Offline streaming recognition and translation for one session."""
import json
import re
import threading
from collections import deque
from pathlib import Path

from .audio import RATE, AudioHistory
from .bilingual import ProjectionDraft, bilingual_target
from .caption_stream import ChipCaptionBuffer
from .i18n import message
from .models import MODELS, Recognizer, Translator
from .speech_review import SpeechReview
from .translation import DEFAULT_DIRECTION, normalize_direction

ROOT = Path(__file__).resolve().parents[1]

# A stable introductory clause can be read before the following action or
# device name. Keep its original PCM with the full instruction for review.
INTRODUCTION = re.compile(
    r"^((?:当|等到|在).{2,48}?(?:的时候|之前|之后|以后|时)|(?:如果|只要).{3,48}?)"
    r"(?=[，,]|请|我们就|你就|就可以|就能)")


class LocalEngine:
    def __init__(self, notify, caption, stop, *, reviewer=None, direction=DEFAULT_DIRECTION):
        self.notify, self.caption, self.stop = notify, caption, stop
        self.reviewer = reviewer
        self.direction = normalize_direction(direction)
        self.preview = ProjectionDraft(self.direction) if reviewer is not None else None
        self.jobs = deque()
        self.latest = None
        self.jobs_ready = threading.Condition()
        self.finished = threading.Event()
        self.error = None
        self.worker = None
        self.last_draft = -RATE
        self.last_visible = None
        self.previous_final_end = 0
        self.audio = AudioHistory()

    def open(self):
        self.notify(message("loading_local_model"))
        translator = Translator(self.direction)
        review = None
        review_folder = MODELS / "sensevoice"
        if all((review_folder / name).is_file() for name in ("model.int8.onnx", "tokens.txt")):
            review = SpeechReview.from_models(review_folder, translator.formatter.catalog)
            if review.spot is None:
                self.notify(message("missing_keyword_model"))
        else:
            self.notify(message("missing_sensevoice_model"))
        self.captions = ChipCaptionBuffer(translator.formatter.catalog)
        self.recognizer = Recognizer(self.captions.push, self.audio.clip)
        self.recognizer.decode(bytes(19200), False)
        self.recognizer.feed(0, bytes(3200))
        self.recognizer.reset()
        translator.translate("你好")
        glossary = json.loads((ROOT / "config/glossary.json").read_text("utf-8"))
        self.review = review
        self.worker = threading.Thread(target=self.translate, args=(translator, glossary, review), daemon=True)
        self.worker.start()

    def translate(self, model, glossary, review):
        catalog = model.formatter.catalog
        previous_start, previous_source = None, ""
        shown_intro = None
        try:
            while True:
                with self.jobs_ready:
                    self.jobs_ready.wait_for(lambda: self.jobs or self.latest or self.finished.is_set())
                    if self.jobs:
                        job = self.jobs.popleft()
                    elif self.latest:
                        job, self.latest = self.latest, None
                    else:
                        return
                start, end, text, final, pcm = job
                language = ""
                if review is not None:
                    text, language = review.inspect(start, text, final, pcm)
                source = catalog.canonicalize(text)
                if self.direction == "zh-en" and self.reviewer is not None and not final:
                    intro = INTRODUCTION.match(source)
                    confirmed = intro and start == previous_start and previous_source.startswith(intro[1])
                    previous_start, previous_source = start, source
                    if confirmed and not self.reviewer.contains_term(intro[1]):
                        if shown_intro != (start, intro[1]):
                            english = model.translate(intro[1] + "，", glossary)
                            if re.match(r"^(?:when|while|once|before|after|if|as)\b", english, re.I):
                                self.caption(start / RATE, end / RATE, intro[1], english, False)
                                shown_intro = start, intro[1]
                                continue
                if self.reviewer is None or not self.reviewer.contains_term(source):
                    english = bilingual_target(
                        text, catalog, lambda part: model.translate(part, glossary), language, self.direction
                    )
                    if self.reviewer is not None and not final:
                        stable = self.preview.update(start, source, english, False)
                        if stable is not None and len(stable[1].split()) >= 3:
                            self.caption(start / RATE, end / RATE, *stable, False)
                    else:
                        self.caption(start / RATE, end / RATE, source, english, final and self.reviewer is None)
                if self.reviewer is not None and final:
                    self.reviewer.submit(start, end, pcm)
        except Exception as exc:  # noqa: BLE001 - reported on the session thread by check()
            self.error = exc
            self.stop.set()

    def submit(self, events):
        with self.jobs_ready:
            for job in events:
                self.latest = None if job[3] else job
                if job[3]:
                    if len(self.jobs) >= 10:
                        raise RuntimeError("翻译持续积压，请重新连接或减少电脑负载")
                    self.jobs.append(job)
            self.jobs_ready.notify()

    def publish(self, events):
        for event in events:
            start, end, text, final = event
            if self.reviewer is not None and not final and end - start < 2 * RATE:
                continue
            if not final and ((start, text) == self.last_visible or end - self.last_draft < int(RATE * 0.45)):
                continue
            pcm = b""
            if self.review or self.reviewer is not None:
                # Keep consonants near VAD boundaries, without waiting for more sound.
                if final:
                    leading = min(RATE // 8, max(0, start - self.previous_final_end))
                    trailing = RATE // 8
                    if self.recognizer.active and self.recognizer.start >= end:
                        trailing = min(trailing, self.recognizer.start - end)
                    pcm = self.audio.clip(start, end, leading=leading, trailing=trailing)
                    self.previous_final_end = end
                else:
                    pcm = self.audio.clip(start, min(end, start + RATE))
            self.submit([(*event, pcm)])
            self.last_visible = None if final else (start, text)
            self.last_draft = end

    def feed(self, pos, data):
        self.audio.append(pos, data)
        self.publish(self.recognizer.feed(pos, data))
        active_start = self.recognizer.start if self.recognizer.active else None
        self.publish(self.captions.advance(pos + len(data) // 2, active_start))

    def boundary(self):
        self.publish(self.recognizer.finish())
        self.publish(self.captions.flush())
        self.recognizer.reset()
        self.audio.pcm.clear()
        self.previous_final_end = 0
        self.last_visible, self.last_draft = None, -RATE

    def check(self):
        if self.error is not None:
            raise self.error
        if self.reviewer is not None:
            self.reviewer.check()

    def wait_frame(self, frames, timeout):
        return frames.get(timeout=timeout)

    def close(self):
        try:
            if self.worker is not None:
                with self.jobs_ready:
                    self.finished.set()
                    self.jobs_ready.notify()
                self.worker.join()
                self.check()
        finally:
            if self.reviewer is not None:
                self.reviewer.close()
