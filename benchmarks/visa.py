"""Detection accuracy on VisA: 12 products, official one-class split, the kit's default settings.

    python benchmarks/visa.py data/visa

Needs the VisA folders (candle, capsules, ...) and the split file 1cls.csv in that folder. No AI, no key.
Finished products are saved in benchmarks/results/visa.json. Stop with Ctrl+C and start again at any time.

VisA: Zou et al., "SPot-the-Difference Self-Supervised Pre-training for Anomaly Detection and Segmentation",
ECCV 2022, CC BY 4.0, https://github.com/amazon-science/spot-diff
"""

import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np

from industrial_kit import __version__
from industrial_kit.images import open_image
from industrial_kit.kit import BORDERLINE, auroc
from industrial_kit.model import InspectionModel, ModelConfig

# The limit rule and the image size of version 0.5 were chosen on these four products, so they are not a fair test.
# The other eight are.
TUNED_ON = ("candle", "cashew", "macaroni1", "pcb1")


def read_split(path: Path) -> dict[str, dict[str, list[str]]]:
    products: dict[str, dict[str, list[str]]] = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            groups = products.setdefault(r["object"], {"train": [], "good": [], "defect": []})
            test_group = "good" if r["label"] == "normal" else "defect"
            groups["train" if r["split"] == "train" else test_group].append(r["image"])
    return products


def measure(root: Path, files: dict[str, list[str]], cfg: ModelConfig) -> dict:
    start = time.time()
    model = InspectionModel(cfg)
    info = model.fit([root / f for f in files["train"]], lambda s: print("   ", s, flush=True))
    learned = time.time()
    scores = {}
    for group in ("good", "defect"):
        scores[group] = np.array([model.score(open_image(root / f))[0] for f in files[group]])
        print(f"    checked {len(files[group])} {group} photos", flush=True)
    limit = model.threshold
    near = limit * (1 - BORDERLINE)
    good, bad = scores["good"], scores["defect"]
    return {
        "photos_learned": info["photos_used"], "good_tested": len(good), "defects_tested": len(bad),
        "auroc": round(auroc(good, bad), 4),
        "defects_found_percent": round(100 * float((bad >= limit).mean()), 1),
        "found_or_borderline_percent": round(100 * float((bad >= near).mean()), 1),
        "false_alarms_percent": round(100 * float((good >= limit).mean()), 1),
        "suspect_training_photos": len(info["suspect_photos"]),
        "setup_seconds": round(learned - start, 1),
        "seconds_per_photo": round((time.time() - learned) / (len(good) + len(bad)), 3),
    }


def table(done: dict[str, dict]) -> str:
    cols = [("AUROC", "auroc"), ("Defects found", "defects_found_percent"),
            ("Found or borderline", "found_or_borderline_percent"), ("False alarms", "false_alarms_percent")]
    lines = ["| Product | " + " | ".join(c for c, _ in cols) + " |", "| --- |" + " --- |" * len(cols)]
    rows = {}
    for title, names in (("fair test", [n for n in done if n not in TUNED_ON]),
                         ("used for tuning", [n for n in done if n in TUNED_ON])):
        rows |= {n: done[n] for n in names}
        if names:
            rows[f"**Average, {title} ({len(names)})**"] = {
                k: float(np.mean([done[n][k] for n in names])) for _, k in cols}
    for name, r in rows.items():
        cells = [f"{r[k]:.3f}" if k == "auroc" else f"{r[k]:.1f}%" for _, k in cols]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("data", type=Path)
    p.add_argument("--fast", action="store_true", help="test the smaller vision model instead")
    p.add_argument("--only", nargs="+", help="product names")
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "results")
    a = p.parse_args()

    split = next((f for f in (a.data / "1cls.csv", a.data / "split_csv" / "1cls.csv") if f.exists()), None)
    if not split:
        p.error(f"1cls.csv not found in {a.data}")
    products = read_split(split)
    missing = [n for n, g in products.items() if not (a.data / g["defect"][0]).exists()]
    if missing:
        p.error(f"Photos not found for: {', '.join(missing)}. Is the download complete?")

    cfg = ModelConfig(backbone="resnet18", image_size=256) if a.fast else ModelConfig()
    a.out.mkdir(parents=True, exist_ok=True)
    path = a.out / ("visa_fast.json" if a.fast else "visa.json")
    saved = json.loads(path.read_text()) if path.exists() else {}
    if saved and saved["kit_version"] != __version__:  # keep the results of older versions to compare
        path.rename(path.with_stem(f"{path.stem}_v{saved['kit_version']}"))
    if saved.get("kit_version") != __version__:
        saved = {"kit_version": __version__, "backbone": cfg.backbone, "products": {}}
    for i, name in enumerate(a.only or products, 1):
        if name in saved["products"]:
            continue
        print(f"{name} ({i} of {len(a.only or products)})", flush=True)
        saved["products"][name] = r = measure(a.data, products[name], cfg)
        path.write_text(json.dumps(saved, indent=2))
        print(f"    AUROC {r['auroc']}, found {r['defects_found_percent']}%, "
              f"false alarms {r['false_alarms_percent']}%", flush=True)
    text = table(saved["products"])
    path.with_suffix(".md").write_text(text + "\n")
    print("\n" + text)


if __name__ == "__main__":
    main()
