"""Offline acoustic evidence for the names used in the workshop."""

import numpy as np

from .audio import RATE
from .caption_text import CONFIG


class KeywordSpotter:
    @classmethod
    def from_folder(cls, folder):
        import sherpa_onnx

        stem = "epoch-13-avg-2-chunk-16-left-64"
        files = {"tokens": folder / "tokens.txt", "encoder": folder / f"encoder-{stem}.int8.onnx",
                 "decoder": folder / f"decoder-{stem}.onnx", "joiner": folder / f"joiner-{stem}.int8.onnx"}
        if not all(path.is_file() for path in files.values()):
            return None
        model = sherpa_onnx.KeywordSpotter(
            **{key: str(path) for key, path in files.items()},
            keywords_file=str(CONFIG / "presentation-keywords.txt"),
            num_threads=1,
        )
        return cls(model)

    def __init__(self, model):
        self.model = model

    def __call__(self, pcm):
        stream = self.model.create_stream()
        audio = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        stream.accept_waveform(RATE, audio)
        stream.accept_waveform(RATE, np.zeros(RATE // 2, dtype=np.float32))
        stream.input_finished()
        hits = []
        while self.model.is_ready(stream):
            self.model.decode_stream(stream)
            label = self.model.get_result(stream)
            if label:
                hits.append(label.replace("_", " "))
                self.model.reset_stream(stream)
        return hits
