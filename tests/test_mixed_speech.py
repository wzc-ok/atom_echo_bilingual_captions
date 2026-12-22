import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import sentencepiece as spm
from funasr_onnx.paraformer_online_bin import Paraformer
from funasr_onnx.utils.utils import TokenIDConverter

from desktop.audio import RATE
from desktop.models import Recognizer, Translator, UtteranceParaformer, clause_prefix, quiet_boundary


class MixedSpeechTest(unittest.TestCase):
    def test_translation_tokenizers_open_from_unicode_install_directory(self):
        model = io.BytesIO()
        spm.SentencePieceTrainer.train(sentence_iterator=iter(["hello world"]), model_writer=model,
                                       model_type="char", vocab_size=20, hard_vocab_limit=False, minloglevel=2)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "实时字幕 portable" / "models"
            translation = folder / "translation-int8"
            translation.mkdir(parents=True)
            for name in ("source.spm", "target.spm"):
                (translation / name).write_bytes(model.getvalue())
            with patch("desktop.models.MODELS", folder), patch("desktop.models.ctranslate2.Translator"):
                translator = Translator()
            ids = translator.source.encode("hello world")
            self.assertEqual(translator.target.decode(ids), "hello world")

    def test_clause_requires_stable_complete_text_before_a_new_instruction(self):
        self.assertEqual(clause_prefix("请保持电源连接", "请保持电源连接不要拔掉数据线"), "请保持电源连接")
        self.assertEqual(clause_prefix("请保持", "请保持电源连接不要拔掉数据线"), "")
        for incomplete in ("请把 ESP32-S3", "当屏幕开始更新时", "make sure the"):
            with self.subTest(incomplete=incomplete):
                self.assertEqual(clause_prefix(incomplete, incomplete + "，然后继续"), "")

    def test_acoustic_clause_cut_preserves_remaining_tokens_and_decoder_context(self):
        asr = UtteranceParaformer.__new__(UtteranceParaformer)
        asr.frontend = Mock()
        asr.reset_utterance()
        phrase = "请保持电源连接"
        asr.utterance_tokens = list(phrase + "不要断开")
        asr.token_centres = [4000 * (i + 1) for i in range(len(asr.utterance_tokens))]
        left, cut, _ = asr.take_clause(phrase, 0, 3 * RATE, phrase, None)
        self.assertEqual((left, cut), (phrase, 30000))
        self.assertEqual("".join(asr.utterance_tokens), "不要断开")
        self.assertEqual(asr.token_centres[0], 32000)
        asr.frontend.cache_reset.assert_called_once()

    def test_short_acoustic_dip_does_not_trigger_a_clause_cut(self):
        pcm = np.full(RATE, 1800, dtype="<i2")
        pcm[8000:9600] = 0  # 100 ms
        self.assertIsNone(quiet_boundary(pcm.tobytes(), 1000))
        pcm[9600:9920] = 0  # 120 ms total
        self.assertEqual(quiet_boundary(pcm.tobytes(), 1000), 9960)

    def test_acoustic_alternative_requires_near_runner_up_and_exact_tokens(self):
        asr = UtteranceParaformer.__new__(UtteranceParaformer)
        asr.frontend = Mock()
        asr.converter = TokenIDConverter(["<blank>", "<s>", "</s>", "as@@", "es@@", "p", "t"])
        for es_score, third, ending, expected in [
            (6.5, 0, 5, (0,)), (5, 0, 5, ()), (8, 9, 5, ()), (8, 0, 6, ()),
        ]:
            asr.reset_utterance()
            scores = np.zeros((3, 7), dtype=np.float32)
            scores[0, 0] = scores[1, 2] = scores[2, 3] = 10
            scores[2, 4], scores[2, 6] = es_score, third
            asr.decode_one(scores, 1)
            last = np.zeros((1, 7), dtype=np.float32)
            last[0, ending] = 10
            asr.decode_one(last, 1)
            self.assertEqual(asr.esp_offsets("asp"), expected)
        asr.reset_utterance()
        self.assertEqual(asr.esp_offsets("asp"), ())

    def test_english_word_across_chunks_and_utterance_boundary(self):
        def init_model(asr, *args, **kwargs):
            asr.frontend = Mock()

        def emit_chunk(asr, values, param_dict):
            # The real runtime invokes decode_one once per inference block.
            asr.decode_one(None, None)

        tokens = [["请", "在", "po@@", "w@@", "er@@"], ["point", "里"], ["面"], ["好"]]
        with (
            patch.object(Paraformer, "__init__", init_model),
            patch.object(Paraformer, "__call__", emit_chunk),
            patch.object(Paraformer, "decode_one", side_effect=tokens),
            patch("desktop.models.Fsmn_vad_online"),
        ):
            recognizer = Recognizer()
            recognizer.active = True
            recognizer.decode(bytes(19200), False)
            self.assertEqual(recognizer.text, "请在")
            recognizer.decode(bytes(19200), False)
            self.assertEqual(recognizer.text, "请在powerpoint里")
            self.assertEqual(recognizer.finish()[0][2], "请在powerpoint里面")
            recognizer.decode(bytes(19200), False)
            self.assertEqual(recognizer.text, "好")
