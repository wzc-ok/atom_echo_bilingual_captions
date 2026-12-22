import base64
import json
import os
import queue
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from websockets.asyncio.client import connect
from websockets.sync.server import serve

from desktop import doubao_ast_pb2 as ast
from desktop.cloud_config import validate_backend
from desktop.cloud_protocols import Doubao, Qwen, Qwen35, SubtitlePairs
from desktop.credentials import CloudCredentials
from desktop.session import Session

ENV = {"DOUBAO_API_KEY": "test", "DASHSCOPE_API_KEY": "test", "DASHSCOPE_WORKSPACE_ID": "test"}


class CloudTests(unittest.TestCase):
    def setUp(self):
        vault = patch("desktop.cloud_config.read_saved", return_value=None)
        self.saved = vault.start()
        self.addCleanup(vault.stop)

    def simulate(self, server_handler, session, *, expected_url=None):
        errors = []

        def handler(ws):
            try:
                server_handler(ws)
            except Exception as exc:  # noqa: BLE001 - re-raise handler errors on the test thread
                errors.append(exc)

        with serve(handler, "127.0.0.1", 0) as server:
            port = server.socket.getsockname()[1]

            def loopback(url, **kwargs):
                self.assertTrue(url.startswith("wss://"))
                if expected_url is not None:
                    self.assertEqual(url, expected_url)
                return connect(f"ws://127.0.0.1:{port}", proxy=None, **kwargs)

            serving = threading.Thread(target=server.serve_forever)
            serving.start()
            try:
                with patch.dict(os.environ, ENV), patch("desktop.cloud_engine.connect", loopback):
                    session.run()
            finally:
                server.shutdown()
                serving.join(3)
        if errors:
            raise errors[0]

    def test_doubao_wav_through_socket_and_final_after_finish(self):
        pcm = bytes(range(160)) * 41
        received = bytearray()
        packet_sizes = []
        captions = Mock()

        def handler(ws):
            start = ast.TranslateRequest.FromString(ws.recv(timeout=3))
            self.assertEqual(ws.request.headers["X-Api-Key"], "from-dialog")
            self.assertEqual(start.event, ast.START)
            self.assertEqual((start.source_audio.rate, start.source_audio.bits), (16000, 16))
            self.assertEqual((start.request.mode, start.request.source_language, start.request.target_language),
                             ("s2t", "auto", "en"))
            self.assertIn("M5StickS3", start.request.corpus.hot_words_list)
            self.assertEqual(start.request.corpus.glossary_list["达摩院"], "DAMO Academy")

            def event(kind, **fields):
                ws.send(ast.TranslateResponse(event=kind, **fields).SerializeToString())

            event(ast.STARTED)
            while True:
                packet = ast.TranslateRequest.FromString(ws.recv(timeout=3))
                self.assertEqual(packet.request_meta.session_id, start.request_meta.session_id)
                if packet.event == ast.FINISH:
                    break
                self.assertEqual(packet.event, ast.AUDIO)
                received.extend(packet.source_audio.binary_data)
                packet_sizes.append(len(packet.source_audio.binary_data))
            event(ast.SOURCE_START, start_time=10)
            event(ast.TARGET_START, start_time=12)
            event(ast.SOURCE_TEXT, text="启动")
            event(ast.SOURCE_TEXT, text="设备")
            event(ast.SOURCE_END, start_time=10, end_time=180, detected_language="zh")
            for fragment in ("Start", " the", " dev", "ice"):
                event(ast.TARGET_TEXT, text=fragment)
            event(ast.TARGET_END, start_time=12, end_time=180, text="Start the device.")
            event(ast.FINISHED)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(pcm)
            session = Session(path, True, False, Mock(), captions, backend="doubao",
                              credentials=CloudCredentials("from-dialog"))
            with patch.dict("sys.modules", {"desktop.local_engine": None, "desktop.models": None}):
                self.simulate(handler, session, expected_url="wss://openspeech.bytedance.com/api/v4/ast/v2/translate")
        self.assertEqual(received, pcm)
        self.assertEqual(packet_sizes, [2560, 2560, len(pcm) - 5120])
        self.assertEqual([c.args for c in captions.call_args_list if c.args[-1]],
                         [(.01, .18, "启动设备", "Start the device.", True)])
        self.assertEqual([(c.args[2], c.args[3]) for c in captions.call_args_list if not c.args[-1]], [
            ("启动", ""), ("启动设备", ""),
            ("启动设备", "Start"), ("启动设备", "Start the"),
            ("启动设备", "Start the dev"), ("启动设备", "Start the device"),
        ])

    def test_hybrid_uses_local_drafts_and_reviews_each_original_audio_segment_once(self):
        from desktop.caption_text import ProductCatalog

        clips = [b"\x10\x00" * 3200, b"\x20\x00" * 3200]
        finals = [[("请坐。", "Please sit down.")],
                  [("使用达摩院", "Use DAMO Academy"), ("的模型。", "models.")]]
        received = []
        captions = Mock()

        def handler(ws):
            start = ast.TranslateRequest.FromString(ws.recv(timeout=3))
            self.assertEqual(ws.request.headers["X-Api-Key"], "test")
            self.assertEqual(start.request.corpus.glossary_list["达摩院"], "DAMO Academy")
            ws.send(ast.TranslateResponse(event=ast.STARTED).SerializeToString())
            pcm = bytearray()
            while True:
                pkt = ast.TranslateRequest.FromString(ws.recv(timeout=3))
                if pkt.event == ast.FINISH:
                    break
                pcm.extend(pkt.source_audio.binary_data)
            parts = finals[len(received)]
            received.append(bytes(pcm))
            for i, (source, english) in enumerate(parts):
                for kind, text in ((ast.SOURCE_END, source), (ast.TARGET_END, english)):
                    ws.send(ast.TranslateResponse(event=kind, start_time=100*i, end_time=100*(i+1),
                                                  text=text).SerializeToString())
            ws.send(ast.TranslateResponse(event=ast.FINISHED).SerializeToString())

        def recognize(pos, data):
            if not any(data):
                return []  # Local model warmup.
            return {0: [(0, 1600, "请", False)], 1600: [(0, 3200, "请坐", True)],
                    3200: [], 4800: [(3200, 6400, "使用达摩院的模型", True)]}[pos]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(b"".join(clips))
            with (patch("desktop.local_engine.MODELS", Path(folder)),
                  patch("desktop.local_engine.Recognizer") as recognizer,
                  patch("desktop.local_engine.Translator") as translator):
                recognizer.return_value.feed.side_effect = recognize
                recognizer.return_value.finish.return_value = []
                recognizer.return_value.active = False
                translator.return_value.formatter.catalog = ProductCatalog()
                translator.return_value.translate.return_value = "Have a seat."
                self.simulate(handler, Session(path, True, False, Mock(), captions, backend="hybrid"),
                              expected_url=Doubao.url)
                translated = [call.args[0] for call in translator.return_value.translate.call_args_list]
                self.assertEqual(translated, ["你好", "请坐"])
        self.assertEqual(received, clips)
        self.assertEqual([call.args for call in captions.call_args_list], [
            (0, .2, "请坐", "Have a seat.", False),
            (0, .2, "请坐。", "Please sit down.", True),
            (.2, .4, "使用达摩院的模型。", "Use DAMO Academy models.", True),
        ])

    def test_hybrid_retries_empty_review_and_preserves_audio_key_and_order(self):
        from desktop.cloud_review import CloudReview

        caption = Mock()
        review = CloudReview(caption, CloudCredentials("test"))
        with patch("desktop.cloud_review.CloudEngine") as engine, patch("desktop.cloud_review.sleep"):
            def complete_second_upload():
                if engine.return_value.boundary.call_count == 2:
                    collect = engine.call_args.args[1]
                    collect(1.0, 1.5, "继续。", "Continue.", True)
                    collect(.5, .9, "准备好，", "Get ready,", True)

            engine.return_value.boundary.side_effect = complete_second_upload
            review.submit(32000, 48000, bytes(32000))
            review.close()
            self.assertEqual(engine.return_value.boundary.call_count, 2)
            self.assertEqual([call.args for call in caption.call_args_list if call.args[-1]],
                             [(2., 3., "准备好，继续。", "Get ready, Continue.", True)])

    def test_hybrid_unreviewed_sentence_never_becomes_a_final(self):
        from desktop.cloud_review import CloudReview

        for failure in (None, OSError("cloud disconnected")):
            with self.subTest(failure=failure), patch("desktop.cloud_review.CloudEngine") as engine:
                engine.return_value.boundary.side_effect = failure
                caption = Mock()
                review = CloudReview(caption, CloudCredentials("test"))
                self.assertTrue(review.contains_term("在ESP32-S3上测试"))
                self.assertTrue(review.contains_term("请介绍达摩院AI团队"))
                self.assertTrue(review.contains_term("不要接到十二伏"))
                self.assertTrue(review.contains_term("改用 3.3V"))
                self.assertFalse(review.contains_term("a rapid change"))
                review.submit(0, 1600, bytes(3200))
                with self.assertRaisesRegex(RuntimeError, "云端复核失败"):
                    review.close()
                caption.assert_not_called()
                engine.return_value.close.assert_called_once()

    def test_qwen_mute_opens_new_stream_and_preserves_device_clock(self):
        captions = Mock()
        streams = []

        def handler(ws):
            self.assertEqual(ws.request.headers["Authorization"], "Bearer test")

            def event(kind, **fields):
                ws.send(json.dumps({"type": kind, **fields}))

            event("session.created")
            config = json.loads(ws.recv(timeout=3))["session"]
            self.assertEqual(config["output_modalities"], ["text"])
            self.assertEqual(config["translation"]["language"], "en")
            event("session.updated")
            pcm = bytearray()
            while True:
                msg = json.loads(ws.recv(timeout=3))
                if msg["type"] == "session.finish":
                    break
                pcm.extend(base64.b64decode(msg["audio"]))
            streams.append(pcm)
            event("input_audio_buffer.speech_started", item_id="s", audio_start_ms=0)
            event("input_audio_buffer.speech_stopped", item_id="s", audio_end_ms=20)
            event("response.text.delta", item_id="t", delta="Power")
            event("conversation.item.created", previous_item_id="s", item={"id": "t", "role": "assistant"})
            event("response.text.done", item_id="t", text="Power on.")
            event("conversation.item.input_audio_transcription.completed", item_id="s",
                  transcript="启动 Core2", language="en")
            event("session.finished")

        frames = [(1, 0, 0, bytes(640)), (1, 1, 320, b""), (1, 2, 640, bytes(640))]
        session = Session("unused", False, False, Mock(), captions, backend="qwen")
        with patch.object(session, "live_source", return_value=frames):
            self.simulate(handler, session)
        self.assertEqual(streams, [bytes(640)] * 2)
        self.assertEqual([c.args for c in captions.call_args_list if c.args[-1]], [
            (0, .02, "启动 Core2", "Power on.", True), (.04, .06, "启动 Core2", "Power on.", True)])

    def test_qwen35_confirmed_english_before_next_audio_packet(self):
        shown = threading.Event()
        captions = []
        def caption(start, end, source, english, final):
            captions.append((start, end, source, english, final))
            if english == "Do not disconnect" and not final:
                shown.set()

        def microphone():
            yield 1, 0, 0, bytes(3200)
            if not shown.wait(3):
                raise AssertionError("The confirmed phrase was held until the end of speech")
            yield 1, 1, 1600, bytes(3200)

        def handler(ws):
            def event(kind, **values):
                ws.send(json.dumps({"type": kind, **values}))

            event("session.created")
            options = json.loads(ws.recv(timeout=3))["session"]
            self.assertEqual(options["modalities"], ["text"])
            self.assertNotIn("output_modalities", options)
            self.assertEqual(options["turn_detection"]["type"], "server_vad")
            self.assertEqual(options["input_audio_transcription"]["model"], "qwen3-asr-flash-realtime")
            self.assertEqual((options["input_audio_format"], options["sample_rate"]), ("pcm", 16000))
            self.assertEqual(options["translation"]["language"], "en")
            self.assertIn("M5StickS3", options["translation"]["corpus"]["phrases"])
            event("session.updated")
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "input_audio_buffer.append")
            event("input_audio_buffer.speech_started", item_id="s", audio_start_ms=0)
            event("response.text.text", item_id="t", text="", stash="Disconnect")
            event("response.text.text", item_id="t", text="Do not", stash="remove it")
            event("conversation.item.created", previous_item_id="s", item={"id": "t", "role": "assistant"})
            event("response.text.text", item_id="t", text="Do not disconnect", stash="the other board")
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "input_audio_buffer.append")
            event("conversation.item.input_audio_transcription.text", item_id="s", text="不要", stash="删除")
            event("conversation.item.input_audio_transcription.text", item_id="s", text="不要断开", stash="")
            event("input_audio_buffer.speech_stopped", item_id="s", audio_end_ms=200)
            event("conversation.item.input_audio_transcription.completed", item_id="s",
                  transcript="不要断开 M5Stack。", language="zh")
            english = "Do not disconnect M5Stack."
            event("response.text.done", item_id="t", text=english)
            event("response.done", response={"status": "completed", "output": [
                {"id": "t", "role": "assistant", "content": [{"type": "text", "text": english}]}]})
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "session.finish")
            event("session.finished")

        session = Session("unused", False, False, Mock(), caption, backend="qwen35")
        with patch.object(session, "live_source", side_effect=microphone):
            self.simulate(handler, session, expected_url=(
                "wss://test.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime?model=qwen3.5-livetranslate-flash-realtime"))
        self.assertEqual([row[3] for row in captions[:2]], ["Do not", "Do not disconnect"])
        self.assertEqual([row[2] for row in captions if row[2]][:2], ["不要", "不要断开"])
        self.assertFalse(any("other board" in en or "remove it" in en or "删除" in zh for _, _, zh, en, _ in captions))
        self.assertEqual([row for row in captions if row[-1]], [
            (0, .2, "不要断开 M5Stack。", "Do not disconnect M5Stack.", True)])

    def test_qwen35_interrupted_response_does_not_commit_partial_translation(self):
        captions = Mock()
        client = Qwen35(SubtitlePairs(captions, independent_drafts=True), {}, CloudCredentials("test", "test"))
        for kind, values in [
            ("input_audio_buffer.speech_started", {"item_id": "s", "audio_start_ms": 0}),
            ("input_audio_buffer.speech_stopped", {"item_id": "s", "audio_end_ms": 100}),
            ("conversation.item.input_audio_transcription.completed", {"item_id": "s", "transcript": "保持供电"}),
            ("conversation.item.created", {"previous_item_id": "s", "item": {"role": "assistant", "id": "t"}}),
            ("response.text.done", {"item_id": "t", "text": "Keep"}),
        ]:
            client.receive(json.dumps({"type": kind, **values}))
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            client.receive(json.dumps({"type": "response.done", "response": {"status": "incomplete"}}))
        self.assertFalse(any(c.args[-1] for c in captions.call_args_list))

    def test_later_english_is_published_once_while_an_earlier_translation_is_pending(self):
        caption = Mock()
        pairs = SubtitlePairs(caption, independent_drafts=True)
        first, next_row = pairs.rows["first"], pairs.rows["next"]
        first.start, first.end, first.source, first.source_final = 0, 200, "准备好", True
        next_row.start, next_row.english = 200, "Do not unplug the cable."
        pairs.publish()
        pairs.publish()
        self.assertEqual([c.args[3] for c in caption.call_args_list], ["", next_row.english])
        next_row.end, next_row.source = 250, "不要拔线"
        next_row.source_final = next_row.english_final = True
        pairs.publish()
        first.english, first.english_final = "Get ready.", True
        pairs.finish()
        self.assertEqual([c.args[0] for c in caption.call_args_list if c.args[-1]], [.2, 0])

    def test_doubao_pairs_accept_translation_first_and_commit_once(self):
        caption = Mock()
        client = Doubao(SubtitlePairs(caption, independent_drafts=True), {}, CloudCredentials("test"))
        def event(kind, **fields):
            client.receive(ast.TranslateResponse(event=kind, **fields).SerializeToString())

        event(ast.SOURCE_START, start_time=20)
        event(ast.TARGET_START, start_time=20)
        event(ast.TARGET_TEXT, text="Power on.")
        event(ast.TARGET_END, start_time=20, end_time=180, text="Power on.")
        event(ast.SOURCE_TEXT, text="开机")
        event(ast.SOURCE_END, start_time=20, end_time=180, text="开机")
        client.pairs.finish()
        self.assertEqual([c.args[2:] for c in caption.call_args_list], [
            ("", "Power on.", False), ("开机", "Power on.", False), ("开机", "Power on.", True)])

    def test_result_received_while_waiting_for_microphone(self):
        # The next frame is released by the caption callback itself. Pausing the
        # WebSocket loop inside a blocking microphone read would time out here.
        from desktop.cloud_engine import CloudEngine

        incoming = queue.Queue()
        engine = CloudEngine("doubao", lambda *row: incoming.put(row), Mock(), CloudCredentials("test"))
        try:
            pairs = SubtitlePairs(engine.caption, independent_drafts=True)
            protocol = Doubao(pairs, {}, CloudCredentials("test"))
            message = ast.TranslateResponse(event=ast.SOURCE_TEXT, text="欢迎").SerializeToString()
            engine.runner.get_loop().call_later(.01, protocol.receive, message)
            self.assertEqual(engine.wait_frame(incoming, timeout=1), (0, 0, "欢迎", "", False))
        finally:
            engine.close()

    def test_doubao_mute_reopens_cloud_and_preserves_audio_clock(self):
        captions = Mock()
        def handler(ws):
            start = ast.TranslateRequest.FromString(ws.recv(timeout=3))
            self.assertEqual(start.event, ast.START)
            ws.send(ast.TranslateResponse(event=ast.STARTED).SerializeToString())
            self.assertEqual(ast.TranslateRequest.FromString(ws.recv(timeout=3)).event, ast.AUDIO)
            self.assertEqual(ast.TranslateRequest.FromString(ws.recv(timeout=3)).event, ast.FINISH)
            for kind, text in ((ast.SOURCE_END, "打开"), (ast.TARGET_END, "Open.")):
                ws.send(ast.TranslateResponse(event=kind, end_time=20, text=text).SerializeToString())
            ws.send(ast.TranslateResponse(event=ast.FINISHED).SerializeToString())

        session = Session("unused", False, False, Mock(), captions, backend="doubao")
        frames = [(1, 0, 0, bytes(640)), (1, 1, 320, b""), (1, 2, 640, bytes(640))]
        with patch.object(session, "live_source", return_value=frames):
            self.simulate(handler, session)
        self.assertEqual([c.args for c in captions.call_args_list if c.args[-1]], [
            (0, .02, "打开", "Open.", True), (.04, .06, "打开", "Open.", True)])

    def test_english_uses_original_once_and_duplicate_finals_do_not_reopen(self):
        caption = Mock()
        client = Qwen(SubtitlePairs(caption), {}, CloudCredentials("test", "test"))
        events = [
            ("input_audio_buffer.speech_started", {"item_id": "s", "audio_start_ms": 0}),
            ("input_audio_buffer.speech_stopped", {"item_id": "s", "audio_end_ms": 100}),
            ("conversation.item.created", {"previous_item_id": "s", "item": {"id": "t", "role": "assistant"}}),
            ("conversation.item.input_audio_transcription.completed",
             {"item_id": "s", "transcript": "Keep the cable connected.", "language": "en"}),
            ("response.text.done", {"item_id": "t", "text": "Keep it connected."}),
        ]
        for kind, fields in events + events[-2:]:
            client.receive(json.dumps({"type": kind, **fields}))
        caption.assert_called_once_with(0, .1, "Keep the cable connected.", "Keep the cable connected.", True)

    def test_missing_credentials_are_checked_before_audio(self):
        with patch.dict(os.environ, {}, clear=True):
            validate_backend("local")
            for backend, key in (("doubao", "DOUBAO_API_KEY"), ("doubao_live", "DOUBAO_API_KEY"), ("qwen", "DASHSCOPE_API_KEY")):
                session = Session("unused", False, False, Mock(), Mock(), backend=backend)
                with patch.object(session, "read") as read, self.assertRaisesRegex(ValueError, key):
                    session.run()
                read.assert_not_called()

    def test_service_error_is_visible_without_local_fallback(self):
        def handler(ws):
            ws.recv(timeout=3)
            ws.send(ast.TranslateResponse(event=ast.FAILED, response_meta={"status_code": 45000001,
                                          "message": "permission denied"}).SerializeToString())

        session = Session("unused", False, False, Mock(), Mock(), backend="doubao")
        with patch.object(session, "read") as read, self.assertRaisesRegex(RuntimeError, "45000001"):
            self.simulate(handler, session)
        read.assert_not_called()

    def test_credential_precedence_and_local_isolation(self):
        with patch.dict(os.environ, ENV):
            self.assertIsNone(validate_backend("local"))
            self.saved.assert_not_called()
            self.assertEqual(validate_backend("qwen"), CloudCredentials("test", "test"))
            self.assertEqual(validate_backend("qwen35"), CloudCredentials("test", "test"))
            self.assertEqual(validate_backend("doubao_live"), CloudCredentials("test"))
            self.saved.assert_called_with("doubao")
            self.saved.return_value = CloudCredentials("saved", "ws-old")
            self.assertEqual(validate_backend("qwen"), CloudCredentials("saved", "ws-old"))
            self.assertEqual(validate_backend("qwen35"), CloudCredentials("saved", "ws-old"))
            self.saved.assert_called_with("qwen")
            self.assertEqual(validate_backend("qwen", CloudCredentials("once", "ws-new")),
                             CloudCredentials("once", "ws-new"))
            self.assertEqual(os.environ["DASHSCOPE_API_KEY"], "test")

    def test_edit_and_remove_provider_credentials_from_console(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QLineEdit

        from desktop.app import Window
        from desktop.credential_dialog import CredentialDialog

        vault = {}

        def save(backend, values):
            if values is None:
                vault.pop(backend, None)
            else:
                vault[backend] = values

        def fill(dialog, key, remember):
            self.assertEqual(dialog.key.echoMode(), QLineEdit.EchoMode.Password)
            dialog.key.setText(key)
            if dialog.backend == "qwen":
                dialog.accept()  # Workspace is required, and no key should be persisted yet.
                self.assertFalse(dialog.result())
                self.assertIn("业务空间", dialog.message.text())
                dialog.workspace.setText("ws-demo")
            else:
                self.assertIsNone(dialog.workspace)
            dialog.remember.setChecked(remember)
            dialog.accept()
            return dialog.result()

        self.saved.side_effect = vault.get
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings),
                  patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.Thread"),
                  patch.dict(os.environ, {}, clear=True),
                  patch("desktop.credential_dialog.read_saved", side_effect=vault.get),
                  patch("desktop.credential_dialog.save_credentials", side_effect=save)):
                window = Window()
                self.assertFalse(window.api_settings.isEnabled())
                window.modes["cloud"].click()
                with patch.object(CredentialDialog, "exec", lambda d: fill(d, "doubao-demo-key", False)):
                    window.api_settings.click()
                self.assertFalse(vault)
                window.ports.setEditText("COM_TEST")
                window.toggle()
                self.assertFalse(window.api_settings.isEnabled())
                self.assertEqual(window.session.credentials.api_key, "doubao-demo-key")
                window.complete("已结束")
                window.provider.setCurrentIndex(window.provider.findData("qwen"))
                with patch.object(CredentialDialog, "exec", lambda d: fill(d, "qwen-demo-key", True)):
                    window.api_settings.click()
                self.assertEqual(vault, {"qwen": CloudCredentials("qwen-demo-key", "ws-demo")})
                window.provider.setCurrentIndex(window.provider.findData("qwen35"))
                window.toggle()
                self.assertEqual(window.session.credentials, vault["qwen"])
                self.assertEqual(window.session.backend, "qwen35")
                window.complete("已结束")
                self.assertNotIn("qwen-demo-key", window.status.text())
                window.close()
                reopened = Window()
                self.assertEqual(reopened.provider.currentData(), "qwen35")
                def cancel(dialog):
                    self.assertTrue(dialog.remember.isChecked())
                    self.assertEqual(dialog.workspace.text(), "ws-demo")
                    dialog.key.setText("discarded")
                    dialog.reject()
                    return dialog.result()
                with patch.object(CredentialDialog, "exec", cancel):
                    reopened.api_settings.click()
                self.assertEqual(validate_backend("qwen").api_key, "qwen-demo-key")
                def clear(dialog):
                    dialog.clear_credentials()
                    return dialog.result()
                with patch.object(CredentialDialog, "exec", clear):
                    reopened.api_settings.click()
                self.assertFalse(vault)
                with self.assertRaises(ValueError):
                    validate_backend("doubao")
                settings.sync()
                self.assertNotIn("demo-key", Path(settings.fileName()).read_text())
                reopened.close()
                app.processEvents()

    def test_console_switch_replay_export_and_persisted_choice(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "config.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings),
                  patch("desktop.app.comports", return_value=[]), patch("desktop.app.Thread"),
                  patch.dict(os.environ, {}, clear=True)):
                window = Window()
                self.assertTrue(window.modes["local"].isChecked())
                self.assertFalse(window.provider.isEnabled())
                window.show_caption(0, 1, "上次", "Last time", True)
                window.modes["cloud"].click()
                window.provider.setCurrentIndex(window.provider.findData("qwen"))
                with patch("desktop.app.QFileDialog.getOpenFileName", return_value=("sample.wav", "")):
                    window.choose_file()
                self.assertEqual(len(window.rows), 1)
                self.assertIsNone(window.session)
                self.assertIn("DASHSCOPE_API_KEY", window.status.text())
                with patch.dict(os.environ, ENV):
                    window.toggle()
                self.assertTrue(window.session.is_file)
                self.assertEqual(window.session.backend, "qwen")
                self.assertFalse(window.provider.isEnabled())
                self.assertFalse(window.mode_picker.isEnabled())
                window.status_update("模型就绪，等待音频")
                self.assertFalse(window.rows)
                window.show_caption(.5, 1, "保持供电", "Keep the power on.", False)
                self.assertEqual(window.subtitle.text(), "Keep the power on.")
                window.show_caption(.1, .4, "上一句", "Prior sentence.", True)
                self.assertEqual(window.subtitle.text(), "Keep the power on.")
                self.assertIn("Keep the power on.", window.current.text())
                self.assertIn("Prior sentence.", window.history.toPlainText())
                window.show_caption(.5, 1, "保持供电", "Keep the power on.", True)
                window.complete("已结束")
                self.assertTrue(window.provider.isEnabled())
                path = Path(folder) / "out.srt"
                with patch("desktop.app.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                    window.export()
                self.assertIn("00:00:00,500 --> 00:00:01,000\nKeep the power on.", path.read_text("utf-8-sig"))
                window.close()
                reopened = Window()
                self.assertTrue(reopened.modes["cloud"].isChecked())
                self.assertEqual(reopened.provider.currentData(), "qwen")
                reopened.close()
                app.processEvents()

    def test_doubao_source_can_appear_before_english_without_blank_projection(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.monotonic", return_value=100.0)):
                window = Window()
                try:
                    window.active_backend = "doubao"
                    window.show_caption(0, 1, "你好", "Hello.", True)
                    window.show_caption(2, 3, "开机", "", False)
                    self.assertEqual(window.current.text(), "开机")
                    self.assertEqual(window.subtitle.text(), "Hello.")
                    window.bilingual.setChecked(True)
                    self.assertEqual(window.subtitle.text(), "开机")
                    window.bilingual.setChecked(False)
                    self.assertEqual(window.subtitle.text(), "Hello.")
                    window.bilingual.setChecked(True)
                    window.show_caption(2, 3, "开机", "Power", False)
                    self.assertEqual(window.subtitle.text(), "Power\n开机")
                    self.assertEqual(len(window.rows), 1)
                    window.show_caption(2, 3, "开机", "Power on.", True)
                    self.assertEqual(window.rows[-1], (2, 3, "开机", "Power on."))
                finally:
                    window.close()
                app.processEvents()

    def test_single_caption_keeps_one_pair_and_remembers_live_layout_changes(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            ini = str(Path(folder) / "layout.ini")
            with (patch("desktop.app.QSettings", side_effect=lambda *_: QSettings(ini, QSettings.IniFormat)),
                  patch("desktop.app.comports", return_value=[])):
                window = Window()
                try:
                    self.assertTrue(window.single_caption.isChecked())
                    window.bilingual.setChecked(True)
                    for mode in ("local", "doubao", "hybrid"):
                        with self.subTest(mode=mode):
                            window.active_backend = mode
                            window.pending_reset = True
                            window.status_update("模型就绪，等待音频")
                            window.subtitle.resize(300, 120)
                            app.processEvents()
                            geometry = window.subtitle.geometry()
                            window.events.caption.emit(0, 1, "第一句", "First", False)
                            english = "Keep the power on until the screen finishes updating."
                            window.events.caption.emit(2, 3, "请保持供电", english.replace("until", "\nuntil"), False)
                            window.events.caption.emit(0, 1, "第一句。", "First.", True)
                            label = "[Draft] " if mode == "hybrid" else ""
                            self.assertEqual(window.subtitle.text(), label + english + "\n请保持供电")
                            self.assertEqual(window.subtitle.geometry(), geometry)
                            self.assertFalse(window.subtitle.wordWrap())
                            self.assertFalse(window.read_timer.isActive())
                            window.single_caption.click()
                            self.assertTrue(window.subtitle.wordWrap())
                            self.assertIn("First.\n第一句。\n\n", window.subtitle.text())
                            window.single_caption.click()
                            self.assertEqual(window.subtitle.geometry(), geometry)
                            window.events.caption.emit(2, 3, "请保持供电。", english, True)
                            self.assertEqual(window.subtitle.text(), english + "\n请保持供电。")
                            self.assertEqual([r[0] for r in window.rows], [0, 2])
                    window.single_caption.click()
                finally:
                    window.close()
                reopened = Window()
                try:
                    self.assertFalse(reopened.single_caption.isChecked())
                    self.assertTrue(reopened.bilingual.isChecked())
                finally:
                    reopened.close()

    def test_overlay_paints_live_english_updates_while_prior_sentences_are_readable(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window
        from desktop.overlay import SubtitleOverlay

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            painted = []
            paint = SubtitleOverlay.paintEvent

            def record(widget, event):
                paint(widget, event)
                painted.append(widget.text())

            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch.object(SubtitleOverlay, "paintEvent", record)):
                window = Window()
                try:
                    window.single_caption.setChecked(False)
                    for mode in ("local", "hybrid", "doubao", "qwen", "qwen35"):
                        with self.subTest(mode=mode):
                            window.active_backend = mode
                            window.pending_reset = True
                            window.status_update("模型就绪，等待音频")
                            window.events.caption.emit(0, 1, "第一句", "First.", True)
                            window.events.caption.emit(1, 2, "第二句", "Second.", True)
                            for draft in ("When", "When the screen", "When the screen updates"):
                                painted.clear()
                                window.events.caption.emit(2, 3, "当屏幕更新", draft, False)
                                app.processEvents()
                                label = "[Draft] " if mode == "hybrid" else ""
                                self.assertIn(f"First.\n\nSecond.\n\n{label}{draft}", painted)
                                self.assertIn(draft, window.current.text())
                                self.assertEqual(len(window.rows), 2)
                            window.events.caption.emit(2, 4, "当屏幕更新。", "When the screen updates.", True)
                            self.assertEqual(len(window.rows), 3)
                            self.assertNotIn("[Draft]", window.subtitle.text())
                finally:
                    window.close()

    def test_final_gets_new_reading_time_even_after_a_cosmetic_change_or_a_skipped_draft(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.monotonic") as clock):
                window = Window()
                try:
                    window.active_backend = "hybrid"
                    window.single_caption.setChecked(False)
                    clock.return_value = 10.
                    window.show_caption(0, 1, "接电源", "Connect the power", False)
                    clock.return_value = 10.3
                    window.show_caption(0, 1, "接，", "Connect,", False)
                    self.assertEqual(window.subtitle.text(), "[Draft] Connect the power")
                    window.show_caption(1, 2, "十二伏", "Use 12V", False)
                    window.show_caption(2, 3, "打开开关", "Turn it on.", True)
                    window.show_caption(0, 1, "接电源", "Connect the power.", True)
                    self.assertEqual(window.projected[0].read_until, 15.3)
                    self.assertEqual(window.subtitle.text(), "Connect the power.\n\n[Draft] Use 12V\n\nTurn it on.")
                    clock.return_value = 12.
                    window.show_caption(1, 2, "五伏", "Use 5V.", True)
                    self.assertIsNone(window.projected[1].read_until)
                    self.assertNotIn("12V", window.subtitle.text())
                    clock.return_value = 15.31
                    window.refresh_projection()
                    self.assertEqual(window.subtitle.text(), "Use 5V.\n\nTurn it on.")
                    self.assertAlmostEqual(window.projected[1].read_until, 20.31)
                    for start in range(3, 8):
                        window.show_caption(start, start + 1, "继续", f"Step {start}", False)
                    clock.return_value = 20.35
                    window.refresh_projection()
                    self.assertEqual(window.subtitle.text(), "Turn it on.\n\n[Draft] Step 7")
                    window.show_caption(3, 4, "第三步", "Take step three.", True)
                    self.assertIn("Take step three.", window.subtitle.text())
                    self.assertIn((3, 4, "第三步", "Take step three."), window.rows)
                finally:
                    window.close()
                app.processEvents()

    def test_new_speech_and_a_burst_of_finals_leave_time_to_read_each_translation(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.monotonic") as clock):
                window = Window()
                try:
                    window.single_caption.setChecked(False)
                    for mode in ("local", "doubao", "hybrid"):
                        with self.subTest(mode=mode):
                            window.active_backend = mode
                            window.pending_reset = True
                            window.status_update("模型就绪，等待音频")
                            clock.return_value = 0.
                            window.show_caption(0, 1, "保持供电", "Keep the power on", False)
                            clock.return_value = 8.
                            window.show_caption(0, 4, "保持供电。", "Keep the power on.", True)
                            clock.return_value = 8.1
                            window.show_caption(4, 5, "然后", "Then", False)
                            self.assertIn("Keep the power on.", window.subtitle.text())
                            self.assertIn("Then", window.subtitle.text())
                            for start, text in ((4, "Second."), (5, "Third."), (6, "Fourth.")):
                                window.show_caption(start, start + 1, "下一步", text, True)
                            window.show_caption(7, 8, "继续", "Keep going", False)
                            clock.return_value = 12.99
                            window.refresh_projection()
                            self.assertIn("Keep the power on.\n\nSecond.", window.subtitle.text())
                            self.assertIn("Keep going", window.subtitle.text())
                            self.assertEqual(len(window.rows), 4)
                            clock.return_value = 13.01
                            window.refresh_projection()
                            self.assertAlmostEqual(window.projected[5].read_until, 18.01)
                            self.assertIn("Second.\n\nThird.", window.subtitle.text())
                            clock.return_value = 13.11
                            window.refresh_projection()
                            self.assertIn("Third.\n\nFourth.", window.subtitle.text())
                            self.assertIn("Keep going", window.subtitle.text())
                            clock.return_value = 65.
                            window.show_caption(7, 9, "继续讲", "Keep going now", False)
                            self.assertIn("Fourth.", window.subtitle.text())
                            window.show_caption(7, 9, "继续讲。", "Keep going now.", True)
                            self.assertEqual(window.subtitle.text(), "Fourth.\n\nKeep going now.")
                            clock.return_value = 67.01
                            window.refresh_projection()
                            self.assertEqual(window.subtitle.text(), "Keep going now.")
                finally:
                    window.close()
                app.processEvents()

    def test_projection_corrected_final_survives_a_burst(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.monotonic") as clock):
                window = Window()
                try:
                    window.active_backend = "doubao"
                    english = "Do not disconnect the board until the green light stops flashing twice."
                    window.single_caption.setChecked(False)
                    clock.return_value = 100.0
                    window.show_caption(0, 5, "请保持连接", "Disconnect the board", False)
                    clock.return_value = 110.0
                    window.show_caption(0, 6, "灯停止闪烁前请勿断开", english, True)
                    window.show_caption(6, 7, "好", "Okay.", True)
                    window.show_caption(7, 8, "继续", "Continue.", False)
                    self.assertNotIn("Disconnect the board", window.subtitle.text())
                    self.assertEqual(window.subtitle.text(), english + "\n\nOkay.\n\nContinue.")
                    clock.return_value = 115.01
                    window.refresh_projection()
                    self.assertEqual(window.subtitle.text(), english + "\n\nOkay.\n\nContinue.")
                    clock.return_value = 115.39
                    window.refresh_projection()
                    self.assertIn(english, window.subtitle.text())
                    clock.return_value = 115.41
                    window.refresh_projection()
                    self.assertEqual(window.subtitle.text(), "Okay.\n\nContinue.")
                    window.show_caption(7, 8, "继续", "Continue.", True)
                    self.assertTrue(window.read_timer.isActive())
                    clock.return_value = 118.
                    window.refresh_projection()
                    self.assertFalse(window.read_timer.isActive())
                    clock.return_value = 999
                    window.show_caption(9, 10, "下一句", "", False)
                    self.assertEqual(window.subtitle.text(), "Continue.")
                    window.bilingual.setChecked(True)
                    self.assertEqual(window.subtitle.text(), "Continue.\n继续\n\n下一句")
                    window.bilingual.setChecked(False)
                    self.assertEqual(window.subtitle.text(), "Continue.")
                    window.pending_reset = True
                    window.status_update("模型就绪，等待音频")
                    self.assertEqual(window.subtitle.text(), "")
                    self.assertFalse(window.projected)
                finally:
                    window.close()
                app.processEvents()

    def test_hybrid_late_review_and_exports_share_the_local_sentence_keys(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.Thread")):
                w = Window()
                try:
                    w.modes["hybrid"].click()
                    w.provider_credentials["doubao"] = CloudCredentials("existing")
                    w.ports.setEditText("COM_TEST")
                    w.toggle()
                    self.assertEqual((w.session.backend, w.session.credentials.api_key), ("hybrid", "existing"))
                    w.show_caption(0, 1, "请坐", "Have a seat.", False)
                    w.show_caption(2, 3, "下一句", "Next sentence.", False)
                    self.assertFalse(w.rows)
                    w.show_caption(0, 1, "请坐。", "Please sit down.", True)
                    self.assertEqual(w.subtitle.text(), "[Draft] Next sentence.")
                    self.assertIn("[Draft] Next sentence.", w.current.text())
                    path = Path(folder) / "captions.srt"
                    with patch("desktop.app.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                        w.export()
                    exported = path.read_text("utf-8-sig")
                    self.assertIn("Please sit down.", exported)
                    self.assertNotIn("Have a seat.", exported)
                    self.assertNotIn("Next sentence.", exported)
                    w.show_caption(2, 3, "下一句。", "Next sentence.", True)
                    self.assertNotIn("[Draft]", w.subtitle.text())
                    self.assertEqual(len(w.rows), 2)
                finally:
                    w.complete("已结束")
                    w.close()
                app.processEvents()

    def test_three_visible_modes_migrate_and_keep_cloud_provider_separate(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            settings.setValue("cloud/enabled", True)
            settings.setValue("cloud/provider", "hybrid")
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.Thread")):
                w = Window()
                try:
                    w.show()
                    self.assertEqual([b.text() for b in w.modes.values()], ["本地", "云端", "本地+云端"])
                    self.assertTrue(all(b.isVisible() for b in w.modes.values()))
                    self.assertTrue(w.modes["hybrid"].isChecked())
                    self.assertEqual(w.provider.findData("hybrid"), -1)
                    w.provider_credentials = {"qwen": CloudCredentials("qwen-key", "ws"),
                                              "doubao": CloudCredentials("doubao-key")}
                    w.ports.setEditText("COM_TEST")
                    for mode, backend, key in (("cloud", "qwen35", "qwen-key"), ("local", "local", None),
                                               ("hybrid", "hybrid", "doubao-key")):
                        with self.subTest(mode=mode):
                            w.modes[mode].click()
                            if mode == "cloud":
                                w.provider.setCurrentIndex(w.provider.findData("qwen35"))
                            self.assertEqual(w.provider.isVisible(), mode == "cloud")
                            self.assertEqual(w.api_settings.isVisible(), mode != "local")
                            self.assertEqual(sum(b.isChecked() for b in w.modes.values()), 1)
                            w.toggle()
                            self.assertEqual(w.session.backend, backend)
                            self.assertEqual(getattr(w.session.credentials, "api_key", None), key)
                            self.assertFalse(any(b.isEnabled() for b in w.modes.values()))
                            w.complete("已结束")
                    with patch("desktop.app.CredentialDialog") as dialog:
                        dialog.return_value.exec.return_value = False
                        w.api_settings.click()
                        dialog.assert_called_once_with("hybrid", w.provider_credentials["doubao"], w)
                finally:
                    w.close()
                reopened = Window()
                try:
                    self.assertTrue(reopened.modes["hybrid"].isChecked())
                    reopened.modes["cloud"].click()
                    self.assertEqual(reopened.provider.currentData(), "qwen35")
                finally:
                    reopened.close()
                app.processEvents()

    def test_saved_doubao_live_uses_ast_and_displays_complete_cloud_updates(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop.app import Window

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            settings.setValue("cloud/provider", "doubao_live")
            settings.setValue("cloud/enabled", True)
            with (patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]),
                  patch("desktop.app.Thread"), patch.dict(os.environ, ENV)):
                w = Window()
                try:
                    self.assertTrue(w.modes["cloud"].isChecked())
                    self.assertEqual(w.provider.findData("doubao_live"), -1)
                    self.assertEqual(w.provider.currentData(), "doubao")
                    self.assertEqual(settings.value("cloud/provider"), "doubao")
                    w.ports.setEditText("COM_TEST")
                    w.toggle()
                    self.assertEqual(w.session.backend, "doubao")
                    w.bilingual.setChecked(True)
                    w.events.caption.emit(0, 1, "打开设备", "Turn on the device", False)
                    self.assertEqual(w.subtitle.text(), "Turn on the device\n打开设备")
                    w.events.caption.emit(0, 1, "打开设备", "Turn on M5Stack.", True)
                    self.assertEqual(w.subtitle.text(), "Turn on M5Stack.\n打开设备")
                    self.assertEqual(w.rows, [(0, 1, "打开设备", "Turn on M5Stack.")])
                finally:
                    w.complete("已结束")
                    w.close()
                app.processEvents()
