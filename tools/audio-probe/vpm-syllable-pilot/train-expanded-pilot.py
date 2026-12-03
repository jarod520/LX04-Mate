"""Train once, then test the same checkpoint and word list on unseen synthetic voices."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn.functional import ctc_loss, interpolate
from torch.nn.utils.rnn import pad_sequence

from train_syllable_pilot import contains, decode, make_model, read_branch

ROOT = Path(__file__).parent
OLD_BACKGROUND = (
    "qing3 da3 kai1 ke4 ting1 de5 deng1",
    "wo3 men5 shao1 hou4 ji4 xu4 shou1 kan4 jin1 tian1 de5 jie2 mu4",
)
KEYWORDS = (0, 1, 10, 11)


def raw_logmel(path):
    pcm = np.fromfile(path, dtype="<i2").reshape(-1, 3)[:, 0].astype(np.float32)
    audio = torch.from_numpy(pcm) / 32768
    spectrum = torch.stft(audio, 512, hop_length=160, win_length=400,
                          window=torch.hann_window(400), return_complex=True).abs().square()
    bins = torch.linspace(0, 8000, spectrum.shape[0])
    endpoints = 700 * (torch.exp(torch.linspace(0, np.log1p(7800 / 700), 42)) - 1)
    band = bins[:, None] - endpoints[None, 1:-1]
    rise = band / (endpoints[1:-1] - endpoints[:-2]) + 1
    fall = -band / (endpoints[2:] - endpoints[1:-1]) + 1
    mel = (spectrum.T @ torch.minimum(rise, fall).clamp_min(0)).clamp_min(1e-8).log()
    return mel


def examples(group, frontend):
    manifest = json.loads((ROOT / f"{group}-manifest.json").read_text(encoding="utf-8"))
    for item in manifest:
        if group == "pilot" and item["phrase"] >= 8:
            item["tokens"] = OLD_BACKGROUND[item["phrase"] - 8].split()
        branches = []
        if frontend == "logmel":
            branches.append(raw_logmel(ROOT / f"{group}-input" / f"{item['name']}.pcm"))
        else:
            for prefix in ("167", "335"):
                branch = read_branch(ROOT / f"{group}-features" / item["name"], prefix)
                if branch is not None:
                    branches.append(branch)
        yield item, branches


def augment(sequence):
    scale = 0.83 + (1.20 - 0.83) * torch.rand(1).item()
    length = max(5, round(len(sequence) * scale))
    sequence = interpolate(sequence.T[None], size=length, mode="linear",
                           align_corners=False)[0].T
    gain = torch.exp(torch.randn(40) * 0.075)
    return sequence * gain + torch.randn(40) * 0.08 + torch.randn_like(sequence) * 0.03


def fit(epochs, baseline, frontend):
    torch.manual_seed(6721)
    groups = ["pilot"] if baseline else ["pilot", "expanded-train"]
    data = [(item["tokens"], branch) for group in groups for item, branches in examples(group, frontend)
            for branch in branches]
    symbols = ["<blank>"] + sorted({unit for tokens, _ in data for unit in tokens})
    ids = {unit: i for i, unit in enumerate(symbols)}
    frames = torch.cat([branch for _, branch in data])
    mean = frames.mean(0)
    scale = frames.std(0).clamp_min(0.035)
    model = make_model(len(symbols))
    with torch.no_grad():
        model[-1].bias[0] = 2.5
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002, weight_decay=0.007)
    criterion = nn.CTCLoss()
    for epoch in range(epochs):
        average = 0.0
        for batch in torch.randperm(len(data)).split(16):
            texts, source = zip(*(data[int(i)] for i in batch))
            samples = [augment((seq - mean) / scale) for seq in source]
            x = pad_sequence(samples, batch_first=True)
            logp = model(x.transpose(1, 2)).permute(2, 0, 1).log_softmax(2)
            loss = criterion(logp, torch.tensor([ids[t] for text in texts for t in text]),
                             torch.tensor([len(seq) for seq in samples]),
                             torch.tensor([len(text) for text in texts]))
            if not torch.isfinite(loss):
                raise ValueError("Non-finite CTC training loss")
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5)
            optimizer.step()
            average += loss.item()
        if epoch in {0, 9, 29, 59, 119, epochs - 1}:
            print(f"epoch={epoch + 1} loss={average / len(range(0, len(data), 16)):.4f}", flush=True)
    return dict(weights=model.state_dict(), symbols=symbols, mean=mean, scale=scale,
                training_branches=len(data), frontend=frontend)


def evaluate(checkpoint):
    symbols = checkpoint["symbols"]
    mapping = {unit: i for i, unit in enumerate(symbols)}
    model = make_model(len(symbols))
    model.load_state_dict(checkpoint["weights"])
    model.eval()
    fixtures = list(examples("expanded-blind", checkpoint.get("frontend", "vpm")))
    texts = {item["phrase"]: item["tokens"] for item, _ in fixtures}
    # Compare the same pronunciation alternatives in both training-set variants.
    supported = [key for key in (*range(8), 9, 10, 11)
                 if all(unit in mapping for unit in texts[key])]
    target = torch.tensor([mapping[token] for i in supported for token in texts[i]])
    target_sizes = torch.tensor([len(texts[i]) for i in supported])
    rows = []
    with torch.no_grad():
        for item, branches in fixtures:
            predictions, ranks = [], []
            for seq in branches:
                data = ((seq - checkpoint["mean"]) / checkpoint["scale"]).T[None]
                output = model(data)[0].T
                predictions.append(decode(output.argmax(1).tolist(), symbols))
                logp = output.log_softmax(1).unsqueeze(1).expand(-1, len(supported), -1)
                rank = -ctc_loss(logp, target, torch.full((len(supported),), len(seq)),
                                 target_sizes, reduction="none")
                ranks.append(rank)
            matches = [key for key in KEYWORDS if any(contains(p, texts[key]) for p in predictions)]
            rank_best = supported[int(torch.stack(ranks).max(0).values.argmax())] if ranks else None
            rows.append(dict(item, matched=matches, predictions=predictions, rank_best=rank_best))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("train", "test"))
    parser.add_argument("--epochs", type=int, default=120)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--frontend", choices=("vpm", "logmel"), default="vpm")
    args = parser.parse_args()
    torch.set_num_threads(2)
    path = ROOT / ("expanded-baseline" if args.baseline else "expanded-syllable")
    if args.frontend != "vpm":
        path = path.with_name(path.name + "-" + args.frontend)
    if args.phase == "train":
        checkpoint = fit(args.epochs, args.baseline, args.frontend)
        torch.save(checkpoint, path.with_suffix(".pt"))
        print(f"training_branches={checkpoint['training_branches']} symbols={len(checkpoint['symbols'])}")
        return
    rows = evaluate(torch.load(path.with_suffix(".pt"), weights_only=True))
    path.with_suffix(".json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    for mix in ("clean", "tv+6dB", "tv-only"):
        clips = [r for r in rows if r["mix"] == mix]
        for name, targets in (("trained-phrases", (0, 1)), ("unseen-compositions", (10, 11))):
            positives = [r for r in clips if r["phrase"] in targets]
            print(mix, name, "greedy", sum(r["phrase"] in r["matched"] for r in positives),
                  "/", len(positives), "rank", sum(r["phrase"] == r["rank_best"] for r in positives))
        negatives = [r for r in clips if r["phrase"] not in KEYWORDS]
        print(mix, "false", sum(bool(r["matched"]) for r in negatives), "/", len(negatives),
              "rank false", sum(r["rank_best"] in KEYWORDS for r in negatives))


if __name__ == "__main__":
    main()
