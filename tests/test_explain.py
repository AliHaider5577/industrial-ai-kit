"""API key mode, tested against a small fake server. No key, no internet, no cost."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from test_kit import CFG, part

from industrial_kit import cli, kit
from industrial_kit.explain import explain, usage
from kitcore import llm
from kitcore.llm import AIClient, AIError

KEY = "secret-key-123"
ANSWER = {"seen": "A red patch.", "sure": "high", "section": 2, "second": 0}
SHAPES = {
    "gemini": lambda t: {"candidates": [{"content": {"parts": [{"text": t}]}}],
                         "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 40,
                                           "thoughtsTokenCount": 10}},
    "openai": lambda t: {"output": [{"type": "reasoning"}, {"type": "message",
                                                             "content": [{"type": "output_text", "text": t}]}],
                         "usage": {"input_tokens": 500, "output_tokens": 50}},
    "claude": lambda t: {"content": [{"type": "thinking"}, {"type": "text", "text": t}],
                         "usage": {"input_tokens": 500, "output_tokens": 50}},
    "local": lambda t: {"choices": [{"message": {"content": t}}],
                        "usage": {"prompt_tokens": 500, "completion_tokens": 50}},
}


@pytest.fixture
def server(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            srv.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})
            status, out = srv.replies.pop(0) if srv.replies else (200, srv.default)
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/elsewhere")
            self.end_headers()
            self.wfile.write(json.dumps(out).encode())

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.calls, srv.replies, srv.default = [], [], SHAPES["gemini"](json.dumps(ANSWER))
    url = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(llm, "PROVIDERS", {k: llm.Provider(p.key, p.model or "m", url)
                                           for k, p in llm.PROVIDERS.items()})
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, KEY)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    root = tmp_path_factory.mktemp("shop3")
    for i in range(8):
        part(root / "good" / f"{i}.png", i)
    for i in range(3):
        part(root / "new" / f"bad{i}.png", 50 + i, defect=True)
    part(root / "new" / "ok.png", 60)
    (root / "manuals").mkdir()
    (root / "manuals" / "disc_line.md").write_text("intro\n## Overview\nAbout.\n## Stain\nCause: oil leak.\n")
    (root / "manuals" / "wood_line.md").write_text("## Stain\nCause: wet storage.\n")
    kit.setup_product("disc", root / "good", root / "home", CFG)
    kit.inspect("disc", root / "new", root / "home", root / "out")
    return root


@pytest.fixture
def ev(base):
    return kit.worst_evidence(kit.load_result(base / "out"), 3, base / "home")


@pytest.mark.parametrize("provider", list(SHAPES))
def test_every_provider(server, base, ev, tmp_path, provider):
    server.default = SHAPES[provider](json.dumps(ANSWER))
    r = explain("disc", ev[:1], AIClient(provider), base / "manuals", tmp_path)
    p = r["parts"][0]
    assert p["seen"] == "A red patch."
    assert p["manual"] == {"source": "disc_line.md", "section": "Stain", "text": "Cause: oil leak."}  # word for word
    assert (r["used"]["input_tokens"], r["used"]["output_tokens"]) == (500, 50)
    sent = json.dumps(server.calls[0]["body"])
    assert "/9j/" in sent and "wood" not in sent  # the JPEG is there, the other product's manual is not
    assert KEY not in server.calls[0]["path"] and KEY not in sent
    assert (KEY in str(server.calls[0]["headers"])) == (provider != "local")


def test_second_run_is_free(server, base, ev, tmp_path):
    for _ in range(2):
        r = explain("disc", ev, AIClient("gemini"), base / "manuals", tmp_path)
    assert len(server.calls) == 3 and r["estimate"]["ai_calls"] == 0 and "used" not in r
    assert all(p["from_cache"] for p in r["parts"])
    assert usage(tmp_path)[0]["input_tokens"] == 1500


def test_nothing_is_sent_without_a_yes(server, base, ev, tmp_path):
    r = explain("disc", ev, AIClient("gemini"), None, tmp_path, confirm=lambda e: False)
    assert r["stopped"] and r["estimate"]["cost_at_most_usd"] > 0 and not server.calls


def test_token_limit_stops_the_run(server, base, ev, tmp_path):
    guess = explain("disc", ev[:1], AIClient("gemini"), None, tmp_path, confirm=lambda e: False)["estimate"]
    r = explain("disc", ev, AIClient("gemini"), None, tmp_path, max_tokens=guess["tokens_at_most"] + 100)
    assert len(server.calls) == 1 and "limit" in r["parts"][1]["note"]


def test_passed_photo_is_never_sent(server, base, tmp_path):
    ok = kit.evidence("disc", base / "new" / "ok.png", base / "home")
    r = explain("disc", [ok], AIClient("gemini"), None, tmp_path)
    assert not server.calls and "passed" in r["parts"][0]["note"]


def test_wrong_section_number_gives_no_cause(server, base, ev, tmp_path):
    server.default = SHAPES["gemini"](json.dumps(ANSWER | {"section": 99, "second": -1}))
    r = explain("disc", ev[:1], AIClient("gemini"), base / "manuals", tmp_path)
    assert r["parts"][0]["manual"] == "No matching section in the manuals."


def test_second_possible_section(server, base, ev, tmp_path):
    server.default = SHAPES["gemini"](json.dumps(ANSWER | {"second": 1}))
    p = explain("disc", ev[:1], AIClient("gemini"), base / "manuals", tmp_path)["parts"][0]
    assert (p["manual"]["section"], p["also_possible"]["section"]) == ("Stain", "Overview")


def test_unusable_answer_is_still_counted(server, base, ev, tmp_path):
    server.replies = [(200, SHAPES["gemini"]("sorry"))]
    r = explain("disc", ev[:2], AIClient("gemini"), None, tmp_path)
    assert "usable" in r["parts"][0]["note"] and "seen" in r["parts"][1] and r["used"]["input_tokens"] == 1000


def test_long_manual_is_searched_not_sent(server, base, ev, tmp_path):
    many = "".join(f"## Topic {i}\nNothing here.\n" for i in range(80)) + "## Red patch\nCause: paint.\n"
    (tmp_path / "long.md").write_text(many)
    server.default = SHAPES["gemini"](json.dumps({"seen": "x", "sure": "low", "words": "red patch"}))
    r = explain("disc", ev[:1], AIClient("gemini"), tmp_path / "long.md", tmp_path)
    assert r["parts"][0]["manual"]["text"] == "Cause: paint."
    assert "Topic 5" not in json.dumps(server.calls[0]["body"])


def test_errors_hide_the_key_and_stop(server, base, ev, tmp_path):
    server.replies = [(400, {"error": {"message": f"bad key {KEY}"}})]
    r = explain("disc", ev, AIClient("gemini"), None, tmp_path)
    assert "[key]" in r["stopped"] and KEY not in json.dumps(r) and len(server.calls) == 1
    assert KEY not in repr(AIClient("gemini"))


def test_busy_server_is_tried_again(server, base, ev, tmp_path):
    server.replies = [(429, {}), (503, {})]
    assert "used" in explain("disc", ev[:1], AIClient("gemini", pause=0), None, tmp_path)


def test_redirect_never_carries_the_key(server, base, ev, tmp_path):
    server.replies = [(302, {})]
    assert "302" in explain("disc", ev[:1], AIClient("claude"), None, tmp_path)["stopped"]
    assert len(server.calls) == 1


def test_keys(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "from-shell")
    monkeypatch.setenv("PATH_X", "1")
    with pytest.raises(AIError, match="OPENAI_API_KEY"):
        AIClient("openai")
    (tmp_path / ".env").write_text("# note\nOPENAI_API_KEY='abc'\nGEMINI_API_KEY=other\nPATH_X=2\n")
    llm.load_env(tmp_path / ".env")
    assert AIClient("openai")._key == "abc" and AIClient("gemini")._key == "from-shell"
    import os
    assert os.environ["PATH_X"] == "1"
    os.environ.pop("OPENAI_API_KEY")
    with pytest.raises(AIError, match="only works with"):
        AIClient("gemini", base_url="http://evil.example")


def test_command_line(server, base, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = ["explain", "disc", str(base / "out"), "--provider", "gemini", "--home", str(base / "home"), "--parts", "1"]
    assert cli.main([*args, "--json"]) == 3  # an assistant gets the estimate first, nothing is sent
    assert json.loads(capsys.readouterr().out)["stopped"] and not server.calls
    assert cli.main([*args, "--estimate"]) == 0 and not server.calls
    assert cli.main([*args, "--yes", "--manuals", str(base / "manuals")]) == 0
    out = capsys.readouterr().out
    assert "Cause: oil leak." in out and "$" in out
    assert cli.main(["usage", "--home", str(base / "home")]) == 0
    assert "gemini-3.1-flash-lite: 1 runs" in capsys.readouterr().out


def test_report_from_an_older_version(base):
    old = {k: v for k, v in kit.load_result(base / "out").items() if k != "photos_folder"}
    with pytest.raises(ValueError, match="older version"):
        kit.worst_evidence(old, 1, base / "home")


def test_one_step_for_assistants(base, capsys):
    assert cli.main(["inspect", "disc", str(base / "new"), "--home", str(base / "home"), "--json",
                     "--explain", "1", "--manuals", str(base / "manuals")]) == 0
    r = json.loads(capsys.readouterr().out)
    assert len(r["evidence"]) == 1 and [s["section"] for s in r["manual"]] == ["Overview", "Stain"]
