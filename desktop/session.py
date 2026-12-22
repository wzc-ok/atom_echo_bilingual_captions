import queue
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from serial import SerialException

from .audio import (
    FRAME,
    RATE,
    MicrophoneFilter,
    sequence_gap,
    serial_frames,
    wave_frames,
)
from .cloud_config import resolve_backend, validate_backend
from .i18n import DEFAULT_LANGUAGE, message, normalize_language
from .translation import DEFAULT_DIRECTION, normalize_direction

ROOT = Path(__file__).resolve().parents[1]


class Session:
    def __init__(self, source, is_file, record, notify, caption, *, backend="local", credentials=None,
                 language=DEFAULT_LANGUAGE, direction=DEFAULT_DIRECTION):
        self.backend = resolve_backend(backend)
        self.language = normalize_language(language)
        self.direction = normalize_direction(direction)
        self.credentials = credentials
        self.source, self.is_file, self.record = source, is_file, record
        self.notify, self.caption = notify, caption
        self.stop = threading.Event()
        self.frames = queue.Queue(100)
        self.reader_done = threading.Event()
        self.errors = queue.SimpleQueue()

    def live_source(self):
        connected = False
        interrupted = False
        while not self.stop.is_set():
            try:
                for frame in serial_frames(self.source, self.stop):
                    connected = True
                    interrupted = False
                    yield frame
            except (SerialException, OSError) as exc:
                if not connected:
                    raise
                if not interrupted:
                    interrupted = True
                    yield None
                self.notify(message("bluetooth_reconnecting", source=self.source, error=exc))
                if self.stop.wait(2):
                    return

    def read(self):
        try:
            source = (
                wave_frames(self.source, self.stop)
                if self.is_file
                else self.live_source()
            )
            for frame in source:
                try:
                    self.frames.put_nowait(frame)
                except queue.Full:
                    # Keep the capture responsive. Sample indices reveal exactly what was skipped.
                    while True:
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            break
                    self.frames.put_nowait(frame)
                    self.notify(message("backlog"))
        except Exception as exc:  # noqa: BLE001 - pass reader failures back to the session owner
            self.errors.put(exc)
        finally:
            self.reader_done.set()

    def run(self):
        self.credentials = validate_backend(self.backend, self.credentials, language=self.language)
        if not self.record:
            return self._run(None)
        folder = ROOT / "recordings"
        folder.mkdir(exist_ok=True)
        path = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-asr.wav")
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", ""))
            self.notify(message("saving_recording", name=path.name))
            self._run(wav)

    def _run(self, wav):
        if self.backend in ("local", "hybrid"):
            from .local_engine import LocalEngine
            reviewer = None
            if self.backend == "hybrid":
                from .cloud_review import CloudReview
                reviewer = CloudReview(self.caption, self.credentials, direction=self.direction)
            engine = LocalEngine(
                self.notify, self.caption, self.stop, reviewer=reviewer, direction=self.direction
            )
        else:
            from .cloud_engine import CloudEngine
            engine = CloudEngine(
                self.backend, self.caption, self.notify, self.credentials, direction=self.direction
            )
        try:
            engine.open()
            if self.stop.is_set():
                return
            self.notify(message("model_ready"))
            rx = threading.Thread(target=self.read, daemon=True)
            rx.start()
            try:
                self._process_audio(engine, wav)
            finally:
                self.stop.set()
                rx.join(timeout=2)
        finally:
            engine.close()
        if not self.errors.empty():
            raise self.errors.get()

    def _process_audio(self, engine, wav):
        batch = bytearray()
        total = 0
        last_sid = previous = origin = None
        base = 0
        muted = False
        meter_time = 0
        mic_filter = MicrophoneFilter()
        # Doubao recommends 80 ms of PCM per packet. The offline VAD uses 100 ms.
        batch_frames = 4 if self.backend == "doubao" else 5
        batch_bytes = batch_frames * FRAME * 2

        def consume(pos, data):
            if wav is not None:
                wav.writeframesraw(data)
            engine.feed(pos, data)

        def boundary():
            if batch:
                consume(total - len(batch) // 2, bytes(batch))
                batch.clear()
            engine.boundary()

        while not (self.reader_done.is_set() and self.frames.empty()):
            engine.check()
            try:
                frame = engine.wait_frame(self.frames, timeout=0.1)
            except queue.Empty:
                continue
            if frame is None:
                boundary()
                last_sid = None
                continue
            sid, seq, sample, data = frame
            if sid != last_sid:
                if last_sid is not None:
                    boundary()
                last_sid, origin, base, previous = sid, sample, total, None
                mic_filter = MicrophoneFilter()
            pos = base + sample - origin
            if previous is not None and sequence_gap(previous, seq) < 0:
                continue
            if previous is not None and (
                seq != (previous + 1) & 0xFFFFFFFF or pos != total
            ):
                missing = pos - total
                if 0 < missing <= 1600 and data and not muted:
                    batch.extend(bytes(2 * missing))
                else:
                    boundary()
                    if missing < 0:
                        # A sample counter moving backwards must not rewind exported subtitles.
                        origin, base, pos = sample, total, total
                self.notify(message("audio_gap", seconds=missing / RATE))
            previous = seq
            if not data:
                if not muted:
                    boundary()
                    mic_filter = MicrophoneFilter()
                    self.notify(message("device_muted"))
                if wav is not None:
                    wav.writeframesraw(bytes(2 * FRAME))
                muted = True
                total = pos + FRAME
                continue
            muted = False
            if not self.is_file:
                data = mic_filter.process(data)
            total = pos + len(data) // 2
            batch.extend(data)
            while len(batch) >= batch_bytes:
                consume(total - len(batch) // 2, bytes(batch[:batch_bytes]))
                del batch[:batch_bytes]
            if time.monotonic() - meter_time > 1:
                meter_time = time.monotonic()
                peak = int(
                    np.abs(np.frombuffer(data, "<i2").astype(np.int32)).max()
                )
                self.notify(message(
                    "receiving_audio",
                    dbfs=20 * np.log10(max(1, peak) / 32768),
                    buffer_ms=self.frames.qsize() * 20,
                ))
        boundary()
