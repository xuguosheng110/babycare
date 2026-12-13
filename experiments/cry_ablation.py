"""Exploratory audio-rule comparison on the known public development samples.

Not a held-out evaluation or a multimodal result. No threshold is deployed.
"""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", required=True, type=Path)
    args = parser.parse_args()
    samples = json.loads(Path(__file__).with_name("public-audio-results.json").read_text())
    rules = [("baseline", "baby", .5), ("baby_0.3", "baby", .3),
             ("baby_0.2", "baby", .2), ("broad_0.3", "broad", .3), ("broad_0.1", "broad", .1)]
    results = []
    for name, kind, threshold in rules:
        positive, negative = [], []
        for sample in samples:
            report = json.loads((args.reports/(sample["file"]+".json")).read_text())
            if report["source_sha256"] != next(x["sha256"] for x in json.loads(
                    Path(__file__).with_name("assets.json").read_text()) if x["file"] == sample["file"]):
                raise ValueError("Public sample hash mismatch")
            if report["model_sha256"] != sample["model_sha256"]:
                raise ValueError("Model changed; cannot compare with this baseline")
            streak = 0
            for window in report["windows"]:
                score = window["baby_cry_score"]
                if kind == "broad":
                    score = max(score, window["crying_sobbing_score"])
                streak = streak+1 if score >= threshold else 0
                if streak >= 2:
                    (positive if sample["category"] == "crying_baby" else negative).append(sample["file"])
                    break
        results.append({"rule": name, "threshold": threshold, "positive_candidates": positive,
                        "negative_candidates": negative})
    print(json.dumps({"kind": "development_set_exploration", "results": results}, indent=2))


if __name__ == "__main__":
    main()
