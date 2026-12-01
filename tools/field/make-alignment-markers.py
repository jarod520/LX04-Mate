"""Generate a playback WAV and its exact PCM template for LX04 field alignment."""

import argparse
import math
from pathlib import Path
import struct
import wave


RATE = 16000
MARKER_DURATION = 0.22
MARKER_INTERVAL = 14


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for markers.wav and marker.pcm")
    args = parser.parse_args()

    # Taper a short voice-band sweep to avoid introducing clicks at its edges.
    marker = bytearray()
    frames = round(MARKER_DURATION * RATE)
    for index in range(frames):
        t = index / RATE
        phase = 2 * math.pi * (650 * t + (2400 - 650) * t * t / (2 * MARKER_DURATION))
        envelope = math.sin(math.pi * index / (frames - 1)) ** 2
        marker.extend(struct.pack("<h", round(10000 * envelope * math.sin(phase))))

    args.output.mkdir()
    (args.output / "marker.pcm").write_bytes(marker)
    with wave.open(str(args.output / "markers.wav"), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(marker + bytes(2 * (RATE * MARKER_INTERVAL - frames)) + marker)


if __name__ == "__main__":
    main()
