from __future__ import annotations

import json


def compact_json(data) -> str:
    """JSON without spaces or line breaks. An AI assistant reads this, so every character costs tokens."""
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)
