"""Map the two live translation protocols to source-timed bilingual subtitles."""

import base64
import json
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass

from . import doubao_ast_pb2 as ast
from .bilingual import HAN
from .translation import DEFAULT_DIRECTION, normalize_direction, target_language


@dataclass
class Subtitle:
    start: int | None = None
    end: int | None = None
    source: str = ""
    english: str = ""
    language: str = ""
    source_final: bool = False
    english_final: bool = False
    last_draft: tuple | None = None


class SubtitlePairs:
    """Keep the ASR and translation for each source utterance together."""

    def __init__(self, caption, *, independent_drafts=False, direction=DEFAULT_DIRECTION):
        self.caption = caption
        self.independent_drafts = independent_drafts
        self.direction = normalize_direction(direction)
        self.rows = defaultdict(Subtitle)
        self.completed = set()
        self.origin = 0.0
        self.audio_ms = 0

    def publish(self):
        ordered = sorted(((key, row) for key, row in self.rows.items() if row.start is not None),
                         key=lambda item: item[1].start)
        for key, row in ordered:
            source_is_target = (
                (self.direction == "zh-en" and not HAN.search(row.source))
                or (self.direction == "en-zh" and not re.search(r"[a-z]", row.source, re.IGNORECASE))
            )
            # A source-language label is more reliable than script detection for short mixed phrases.
            verbatim = source_is_target and (
                (self.direction == "zh-en" and (row.language.lower().startswith("en")
                                                or bool(re.search(r"[a-z]", row.source, re.IGNORECASE))))
                or (self.direction == "en-zh" and (row.language.lower().startswith("zh")
                                                   or HAN.search(row.source)))
            )
            # A mixed Chinese sentence can begin with an English product name.
            use_original = verbatim and (row.source_final or not self.independent_drafts)
            english = (row.source if use_original else row.english).strip()
            empty = row.source_final and not (row.source.strip() or row.english.strip())
            final = empty or (row.source_final and row.end is not None and bool(english)
                              and (verbatim or row.english_final))
            source = row.source.strip()
            if (source and english) or (self.independent_drafts and not final and (source or english)):
                start = self.origin + row.start / 1000
                end = self.origin + max(row.start, row.end if row.end is not None else self.audio_ms) / 1000
                draft = source, english
                if final or row.last_draft != draft:
                    self.caption(start, end, source, english, final)
                    row.last_draft = draft
            if final:
                self.completed.add(key)
                del self.rows[key]

    def finish(self):
        self.publish()
        if any(r.source.strip() or r.english.strip() for r in self.rows.values()):
            raise RuntimeError("云端已结束，但仍有字幕未收到完整定稿")


