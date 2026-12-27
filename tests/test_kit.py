"""Fast tests on made-up parts, with an untrained network so nothing is downloaded.
They prove the logic. Real accuracy is measured with `industrial-kit evaluate` on real photos."""

import csv
import json

import numpy as np
import pytest
import torch
from PIL import Image, ImageDraw

from industrial_kit import cli, kit
from industrial_kit.model import InspectionModel, ModelConfig, greedy_coreset, safe_limit
from industrial_kit.region import region_facts
from kitcore import ResultCache

CFG = ModelConfig(backbone="resnet18", image_size=128, pretrained=False, min_coreset=500)


def part(path, seed, defect=False, size=(200, 160)):
    rng = np.random.default_rng(seed)
    img = Image.fromarray((rng.normal(150, 4, (size[1], size[0], 3))).clip(0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    d.ellipse([60, 40, 140, 120], fill=(90, 90, 95))
    if defect:
        d.rectangle([150, 10, 185, 40], fill=(250, 30, 30))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    root = tmp_path_factory.mktemp("shop")
    for i in range(12):
        part(root / "good" / f"{i:02}.png", i)
    for i in range(4):
        part(root / "new" / f"ok{i}.png", 100 + i)
        part(root / "bad" / f"bad{i}.png", 200 + i, defect=True)
    part(root / "new" / "sub" / "bad.png", 300, defect=True)
    (root / "new" / "broken.jpg").write_bytes(b"not a photo")
    info = kit.setup_product("disc", root / "good", root / "home", CFG)
    return root, info


def test_setup_reports_photo_count_and_warns_when_few(shop):
    _, info = shop
    assert info["photos_used"] == 12
    assert any("Only 12" in w for w in info["warnings"])


def test_inspect_finds_defect_and_never_passes_unreadable(shop):
    root, _ = shop
    out = root / "out"
    r = kit.inspect("disc", root / "new", root / "home", out)
    by = {x["file"]: x for x in r["items"]}
    assert by["sub/bad.png"]["verdict"] == "fail"
    assert by["sub/bad.png"]["location"] == "top-right"
    assert by["broken.jpg"]["verdict"] == "error"
    assert r["pass"] + r["fail"] + r["error"] == r["photos"] == 6
    assert (out / by["sub/bad.png"]["picture"]).exists()
    assert "sub/bad.png" in (out / "report.html").read_text()
    assert len(list(csv.reader(open(out / "results.csv")))) == 7


def test_second_run_uses_cache_without_loading_the_model(shop, monkeypatch):
    root, _ = shop
    first = kit.inspect("disc", root / "new", root / "home")
    monkeypatch.setattr(InspectionModel, "load", lambda *_: pytest.fail("model was loaded"))
    again = kit.inspect("disc", root / "new", root / "home")
    assert again["items"] == first["items"]
    assert again["from_cache"] == 5


def test_evaluate(shop):
    root, _ = shop
    r = kit.evaluate("disc", root / "good", root / "bad", root / "home")
    assert r["auroc"] == 1.0 and r["defects_found_percent"] == 100.0


def test_limit_by_hand():
    scores = np.arange(1.0, 101.0)
    assert safe_limit(scores, 5) == 96  # 95% of 101 is 95.95, rounded up
    assert safe_limit(scores[:10], 5) == 10  # few photos: the highest score, never a guess below it


def test_auroc_by_hand():
    assert kit.auroc(np.array([1.0, 2.0]), np.array([2.0, 3.0])) == pytest.approx(0.875)


def test_hidden_defect_in_good_photos_is_reported(tmp_path):
    for i in range(10):
        part(tmp_path / "good" / f"{i}.png", i)
    part(tmp_path / "good" / "oops.png", 99, defect=True)
    info = kit.setup_product("p", tmp_path / "good", tmp_path / "home", CFG)
    assert [s.split("/")[-1] for s in info["suspect_photos"]] == ["oops.png"]


def test_many_photos(tmp_path):
    for i in range(50):
        part(tmp_path / "good" / f"{i}.png", i)
    part(tmp_path / "bad.png", 99, defect=True)
    info = kit.setup_product("p", tmp_path / "good", tmp_path / "home", CFG)
    assert info["suspect_photos"] == []
    assert kit.inspect("p", tmp_path / "bad.png", tmp_path / "home")["fail"] == 1


@pytest.mark.parametrize("where", ["00", "13", "31"])
def test_hidden_defect_is_found_among_many_photos(tmp_path, where):
    for i in range(50):
        part(tmp_path / "good" / f"{i:02}.png", i)
    part(tmp_path / "good" / f"{where}.png", 99, defect=True)
    info = kit.setup_product("p", tmp_path / "good", tmp_path / "home", CFG)
    assert [s.split("/")[-1] for s in info["suspect_photos"]] == [f"{where}.png"]


def test_shape_warning(shop):
    root, _ = shop
    part(root / "tall.png", 5, size=(160, 300))
    r = kit.inspect("disc", root / "tall.png", root / "home")
    assert "shape" in r["items"][0]["warning"]


def test_setup_does_not_overwrite_and_needs_enough_photos(shop, tmp_path):
    root, _ = shop
    with pytest.raises(FileExistsError):
        kit.setup_product("disc", root / "good", root / "home", CFG)
    part(tmp_path / "g" / "1.png", 1)
    with pytest.raises(ValueError, match="at least 5"):
        kit.setup_product("x", tmp_path / "g", tmp_path / "home", CFG)


@pytest.mark.parametrize("name", ["../x", "", "a/b", ".hidden"])
def test_bad_product_names(name, tmp_path):
    with pytest.raises(ValueError):
        kit.product_folder(tmp_path, name)


def test_summary_is_short():
    items = [{"file": f"{i}.png", "verdict": "pass", "score": 1.0} for i in range(1000)]
    items.append({"file": "x.png", "verdict": "fail", "score": 9.0, "location": "center", "box": [0, 0, 1, 1]})
    s = kit.summary({"product": "p", "photos": 1001, "items": items, "from_cache": 0})
    assert len(s["worst_fails"]) == 1 and len(json.dumps(s)) < 300


def test_many_fails_never_hide_photos_a_person_must_check():
    """Found in the first real Claude Code run: 87 fails pushed 8 borderline photos out of the short output."""
    items = [{"file": f"f{i}.png", "verdict": "fail", "score": 9.0, "location": "center"} for i in range(87)]
    items += [{"file": "nearfail.png", "verdict": "fail", "score": 5.1, "location": "center", "borderline": True},
              {"file": "nearpass.png", "verdict": "pass", "score": 4.9, "borderline": True},
              {"file": "broken.png", "verdict": "error", "error": "x"}]
    s = kit.summary({"product": "p", "items": items})
    assert s["borderline"] == {"count": 2, "passed": 1, "files": ["nearpass.png", "nearfail.png"]}
    assert s["unreadable"]["files"] == ["broken.png"] and s["fails_not_listed"] == 78


def test_cli_json_and_exit_codes(shop, capsys):
    root, _ = shop
    home = ["--home", str(root / "home")]
    assert cli.main(["inspect", "disc", str(root / "new"), "--json", "--strict", *home]) == 1
    r = json.loads(capsys.readouterr().out)
    assert r["fail"] >= 1 and "items" not in r
    assert cli.main(["inspect", "nope", str(root / "new"), *home]) == 2
    assert cli.main(["products", *home]) == 0
    assert "disc" in capsys.readouterr().out


def test_coreset_spreads_out():
    pts = torch.cat([torch.zeros(100, 2), torch.ones(1, 2) * 10])
    assert 100 in greedy_coreset(pts, 2).tolist()


def test_region_facts_scales_to_photo():
    heat = np.zeros((100, 100), dtype=np.float32)
    heat[80:90, 10:20] = 1
    f = region_facts(heat, (1000, 500))
    assert f["box"] == [100, 400, 200, 450] and f["location"] == "bottom-left" and f["area_percent"] == 1.0


def test_cache_roundtrip(tmp_path):
    c = ResultCache(tmp_path / "a" / "c.sqlite")
    assert c.get("k") is None
    c.set("k", {"a": 1})
    assert c.get("k") == {"a": 1}
