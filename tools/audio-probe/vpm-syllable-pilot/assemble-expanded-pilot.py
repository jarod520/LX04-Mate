import argparse
import hashlib
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).parent
base = runpy.run_path(str(ROOT / "assemble-syllable-pilot.py"))
tokens = base["TRANSCRIPTS"][:8] + [
    "hui4 yi4 gai3 dao4 xing1 qi1 wu3", "qing3 da3 kai1 ke4 ting1 de5 deng1",
] + base["TRANSFER"][:2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=("train", "blind"))
    args = parser.parse_args()
    folder = ROOT / f"expanded-{args.split}-input"
    folder.mkdir(exist_ok=True)
    rows = []
    voices = ("atlas", "jade") if args.split == "train" else ("willow", "cub")
    for i, voice in enumerate(voices):
        for phrase in range(10 if args.split == "train" else 12):
            for speed in (-10, 3):
                name = f"{voice}_expanded{phrase}_{speed}"
                background = "room_bgA" if args.split == "train" else f"program_vid{('A', 'B')[i]}"
                data = base["assemble"](name, voice, phrase, speed > 0, i, background)
                (folder / f"{name}.pcm").write_bytes(data)
                rows.append(dict(name=name, voice=voice, phrase=phrase,
                                 mix="tv+6dB" if speed > 0 else "clean", tokens=tokens[phrase].split(),
                                 sha256=hashlib.sha256(data).hexdigest()))
    if args.split == "blind":
        for i, name in enumerate(("program_vidA", "program_vidB")):
            clip = base["assemble"](name, "program", 12 + i, False, i)
            (folder / f"{name}.pcm").write_bytes(clip)
            rows.append(dict(name=name, voice="program", phrase=12 + i, mix="tv-only",
                             tokens=[], sha256=hashlib.sha256(clip).hexdigest()))
    path = ROOT / f"expanded-{args.split}-manifest.json"
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
