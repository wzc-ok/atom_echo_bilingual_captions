"""Check a paired ATOM SPP port without persisting microphone audio."""

import argparse
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from desktop.audio import serial_frames, sequence_gap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("port")
    parser.add_argument("--seconds", type=float, default=15)
    args = parser.parse_args()
    stop = threading.Event()
    timer = threading.Timer(args.seconds, stop.set)
    timer.start()
    count = gaps = late = peak = muted = samples = 0
    energy = 0.0
    previous = None
    try:
        for sid, seq, pos, data in serial_frames(args.port, stop):
            if previous and previous[0] == sid:
                gap = sequence_gap(previous[1], seq)
                if gap < 0:
                    late += 1
                    continue
                gaps += gap
            previous = (sid, seq)
            count += 1
            if not data:
                muted += 1
                continue
            signal = np.frombuffer(data, "<i2").astype(np.float64)
            peak = max(peak, int(np.abs(signal).max()))
            energy += float(signal @ signal)
            samples += len(signal)
    finally:
        timer.cancel()
    print(
        f"frames={count} missing={gaps} duplicate_or_late={late} muted={muted} peak={peak} rms={(energy / max(1, samples)) ** 0.5:.2f}"
    )
    if not count or not peak:
        sys.exit(1)


if __name__ == "__main__":
    main()
