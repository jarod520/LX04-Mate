"""Whole-clip cross-voice diagnostic using the reconstructed VPM feature sequence."""
import json
from pathlib import Path

import numpy as np
from train_syllable_pilot import read_branch

ROOT = Path(__file__).parent


def encode(seq):
    seq = seq.numpy()
    # Channel centering reduces spectral tilt between voices.
    seq = seq - np.median(seq, axis=0)
    frames = np.linspace(0, len(seq) - 1, 50).round().astype(int)
    seq = seq[frames]
    delta = np.concatenate((np.zeros_like(seq[:1]), np.diff(seq, axis=0)))
    seq = np.concatenate((seq, delta), axis=1)
    return seq / np.maximum(np.linalg.norm(seq, axis=1, keepdims=True), 0.25)


def distance(first, second):
    cost = 1 - np.clip(first @ second.T, -1, 1)
    dp = np.full((len(first) + 1, len(second) + 1), np.inf)
    dp[0, 0] = 0
    for i in range(1, len(first) + 1):
        for j in range(max(1, i - 8), min(len(second), i + 8) + 1):
            dp[i, j] = cost[i - 1, j - 1] + min(dp[i - 1, j - 1],
                                                 dp[i - 1, j] + 0.14,
                                                 dp[i, j - 1] + 0.14)
    return float(dp[-1, -1] / len(first))


def main():
    examples = json.loads((ROOT / "pilot-manifest.json").read_text())
    for item in examples:
        item["branches"] = {
            prefix: encode(seq)
            for prefix in ("167", "335")
            if (seq := read_branch(ROOT / "pilot-features" / item["name"], prefix)) is not None
        }
    for voice in ("child", "female", "male"):
        counts = {"clean": [0, 0, 0, 0], "tv+6dB": [0, 0, 0, 0]}
        for item in examples:
            if item["voice"] != voice:
                continue
            candidates = []
            for template in examples:
                if template["voice"] == voice:
                    continue
                common = item["branches"].keys() & template["branches"].keys()
                if not common:
                    continue
                score = np.mean([distance(item["branches"][k], template["branches"][k])
                                 for k in common])
                candidates.append((score, template["phrase"]))
            best = min(candidates)[1]
            result = counts[item["mix"]]
            is_target = item["phrase"] < 2
            result[0 if is_target else 2] += best == item["phrase"] if is_target else best < 2
            result[1 if is_target else 3] += 1
            print(item["name"], item["phrase"], best)
        print(voice, counts)


if __name__ == "__main__":
    main()
