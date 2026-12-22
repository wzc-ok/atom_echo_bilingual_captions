import json
import unittest

from desktop.caption_text import CONFIG, CaptionFormatter, english_numbers


class CaptionTextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formatter = CaptionFormatter()

    def test_entire_snapshot_recognized_verbatim(self):
        names = json.loads((CONFIG / "m5-products.json").read_text("utf-8"))["names"]
        for name in names:
            with self.subTest(name=name):
                prefix = "" if any(c.isalpha() for c in name) else "型号"
                self.assertEqual(list(self.formatter.catalog.mentions(prefix + name)),
                                 [(len(prefix), len(prefix + name), name)])

    def test_spoken_names_and_longest_model(self):
        text = "用m五stick c plus二连接atom s三 r cam、core二 v一点一和Cardputer Zero"
        names = [name for _, _, name in self.formatter.catalog.mentions(text)]
        self.assertEqual(names, ["M5StickC PLUS2", "AtomS3R-CAM", "Core2 v1.1", "CardputerZero"])
        self.assertEqual(list(self.formatter.catalog.mentions("we can read the newspaper")), [])

    def test_esp32_spoken_forms_suffixes_and_quantities(self):
        for spoken, name in [
            ("esp三二", "ESP32"), ("E S P 三十二", "ESP32"),
            ("E.S.P. thirty-two S three", "ESP32-S3"),
            ("esp三十二c三", "ESP32-C3"), ("ESP three two c六一", "ESP32-C61"),
            ("ESP32-PICO-D4", "ESP32-PICO-D4"),
        ]:
            with self.subTest(spoken=spoken):
                self.assertEqual(self.formatter.translate(spoken, self.fail), name)
        self.assertEqual(list(self.formatter.catalog.mentions("三十二个接口和ASP.NET或desp32")), [])
        self.assertEqual(self.formatter.catalog.display_chips("把esp 三十二和E S P 三二S三连起来"),
                         "把ESP32和ESP32-S3连起来")
        def translate(template):
            self.assertEqual(template, "2块ZXQ7100开发板有32个接口")
            return "2 ZXQ7100 boards have 32 interfaces."
        self.assertEqual(self.formatter.translate("两块esp三十二s三开发板有三十二个接口", translate),
                         "two ESP32-S3 boards have thirty-two interfaces.")

    def test_quantities_decimal_and_enumeration(self):
        self.assertEqual(english_numbers("1, two, 3; 23; 3.30V; the 21st; -0.5%; $2"),
                         "one, two, three; twenty-three; three point three zero V; "
                         "the twenty-first; minus zero point five percent; two dollars")
        self.assertEqual(english_numbers("No one saw one another."), "No one saw one another.")
        text = "两个模块和三点三伏，百分之五，一起测试。"
        def translate(template):
            self.assertEqual(template, "2个模块和3.3伏，5%，一起测试。")
            return "Test 2 modules together at 3.3 volts and 5%."
        self.assertEqual(self.formatter.translate(text, translate),
                         "Test two modules together at three point three volts and five percent.")
        self.assertEqual(self.formatter.translate("3.96", lambda x: x), "three point nine six")

    def test_restores_names_after_reordering_and_glossary(self):
        def translate(template):
            self.assertEqual(template, "用2台ZXQ7100连接1台ZXQ7101")
            return "One ZXQ 7101 connects to two ZXQ7100s."
        result = self.formatter.translate("用两台atom echo连接一台CardputerZero", translate, {"Zero": "0"})
        self.assertEqual(result, "One CardputerZero connects to two ATOM ECHO.")

    def test_workshop_connection_command_keeps_direction_count_and_negation(self):
        for text, expected in (
            ("请把两台ATOM ECHO连接到一台Core2", "Please connect two ATOM ECHO to one Core2."),
            ("别将CoreS3接到Glass 2 Unit上。", "Do not connect CoreS3 to Glass 2 Unit."),
            ("请把Glass 2 Unit接到CoreS3", "Please connect Glass 2 Unit to CoreS3."),
        ):
            self.assertEqual(self.formatter.translate(text, self.fail), expected)

    def test_counts_around_product_names(self):
        translate = lambda _: "Please connect 2 ZXQ7100s to 1 ZXQ7101."
        self.assertEqual(self.formatter.translate("请把两台 ATOM ECHO 连接到一台 Core2", translate),
                         "Please connect two ATOM ECHO to one Core2.")
        self.assertEqual(self.formatter.translate("Core2 v1.1", self.fail), "Core2 v1.1")
        self.assertEqual(self.formatter.translate("1 to 3 HUB Expansion Unit", self.fail),
                         "1 to 3 HUB Expansion Unit")

    def test_missing_or_repeated_marker_preserves_every_occurrence(self):
        translations = {"连接ZXQ7100和ZXQ7101": "Connect to ZXQ7100 twice: ZXQ7100.",
                        "连接": "Connect.", "和": "and"}
        result = self.formatter.translate("连接ATOM ECHO和Core2", translations.__getitem__)
        self.assertEqual(result, "Connect ATOM ECHO and Core2")
