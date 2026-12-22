"""Small runtime translation table for the desktop controls and statuses."""

from dataclasses import dataclass


LANGUAGES = ("zh-CN", "en-US")
DEFAULT_LANGUAGE = "zh-CN"
LANGUAGE_LABELS = {"zh-CN": "中文", "en-US": "English"}

BACKEND_LABELS = {
    "zh-CN": {
        "local": "本地离线",
        "doubao": "火山引擎 · 豆包同传",
        "hybrid": "本地草稿 + 豆包云端复核",
        "qwen35": "阿里云 · 千问 3.5 同传",
        "qwen": "阿里云 · 千问 3.8 同传",
    },
    "en-US": {
        "local": "Local offline",
        "doubao": "Volcengine · Doubao simultaneous interpretation",
        "hybrid": "Local drafts + Doubao cloud review",
        "qwen35": "Alibaba Cloud · Qwen 3.5 live translation",
        "qwen": "Alibaba Cloud · Qwen 3.8 live translation",
    },
}

TEXT = {
    "zh-CN": {
        "window_title": "ATOM Translate",
        "startup_error": "启动字幕失败。请确认已完整解压程序。\n\n{error}",
        "processing_mode": "处理模式",
        "local_mode": "本地",
        "local_hint": "在本机识别和翻译",
        "cloud_mode": "云端",
        "cloud_hint": "把音频发送给所选云端服务商",
        "hybrid_mode": "本地+云端",
        "hybrid_hint": "本地生成普通句草稿，每句原声由豆包复核定稿",
        "cloud_provider": "云端服务商",
        "api_settings": "API 设置",
        "doubao_api_settings": "豆包 API 设置",
        "translation_direction": "翻译方向",
        "direction_changed": "已切换为{direction}，下次连接时生效",
        "language": "界面语言",
        "refresh_ports": "刷新端口",
        "open_wav": "打开 WAV",
        "connect": "连接",
        "stop": "停止",
        "save_debug_wav": "保存调试 WAV",
        "bilingual": "双语",
        "single_caption": "只显示当前句",
        "filter_profanity": "屏蔽英文脏话",
        "font_family": "字幕字体",
        "font_size_prefix": "字号 ",
        "font_color": "字色",
        "font_color_title": "字幕字色",
        "background_prefix": "底色 ",
        "subtitle_window": "字幕窗口",
        "adjust_position": "调整字幕位置",
        "lock_position": "锁定字幕位置",
        "export_subtitles": "导出字幕",
        "startup_prompt": "选择 ATOM Translate 的蓝牙传出端口，或打开 WAV 回放。",
        "bluetooth_placeholder": "选择串口，优先使用蓝牙传出端口",
        "wav_dialog_title": "选择中英语音",
        "wav_filter": "WAV (*.wav)",
        "save_subtitle_title": "导出字幕",
        "srt_filter": "SRT (*.srt)",
        "txt_filter": "TXT (*.txt)",
        "credentials_cleared": "已清除{backend}的界面配置。",
        "credentials_set": "{backend}凭证已设置（{scope}），可连接设备或打开 WAV。",
        "remember_credentials": "在这台电脑上记住凭证",
        "api_key_placeholder": "粘贴该服务商的 API Key",
        "workspace_id": "业务空间 ID",
        "workspace_placeholder": "百炼北京地域业务空间 ID",
        "apply": "应用",
        "cancel": "取消",
        "clear_credentials": "清除配置",
        "credential_store_error": "{error}。仍可在本次运行中填写凭证。",
        "remembered": "已记住",
        "session_only": "本次运行使用",
        "ending_session": "正在结束本次字幕",
        "session_done": "已结束，可导出字幕或重新连接",
        "session_failed": "会话失败：{error}",
        "unknown_backend": "未知字幕引擎 {backend}",
        "api_key_required": "请在「API 设置」填写{backend}的 API Key，或设置 {variable}",
        "invalid_api_key": "API Key 含有空格或无效字符，请重新粘贴",
        "workspace_required": "请填写北京地域的业务空间 ID（DASHSCOPE_WORKSPACE_ID）",
        "backend_connecting": "正在连接{backend}",
        "loading_local_model": "正在加载本地模型",
        "missing_keyword_model": "缺少演讲关键词模型，可运行 scripts/prepare_models.py 补齐。",
        "missing_sensevoice_model": "缺少 SenseVoice 权重，当前按转写文字判断语种。可运行 scripts/prepare_models.py 补齐。",
        "model_ready": "模型就绪，等待音频",
        "bluetooth_reconnecting": "蓝牙连接中断，正在重连 {source}（{error}）",
        "backlog": "处理积压，已跳到最新音频",
        "saving_recording": "正在保存识别输入录音 {name}",
        "audio_gap": "音频不连续，相差 {seconds:.2f} 秒",
        "device_muted": "设备已静音",
        "receiving_audio": "接收中   峰值 {dbfs:.0f} dBFS   缓冲 {buffer_ms} ms",
        "no_final_captions": "本次还没有定稿字幕",
        "drag_subtitle": "拖动字幕到放映位置",
    },
    "en-US": {
        "window_title": "ATOM Translate",
        "startup_error": "Caption startup failed. Make sure the program was fully extracted.\n\n{error}",
        "processing_mode": "Processing mode",
        "local_mode": "Local",
        "local_hint": "Recognize and translate on this computer",
        "cloud_mode": "Cloud",
        "cloud_hint": "Send audio to the selected cloud provider",
        "hybrid_mode": "Local + cloud",
        "hybrid_hint": "Draft ordinary sentences locally and have Doubao review each source segment",
        "cloud_provider": "Cloud provider",
        "api_settings": "API settings",
        "doubao_api_settings": "Doubao API settings",
        "translation_direction": "Translation direction",
        "direction_changed": "Direction changed to {direction}. It will apply to the next session.",
        "language": "Interface language",
        "refresh_ports": "Refresh ports",
        "open_wav": "Open WAV",
        "connect": "Connect",
        "stop": "Stop",
        "save_debug_wav": "Save debug WAV",
        "bilingual": "Bilingual",
        "single_caption": "Current sentence only",
        "filter_profanity": "Mask English profanity",
        "font_family": "Subtitle font",
        "font_size_prefix": "Size ",
        "font_color": "Text color",
        "font_color_title": "Subtitle text color",
        "background_prefix": "Background ",
        "subtitle_window": "Subtitle window",
        "adjust_position": "Adjust subtitle position",
        "lock_position": "Lock subtitle position",
        "export_subtitles": "Export subtitles",
        "startup_prompt": "Select the ATOM Translate Bluetooth output port, or open a WAV file.",
        "bluetooth_placeholder": "Select a serial port, preferably Bluetooth output",
        "wav_dialog_title": "Select Chinese-English audio",
        "wav_filter": "WAV (*.wav)",
        "save_subtitle_title": "Export subtitles",
        "srt_filter": "SRT (*.srt)",
        "txt_filter": "TXT (*.txt)",
        "credentials_cleared": "Cleared the interface credentials for {backend}.",
        "credentials_set": "{backend} credentials are set ({scope}). You can connect a device or open a WAV file.",
        "remember_credentials": "Remember credentials on this computer",
        "api_key_placeholder": "Paste the provider API key",
        "workspace_id": "Workspace ID",
        "workspace_placeholder": "Beijing-region DashScope workspace ID",
        "apply": "Apply",
        "cancel": "Cancel",
        "clear_credentials": "Clear settings",
        "credential_store_error": "{error}. You can still enter credentials for this run.",
        "remembered": "saved for this computer",
        "session_only": "for this run",
        "ending_session": "Stopping the current caption session",
        "session_done": "Finished. You can export the subtitles or connect again.",
        "session_failed": "Session failed: {error}",
        "unknown_backend": "Unknown caption engine {backend}",
        "api_key_required": "Enter the {backend} API key in API settings, or set {variable}",
        "invalid_api_key": "The API key contains spaces or invalid characters. Paste it again.",
        "workspace_required": "Enter the Beijing-region workspace ID (DASHSCOPE_WORKSPACE_ID)",
        "backend_connecting": "Connecting to {backend}",
        "loading_local_model": "Loading local models",
        "missing_keyword_model": "The presentation keyword model is missing. Run scripts/prepare_models.py to install it.",
        "missing_sensevoice_model": "SenseVoice weights are missing. Language will be inferred from the transcript. Run scripts/prepare_models.py to install them.",
        "model_ready": "Model ready, waiting for audio",
        "bluetooth_reconnecting": "Bluetooth connection interrupted. Reconnecting {source} ({error})",
        "backlog": "Processing backlog. Skipped ahead to the latest audio.",
        "saving_recording": "Saving recognition input recording {name}",
        "audio_gap": "Audio is discontinuous by {seconds:.2f} seconds",
        "device_muted": "Device muted",
        "receiving_audio": "Receiving   peak {dbfs:.0f} dBFS   buffer {buffer_ms} ms",
        "no_final_captions": "There are no finalized captions in this session.",
        "drag_subtitle": "Drag the subtitle to the presentation position",
    },
}


@dataclass(frozen=True)
class StatusMessage:
    key: str
    values: dict


def message(key, **values):
    return StatusMessage(key, values)


def normalize_language(value):
    return value if value in LANGUAGES else DEFAULT_LANGUAGE


def translate(language, key, **values):
    language = normalize_language(language)
    template = TEXT[language].get(key, TEXT[DEFAULT_LANGUAGE].get(key, key))
    return template.format(**values)


def render(language, value):
    if isinstance(value, StatusMessage):
        values = dict(value.values)
        backend = values.get("backend")
        if backend in BACKEND_LABELS[normalize_language(language)]:
            values["backend"] = backend_label(language, backend)
        direction = values.get("direction")
        if direction in ("zh-en", "en-zh"):
            from .translation import direction_label
            values["direction"] = direction_label(language, direction)
        return translate(language, value.key, **values)
    return str(value)


def status_key(value):
    if isinstance(value, StatusMessage):
        return value.key
    return {
        "模型就绪，等待音频": "model_ready",
        "Model ready, waiting for audio": "model_ready",
    }.get(value)


def backend_label(language, backend):
    language = normalize_language(language)
    return BACKEND_LABELS[language].get(backend, backend)
