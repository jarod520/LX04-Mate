"""Binary fixed-word diagnostic for 小智小智, using only the established training clips."""
import json
from pathlib import Path
import runpy

import torch
from torch import nn
from torch.nn.utils.rnn import pad_sequence

ROOT = Path(__file__).parent
experiment = runpy.run_path(str(ROOT / "train-expanded-pilot.py"))


class FixedHead(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = experiment["make_model"](48)
        self.output = nn.Linear(96, 1)

    def forward(self, sequences):
        frames = pad_sequence(sequences, batch_first=True)
        hidden = self.encoder(frames.transpose(1, 2)).transpose(1, 2)
        embeddings = torch.stack([
            torch.cat((vec[:len(seq)].mean(0), vec[:len(seq)].amax(0)))
            for vec, seq in zip(hidden, sequences)
        ])
        return self.output(embeddings).squeeze(1)


def main():
    torch.manual_seed(3901)
    torch.set_num_threads(2)
    training = [(float(item["phrase"] == 0), branch)
                for group in ("pilot", "expanded-train")
                for item, branches in experiment["examples"](group, "vpm")
                for branch in branches]
    joined = torch.cat([branch for _, branch in training])
    mean = joined.mean(0)
    scale = joined.std(0).clamp_min(0.035)
    positive = sum(label for label, _ in training)
    criterion = nn.BCEWithLogitsLoss(pos_weight=torch.tensor((len(training) - positive) / positive))
    model = FixedHead()
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002, weight_decay=0.007)
    for epoch in range(70):
        for batch in torch.randperm(len(training)).split(16):
            y, x = zip(*(training[int(i)] for i in batch))
            sequences = [experiment["augment"]((seq - mean) / scale) for seq in x]
            loss = criterion(model(sequences), torch.tensor(y))
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        if epoch in (0, 19, 69):
            print(f"fixed epoch={epoch + 1} loss={loss.item():.4f}", flush=True)
    model.eval()
    rows = []
    with torch.no_grad():
        for item, branches in experiment["examples"]("expanded-blind", "vpm"):
            logits = model([(seq - mean) / scale for seq in branches]).tolist() if branches else []
            rows.append(dict(item, logits=logits, matched=any(x >= 0 for x in logits)))
    (ROOT / "expanded-fixed-xiaozhi.json").write_text(json.dumps(rows, indent=2))
    for mix in ("clean", "tv+6dB", "tv-only"):
        items = [r for r in rows if r["mix"] == mix]
        positives = [r for r in items if r["phrase"] == 0]
        negatives = [r for r in items if r["phrase"] != 0]
        print(mix, "hit", sum(r["matched"] for r in positives), "/", len(positives),
              "false", sum(r["matched"] for r in negatives), "/", len(negatives))


if __name__ == "__main__":
    main()
