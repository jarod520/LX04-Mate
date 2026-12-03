import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
TRANSCRIPTS = [
    "xiao3 zhi4 xiao3 zhi4", "ni3 hao3 gao1 da2", "xiao3 zhi4 xiao3 jie2",
    "xiao3 zhi4 xiao3 zi3", "ni3 hao3 gao1 da4", "ni3 hao3 gao1 de2",
    "ni3 hao3 gao1 ta3", "xiao3 ai4 tong2 xue2", "other", "other",
]
TRANSFER = ["ni3 hao3 xiao3 zhi4", "xiao3 zhi4 ni3 hao3", "other"]


def read(name):
    return np.fromfile(ROOT / "volc" / f"{name}.pcm", dtype="<i2").astype(np.float32)


def assemble(name, voice, phrase, mix, voice_index, background=None):
    pcm = read(name)
    hits = np.flatnonzero(np.abs(pcm) > 180)
    if not len(hits):
        raise ValueError(f"{name} does not contain speech")
    pcm = pcm[max(0, hits[0] - 480):hits[-1] + 481]
    padded = np.pad(pcm, (3840, 8320))
    padded = np.pad(padded, (0, -len(padded) % 320))
    if mix:
        tv = read(background or ("room_bgB" if voice == "child" else "room_bgA"))
        offset = (phrase * 12019 + voice_index * 3271) % len(tv)
        noise = tv[(np.arange(len(padded)) + offset) % len(tv)]
        ratio = np.sqrt(np.mean(pcm ** 2) / np.mean(noise ** 2)) / (10 ** (6 / 20))
        left = padded + ratio * noise
        right = np.roll(padded, 1) + 0.9 * ratio * np.roll(noise, 3)
    else:
        left, right = padded, np.roll(padded, 1)
    interleaved = np.column_stack((left, right, np.zeros_like(padded)))
    return np.clip(interleaved, -32768, 32767).astype("<i2").tobytes()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--transfer", action="store_true")
    args = parser.parse_args()
    group = "transfer" if args.transfer else "pilot"
    transcripts = TRANSFER if args.transfer else TRANSCRIPTS
    voices = ("child",) if args.transfer else ("male", "female", "child")
    speed_magnitude = 4 if args.transfer else 7
    destination = ROOT / f"{group}-input"
    destination.mkdir(exist_ok=True)
    manifest = []
    for voice_index, voice in enumerate(voices):
        for phrase, transcript in enumerate(transcripts):
            for speed in (-speed_magnitude, speed_magnitude):
                name = f"{voice}_{group}{phrase}_{speed}"
                data = assemble(name, voice, phrase, speed > 0, voice_index)
                (destination / f"{name}.pcm").write_bytes(data)
                manifest.append(dict(name=name, voice=voice, phrase=phrase,
                                     mix="tv+6dB" if speed > 0 else "clean",
                                     tokens=transcript.split(), sha256=hashlib.sha256(data).hexdigest()))
    (ROOT / f"{group}-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
