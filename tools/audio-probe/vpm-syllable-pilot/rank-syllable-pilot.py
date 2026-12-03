"""Rank each reference pronunciation with the existing CTC head; no re-training."""
import argparse
import json
from pathlib import Path

import torch
from torch.nn.functional import ctc_loss

from train_syllable_pilot import make_model, read_branch


def main():
    root = Path(__file__).parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdout", default="child")
    args = parser.parse_args()
    torch.set_num_threads(2)
    checkpoint = torch.load(root / f"syllable-pilot-{args.holdout}.pt", weights_only=True)
    symbols = checkpoint["symbols"]
    index = {token: i for i, token in enumerate(symbols)}
    model = make_model(len(symbols))
    model.load_state_dict(checkpoint["weights"])
    model.eval()
    manifest = json.loads((root / "pilot-manifest.json").read_text(encoding="utf-8"))
    phrases = list(dict.fromkeys(tuple(item["tokens"]) for item in manifest))
    targets = torch.tensor([index[t] for phrase in phrases for t in phrase])
    lengths = torch.tensor(list(map(len, phrases)))
    output = []
    with torch.no_grad():
        for item in manifest:
            if item["voice"] != args.holdout:
                continue
            branch_scores = []
            for prefix in ("167", "335"):
                seq = read_branch(root / "pilot-features" / item["name"], prefix)
                if seq is None:
                    continue
                x = ((seq - checkpoint["mean"]) / checkpoint["scale"]).T.unsqueeze(0)
                logits = model(x)[0].T.log_softmax(1).unsqueeze(1).expand(-1, len(phrases), -1)
                losses = ctc_loss(logits, targets, torch.full((len(phrases),), len(seq)),
                                  lengths, reduction="none")
                branch_scores.append(-losses)
            if not branch_scores:
                output.append(dict(item, best=None, scores=None))
                continue
            scores = torch.stack(branch_scores).max(0).values
            output.append(dict(item, best=int(scores.argmax()), scores=scores.tolist()))
    summary = [(item["name"], min(item["phrase"], 8), item["best"]) for item in output]
    for row in summary:
        print(*row)
    (root / f"syllable-pilot-rank-{args.holdout}.json").write_text(
        json.dumps(output, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
