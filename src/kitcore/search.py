"""Keyword search over the user's own documents (BM25). Runs locally, so finding a passage costs no tokens."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

TYPES = {".md", ".txt", ".pdf"}
MAX_CHARS = 1200
_STOP = set("the and for are was were with that this from have has not but can may into onto its their there when "
            "where which what who how why all any one two per out off than then them they you your will been".split())


def _stem(word: str) -> str:
    """Very light: scratch, scratches, scratched and scratching become one word."""
    for end in ("ing", "ed", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 4 and not word.endswith("ss"):
            return word[: -len(end)]
    return word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 2 and w not in _STOP]


def _pieces(source: str, title: str, text: str) -> list[dict]:
    """Cut long text at paragraph or sentence ends, so an answer stays short."""
    out, current = [], ""
    for part in re.split(r"(?<=\n)\s*\n|(?<=[.!?])\s+", text.strip()):
        if current and len(current) + len(part) > MAX_CHARS:
            out.append(current)
            current = ""
        current = f"{current} {part}".strip()
        while len(current) > MAX_CHARS:
            out.append(current[:MAX_CHARS])
            current = current[MAX_CHARS:]
    if current:
        out.append(current)
    return [{"source": source, "section": title, "text": t} for t in out]


def _read(path: Path, name: str) -> list[dict]:
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError('Reading PDF manuals needs one more package: pip install pypdf') from None
        try:
            pages = [p.extract_text() or "" for p in PdfReader(path).pages]
        except Exception as e:  # pypdf raises many different errors on damaged files
            raise ValueError(f"Cannot read {name}: {e}") from None
        return [x for i, t in enumerate(pages, 1) for x in _pieces(name, f"page {i}", t)]
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".txt":
        return _pieces(name, "", text)
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    parts = re.split(r"^#{1,6}\s+(.+)$", text, flags=re.M)
    out = _pieces(name, "", parts[0])
    for title, body in zip(parts[1::2], parts[2::2], strict=True):
        out += _pieces(name, title.strip(), body)
    return out


def _load(path: str | Path) -> list[dict]:
    path = Path(path)
    if path.is_file():
        files, root = [path], path.parent
    elif path.is_dir():
        files, root = sorted(p for p in path.rglob("*") if p.suffix.lower() in TYPES and p.is_file()), path
    else:
        raise FileNotFoundError(f"No such file or folder: {path}")
    if not files:
        raise ValueError(f"No .md, .txt or .pdf documents in {path}")
    return [d for f in files for d in _read(f, f.relative_to(root).as_posix())]


def _pick_files(docs: list[dict], terms: set[str]) -> tuple[list[dict], set[str]]:
    """Words that name a file pick the manual: "metal nut scratch" must never return a scratch in the wood manual.
    Returns the passages of those files, and the words that are left to search for."""
    named = {d["source"]: terms & set(_words(d["source"].rpartition(".")[0])) for d in docs}
    best = max((len(v) for v in named.values()), default=0)
    if not best or len(named) == 1:
        return docs, terms
    docs = [d for d in docs if len(named[d["source"]]) == best]
    return docs, (terms - set().union(*(named[d["source"]] for d in docs))) or terms


def load_sections(path: str | Path, product: str) -> list[dict]:
    """All passages of the manual for this product (of every manual if no file name matches the product)."""
    docs, _ = _pick_files(_load(path), set(_words(product)))
    titled = {d["source"] for d in docs if d["section"]}
    return [d for d in docs if d["section"] or d["source"] not in titled]  # skip text before the first heading


def search_documents(path: str | Path, query: str, top: int = 2) -> list[dict]:
    """Best matching passages, or an empty list when nothing in the documents matches."""
    docs, terms = _pick_files(_load(path), set(_words(query)))
    counts = [Counter(_words(d["section"]) * 3 + _words(d["text"])) for d in docs]  # headings count more
    lengths = [sum(c.values()) for c in counts]
    average = sum(lengths) / max(len(lengths), 1) or 1
    scores = [0.0] * len(docs)
    for term in terms:
        having = sum(term in c for c in counts)
        idf = math.log(1 + (len(docs) - having + 0.5) / (having + 0.5))
        for i, c in enumerate(counts):
            if c[term]:
                scores[i] += idf * c[term] * 2.5 / (c[term] + 1.5 * (0.25 + 0.75 * lengths[i] / average))
    order = sorted(range(len(docs)), key=lambda i: -scores[i])
    return [docs[i] for i in order[:top] if scores[i] > 0]
