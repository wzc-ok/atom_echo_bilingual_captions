import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

import numpy as np

from desktop.audio import HEADER, MAGIC, parse, sequence_gap
from desktop.audio import FRAME, MicrophoneFilter, wave_frames
from desktop.session import Session


class ProtocolTest(unittest.TestCase):
    def test_debug_wav_replays_the_processed_input_with_short_gaps(self):
        frame = np.arange(FRAME, dtype="<i2").tobytes()
        filt = MicrophoneFilter()
        expected = filt.process(frame) + bytes(2 * FRAME) + filt.process(frame)
        session = Session("unused", False, True, Mock(), Mock())
        with (
            TemporaryDirectory() as folder,
            patch("desktop.session.ROOT", Path(folder)),
            patch("desktop.local_engine.Translator"),
            patch("desktop.local_engine.Recognizer"),
            patch("desktop.local_engine.SpeechReview.from_models"),
            patch.object(session, "live_source", return_value=[
                (1, 0, 0, frame), (1, 2, FRAME * 2, frame)]),
        ):
            config = Path(folder) / "config"
            config.mkdir()
            (config / "glossary.json").write_text("{}", encoding="utf-8")
            session.run()
            path, = (Path(folder) / "recordings").glob("*-asr.wav")
            self.assertEqual(b"".join(f[3] for f in wave_frames(path, Event(), False)), expected)

    def test_counter_rollover_and_duplicates(self):
        self.assertEqual(sequence_gap(0xFFFFFFFF, 0), 0)
        self.assertEqual(sequence_gap(0xFFFFFFFE, 1), 2)
        self.assertEqual(sequence_gap(12, 12), -1)
        self.assertEqual(sequence_gap(12, 11), -1)

    def test_partial_reads_and_resync(self):
        pcm = bytes(640)
        # Embedded magic inside corrupt headers and PCM must not desynchronise later frames.
        pcm = pcm[:30] + MAGIC + pcm[34:]
        audio = HEADER.pack(MAGIC, 1, 1, 640, 77, 0xFFFFFFFF, 98765) + pcm
        mute = HEADER.pack(MAGIC, 1, 2, 0, 77, 0, 99085)
        bad = HEADER.pack(MAGIC, 1, 1, 50000, 77, 5, 0)
        data = b"boot noise" + bad + audio + mute
        for width in (1, 3, 23, 87, len(data)):
            buffer = bytearray()
            frames = []
            for i in range(0, len(data), width):
                buffer.extend(data[i : i + width])
                frames.extend(parse(buffer))
            self.assertEqual(
                frames, [(77, 0xFFFFFFFF, 98765, pcm), (77, 0, 99085, b"")]
            )
            self.assertFalse(buffer)


if __name__ == "__main__":
    unittest.main()
