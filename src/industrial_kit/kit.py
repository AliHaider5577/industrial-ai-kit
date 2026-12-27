"""What the kit can do. The command line uses these functions, and AI tools will use the same ones."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np

from kitcore import ResultCache, file_hash

from .evidence import make_picture
from .images import find_images, open_image
from .model import ADVISED_PHOTOS, InspectionModel, ModelConfig
from .region import is_whole_part, overlay, region_facts
from .report import write_reports

DEFAULT_HOME = Path(".industrial-kit")
BORDERLINE = 0.05  # within 5% of the limit: worth a human look


def _quiet(_: str) -> None:
    pass


def product_folder(home: Path, product: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", product):
        raise ValueError("Product names can use letters, digits, - and _ only.")
    return Path(home) / "products" / product


def list_products(home: Path = DEFAULT_HOME) -> list[dict]:
    out = []
    for f in sorted((Path(home) / "products").glob("*/model.json")):
        meta = json.loads(f.read_text())
        out.append({"product": f.parent.name, "photos": meta["info"]["photos_used"],
                    "threshold": round(meta["threshold"], 4), "backbone": meta["config"]["backbone"]})
    return out


def setup_product(product: str, good_photos: Path, home: Path = DEFAULT_HOME, config: ModelConfig | None = None,
                  replace: bool = False, progress: Callable[[str], None] = _quiet) -> dict:
    folder = product_folder(home, product)
    if folder.exists() and not replace:
        raise FileExistsError(f"Product '{product}' already exists. Use --replace to learn it again.")
    paths = find_images(good_photos)
    model = InspectionModel(config)
    info = dict(model.fit(paths, progress))
    tmp = folder.with_name(folder.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    model.save(tmp)
    if folder.exists():
        shutil.rmtree(folder)
    tmp.rename(folder)  # the old version is only dropped once the new one is complete
    warnings = []
    if info["photos_used"] < ADVISED_PHOTOS:
        warnings.append(f"Only {info['photos_used']} good photos: the limit is a rough estimate. "
                        f"Use {ADVISED_PHOTOS} or more for real work.")
    if info["suspect_photos"]:
        warnings.append("Some 'good' photos look unusual. Check them, remove any defects and run setup again.")
    if info["unreadable"]:
        warnings.append(f"{len(info['unreadable'])} file(s) could not be read.")
    return {"product": product, **info, "warnings": warnings}


def _product(home: Path, product: str) -> Path:
    folder = product_folder(home, product)
    if not (folder / "model.json").exists():
        raise FileNotFoundError(f"Unknown product '{product}'. Run setup first.")
    return folder


def inspect(product: str, photos: Path, home: Path = DEFAULT_HOME, out: Path | None = None,
            progress: Callable[[str], None] = _quiet) -> dict:
    """Check photos. The verdict is a number compared with a limit: no AI, zero tokens."""
    folder = _product(home, product)
    photos = Path(photos)
    paths = find_images(photos)
    if not paths:
        raise ValueError(f"No photos found in {photos}")
    meta = json.loads((folder / "model.json").read_text())
    limit, fingerprint = meta["threshold"], meta["fingerprint"]
    root = photos if photos.is_dir() else photos.parent
    cache = ResultCache(Path(home) / "cache.sqlite")
    model: InspectionModel | None = None  # loaded only if something is not in the cache yet
    items, cached = [], 0
    try:
        for i, path in enumerate(paths, 1):
            name = path.relative_to(root).as_posix()
            try:
                key = f"{fingerprint}:{file_hash(path)}"
                facts = cache.get(key)
                picture = out / "failed" / f"{name}.jpg" if out else None
                img = heat = None
                if facts:
                    cached += 1
                if not facts or (picture and facts["score"] >= limit):
                    img = open_image(path)
                    model = model or InspectionModel.load(folder)
                    score, heat = model.score(img)
                    if not facts:
                        facts = {"score": round(score, 4), **region_facts(heat, img.size),
                                 "aspect": round(img.width / img.height, 4)}
                        cache.set(key, facts)
            except (OSError, ValueError) as e:
                # An unreadable photo is never a pass.
                items.append({"file": name, "verdict": "error", "error": str(e)[:200]})
                continue
            failed = facts["score"] >= limit
            item = {"file": name, "verdict": "fail" if failed else "pass", "score": facts["score"]}
            if failed:
                item |= {k: facts[k] for k in ("location", "area_percent", "box")}
                if picture:
                    picture.parent.mkdir(parents=True, exist_ok=True)
                    overlay(img, heat, limit, facts["box"]).save(picture, quality=85)
                    item["picture"] = picture.relative_to(out).as_posix()
            if abs(facts["score"] - limit) <= BORDERLINE * limit:
                item["borderline"] = True
            if abs(facts["aspect"] / meta["aspect"] - 1) > 0.1:
                item["warning"] = "photo shape differs from the good photos, so the result may be wrong"
            items.append(item)
            if i % 20 == 0:
                progress(f"checked {i}/{len(paths)} photos")
    finally:
        cache.close()
    counts = {v: sum(x["verdict"] == v for x in items) for v in ("pass", "fail", "error")}
    checked = counts["pass"] + counts["fail"]
    result = {"product": product, "photos_folder": str(root.resolve()), "limit": round(limit, 4),
              "photos": len(items), **counts,
              "defect_rate_percent": round(100 * counts["fail"] / checked, 1) if checked else None,
              "from_cache": cached, "items": items}
    if out:
        write_reports(result, Path(out))
    return result


def _checks(items: list[dict], max_files: int) -> dict:
    """Photos a person must look at. Counts are always given, so a long batch can never hide them."""
    out = {}
    for name, wanted in (("borderline", lambda x: x.get("borderline")), ("unreadable", lambda x: "error" in x),
                         ("odd_shape", lambda x: "warning" in x)):
        hits = [x for x in items if wanted(x)]
        out[name] = {"count": len(hits)}
        if hits:
            if name == "borderline":
                out[name]["passed"] = sum(x["verdict"] == "pass" for x in hits)
                hits.sort(key=lambda x: x["verdict"] != "pass")  # a passed one may be a missed defect: show it first
            out[name]["files"] = [x["file"] for x in hits[:max_files]]
    return out


def summary(result: dict, max_fails: int = 10, max_files: int = 20) -> dict:
    """The short version for an AI assistant: totals, the worst fails, and every group a person must check."""
    s = {k: v for k, v in result.items() if k not in ("items", "from_cache", "error", "photos_folder")}
    fails = sorted((x for x in result["items"] if x["verdict"] == "fail"), key=lambda x: -x["score"])
    s["worst_fails"] = [{k: x[k] for k in ("file", "score", "location")} for x in fails[:max_fails]]
    if len(fails) > max_fails:
        s["fails_not_listed"] = len(fails) - max_fails
    return s | _checks(result["items"], max_files)


def evidence(product: str, photo: Path, home: Path = DEFAULT_HOME, model: InspectionModel | None = None) -> dict:
    """Facts and one small picture for explaining a single photo."""
    folder = _product(home, product)
    img = open_image(photo)
    model = model or InspectionModel.load(folder)
    score, heat, unusual = model.measure(img)
    whole = is_whole_part(unusual)
    ref = folder / "reference.jpg"
    out = Path(home) / "evidence" / f"{product}-{file_hash(photo)[:12]}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    make_picture(img, heat, open_image(ref) if ref.exists() else None, whole).save(out, quality=88)
    facts = region_facts(heat, img.size)
    return {"product": product, "file": Path(photo).name, "verdict": "fail" if score >= model.threshold else "pass",
            "score": round(score, 4), "limit": round(model.threshold, 4),
            "location": "whole part" if whole else facts["location"],
            "unusual_percent": round(100 * float(unusual.mean()), 1),
            "picture": out.as_posix(),
            "panels": (["good part"] if ref.exists() else []) + ["checked part"] + ([] if whole else ["zoom"])}


def worst_evidence(result: dict, count: int, home: Path = DEFAULT_HOME) -> list[dict]:
    """Evidence for the worst failed photos of an inspection."""
    fails = sorted((x for x in result["items"] if x["verdict"] == "fail"), key=lambda x: -x["score"])[:count]
    if not fails:
        return []
    if "photos_folder" not in result:
        raise ValueError("This inspection was made by an older version. Run inspect again, then explain.")
    model = InspectionModel.load(_product(home, result["product"]))
    root = Path(result["photos_folder"])
    return [evidence(result["product"], root / x["file"], home, model) | {"file": x["file"]} for x in fails]


def load_result(report: Path) -> dict:
    path = Path(report)
    path = path / "results.json" if path.is_dir() else path
    return json.loads(path.read_text(encoding="utf-8"))


def batch_summary(report: Path) -> dict:
    """Totals and patterns of a finished inspection, small enough to paste into a chat."""
    r = load_result(report)
    failed = [x for x in r["items"] if x["verdict"] == "fail"]
    s = {k: r[k] for k in ("product", "limit", "photos", "pass", "fail", "defect_rate_percent")}
    s["failed_by_location"] = dict(Counter(x["location"] for x in failed).most_common())
    groups: dict[str, list[int]] = {}
    for x in r["items"]:
        g = groups.setdefault(x["file"].rpartition("/")[0] or ".", [0, 0])
        g[0] += 1
        g[1] += x["verdict"] == "fail"
    if 1 < len(groups) <= 20:
        s["by_folder"] = {k: {"photos": n, "fail": f} for k, (n, f) in groups.items()}
    s["worst"] = [{"file": x["file"], "score": x["score"]} for x in sorted(failed, key=lambda x: -x["score"])[:5]]
    return s | _checks(r["items"], 10)


def auroc(good: np.ndarray, bad: np.ndarray) -> float:
    """Chance that a random defective photo scores above a random good one (1.0 = perfect, 0.5 = guessing)."""
    diff = bad[:, None] - good[None, :]
    return float((diff > 0).mean() + 0.5 * (diff == 0).mean())


def evaluate(product: str, good: Path, bad: Path, home: Path = DEFAULT_HOME,
             progress: Callable[[str], None] = _quiet) -> dict:
    """Measure the kit on photos with known answers."""
    rg, rb = inspect(product, good, home, progress=progress), inspect(product, bad, home, progress=progress)
    sg, sb = (np.array([x["score"] for x in r["items"] if "score" in x]) for r in (rg, rb))
    if not len(sg) or not len(sb):
        raise ValueError("Need at least one readable photo in both folders.")
    return {"product": product, "good_photos": len(sg), "defect_photos": len(sb), "auroc": round(auroc(sg, sb), 4),
            "defects_found_percent": round(100 * rb["fail"] / len(sb), 1),
            "false_alarms_percent": round(100 * rg["fail"] / len(sg), 1), "errors": rg["error"] + rb["error"]}