class Doubao:
    url = "wss://openspeech.bytedance.com/api/v4/ast/v2/translate"

    def __init__(self, pairs, terms, credentials, *, direction=DEFAULT_DIRECTION):
        self.pairs, self.terms = pairs, terms
        self.direction = normalize_direction(direction)
        self.sid = str(uuid.uuid4())
        self.headers = {"X-Api-Key": credentials.api_key,
                        "X-Api-Resource-Id": "volc.service_type.10053",
                        "X-Api-Connect-Id": str(uuid.uuid4())}
        self.active = {}
        self.source_spans = {}
        self.targets = {}

    def match_targets(self):
        # AST has separate start/end events for each stream and no shared item ID.
        # Prefer an exact audio onset. Rounding or different segmentation may
        # leave just one overlapping source interval once both ends are known.
        for onset, (text, end, final) in list(self.targets.items()):
            if onset in self.source_spans:
                key = onset
            else:
                matches = [start for start, stop in self.source_spans.items() if stop is not None
                           and onset < stop and (end if end is not None else onset + 1) > start]
                if len(matches) != 1:
                    continue
                key = matches[0]
            if key not in self.pairs.completed:
                row = self.pairs.rows[key]
                row.english, row.english_final = text, final
            if final:
                del self.targets[onset]

    def request(self, event):
        packet = ast.TranslateRequest(event=event)
        packet.request_meta.session_id = self.sid
        return packet

    async def start(self, ws):
        packet = self.request(ast.START)
        audio = packet.source_audio
        audio.format, audio.codec, audio.rate, audio.bits, audio.channel = "wav", "raw", 16000, 16, 1
        options = packet.request
        options.mode, options.source_language, options.target_language = "s2t", "auto", target_language(self.direction)
        options.enable_source_language_detect = True
        options.corpus.hot_words_list.extend(dict.fromkeys(self.terms.values()))
        options.corpus.glossary_list.update(self.terms)
        await ws.send(packet.SerializeToString())
        if self.parse(await ws.recv()).event != ast.STARTED:
            raise RuntimeError("豆包未确认会话启动")

    def audio(self, pcm):
        packet = self.request(ast.AUDIO)
        packet.source_audio.binary_data = pcm
        return packet.SerializeToString()

    def finish(self):
        return self.request(ast.FINISH).SerializeToString()

    def parse(self, message):
        response = ast.TranslateResponse.FromString(message)
        meta = response.response_meta
        if meta.session_id and meta.session_id != self.sid:
            raise RuntimeError("豆包返回了其他会话的消息")
        if (response.event in (ast.CONNECTION_FAILED, ast.CANCELED, ast.FAILED)
                or meta.status_code not in (0, 21000, 20000000)):
            raise RuntimeError(f"豆包错误 {meta.status_code} {meta.message}")
        return response

    def receive(self, message):
        r = self.parse(message)
        if r.event == ast.FINISHED:
            if any(text.strip() for text, _, _ in self.targets.values()):
                raise RuntimeError("豆包会话结束时有译文未关联到原文")
            return True
        if r.event not in (ast.SOURCE_START, ast.SOURCE_TEXT, ast.SOURCE_END,
                           ast.TARGET_START, ast.TARGET_TEXT, ast.TARGET_END):
            return False
        source = r.event in (ast.SOURCE_START, ast.SOURCE_TEXT, ast.SOURCE_END)
        if r.event in (ast.SOURCE_START, ast.TARGET_START):
            self.active[source] = r.start_time
        key = self.active.get(source, r.start_time)
        final = r.event in (ast.SOURCE_END, ast.TARGET_END)
        if final:
            self.active.pop(source, None)
        if source:
            if key not in self.pairs.completed:
                row = self.pairs.rows[key]
                row.start = key
                if r.event == ast.SOURCE_TEXT:
                    row.source += r.text
                elif r.text:
                    row.source = r.text
                if final:
                    row.end, row.language, row.source_final = r.end_time, r.detected_language, True
                self.source_spans[key] = row.end
        else:
            previous, _, _ = self.targets.get(key, ("", None, False))
            text = previous + r.text if r.event == ast.TARGET_TEXT else (r.text or previous)
            self.targets[key] = text, r.end_time if final else None, final
        self.match_targets()
        self.pairs.publish()
        return False


