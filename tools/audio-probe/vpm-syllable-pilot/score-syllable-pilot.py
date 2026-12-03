import json
import sys
from pathlib import Path


def score(data, transfer=False):
    labels = ("你好小智", "小智你好") if transfer else ("小智小智", "你好高达")
    for condition in ("clean", "tv+6dB"):
        clips = [row for row in data if row["mix"] == condition]
        for keyword, name in enumerate(labels):
            positives = [row for row in clips if row["phrase"] == keyword]
            negatives = [row for row in clips if row["phrase"] != keyword]
            hit = sum(keyword in row["matched"] for row in positives)
            false = sum(keyword in row["matched"] for row in negatives)
            print(f"{condition:8} {name} {hit}/{len(positives)} false={false}/{len(negatives)}")
    any_hits = sum(row["phrase"] in row["matched"] for row in data if row["phrase"] < 2)
    any_false = sum(bool(row["matched"]) for row in data if row["phrase"] >= 2)
    print(f"target_hits={any_hits}/{sum(r['phrase'] < 2 for r in data)} "
          f"negative_clips_fired={any_false}/{sum(r['phrase'] >= 2 for r in data)} "
          f"no_features={sum(not r['predictions'] for r in data)}")


root = Path(__file__).parent
for filename in sys.argv[1:]:
    input_path = root / filename
    print(input_path.stem)
    rows = json.loads(input_path.read_text(encoding="utf-8"))
    if "transfer" in filename:
        score(rows, transfer=True)
    else:
        holdout = input_path.stem.split("-")[-1]
        score([row for row in rows if row["voice"] == holdout])
        print("Training detection:")
        score([row for row in rows if row["voice"] != holdout])
