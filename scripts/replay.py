"""Replay 16-kHz PCM at speech speed with the selected caption backend."""

import argparse
import sys
import time
from pathlib import Path
from PySide6.QtCore import QSettings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop.session import Session
from desktop import profanity
from desktop.cloud_config import BACKENDS, resolve_backend, validate_backend
from desktop.translation import DIRECTIONS, DEFAULT_DIRECTION


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", type=Path)
    parser.add_argument("--backend", type=resolve_backend, choices=BACKENDS, default="local",
                        help="Caption backend (default: local)")
    parser.add_argument("--direction", choices=DIRECTIONS, default=DEFAULT_DIRECTION,
                        help="Translation direction (default: zh-en)")
    parser.add_argument("--projection", action="store_true", help="Report target-language updates available to the overlay")
    parser.add_argument("--cloud-only", action="store_true", help=argparse.SUPPRESS)  # Older replay commands.
    args = parser.parse_args()
    try:
        credentials = validate_backend(args.backend)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"字幕引擎  {BACKENDS[args.backend]}", flush=True)
    ready = None
    first_english = {}
    first_multiword_draft = {}
    display_start = -1
    filter_profanity = QSettings("OpenELAB", "AtomTranslate").value(profanity.SETTING, True, type=bool)

    def status(message):
        nonlocal ready
        if message == "模型就绪，等待音频":
            ready = time.monotonic()
        print(message, flush=True)

    def caption(start, end, text, english, final):
        nonlocal display_start
        visible_now = start >= display_start or end > display_start
        if args.projection and args.backend == "local" and not visible_now and not final:
            return
        if args.projection and not english:
            return
        text, english = profanity.caption_text(text, english, filter_profanity)
        shown = time.monotonic() - ready
        if visible_now:
            display_start = start
        state = "定稿" if final else "草稿"
        print(
            f"[{shown:.2f}s] {state} ({start:.2f}–{end:.2f}s) {text} | {english}",
            flush=True,
        )
        if args.projection:
            first_english.setdefault(start, shown)
            if visible_now and not final and len(english.split()) >= 2:
                first_multiword_draft.setdefault(start, (shown, english))
            if final:
                first = first_english.pop(start)
                print(f"距句首到首次投影 {first - start:.2f}s，距句末到定稿 {shown - end:.2f}s", flush=True)
                phrase = first_multiword_draft.pop(start, None)
                if phrase is None:
                    print("该句定稿前没有多词英文草稿", flush=True)
                else:
                    when, words = phrase
                    side = "前" if when < end else "后"
                    print(f"首条多词英文草稿在句末{side} {abs(when - end):.2f}s 显示 | {words}", flush=True)

    try:
        Session(
            args.wav, True, False, status, caption,
            backend=args.backend, credentials=credentials, direction=args.direction,
        ).run()
    except Exception as exc:
        parser.exit(1, f"{BACKENDS[args.backend]}回放失败：{str(exc) or type(exc).__name__}\n")


if __name__ == "__main__":
    main()
