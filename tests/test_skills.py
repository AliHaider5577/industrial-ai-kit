import json
import re
from dataclasses import replace

import pytest
from PIL import Image
from test_kit import CFG, part

from industrial_kit import cli, kit
from industrial_kit.skills import HERE, available, install_skills
from kitcore import search_documents

MANUAL = """---
title: x
---
# Line
Overview of the line.
## Scratched disc
A thin line on the surface. Likely cause: worn guide rail.
## Stained disc
A patch with another colour. Likely cause: oil.
"""


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    root = tmp_path_factory.mktemp("shop2")
    for i in range(8):
        part(root / "good" / f"{i}.png", i)
    part(root / "new" / "a" / "ok.png", 50)
    part(root / "new" / "b" / "bad.png", 51, defect=True)
    (root / "new" / "b" / "broken.png").write_bytes(b"x")
    # Real image size: on the tiny test size, one local defect influences every patch.
    kit.setup_product("disc", root / "good", root / "home", replace(CFG, image_size=256))
    kit.inspect("disc", root / "new", root / "home", root / "out")
    (root / "manuals").mkdir()
    (root / "manuals" / "disc.md").write_text(MANUAL)
    return root


def test_evidence_is_one_small_picture(shop):
    e = kit.evidence("disc", shop / "new" / "b" / "bad.png", shop / "home")
    assert e["verdict"] == "fail" and e["panels"] == ["good part", "checked part", "zoom"]
    with Image.open(e["picture"]) as im:
        assert im.size == (1164, 384)
        r, g, b = im.crop((800, 90, 1110, 300)).resize((1, 1)).getpixel((0, 0))
    assert r > g + 20 and r > b + 20  # the zoom shows the red defect


def test_whole_part_difference_gets_no_misleading_box(shop):
    part(shop / "other.png", 70)
    with Image.open(shop / "other.png") as im:
        Image.eval(im, lambda v: 255 - v).save(shop / "other.png")  # every pixel differs, like the wrong side
    e = kit.evidence("disc", shop / "other.png", shop / "home")
    assert e["location"] == "whole part" and e["unusual_percent"] > 15 and e["panels"] == ["good part", "checked part"]
    local = kit.evidence("disc", shop / "new" / "b" / "bad.png", shop / "home")
    assert local["unusual_percent"] > 15 and local["location"] == "top-right"  # big, but only in one corner


def test_evidence_without_reference_photo(shop):
    ref = shop / "home" / "products" / "disc" / "reference.jpg"
    data = ref.read_bytes()
    ref.unlink()
    assert len(kit.evidence("disc", shop / "new" / "a" / "ok.png", shop / "home")["panels"]) == 2
    ref.write_bytes(data)


def test_batch_summary(shop):
    s = kit.batch_summary(shop / "out")
    assert s["fail"] == 1 and s["unreadable"]["files"] == ["b/broken.png"]
    assert s["by_folder"]["b"] == {"photos": 2, "fail": 1}
    assert s["worst"][0]["file"] == "b/bad.png"


def test_manual_search(shop):
    hits = search_documents(shop / "manuals", "thin scratch line")
    assert hits[0]["section"] == "Scratched disc" and "guide rail" in hits[0]["text"]
    assert search_documents(shop / "manuals", "zebra") == []


def test_manual_search_prefers_the_named_product(tmp_path):
    (tmp_path / "wood_line.md").write_text("## Scratch\nA scratch line, a long scratch. Cause: sanding belt.")
    (tmp_path / "metal_nut_line.md").write_text("## Scratched part\nA line on the surface. Cause: guide rail.")
    assert search_documents(tmp_path, "metal nut scratch line")[0]["source"] == "metal_nut_line.md"
    assert search_documents(tmp_path, "metal nut zebra") == []  # never fall back to another product


def test_manual_errors(shop):
    with pytest.raises(FileNotFoundError):
        search_documents(shop / "nope", "x")


def test_long_text_is_cut_into_short_passages(tmp_path):
    (tmp_path / "a.txt").write_text("word " * 3000 + "\n\nneedle here.")
    hits = search_documents(tmp_path, "needle")
    assert len(hits) == 1 and len(hits[0]["text"]) <= 1200


def test_new_commands_print_json(shop, capsys):
    home = ["--home", str(shop / "home"), "--json"]
    for args in (["evidence", "disc", str(shop / "new" / "b" / "bad.png")], ["summary", str(shop / "out")],
                 ["manual", str(shop / "manuals"), "stain"]):
        assert cli.main([*args, *home]) == 0
        json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("name", available())
def test_skill_format_and_size(name):
    """Rules from agentskills.io, plus our own size limit: a skill must stay cheap to load."""
    text = (HERE / name / "SKILL.md").read_text()
    meta, body = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.S).groups()
    fields = dict(line.split(": ", 1) for line in meta.splitlines())
    assert fields["name"] == name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
    assert len(fields["description"]) <= 300 and ": " not in fields["description"]
    assert len(body) < 2600


def test_skills_only_mention_real_commands():
    commands = set(cli._parser()._subparsers._group_actions[0].choices)
    for name in available():
        used = set(re.findall(r"`industrial-kit (\w+)", (HERE / name / "SKILL.md").read_text()))
        assert used and used <= commands


def test_install_only_what_the_user_picks(tmp_path):
    assert len(available()) == 4
    install_skills("claude", ["inspect"], tmp_path)
    assert [p.parent.name for p in tmp_path.rglob("SKILL.md")] == ["industrial-inspect"]
    assert len(install_skills("all", None, tmp_path)) == 8
    assert (tmp_path / ".agents" / "skills" / "industrial-report" / "SKILL.md").exists()
    with pytest.raises(ValueError, match="Unknown skill"):
        install_skills("claude", ["nope"], tmp_path)
