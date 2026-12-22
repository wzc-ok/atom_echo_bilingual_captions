import re
from collections import deque
from pathlib import Path

import ctranslate2
import numpy as np
import sentencepiece as spm
from funasr_onnx import Fsmn_vad_online
from funasr_onnx.paraformer_online_bin import Paraformer
from funasr_onnx.utils.postprocess_utils import sentence_postprocess
from .audio import RATE
from .caption_text import CaptionFormatter, partial_chip
from .translation import DEFAULT_DIRECTION, normalize_direction

MODELS = Path(__file__).resolve().parents[1] / "models"
TRANSLATION_FOLDERS = {"zh-en": "translation-int8", "en-zh": "translation-en-zh"}
# Decoder score units, calibrated on local ESP/ASP pause replays. The subtitle
# layer also requires the rest of a chip name and supporting context.
ESP_CANDIDATE_MAX_GAP = 4.0

# A following clause is evidence that the preceding thought has ended, even
# if VAD still sees continuous speech. Keep conjunctions with the new clause.
CLAUSE_START = re.compile(
    r"[，。！？；,;!?]\s*|(?=然后|接下来|接着|另外|但是|所以|因为|最后我们|与此同时|请勿|不要|请先|请保持)"
    r"|(?=\b(?:and then|next we|after that|but now|because|however|then we|do not|don't)\b)", re.I)
INCOMPLETE = re.compile(
    r"(?:[的把将请在到和或与从向是没不别要]|是否|能不能|告诉我|请确认|确保|为什么|如果|因为|比如|例如|叫做|所谓|接到|连接到)$"
    r"|^(?:当|等到|如果|只有|即使|虽然|等).*(?:时|后|前|的话|时候|为止)$"
    r"|(?:把|将)\s*[a-z0-9 ._+/第零〇一二两三四五六七八九十百个台块根-]*(?:电源|设备|开关)?$"
    r"|\b(?:the|a|an|to|of|if|whether|not|don't|called|say|says|that|because|and|or)$", re.I)


def complete_prefix(previous, left):
    words = left.rstrip("，。！？；,;!? ")
    return (len(words) >= 5 and previous.startswith(words)
            and not INCOMPLETE.search(words) and not partial_chip(words))


def clause_prefix(previous, text):
    for match in CLAUSE_START.finditer(text):
        left = text[:match.end()].strip()
        if text[match.end():].strip() and complete_prefix(previous, left):
            return left
    return ""


