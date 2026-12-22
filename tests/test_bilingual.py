import unittest
from unittest.mock import Mock

from desktop.audio import AudioHistory, RATE
from desktop.bilingual import ProjectionDraft, bilingual_english
from desktop.caption_text import ProductCatalog
from desktop.speech_review import PresentationTerms, SpeechReview


class BilingualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = ProductCatalog()

    def test_english_is_verbatim_except_display_formatting(self):
        for raw, expected in (
            ("please connect the two devices to the computer", "Please connect the two devices to the computer"),
            ("do not turn off the power", "Do not turn off the power"),
            ("connect 2 ATOM ECHO to 1 Core2", "Connect two ATOM ECHO to one Core2"),
            ("this board uses esp三二", "This board uses ESP32"),
            ("stop", "Stop"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(bilingual_english(raw, self.catalog, self.fail, "en"), expected)

    def test_clause_switch_in_both_directions_and_embedded_products(self):
        mt = Mock(side_effect={"接下来测试": "Next comes the test.",
                               "现在演示": "Here is the demo.",
                               "请用 Core2。": "Use Core2.",
                               "请把两台 ATOM ECHO 连接到一台 Core2": "Connect two ATOM ECHO to one Core2."}.__getitem__)
        self.assertEqual(bilingual_english("do not turn off the power接下来测试", self.catalog, mt, "zh"),
                         "Do not turn off the power. Next comes the test.")
        self.assertEqual(bilingual_english("现在演示please turn on the microphone", self.catalog, mt, "zh"),
                         "Here is the demo. Please turn on the microphone")
        self.assertEqual(bilingual_english("请用 Core2。Please turn on the microphone", self.catalog, mt),
                         "Use Core2. Please turn on the microphone")
        text = "请把两台 ATOM ECHO 连接到一台 Core2"
        self.assertEqual(bilingual_english(text, self.catalog, mt), "Connect two ATOM ECHO to one Core2.")
        mt.assert_called_with(text)

    def test_projection_waits_for_translation_and_never_delays_a_final(self):
        p = ProjectionDraft()
        self.assertIsNone(p.update(0, "这块开发板", "This development board.", False))
        self.assertEqual(p.update(0, "这块开发板通过蓝", "This development board is blue.", False)[1],
                         "This development board")
        self.assertIsNone(p.update(0, "这块开发板通过蓝牙", "Use Bluetooth on this board.", False))
        self.assertEqual(p.update(0, "停止", "Stop.", True), ("停止", "Stop."))
        self.assertIsNone(p.update(2, "do not", "Do not", False))
        self.assertEqual(p.update(2, "do not turn off the", "Do not turn off the", False)[1], "Do not turn off")
        self.assertEqual(p.update(2, "this board uses an ESP32 trip", "This board uses an ESP32 chip", True)[1],
                         "This board uses an ESP32 chip")
        self.assertEqual(p.update(3, "this board uses an ESP32 trip", "This board uses an ESP32 trip", False)[1],
                         "This board uses")

    def test_audio_hint_cached_per_segment_and_only_suspects_get_full_review(self):
        decode = Mock(side_effect=[("en", "Please"), ("en", "This board uses an ESP32 chip."), ("zh", "现在")])
        r = SpeechReview(decode, PresentationTerms.load())
        audio = bytes(4 * RATE)
        self.assertEqual(r.inspect(0, "please", False, audio), ("please", "en"))
        self.assertEqual(r.inspect(0, "please connect", False, audio), ("please connect", "en"))
        self.assertEqual(r.inspect(0, "this board uses an ESP32 trip", True, audio),
                         ("this board uses an ESP32 chip", "en"))
        self.assertEqual(r.inspect(RATE, "现在", True, audio), ("现在", "zh"))
        self.assertEqual([len(c.args[0]) for c in decode.call_args_list], [2*RATE, 4*RATE, 2*RATE])

    def test_completed_noun_phrase_survives_a_word_order_change(self):
        p = ProjectionDraft()
        self.assertIsNone(p.update(1, "这块开发板", "This development board.", False))
        self.assertEqual(p.update(1, "这块开发板使用", "Use this development board", False),
                         ("这块开发板", "This development board"))

    def test_live_translation_recovers_a_moving_phrase_in_unscripted_speech(self):
        p = ProjectionDraft()
        self.assertIsNone(p.update(1, "明天下午我", "Tomorrow afternoon, I'll...", False))
        self.assertEqual(p.update(1, "明天下午我们见面", "We'll meet tomorrow afternoon.", False)[1],
                         "Tomorrow afternoon")
        self.assertEqual(p.update(1, "明天下午我们见面讨论", "We'll meet tomorrow afternoon to discuss it.", False)[1],
                         "We'll meet tomorrow afternoon")

    def test_live_translation_keeps_qualifiers_and_confirms_revised_english(self):
        p = ProjectionDraft()
        p.update(1, "我们能打开阀门", "Open the valve.", False)
        self.assertIsNone(p.update(1, "我们能打开阀门吗", "Should we open the valve?", False))
        p.update(2, "connect the glass two", "Connect the glass two", False)
        self.assertIsNone(p.update(2, "connect the Glass 2 Unit", "Connect the Glass 2 Unit", False))
        self.assertEqual(p.update(2, "connect the Glass 2 Unit to the core as",
                                  "Connect the Glass 2 Unit to the core as", False)[1],
                         "Connect the Glass 2 Unit")

    def test_second_read_cannot_rewrite_unrelated_words_or_guess_a_model(self):
        for heard, second, expected in (
            ("通过Type P接口", "通过typeP接口。", "通过Type P接口"),
            ("通过Type P接口", "通过Type-C接口。", "通过Type-C接口"),
            ("使用EP32", "使用ESP32-S3", "使用EP32"),
            ("do not use ESP32 trip", "please do use ESP32 chip", "do not use ESP32 chip"),
            ("use ESP32 trip", "use ESP32 chipmunk", "use ESP32 trip"),
            ("deep32", "ESP32", "deep32"),
        ):
            r = SpeechReview(lambda pcm: ("en", second), PresentationTerms.load())
            self.assertEqual(r.inspect(0, heard, True, bytes(RATE))[0], expected)

    def test_audio_history_discards_gaps_and_never_returns_another_utterance(self):
        h = AudioHistory()
        h.append(200, bytes([1, 2, 3, 4]))
        h.append(202, bytes([5, 6]))
        self.assertEqual(h.clip(201, 203), bytes([3, 4, 5, 6]))
        self.assertEqual(h.clip(201, 202, leading=10, trailing=10), bytes([1, 2, 3, 4, 5, 6]))
        h.append(300, bytes([7, 8]))
        self.assertEqual(h.clip(201, 203), b"")
        self.assertEqual(h.clip(300, 301), bytes([7, 8]))

    def test_review_finds_new_m5_readings_without_enumerating_each_spelling(self):
        cases = (
            ("today we are testing and five stack in this demo", "Today, we are testing M5 stack in this demo.",
             "today we are testing M5Stack in this demo"),
            ("today we are testing core as three in this demo", "Today we are testing Core S3 in this demo.",
             "today we are testing CoreS3 in this demo"),
            ("今天我们来测试点five stack的功能", "今天我们来测试 M five stack 的功能。",
             "今天我们来测试M5Stack的功能"),
        )
        for primary, second, expected in cases:
            decode = Mock(return_value=("zh", second))
            r = SpeechReview(decode, PresentationTerms.load(), self.catalog)
            r.language, r.start = "zh", 0
            self.assertEqual(r.inspect(0, primary, True, bytes(RATE))[0], expected)
            decode.assert_called_once()

    def test_product_review_requires_matching_context_and_keeps_competing_models(self):
        r = SpeechReview(Mock(), PresentationTerms.load(), self.catalog)
        for primary, second in (
            ("we test Core S two in this demo", "We test Core S3 in this demo."),
            ("we test core as two in this demo", "We test Core2 in this demo."),
            ("we test Core C three in this demo", "We test Core S3 in this demo."),
            ("we test CoreS4 in this demo", "We test Core S3 in this demo."),
            ("we do not test core as three", "We do test Core S3."),
            ("今天测试的是adam eachao", "今天测试的是adom echo。"),
        ):
            self.assertEqual(r.aligned_product(primary, second), primary)
        self.assertFalse(r.needs_product_review("We have five stacks of paper."))
        self.assertFalse(r.needs_product_review("Today we are testing CoreS3 in this demo."))
        self.assertFalse(r.needs_product_review("请把两台 ATOM ECHO 连接到一台 Core2"))
        self.assertTrue(r.needs_product_review("今天测试的是adam echo"))

    def test_spelled_interface_names(self):
        for raw, name in (("gp io", "GPIO"), ("I two C", "I2C"), ("I 二 S", "I2S"),
                          ("U A R T", "UART"), ("S P I", "SPI")):
            self.assertEqual(self.catalog.canonicalize("接口" + raw), "接口" + name)
        self.assertEqual(self.catalog.canonicalize("please type c to continue"), "please type c to continue")
        self.assertEqual(self.catalog.canonicalize("please connect the type c cable"), "please connect the Type-C cable")

    def test_workshop_names_and_ordinary_quantities(self):
        source = "connect 2 Glass two unit modules to 1 M five stick S three"
        self.assertEqual(bilingual_english(source, self.catalog, self.fail),
                         "Connect two Glass 2 Unit modules to one M5StickS3")
        self.assertEqual(self.catalog.canonicalize("用env three unit接K一五零"), "用ENV III Unit接K150")
        self.assertEqual(self.catalog.canonicalize("start a stopwatch"), "start a stopwatch")

    def test_two_local_alignments_keep_surrounding_words(self):
        review = SpeechReview(Mock(), PresentationTerms.load(), self.catalog)
        self.assertEqual(review.aligned_product("connect the core as three to and five stack",
                                               "Connect the Core S3 to M5 Stack."),
                         "connect the CoreS3 to M5Stack")
        self.assertEqual(review.aligned_product("不要接core as two和core as three",
                                               "不要接CoreS3和CoreS3"), "不要接core as two和CoreS3")

    def test_acoustic_hits_need_a_unique_matching_text_span(self):
        spot = Mock(return_value=["ATOM ECHO", "Core2"])
        review = SpeechReview(lambda pcm: ("en", ""), PresentationTerms.load(), self.catalog, spot)
        pcm = bytes(RATE)
        sample = "connect two adam echo to one cord two"
        self.assertEqual(review.inspect(0, sample, False, pcm)[0], sample)
        spot.assert_not_called()
        self.assertEqual(review.inspect(0, sample, True, pcm)[0], "connect two ATOM ECHO to one Core2")
        for sample in ("move the core to the left", "introduce Adam Echo and ATOM ECHO",
                       "we have two separate sensors"):
            self.assertEqual(review.inspect(0, sample, True, pcm)[0], sample)
        spot.return_value = ["Core2", "ATOM ECHO"]
        reversed_audio = "connect two adam echo to one cord two"
        self.assertEqual(review.inspect(0, reversed_audio, True, pcm)[0], reversed_audio)
        spot.return_value = ["Type-C"]
        self.assertEqual(review.inspect(0, "please type P to continue", True, pcm)[0], "please type P to continue")

    def test_sensor_homophone_requires_hardware_context_and_second_read(self):
        heard = "please connect two censors to one board"
        projection = ProjectionDraft()
        partial = "Please connect two censors to one"
        self.assertEqual(projection.update(0, partial, partial, False)[1], "Please connect two")
        self.assertEqual(projection.update(0, heard, heard, True)[1], heard)
        for second, expected in (
            ("Please connect two sensors to one board.", "please connect two sensors to one board"),
            ("Please connect two censors to one board.", heard),
        ):
            review = SpeechReview(lambda pcm: ("en", second), PresentationTerms.load(), self.catalog)
            self.assertEqual(review.inspect(0, heard, True, bytes(RATE))[0], expected)
        decode = Mock()
        review = SpeechReview(decode, PresentationTerms.load(), self.catalog)
        review.start, review.language = 0, "en"
        ordinary = "the censors reviewed the movie"
        self.assertEqual(review.inspect(0, ordinary, True, bytes(RATE))[0], ordinary)
        decode.assert_not_called()

    def test_homophone_between_devices_needs_audio_confirmation(self):
        primary = "请把Glass 2 Unit街道CoreS3"
        for second, expected in (("请把glas two unit接到corre S3。", "请把Glass 2 Unit接到CoreS3"),
                                 ("请把Glass 2 Unit街道CoreS3", primary),
                                 ("请不要把Glass 2 Unit接到CoreS3", primary)):
            review = SpeechReview(lambda pcm: ("zh", second), PresentationTerms.load(), self.catalog)
            self.assertEqual(review.inspect(0, primary, True, bytes(RATE))[0], expected)