class Qwen:
    model = "qwen3.8-livetranslate-flash-realtime"
    source_update = "conversation.item.input_audio_transcription.delta"
    translation_update = "response.text.delta"
    finalize_on_text_done = True

    def __init__(self, pairs, terms, credentials, *, direction=DEFAULT_DIRECTION):
        self.pairs, self.terms = pairs, terms
        self.direction = normalize_direction(direction)
        workspace = credentials.workspace_id
        self.url = (f"wss://{workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime"
                    f"?model={self.model}")
        self.headers = {"Authorization": "Bearer " + credentials.api_key}
        self.source_ids = {}
        self.unlinked = defaultdict(list)

    @staticmethod
    def parse(message):
        event = json.loads(message)
        if event["type"] in ("error", "conversation.item.input_audio_transcription.failed") or event.get("code"):
            error = event.get("error") or event
            raise RuntimeError(f"千问错误 {error.get('code', '')} {error.get('message', '')}")
        return event

    def session_options(self):
        return {"output_modalities": ["text"]}

    async def start(self, ws):
        if self.parse(await ws.recv())["type"] != "session.created":
            raise RuntimeError("千问未确认会话创建")
        options = self.session_options()
        options["translation"] = {"language": target_language(self.direction), "corpus": {"phrases": self.terms}}
        await ws.send(json.dumps({"type": "session.update", "session": options}))
        if self.parse(await ws.recv())["type"] != "session.updated":
            raise RuntimeError("千问未确认字幕配置")

    def audio(self, pcm):
        return json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode("ascii")})

    def finish(self):
        return json.dumps({"type": "session.finish"})

    def translation(self, event, *, final=False):
        key = event["item_id"]
        if key not in self.source_ids:
            self.unlinked[key].append((event, final))
            return
        source = self.source_ids[key]
        if source in self.pairs.completed:
            return
        row = self.pairs.rows[source]
        if row.english_final and not final:
            return
        if event["type"] == "response.text.delta":
            row.english += event["delta"]
        else:
            # 3.5 sends the current confirmed text and a separately revisable stash.
            row.english = event.get("text") or row.english
        row.english_final = final

    def receive(self, message):
        event = self.parse(message)
        kind = event["type"]
        if kind == "session.finished":
            if self.unlinked:
                raise RuntimeError("千问会话结束时有译文未关联到原文")
            return True
        if kind == "conversation.item.created":
            item = event["item"]
            if item.get("role") == "assistant" and event.get("previous_item_id"):
                key = item["id"]
                self.source_ids[key] = event["previous_item_id"]
                for pending, final in self.unlinked.pop(key, []):
                    self.translation(pending, final=final)
        elif kind in (self.translation_update, "response.text.done"):
            self.translation(event, final=kind == "response.text.done" and self.finalize_on_text_done)
        elif kind == "response.done":
            response = event.get("response", {})
            if response.get("status") in ("failed", "cancelled", "canceled", "incomplete"):
                raise RuntimeError(f"千问翻译未完成 {response['status']}")
            for item in response.get("output", []):
                text = "".join(part.get("text", "") for part in item.get("content", []) if part.get("type") == "text")
                if text or (not self.finalize_on_text_done and item.get("role") == "assistant"
                            and response.get("status") == "completed"):
                    self.translation({"type": "response.text.done", "item_id": item["id"], "text": text}, final=True)
        elif kind in ("input_audio_buffer.speech_started", "input_audio_buffer.speech_stopped",
                      self.source_update,
                      "conversation.item.input_audio_transcription.completed"):
            key = event["item_id"]
            if key in self.pairs.completed:
                return False
            row = self.pairs.rows[key]
            if kind == "input_audio_buffer.speech_started":
                row.start = event["audio_start_ms"]
            elif kind == "input_audio_buffer.speech_stopped":
                row.end = event["audio_end_ms"]
            elif kind.endswith(".delta"):
                row.source += event["delta"]
            elif kind == self.source_update:
                if not row.source_final:
                    row.source = event.get("text") or row.source
            else:
                row.source = event["transcript"]
                row.language = event.get("language") or ""
                row.source_final = True
        self.pairs.publish()
        return False


class Qwen35(Qwen):
    model = "qwen3.5-livetranslate-flash-realtime"
    source_update = "conversation.item.input_audio_transcription.text"
    translation_update = "response.text.text"
    # text.done can also arrive for an interrupted response. Commit on response.done.
    finalize_on_text_done = False

    def session_options(self):
        return {
            "modalities": ["text"],
            "sample_rate": 16000,
            "input_audio_format": "pcm",
            "input_audio_transcription": {"model": "qwen3-asr-flash-realtime"},
            "turn_detection": {"type": "server_vad"},
        }
