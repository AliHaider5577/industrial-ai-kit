"""The industrial-kit command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kitcore import compact_json, load_sections, search_documents

from . import __version__


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="industrial-kit", description="Visual quality inspection. No AI key needed.")
    p.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", type=Path, default=Path(".industrial-kit"), help="where products are stored")
    common.add_argument("--json", action="store_true", help="short machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", parents=[common], help="learn a product from photos of good parts")
    s.add_argument("product")
    s.add_argument("good_photos", type=Path)
    s.add_argument("--fast", action="store_true", help="smaller, faster vision model")
    s.add_argument("--false-alarms", type=float, default=5, metavar="PERCENT",
                   help="how many good parts may be stopped by mistake (default 5). Lower means more missed defects")
    s.add_argument("--replace", action="store_true", help="learn an existing product again")

    s = sub.add_parser("inspect", parents=[common], help="check a photo or a folder of photos")
    s.add_argument("product")
    s.add_argument("photos", type=Path)
    s.add_argument("--out", type=Path, help="also write a report into this folder")
    s.add_argument("--strict", action="store_true", help="exit with code 1 if any photo fails or cannot be read")

    s.add_argument("--explain", type=int, default=0, metavar="N", help="also make the picture for the N worst photos")
    s.add_argument("--manuals", type=Path, help="with --explain: also give the manual sections for this product")

    s = sub.add_parser("explain", parents=[common], help="explain failed photos with an AI provider (needs a key)")
    s.add_argument("product")
    s.add_argument("target", type=Path, help="one photo, or a folder written by inspect --out")
    s.add_argument("--provider", choices=["gemini", "openai", "claude", "local"], required=True)
    s.add_argument("--model", help="default: a low-cost model of that provider")
    s.add_argument("--url", help="address of a local, OpenAI-compatible server (default: Ollama)")
    s.add_argument("--manuals", type=Path, help="a manual, or a folder of manuals (.md, .txt, .pdf)")
    s.add_argument("--parts", type=int, default=3, help="how many of the worst photos to explain (default 3)")
    s.add_argument("--max-tokens", type=int, default=20_000, help="hard limit for this run (default 20000)")
    s.add_argument("--estimate", action="store_true", help="only show the cost, send nothing")
    s.add_argument("--yes", action="store_true", help="do not ask before sending")

    sub.add_parser("usage", parents=[common], help="real token use and cost so far")

    s = sub.add_parser("evaluate", parents=[common], help="measure accuracy on photos with known answers")
    s.add_argument("product")
    s.add_argument("good", type=Path)
    s.add_argument("bad", type=Path)

    s = sub.add_parser("evidence", parents=[common], help="make one small picture that explains a failed photo")
    s.add_argument("product")
    s.add_argument("photo", type=Path)

    s = sub.add_parser("manual", parents=[common], help="search your own manuals (.md, .txt, .pdf)")
    s.add_argument("documents", type=Path)
    s.add_argument("query")
    s.add_argument("--top", type=int, default=2, help="how many passages to return")

    s = sub.add_parser("summary", parents=[common], help="totals and patterns of a finished inspection")
    s.add_argument("report", type=Path, help="the folder given to inspect --out")

    s = sub.add_parser("skills", parents=[common], help="add the skills to your AI assistant")
    s.add_argument("--for", dest="agent", choices=["claude", "codex", "all"], default="all",
                   help="claude = .claude/skills, codex = .agents/skills (also read by some other tools)")
    s.add_argument("--only", nargs="+", metavar="SKILL", help="setup, inspect, explain, report (default: all)")
    s.add_argument("--project", type=Path, default=Path("."), help="project folder to add them to")
    s.add_argument("--user", action="store_true", help="add them for all your projects instead")

    sub.add_parser("products", parents=[common], help="list the products learned so far")
    return p


def _money(dollars: float | None) -> str:
    return "price unknown" if dollars is None else f"${dollars:.4f}"


def _short_manual(sections: list[dict], max_chars: int = 6000) -> list[dict]:
    """The whole manual if it is short. For a long one only the headings: the text comes from `manual`."""
    if sum(len(s["text"]) for s in sections) <= max_chars:
        return sections
    return [{"source": s["source"], "section": s["section"]} for s in sections[:60]]


def _confirm(a: argparse.Namespace):
    def ask(e: dict) -> bool:
        if a.estimate or a.yes:
            return a.yes and not a.estimate
        if a.json or not sys.stdin.isatty():
            return False
        where = "a model on your own computer" if a.provider == "local" else f"{e['provider']} ({e['model']})"
        _say(f"This sends {e['ai_calls']} small picture(s) and manual section titles to {where}.\n"
             f"At most {e['tokens_at_most']} tokens, {_money(e['cost_at_most_usd'])}.")
        return input("Continue? [y/N] ").strip().lower() in ("y", "yes")
    return ask


def _explain_text(r: dict) -> list[str]:
    text = []
    for p in r["parts"]:
        text.append(f"{p['file']}  score {p['score']}, {p['location']}")
        if "seen" in p:
            text.append(f"  Seen: {p['seen']} (sure: {p['sure']})")
        if isinstance(p.get("manual"), dict):
            m = p["manual"]
            text.append(f"  From {m['source']}, {m['section']}:\n    " + m["text"].replace("\n", "\n    "))
            if "also_possible" in p:
                m = p["also_possible"]
                text.append(f"  Also possible, {m['source']}, {m['section']}:")
                text.append("    " + m["text"].replace("\n", "\n    "))
        elif "manual" in p:
            text.append(f"  {p['manual']}")
        if "note" in p:
            text.append(f"  {p['note']}")
    e = r["estimate"]
    if "used" in r:
        u = r["used"]
        text.append(f"Used {u['input_tokens']} + {u['output_tokens']} tokens, {_money(u['cost_usd'])}")
    elif e["ai_calls"] == 0:
        text.append("No AI call was needed.")
    else:
        text.append(f"{r['stopped']} Estimate: at most {e['tokens_at_most']} tokens, {_money(e['cost_at_most_usd'])}")
    if any("seen" in p for p in r["parts"]):
        text.append("Causes are suggestions from your manual. A person must confirm them.")
    return text


def _say(text: str) -> None:
    print(text, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_args(argv)
    from kitcore.llm import AIClient, load_env

    from . import kit  # imported here so that --help stays instant
    from .explain import explain, usage
    from .model import ModelConfig
    from .skills import install_skills

    progress = (lambda _: None) if a.json else _say
    try:
        if a.command == "setup":
            if not 0 < a.false_alarms <= 50:
                raise ValueError("--false-alarms must be between 0 and 50 percent.")
            size = {"backbone": "resnet18", "image_size": 256} if a.fast else {}
            cfg = ModelConfig(**size, false_alarms=a.false_alarms)
            r = kit.setup_product(a.product, a.good_photos, a.home, cfg, a.replace, progress)
            text = [f"Learned '{a.product}' from {r['photos_used']} good photos. Limit: {r['threshold']}"]
            text += [f"Warning: {w}" for w in r["warnings"]] + [f"  check: {s}" for s in r["suspect_photos"]]
        elif a.command == "inspect":
            full = kit.inspect(a.product, a.photos, a.home, a.out, progress)
            r = kit.summary(full)
            if a.explain > 0:
                r["evidence"] = [{k: e[k] for k in ("file", "picture", "location", "unusual_percent", "panels")}
                                 for e in kit.worst_evidence(full, min(a.explain, 5), a.home)]
                if a.manuals and r["evidence"]:
                    r["manual"] = _short_manual(load_sections(a.manuals, a.product))
            text = [f"{full['photos']} photos: {full['pass']} pass, {full['fail']} fail, {full['error']} unreadable"]
            text += [f"  FAIL  {x['file']}  score {x['score']}, {x['location']}" for x in r["worst_fails"]]
            if "fails_not_listed" in r:
                text.append(f"  ... and {r['fails_not_listed']} more fails")
            labels = {"borderline": "Close to the limit, check by hand", "unreadable": "Could not be read, not a pass",
                      "odd_shape": "Photo shape differs from the good photos, result may be wrong"}
            for key, label in labels.items():
                if r[key]["count"]:
                    text.append(f"{label} ({r[key]['count']}):")
                    text += [f"  {f}" for f in r[key]["files"]]
                    if r[key]["count"] > len(r[key]["files"]):
                        text.append(f"  ... and {r[key]['count'] - len(r[key]['files'])} more")
            if r["borderline"].get("passed"):
                text.append(f"{r['borderline']['passed']} of the close ones passed; they are listed first.")
            text += [f"Picture for {e['file']}: {e['picture']}" for e in r.get("evidence", [])]
            if a.out:
                text.append(f"Report: {a.out / 'report.html'}")
        elif a.command == "evaluate":
            r = kit.evaluate(a.product, a.good, a.bad, a.home, progress)
            text = [f"Defects found: {r['defects_found_percent']}% of {r['defect_photos']}",
                    f"False alarms:  {r['false_alarms_percent']}% of {r['good_photos']}", f"AUROC: {r['auroc']}"]
        elif a.command == "explain":
            load_env()
            client = AIClient(a.provider, a.model, a.url)
            if a.target.is_dir() or a.target.name == "results.json":
                ev = kit.worst_evidence(kit.load_result(a.target), a.parts, a.home)
            else:
                ev = [kit.evidence(a.product, a.target, a.home)]
            r = explain(a.product, ev, client, a.manuals, a.home, a.max_tokens, _confirm(a))
            text = _explain_text(r)
            if "stopped" in r and not a.estimate:
                print(compact_json(r) if a.json else "\n".join(text))
                return 3
        elif a.command == "usage":
            r = usage(a.home)
            text = [f"{x['model']}: {x['runs']} runs, {x['input_tokens']} + {x['output_tokens']} tokens, "
                    f"{_money(x['cost_usd'])}" for x in r] or ["No AI use so far."]
        elif a.command == "evidence":
            r = kit.evidence(a.product, a.photo, a.home)
            text = [f"{r['file']}: {r['verdict']}, score {r['score']} (limit {r['limit']}), {r['location']}",
                    f"Picture ({', '.join(r['panels'])}): {r['picture']}"]
        elif a.command == "manual":
            r = search_documents(a.documents, a.query, a.top)
            text = [f"[{x['source']}] {x['section']}\n{x['text']}\n" for x in r] or ["Nothing in the manuals matches."]
        elif a.command == "summary":
            r = kit.batch_summary(a.report)
            text = [f"{k}: {v}" for k, v in r.items()]
        elif a.command == "skills":
            r = install_skills(a.agent, a.only, Path.home() if a.user else a.project)
            text = [f"Added {x}" for x in r] + ["Restart your AI assistant so it finds them."]
        else:
            r = kit.list_products(a.home)
            text = [f"{x['product']}  ({x['photos']} photos, {x['backbone']})" for x in r] or ["No products yet."]
    except (OSError, ValueError) as e:
        _say(f"Error: {e}")
        return 2
    print(compact_json(r) if a.json else "\n".join(text))
    return int(a.command == "inspect" and a.strict and bool(r["fail"] or r["error"]))


if __name__ == "__main__":
    sys.exit(main())
