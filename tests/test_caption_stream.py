import unittest

from desktop.audio import RATE
from desktop.caption_stream import ChipCaptionBuffer, JOIN_GAP
from desktop.caption_text import ProductCatalog


class ChipStreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = ProductCatalog()

    def setUp(self):
        self.captions = ChipCaptionBuffer(self.catalog)

    def test_draft_shows_stable_words_and_completed_base(self):
        for partial in ("esp", "esp三", "E S P 三十", "ESP thirty"):
            self.assertEqual(self.captions.push((0, RATE, "这块板使用" + partial, False)),
                             [(0, RATE, "这块板使用", False)])
        self.assertEqual(self.captions.push((0, RATE, "ESP三", False)), [])
        self.assertEqual(self.captions.push((0, RATE, "这块板使用esp三十二 S", False)),
                         [(0, RATE, "这块板使用ESP32", False)])
        for complete in ("esp三十二s三", "ASP.NET", "有三十二个接口", "cesp"):
            event = (0, RATE, complete, False)
            self.assertEqual(self.captions.push(event), [event])

    def test_join_only_final_is_exported_with_original_span(self):
        left = (0, RATE, "这块开发板使用E S P", True)
        second = RATE + RATE // 2
        self.assertEqual(self.captions.push(left), [(0, RATE, "这块开发板使用", False)])
        self.assertEqual(self.captions.push((second, 2 * RATE, "三", False)), [])
        draft = self.captions.push((second, 3 * RATE, "三十二芯片", False))
        self.assertEqual(draft, [(0, 3 * RATE, left[2] + " 三十二芯片", False)])
        self.assertEqual(self.captions.advance(4 * RATE, second), [])
        final = self.captions.push((second, 5 * RATE, "三十二S三芯片", True))
        self.assertEqual(final, [(0, 5 * RATE, left[2] + " 三十二S三芯片", True)])
        self.assertEqual([name for _, _, name in self.catalog.mentions(final[0][2])], ["ESP32-S3"])
        self.assertEqual(self.captions.flush(), [])

    def test_next_final_can_revise_a_plausible_draft(self):
        left = (0, RATE, "开发板使用esp", True)
        self.captions.push(left)
        self.captions.push((RATE, 2 * RATE, "三十二", False))
        right = (RATE, 3 * RATE, "三十二个接口", True)
        self.assertEqual(self.captions.push(right), [left, right])
        self.assertEqual(self.captions.flush(), [])

    def test_quantity_unrelated_words_and_ambiguous_prefix_stay_separate(self):
        for first, second in (("开发板使用esp", "三十二个接口"), ("ASP", "三十二"),
                              ("开发板使用asp", "三十二芯片"), ("使用esp", "接下来演示")):
            left, right = (0, RATE, first, True), (RATE, 2 * RATE, second, True)
            events = self.captions.push(left) + self.captions.push(right) + self.captions.flush()
            self.assertEqual([ev for ev in events if ev[3]], [left, right])

    def test_standalone_model_can_span_two_segments(self):
        self.assertEqual(self.captions.push((0, RATE, "ESP", True)), [])
        self.assertEqual(self.captions.push((RATE, 2 * RATE, "三十二", False)), [])
        final = self.captions.push((RATE, 2 * RATE, "三十二", True))
        self.assertEqual(final, [(0, 2 * RATE, "ESP 三十二", True)])
        self.assertEqual(self.catalog.display_chips(final[0][2]), "ESP32")

    def test_audio_candidate_needs_a_matching_model_or_hardware_context(self):
        for raw in ("asp.net", "asp三十二个接口", "wasp三二s三"):
            event = (0, RATE, raw, True)
            self.assertEqual(self.captions.push(event, (raw.index("asp"),)), [event])
        left = (0, RATE, "这块开发板使用asp", True)
        offset = (left[2].index("asp"),)
        self.captions.push(left, offset)
        self.assertEqual(self.captions.flush(), [left])
        self.captions.push(left, offset)
        self.assertEqual(self.captions.push((RATE, 2 * RATE, "三十二芯", False)), [])
        final = self.captions.push((RATE, 3 * RATE, "三十二芯片", True))
        self.assertEqual(final, [(0, 3 * RATE, "这块开发板使用esp 三十二芯片", True)])
        event = (0, RATE, "asp三二s三开发版", True)
        self.assertEqual(self.captions.push(event), [event])
        self.assertEqual(self.captions.push(event, (0,)), [(0, RATE, "esp三二s三开发版", True)])
        self.captions.push(left, offset)
        right = (RATE, 2 * RATE, "三十二个接口", True)
        self.assertEqual(self.captions.push(right), [left, right])

    def test_silence_hard_boundary_and_late_utterance_release_original(self):
        left = (0, RATE, "使用ESP三", True)
        right = (RATE + JOIN_GAP + 1, 4 * RATE, "二芯片", True)
        self.captions.push(left)
        self.assertEqual(self.captions.advance(RATE + JOIN_GAP, None), [left])
        self.captions.push(left)
        self.assertEqual(self.captions.push(right), [left, right])
        self.captions.push(left)
        self.assertEqual(self.captions.flush(), [left])
        self.assertEqual(self.captions.push(right), [right])
