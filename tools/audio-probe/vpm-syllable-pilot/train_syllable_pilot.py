"""Small CTC feasibility check. The same checkpoint decodes either keyword."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn.utils.rnn import pad_sequence

ROOT = Path(__file__).parent


def read_branch(root, prefix, layout="overlap"):
    paths = [p for p in sorted(root.glob(f"amfeat_{prefix}*.txt")) if p.stat().st_size]
    tables = [np.loadtxt(path, dtype=np.float32, ndmin=2) for path in paths]
    if not tables:
        return None
    for table in tables:
        if table.shape[1] != 40 or not np.isfinite(table).all():
            raise ValueError(f"Invalid acoustic features in {root}")
    if layout == "raw":
        return torch.from_numpy(np.concatenate(tables)[::3].copy())
    frames = []
    for table in tables:
        windows = table.reshape(-1, 5, 40)
        overlaps = np.all(windows[:-1, 2:] == windows[1:, :3], axis=(1, 2))
        if not np.all(overlaps[:-1]):
            raise ValueError(f"Unexpected VPM context window overlap in {root}")
        # A flush can emit a final window outside the regular two-frame stepping.
        if len(overlaps) and not overlaps[-1]:
            windows = windows[:-1]
        frames.append(np.concatenate((windows[0, :3], windows[:, 3:].reshape(-1, 40))))
    return torch.from_numpy(np.concatenate(frames))


def decode(path, symbols):
    return [symbols[token] for position, token in enumerate(path)
            if token and (position == 0 or token != path[position - 1])]


def contains(tokens, keyword):
    return any(tokens[i:i + len(keyword)] == keyword
               for i in range(len(tokens) - len(keyword) + 1))


def make_model(vocabulary_size):
    return nn.Sequential(
        nn.Conv1d(40, 64, 5, padding=2), nn.ReLU(),
        nn.Conv1d(64, 64, 5, padding=4, dilation=2), nn.ReLU(),
        nn.Conv1d(64, 64, 5, padding=8, dilation=4), nn.ReLU(),
        nn.Conv1d(64, vocabulary_size, 1),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", type=Path, default=ROOT / "pilot-features")
    parser.add_argument("--holdout", default="child")
    parser.add_argument("--epochs", type=int, default=180)
    parser.add_argument("--layout", choices=("overlap", "raw"), default="overlap")
    args = parser.parse_args()
    torch.manual_seed(6407)
    torch.set_num_threads(2)
    manifest = json.loads((ROOT / "pilot-manifest.json").read_text(encoding="utf-8"))
    symbols = ["<blank>"] + sorted({token for item in manifest for token in item["tokens"]})
    index = {token: i for i, token in enumerate(symbols)}
    examples = []
    for item in manifest:
        source = args.features / item["name"]
        branches = [read_branch(source, prefix, args.layout) for prefix in ("167", "335")]
        examples.append((item, [branch for branch in branches if branch is not None]))
    training = [(item, branch) for item, branches in examples if item["voice"] != args.holdout
                for branch in branches if len(branch) >= 2 * len(item["tokens"])]
    train_features = torch.cat([branch for _, branch in training])
    mean = train_features.mean(0)
    scale = train_features.std(0).clamp_min(0.035)
    model = make_model(len(symbols))
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002, weight_decay=0.007)
    ctc = nn.CTCLoss(zero_infinity=False)
    for epoch in range(args.epochs):
        model.train()
        loss_sum = 0.0
        for batch in torch.randperm(len(training)).split(12):
            items, sequences = zip(*(training[j] for j in batch))
            x = pad_sequence([(seq - mean) / scale for seq in sequences], batch_first=True)
            x = x + torch.randn_like(x) * 0.04
            logits = model(x.transpose(1, 2)).permute(2, 0, 1)
            targets = [item["tokens"] for item in items]
            loss = ctc(
                logits.log_softmax(2), torch.tensor([index[t] for ts in targets for t in ts]),
                torch.tensor([len(s) for s in sequences]), torch.tensor([len(ts) for ts in targets]),
            )
            if not torch.isfinite(loss):
                raise ValueError(f"CTC loss diverged in epoch {epoch + 1}")
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            loss_sum += loss.item()
        if epoch in {0, 19, 49, 99, args.epochs - 1}:
            print(f"epoch={epoch + 1} loss={loss_sum / len(range(0, len(training), 12)):.4f}",
                  flush=True)

    print(f"holdout={args.holdout} training_branches={len(training)} tokens={len(symbols)}")
    keywords = [manifest[0]["tokens"], next(item["tokens"] for item in manifest if item["phrase"] == 1)]
    result = []
    model.eval()
    with torch.no_grad():
        for item, branches in examples:
            sequences = []
            for seq in branches:
                x = ((seq - mean) / scale).transpose(0, 1).unsqueeze(0)
                sequences.append(decode(model(x)[0].argmax(0).tolist(), symbols))
            matched = [i for i, kw in enumerate(keywords) if any(contains(s, kw) for s in sequences)]
            result.append(dict(item, predictions=sequences, matched=matched))
            if item["voice"] == args.holdout:
                print(item["name"], item["mix"], matched, sequences)
    tag = "-raw" if args.layout == "raw" else ""
    output = ROOT / f"syllable-pilot{tag}-{args.holdout}"
    output.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    torch.save(dict(weights=model.state_dict(), mean=mean, scale=scale, symbols=symbols, layout=args.layout),
               output.with_suffix(".pt"))


if __name__ == "__main__":
    main()
