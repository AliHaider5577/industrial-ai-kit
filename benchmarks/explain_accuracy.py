"""How often does an AI provider pick the right manual section?

The test folder needs one subfolder per defect type. Tell the script which section belongs to each:

    python benchmarks/explain_accuracy.py nut path/to/test --manuals path/to/manuals --provider gemini \\
        --expect bent=MN-01 color=MN-02 flip=MN-03 scratch=MN-04 --per-type 5

The folder names are never sent to the AI.
"""

import argparse
import sys
import time
from pathlib import Path

import numpy as np

from industrial_kit import kit
from industrial_kit.explain import explain
from industrial_kit.images import find_images
from industrial_kit.model import InspectionModel
from kitcore.llm import AIClient, load_env

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("product")
p.add_argument("test", type=Path)
p.add_argument("--manuals", type=Path, required=True)
p.add_argument("--provider", required=True)
p.add_argument("--model")
p.add_argument("--expect", nargs="+", required=True, metavar="FOLDER=SECTION")
p.add_argument("--per-type", type=int, default=5)
p.add_argument("--home", type=Path, default=Path(".industrial-kit"))
p.add_argument("--wait", type=float, default=5, help="seconds between calls, for free tiers")
a = p.parse_args()

load_env()
client = AIClient(a.provider, a.model)
model = InspectionModel.load(kit.product_folder(a.home, a.product))
total = len(a.expect) * a.per_type
if input(f"This sends up to {total} small pictures to {client.provider} ({client.model}). Continue? [y/N] ") != "y":
    sys.exit("Nothing was sent.")

right = either = asked = tokens = 0
wrong = []
for pair in a.expect:
    folder, _, section = pair.partition("=")
    paths = find_images(a.test / folder)
    ok = ok2 = n = missed = 0
    for i in np.unique(np.linspace(0, len(paths) - 1, min(a.per_type, len(paths))).astype(int)):
        ev = kit.evidence(a.product, paths[i], a.home, model)
        if ev["verdict"] != "fail":
            missed += 1
            continue  # a missed defect is a detection result, not an explanation result
        r = explain(a.product, [ev], client, a.manuals, a.home)
        if "stopped" in r:
            sys.exit(f"Stopped: {r['stopped']}")
        found = r["parts"][0]
        got = found["manual"]["section"] if isinstance(found.get("manual"), dict) else "none"
        second = found.get("also_possible", {}).get("section", "-")
        n += 1
        ok += section in got
        ok2 += section in got or section in second
        if section not in got:
            wrong.append(f"  {folder}/{paths[i].name}: {got}, then {second} | {found.get('seen', found.get('note'))}")
        if "used" in r:
            tokens += r["used"]["input_tokens"] + r["used"]["output_tokens"]
            time.sleep(a.wait)
    print(f"{folder:12} first choice {ok}/{n}   first or second {ok2}/{n}   "
          f"(passed, so not sent: {missed})", flush=True)
    right, either, asked = right + ok, either + ok2, asked + n
print(f"{'all':12} first choice {right}/{asked}   first or second {either}/{asked}   "
      f"({client.model}, {tokens} new tokens)")
if wrong:
    print("First choice wrong:", *wrong, sep="\n")