def quiet_boundary(pcm, start):
    """Locate at least 120 ms of quiet between two acoustic token landmarks."""
    samples = np.frombuffer(pcm, "<i2")
    width = RATE // 50
    frames = samples[:len(samples) // width * width].astype(np.float32).reshape(-1, width)
    if len(frames) < 6:
        return None
    rms = np.sqrt(np.mean(frames**2, axis=1))
    quiet = rms < max(32, np.max(rms) * .045)
    runs = np.convolve(quiet.astype(int), np.ones(6, dtype=int), mode="valid")
    if runs.max() == 6:
        return start + (int(runs.argmax()) + 3) * width
    return None


class UtteranceParaformer(Paraformer):
    """Keep the decoder tokens before funasr-onnx formats each chunk separately."""

    def reset_utterance(self):
        self.frontend.cache_reset()
        self.utterance_tokens = []
        self.es_candidates = []
        self.token_centres = []
        self.fires = []
        self.chunk_end = 0

    def cif_search(self, hidden, alphas, cache):
        # The online predictor emits a token when accumulated frame weights
        # cross its threshold. Reuse these acoustic landmarks to cut review
        # audio between tokens, accounting for the encoder's right lookahead.
        left, width, right = self.chunk_size
        frame = self.frontend.frame_shift_sample_length * self.frontend.lfr_n
        origin = self.chunk_end - (width + right) * frame
        total = float(cache["cif_alphas"].item())
        self.fires = []
        for i, weight in enumerate(alphas[0, left:left + width]):
            total += float(weight)
            if total >= self.cif_threshold:
                self.fires.append(origin + i * frame)
                total -= self.cif_threshold
        return super().cif_search(hidden, alphas, cache)

    def decode_one(self, am_score, valid_token_num):
        tokens = super().decode_one(am_score, valid_token_num)
        if self.fires:
            ids = am_score.argmax(axis=-1)
            centres = [sample for sample, token in zip(self.fires, ids) if token not in (0, 2)]
        else:
            centres = []
        self.token_centres.extend((centres + [None] * len(tokens))[:len(tokens)])
        if "as@@" in tokens:
            # Mirror the decoder's blank/EOS filtering to align scored rows to tokens.
            ids = am_score.argmax(axis=-1)
            rows = am_score[(ids != 0) & (ids != 2)]
            es = self.converter.token2id["es@@"]
            for i, token in enumerate(tokens):
                if token == "as@@":
                    row = rows[i]
                    if row.max() - row[es] <= ESP_CANDIDATE_MAX_GAP and np.count_nonzero(row > row[es]) <= 1:
                        self.es_candidates.append(len(self.utterance_tokens) + i)
        self.utterance_tokens.extend(tokens)
        return tokens

    def take_clause(self, prefix, start, end, previous, audio_clip):
        # Verify both the text and a complete subword boundary before consuming
        # any tokens. Decoder context stays intact for the following clause.
        for i in range(1, len(self.utterance_tokens)):
            if self.utterance_tokens[i - 1].endswith("@@"):
                continue
            before, after = self.token_centres[i - 1:i + 1]
            if before is None or after is None or not start < before < after < end:
                continue
            cut = (before + after) // 2
            if cut - start < RATE:
                continue
            if not prefix and (not audio_clip or cut - start < 3 * RATE or after - before < RATE * .45):
                continue
            left = sentence_postprocess(self.utterance_tokens[:i])[0].strip()
            if prefix:
                if left != prefix:
                    continue
            else:
                if not complete_prefix(previous, left):
                    continue
                right = sentence_postprocess(self.utterance_tokens[i:])[0].strip()
                if not right or re.match(r"^(?:[的了过着吗]|伏|毫安|赫兹|个|台|[\d.-]|volts?\b|amps?\b)", right, re.I):
                    continue
                if re.search(r"(?:[a-z]+\d[\w-]*|m五[a-z]*)$", left, re.I) and right[0].isascii():
                    continue
                cut = quiet_boundary(audio_clip(before, after), before)
                if cut is None:
                    continue
            offsets = self.esp_offsets(sentence_postprocess(self.utterance_tokens)[0]) if self.es_candidates else ()
            del self.utterance_tokens[:i]
            del self.token_centres[:i]
            self.es_candidates = [pos - i for pos in self.es_candidates if pos >= i]
            return left, cut, tuple(j for j in offsets if j < len(left))
        return None

    def esp_offsets(self, text):
        """Locations of literal 'asp' for which the audio also supports 'esp'."""
        if not self.es_candidates or "asp" not in text:
            return ()
        tokens = self.utterance_tokens.copy()
        for i in self.es_candidates:
            if tokens[i + 1:i + 2] == ["p"]:
                tokens[i] = "es@@"
        alternate = sentence_postprocess(tokens)[0].strip()
        if len(alternate) != len(text):
            return ()
        return tuple(m.start() for m in re.finditer("asp", text)
                     if alternate[m.start():m.end()] == "esp")


class Recognizer:
    """All times are sample offsets in the current receiver timeline."""

    def __init__(self, caption_events=None, audio_clip=None):
        self.caption_events = caption_events
        self.audio_clip = audio_clip
        self.asr = UtteranceParaformer(
            str(MODELS / "asr"), quantize=True, intra_op_num_threads=3
        )
        self.vad = Fsmn_vad_online(
            str(MODELS / "vad"), quantize=True, intra_op_num_threads=1, max_end_sil=600
        )
        self.reset()

    def reset(self):
        self.asr.reset_utterance()
        self.vad.frontend.cache_reset()
        self.vad.vad_scorer.AllResetDetection()
        self.vad_params = {"in_cache": []}
        self.preroll = deque(maxlen=5)
        self.active = False
        self.cache = {}
        self.pending = bytearray()
        self.text = ""
        self.end = 0
        self.start = 0
        self.previous_text = ""
        self.vad_origin = None

    def decode(self, data, final):
        self.previous_text = self.text
        values = np.frombuffer(data, "<i2").astype("float32") / 32768
        # The ONNX frontend needs enough samples to form a final feature window.
        if final and len(values) < 1600:
            values = np.pad(values, (0, 1600 - len(values)))
        self.asr(values, param_dict={"cache": self.cache, "is_final": final})
        # A chunk can end in e.g. "er@@", with "point" arriving in the next one.
        self.text = sentence_postprocess(self.asr.utterance_tokens)[0]

    def finish(self):
        if not self.active:
            return []
        self.decode(bytes(self.pending), True)
        event = self.events(True)
        self.active = False
        self.cache = {}
        self.asr.reset_utterance()
        self.pending.clear()
        self.preroll.clear()
        self.text = ""
        self.previous_text = ""
        return event

    def events(self, final):
        text = self.text.strip()
        if not text:
            return []
        event = (self.start, self.end, text, final)
        if self.caption_events is None:
            return [event]
        return self.caption_events(event, self.asr.esp_offsets(text))

    def feed(self, pos, data):
        # Caller batches 100 ms. VAD emits start/end markers in milliseconds.
        if self.vad_origin is None:
            self.vad_origin = pos
        values = np.frombuffer(data, "<i2").astype("float32") / 32768
        if len(values) < 800:
            values = np.pad(values, (0, 800 - len(values)))
        boundaries = [
            pair
            for group in self.vad(values, param_dict=self.vad_params)
            for pair in group
        ]
        self.end = pos + len(data) // 2
        if not self.active:
            self.preroll.append((pos, data))
            if not any(begin >= 0 for begin, _ in boundaries):
                return []
            self.active = True
            onset = next(begin for begin, _ in boundaries if begin >= 0)
            self.start = max(self.preroll[0][0], self.vad_origin + onset * 16)
            self.pending = bytearray(b"".join(buf for _, buf in self.preroll))
            self.preroll.clear()
        else:
            self.pending.extend(data)
        events = []
        chunk_bytes = 9600 * 2
        while len(self.pending) >= chunk_bytes:
            self.asr.chunk_end = self.end - (len(self.pending) - chunk_bytes) // 2
            self.decode(bytes(self.pending[:chunk_bytes]), False)
            del self.pending[:chunk_bytes]
            prefix = clause_prefix(self.previous_text, self.text)
            if (prefix or (self.audio_clip and self.end - self.start > 3 * RATE)) and not boundaries:
                split = self.asr.take_clause(prefix, self.start, self.end, self.previous_text, self.audio_clip)
                if split is not None:
                    left, cut, offsets = split
                    part = (self.start, cut, left, True)
                    events.extend(self.caption_events(part, offsets)
                                  if self.caption_events else [part])
                    self.start = cut
                    self.text = sentence_postprocess(self.asr.utterance_tokens)[0]
            events.extend(self.events(False))
        if any(end >= 0 for _, end in boundaries):
            detected_end = next(end for _, end in boundaries if end >= 0)
            self.end = max(
                self.start, min(self.end, self.vad_origin + detected_end * 16)
            )
            events.extend(self.finish())
        elif self.end - self.start >= 12 * 16000:
            events.extend(self.finish())
            # VAD still sees continuous speech and will not emit a new start here.
            self.active = True
            self.start = self.end
        return events


class Translator:
    def __init__(self, direction=DEFAULT_DIRECTION):
        self.direction = normalize_direction(direction)
        self.formatter = CaptionFormatter()
        base = MODELS / TRANSLATION_FOLDERS[self.direction]
        # The Windows SentencePiece file loader cannot open some Unicode paths.
        self.source = spm.SentencePieceProcessor(model_proto=(base / "source.spm").read_bytes())
        self.target = spm.SentencePieceProcessor(model_proto=(base / "target.spm").read_bytes())
        self.engine = ctranslate2.Translator(
            str(base), device="cpu", compute_type="int8", intra_threads=3
        )

    def translate(self, text, glossary=None):
        if self.direction == "en-zh":
            return self.formatter.translate_reverse(text, self._translate_sentence)
        return self.formatter.translate(text, self._translate_sentence, glossary)

    def _translate_sentence(self, text):
        tokens = self.source.encode(text, out_type=str) + ["</s>"]
        result = self.engine.translate_batch(
            [tokens], beam_size=2, max_decoding_length=200
        )
        return self.target.decode(result[0].hypotheses[0]).strip()
