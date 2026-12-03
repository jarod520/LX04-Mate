"""Run two new keyword spellings against the sealed pilot checkpoint."""
import json
from pathlib import Path

import torch

from train_syllable_pilot import contains, decode, make_model, read_branch


root = Path(__file__).parent
torch.set_num_threads(2)
checkpoint = torch.load(root / "syllable-pilot-child.pt", weights_only=True)
symbols = checkpoint["symbols"]
model = make_model(len(symbols))
model.load_state_dict(checkpoint["weights"])
model.eval()
manifest = json.loads((root / "transfer-manifest.json").read_text(encoding="utf-8"))
keywords = [manifest[0]["tokens"], manifest[2]["tokens"]]
output = []
with torch.no_grad():
    for item in manifest:
        predictions = []
        for prefix in ("167", "335"):
            branch = read_branch(root / "transfer-features" / item["name"], prefix)
            if branch is None:
                continue
            x = ((branch - checkpoint["mean"]) / checkpoint["scale"]).T.unsqueeze(0)
            predictions.append(decode(model(x)[0].argmax(0).tolist(), symbols))
        matches = [i for i, kw in enumerate(keywords) if any(contains(p, kw) for p in predictions)]
        output.append(dict(item, predictions=predictions, matched=matches))
        print(item["name"], matches, predictions)
(root / "syllable-transfer-child.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
