"""Read version 1 ATOM frames or replay an equivalent PCM WAV."""

import struct
import time
import wave

import serial
import numpy as np
from scipy.signal import lfilter

HEADER = struct.Struct("<4sBBHIIQ")
MAGIC = b"AEC1"
RATE = 16000
FRAME = 320


class AudioHistory:
    """Recent contiguous receiver samples, including preroll and short joined segments."""
    def __init__(self):
        self.pcm = bytearray()
        self.end = 0

    def append(self, pos, data):
        if pos != self.end:
            self.pcm.clear()
        self.pcm.extend(data)
        self.end = pos + len(data) // 2
        excess = len(self.pcm) - 32 * RATE * 2
        if excess > 0:
            del self.pcm[:excess]

    def clip(self, start, end, *, leading=0, trailing=0):
        origin = self.end - len(self.pcm) // 2
        if start < origin or end > self.end or end <= start:
            return b""
        start = max(origin, start - leading)
        end = min(self.end, end + trailing)
        return bytes(self.pcm[(start-origin)*2:(end-origin)*2])


class MicrophoneFilter:
    """Remove PDM DC offset and apply up to 12 dB of gain with peak headroom."""

    def __init__(self):
        self.state = None

    def process(self, pcm):
        x = np.frombuffer(pcm, "<i2").astype(np.float64)
        if self.state is None:
            self.state = np.array([-x[0]])
        y, self.state = lfilter([1, -1], [1, -0.973], x, zi=self.state)
        gain = min(4, 31000 / max(1, np.max(np.abs(y))))
        return np.rint(y * gain).astype("<i2").tobytes()


def sequence_gap(previous, current):
    """Missing frames, or -1 for a duplicate/late packet (uint32 counter)."""
    advance = (current - previous) & 0xFFFFFFFF
    return advance - 1 if advance < 0x80000000 else -1


def parse(buffer):
    while len(buffer) >= HEADER.size:
        start = buffer.find(MAGIC)
        if start < 0:
            del buffer[:-3]
            return
        del buffer[:start]
        if len(buffer) < HEADER.size:
            return
        _, version, kind, length, session, seq, sample = HEADER.unpack_from(buffer)
        if version != 1 or (kind, length) not in ((1, 640), (2, 0)):
            del buffer[:1]
            continue
        end = HEADER.size + length
        if len(buffer) < end:
            return
        yield session, seq, sample, bytes(buffer[HEADER.size : end])
        del buffer[:end]


def serial_frames(port, stop):
    with serial.Serial(port, 115200, timeout=0.15) as device:
        buffer = bytearray()
        last = time.monotonic()
        while not stop.is_set():
            buffer.extend(device.read(max(1, min(8192, device.in_waiting))))
            for frame in parse(buffer):
                last = time.monotonic()
                yield frame
            if time.monotonic() - last > 5:
                raise TimeoutError(
                    "5 秒内未收到 ATOM 音频帧，请检查蓝牙传出端口和设备供电"
                )


def wave_frames(path, stop, realtime=True):
    with wave.open(str(path), "rb") as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
            raise ValueError("请选择 16 kHz、单声道、16 位 PCM WAV")
        started = time.monotonic()
        seq = 0
        while not stop.is_set():
            data = f.readframes(FRAME)
            if not data:
                return
            if realtime:
                stop.wait(max(0, started + seq * FRAME / RATE - time.monotonic()))
            yield 1, seq, seq * FRAME, data
            seq += 1
