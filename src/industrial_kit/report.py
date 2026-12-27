"""Batch reports: JSON for programs, CSV for spreadsheets, HTML for people."""

from __future__ import annotations

import csv
import json
from html import escape
from pathlib import Path
from urllib.parse import quote

COLUMNS = ["file", "verdict", "score", "location", "area_percent", "borderline", "warning", "error"]
STYLE = """body{font:16px/1.5 system-ui,sans-serif;max-width:960px;margin:32px auto;padding:0 16px;color:#1c2430}
h1{font-size:26px;margin:0}.sum{display:flex;flex-wrap:wrap;gap:8px 32px;margin:20px 0}
.sum b{display:block;font-size:26px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:20px}figure{margin:0}
img{width:100%;border-radius:4px}figcaption{font-size:14px;overflow-wrap:anywhere}li{overflow-wrap:anywhere}"""


def _safe_cell(value):
    """Stop spreadsheets from running a file name such as '=cmd()' as a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def write_reports(result: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(out / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows([_safe_cell(x.get(c, "")) for c in COLUMNS] for x in result["items"])
    (out / "report.html").write_text(_html(result), encoding="utf-8")


def _html(r: dict) -> str:
    rate = "n/a" if r["defect_rate_percent"] is None else f"{r['defect_rate_percent']}%"
    totals = [("Checked", r["photos"]), ("Pass", r["pass"]), ("Fail", r["fail"]), ("Unreadable", r["error"]),
              ("Defect rate", rate)]
    failed = sorted((x for x in r["items"] if x["verdict"] == "fail"), key=lambda x: -x["score"])
    figs = "".join(
        f'<figure><img loading="lazy" src="{quote(x["picture"])}" alt="Marked area on {escape(x["file"], True)}">'
        f'<figcaption><b>{escape(x["file"])}</b><br>Score {x["score"]:.2f}, {x["location"]}, '
        f'{x["area_percent"]}% of the photo{", borderline" if x.get("borderline") else ""}</figcaption></figure>'
        for x in failed)
    notes = [f"{x['file']}: {x['error']}" for x in r["items"] if "error" in x]
    notes += [f"{x['file']}: passed, but close to the limit" for x in r["items"]
              if x["verdict"] == "pass" and x.get("borderline")]
    notes += [f"{x['file']}: {x['warning']}" for x in r["items"] if "warning" in x]
    rows = "".join(f"<li>{escape(n)}</li>" for n in notes)
    notes_html = f"<h2>Check by hand</h2><ul>{rows}</ul>" if notes else ""
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>Inspection: {escape(r['product'])}</title><style>{STYLE}</style>"
        f"<h1>Inspection: {escape(r['product'])}</h1><div class=sum>"
        + "".join(f"<div><b>{v}</b>{k}</div>" for k, v in totals)
        + f"</div><p>A photo fails when its score reaches {r['limit']:.2f}. The box marks the most unusual area.</p>"
        + (f"<h2>Failed</h2><div class=grid>{figs}</div>" if failed else "<p>No photo failed.</p>")
        + notes_html + "</html>")
