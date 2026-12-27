import json
import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from websockets.sync.client import connect

from k1_agent.claude_code import ClaudeCodeRunner
from k1_agent.client import K1Client
from k1_agent import antigravity_gate
from k1_agent.antigravity import AntigravityError, AntigravityRunner
from k1_agent.codex import CodexRunner
from k1_agent.pricing import Pricing
from k1_agent.primitives import Primitives
from k1_agent.providers.base import Provider, Reply, ToolCall
from k1_agent.runner import AgentRunner
from k1_agent.service import AgentService
from k1_agent.skills import SkillLibrary
from k1_agent.tools import ArmToolbox
from k1_agent.trace import Trace
from conftest import motors_on


class ScriptedProvider(Provider):
    name = "fake"

    def __init__(self, replies):
        super().__init__("scripted")
        self.replies = list(replies)

    def chat(self, system, messages, tools, max_tokens=4096):
        return self.replies.pop(0)


class Page:
    """A human's browser tab, over a raw WebSocket."""

    def __init__(self, live_server):
        self.ws = connect(live_server["url"].replace("http", "ws") + "/ws",
                          additional_headers={"Authorization": f"Bearer {live_server['token']}"}).__enter__()
        self.ws.send(json.dumps({"type": "hello", "role": "human"}))

    def send(self, msg):
        self.ws.send(json.dumps(msg))

    def receive(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = json.loads(self.ws.recv(timeout=deadline - time.monotonic()))
            if predicate(msg):
                return msg
        raise AssertionError("message never arrived")

    def agent_state(self, state):
        return self.receive(lambda m: m["type"] == "state" and (m.get("agent") or {}).get("state") == state)


def test_prompt_from_the_page_runs_a_task_and_asks_questions(live_server, tmp_path):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        motors_on(live_server, k1)
        provider = ScriptedProvider([
            Reply("", [ToolCall("1", "ask_operator", {"question": "Where is the cup?"})]),
            Reply("", [ToolCall("2", "move_joint_delta", {"joint": "shoulder_pan", "delta": 0.1})]),
            Reply("Done.", [ToolCall("3", "done", {"success": True, "summary": "turned toward the cup"})]),
        ])
        results = []

        def run_task(text, mode, operator):
            trace = Trace(live_server["runs"], text)
            prims = Primitives(k1, trace, allow_motion=True)
            toolbox = ArmToolbox(prims, SkillLibrary(str(tmp_path / "skills")), operator)
            runner = AgentRunner(provider, toolbox, trace, operator)
            result = runner.run_tools(text)
            results.append((text, mode, result, operator.confirm("Save a skill draft?")))
            return result

        service = AgentService(k1, run_task, {"provider": "fake", "model": "scripted", "allow_motion": True})
        thread = threading.Thread(target=service.serve_forever, kwargs={"max_tasks": 1}, daemon=True)
        thread.start()

        status = page.agent_state("idle")["agent"]
        assert status == {"state": "idle", "task": "", "provider": "fake", "model": "scripted", "allow_motion": True}
        page.send({"type": "agent_prompt", "text": "turn to the cup", "mode": "tools", "id": "prompt"})
        assert page.receive(lambda m: m.get("id") == "prompt")["type"] == "ack"

        question = page.receive(lambda m: m["type"] == "agent_question")
        assert question["text"] == "Where is the cup?" and question["kind"] == "ask"
        page.send({"type": "agent_answer", "qid": question["qid"], "text": "on the left"})

        confirm = page.receive(lambda m: m["type"] == "agent_question")
        assert confirm["kind"] == "confirm"
        page.send({"type": "agent_answer", "qid": confirm["qid"], "text": "no"})

        thread.join(timeout=10)
        assert not thread.is_alive()
        text, mode, result, saved = results[0]
        assert (text, mode, result.success, saved) == ("turn to the cup", "tools", True, False)
        assert page.agent_state("idle")["agent"]["task"] == ""
    page.ws.close()


def test_stop_before_a_task_does_not_cancel_the_next_one(live_server):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        page.send({"type": "stop"})
        page.receive(lambda m: m["type"] == "event")
        time.sleep(0.2)
        assert k1.stopped
        seen = []
        service = AgentService(k1, lambda text, mode, op: seen.append(k1.stopped), {"provider": "fake"})
        thread = threading.Thread(target=service.serve_forever, kwargs={"max_tasks": 1}, daemon=True)
        thread.start()
        page.agent_state("idle")
        page.send({"type": "agent_prompt", "text": "wave"})
        thread.join(timeout=10)
        assert seen == [False]
    page.ws.close()


def test_the_page_picks_the_model(live_server):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        seen = []

        def runner(label):
            def run_task(text, mode, operator):
                seen.append((label, text))
                time.sleep(0.3)         # long enough for the page to see the "running" status
            return run_task, {"provider": label.split(":")[0], "model": label.split(":")[1], "allow_motion": False}

        choices = {label: runner(label) for label in ("claude-code:claude-opus-5-5", "openai:gpt-6-astra")}
        service = AgentService(k1, *choices["claude-code:claude-opus-5-5"], choices=choices)
        thread = threading.Thread(target=service.serve_forever, kwargs={"max_tasks": 2}, daemon=True)
        thread.start()

        status = page.agent_state("idle")["agent"]
        assert status["models"] == ["claude-code:claude-opus-5-5", "openai:gpt-6-astra"]
        assert (status["provider"], status["model"]) == ("claude-code", "claude-opus-5-5")
        page.send({"type": "agent_prompt", "text": "wave", "model": "openai:gpt-9", "id": "bad"})
        assert "must be one of" in page.receive(lambda m: m.get("id") == "bad")["message"]

        page.send({"type": "agent_prompt", "text": "wave", "model": "openai:gpt-6-astra"})
        running = page.agent_state("running")["agent"]
        assert (running["provider"], running["model"]) == ("openai", "gpt-6-astra")
        page.agent_state("idle")
        page.send({"type": "agent_prompt", "text": "nod"})     # no model: the default
        thread.join(timeout=10)
        assert seen == [("openai:gpt-6-astra", "wave"), ("claude-code:claude-opus-5-5", "nod")]
    page.ws.close()


FAKE_CLAUDE = textwrap.dedent("""
    import json, os, sys, time
    with open(os.environ["FAKE_CLAUDE_LOG"], "w") as f:
        json.dump({"argv": sys.argv[1:], "token": os.environ.get("K1_WEB_TOKEN"),
                   "api_key": os.environ.get("ANTHROPIC_API_KEY")}, f)
    if "sleep" in sys.argv[2]:
        time.sleep(60)
    events = [
        {"type": "system", "subtype": "init", "model": "claude-test", "tools": ["mcp__k1__observe"]},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Looking first."},
            {"type": "tool_use", "id": "t1", "name": "mcp__k1__observe", "input": {}}]}},
    ]
    if "forget" not in sys.argv[2]:
        events.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2",
                       "name": "mcp__k1__done", "input": {"success": True, "summary": "turned the base left"}}]}})
    events.append({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": 0,
                   "result": "The base is turned."})
    for event in events:
        print(json.dumps(event), flush=True)
""")


def make_claude_runner(live_server, tmp_path, k1, monkeypatch):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE)
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude_args.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-passed")
    return ClaudeCodeRunner(k1, Trace(live_server["runs"], "cc"), live_server["url"], None,
                            ["--allow-motion", "--max-steps", "5"], model="sonnet",
                            command=[sys.executable, str(script)])


def test_claude_code_runner(live_server, tmp_path, monkeypatch):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_claude_runner(live_server, tmp_path, k1, monkeypatch)
        result = runner.run("turn the base left")
        assert (result.success, result.reason, result.summary) == (True, "done", "turned the base left")

        seen = json.loads((tmp_path / "claude_args.json").read_text())
        argv = seen["argv"]
        assert seen["token"] == live_server["token"] and seen["api_key"] is None
        assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--allowedTools") + 1] == "mcp__k1"
        assert argv[argv.index("--model") + 1] == "sonnet"
        server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["k1"]
        assert server["args"][-4:] == ["--web-operator", "--allow-motion", "--max-steps", "5"]
        rules = argv[argv.index("--append-system-prompt") + 1]
        assert "done(success, summary)" in rules and "only the k1 tools" in rules

        notes = [page.receive(lambda m: m["type"] == "agent_note")["text"] for _ in range(3)]
        assert notes[:2] == ["Looking first.", "-> observe({})"] and notes[2].startswith("SUCCESS")
        kinds = [json.loads(line)["kind"] for line in open(runner.trace.path)]
        assert {"task", "claude_code_init", "llm", "tool_call", "claude_code_result", "outcome"} <= set(kinds)
    page.ws.close()


def test_claude_code_runner_ends_on_stop(live_server, tmp_path, monkeypatch):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_claude_runner(live_server, tmp_path, k1, monkeypatch)
        threading.Timer(1.0, lambda: page.send({"type": "stop"})).start()
        start = time.monotonic()
        result = runner.run("sleep forever")
        assert result.reason == "stopped" and time.monotonic() - start < 10
    page.ws.close()


def test_claude_code_session_error_is_not_a_result(tmp_path):
    runner = ClaudeCodeRunner(None, Trace(str(tmp_path), "cc"), "http://x")
    refused = {"type": "result", "subtype": "success", "is_error": True, "total_cost_usd": 0,
               "result": "Fable 5.1 requires usage credits."}
    assert runner.handle_event(refused) is None and "usage credits" in runner.error
    out_of_turns = {"type": "result", "subtype": "error_max_turns", "is_error": True, "result": "gave up"}
    assert runner.handle_event(out_of_turns) == "gave up"       # the model ran out of turns: its own failure


def test_claude_code_session_without_done_fails(live_server, tmp_path, monkeypatch):
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_claude_runner(live_server, tmp_path, k1, monkeypatch)
        result = runner.run("forget to call done")
        assert (result.success, result.reason) == (False, "no_done") and "The base is turned." in result.summary


FAKE_CODEX = textwrap.dedent("""
    import json, os, sys, time
    with open(os.environ["FAKE_CODEX_LOG"], "w") as f:
        json.dump({"argv": sys.argv[1:], "token": os.environ.get("K1_WEB_TOKEN"),
                   "api_key": os.environ.get("OPENAI_API_KEY")}, f)
    if "sleep" in sys.argv[-1]:
        time.sleep(60)
    item = {"id": "i1", "type": "mcp_tool_call", "server": "k1", "tool": "observe", "arguments": {}}
    events = [
        {"type": "thread.started", "thread_id": "th1"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Looking first."}},
        {"type": "item.started", "item": dict(item, status="in_progress")},
        {"type": "item.completed", "item": dict(item, status="completed")},
        {"type": "item.completed", "item": {"id": "i2", "type": "file_change", "status": "failed"}},
        {"type": "item.started", "item": {"id": "i3", "type": "mcp_tool_call", "server": "k1", "tool": "done",
                                          "arguments": {"success": True, "summary": "turned the base left"}}},
        {"type": "item.completed", "item": {"id": "i4", "type": "agent_message", "text": "The base is turned."}},
        {"type": "turn.completed", "usage": {"input_tokens": 3000, "cached_input_tokens": 1000, "output_tokens": 100,
                                             "reasoning_output_tokens": 20}},
    ]
    for event in events:
        print(json.dumps(event), flush=True)
""")


def make_codex_runner(live_server, tmp_path, k1, monkeypatch):
    script = tmp_path / "fake_codex.py"
    script.write_text(FAKE_CODEX)
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "codex_args.json"))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-be-passed")
    pricing = Pricing({"gpt-test": {"input": 10.0, "output": 50.0, "cache_read": 1.0, "cache_write": 0.0}})
    return CodexRunner(k1, Trace(live_server["runs"], "codex"), live_server["url"], None,
                       ["--allow-motion", "--max-steps", "5"], model="gpt-test",
                       command=[sys.executable, str(script)], pricing=pricing, effort="low")


def test_codex_runner(live_server, tmp_path, monkeypatch):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_codex_runner(live_server, tmp_path, k1, monkeypatch)
        result = runner.run("turn the base left")
        assert (result.success, result.reason, result.summary) == (True, "done", "turned the base left")
        # 2000 uncached + 1000 cached input, 100 output, at the test prices
        assert result.cost_usd == pytest.approx((2000 * 10 + 1000 * 1 + 100 * 50) / 1e6)

        seen = json.loads((tmp_path / "codex_args.json").read_text())
        argv = seen["argv"]
        assert seen["token"] == live_server["token"] and seen["api_key"] is None
        assert argv[:2] == ["exec", "--json"] and argv[argv.index("-m") + 1] == "gpt-test"
        assert argv[argv.index("-s") + 1] == "read-only" and 'approval_policy="never"' in argv
        assert {"shell_tool", "unified_exec", "multi_agent"} <= {argv[i + 1] for i, a in enumerate(argv)
                                                                 if a == "--disable"}
        overrides = dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-c")
        assert overrides["mcp_servers.k1.default_tools_approval_mode"] == '"approve"'
        assert overrides["model_reasoning_effort"] == '"low"'
        assert json.loads(overrides["mcp_servers.k1.args"])[-4:] == ["--web-operator", "--allow-motion",
                                                                    "--max-steps", "5"]
        assert "done(success, summary)" in argv[-1] and argv[-1].endswith("Task for the K1 arm: turn the base left")

        notes = [page.receive(lambda m: m["type"] == "agent_note")["text"] for _ in range(4)]
        assert notes[:3] == ["Looking first.", "-> observe({})", "The base is turned."]
        assert notes[3].startswith("SUCCESS")
        entries = [json.loads(line) for line in open(runner.trace.path)]
        assert {"task", "codex_init", "llm", "tool_call", "codex_item", "codex_result", "outcome"} <= {
            e["kind"] for e in entries}
        assert next(e for e in entries if e["kind"] == "codex_item")["item"]["type"] == "file_change"
    page.ws.close()


def test_codex_runner_ends_on_stop(live_server, tmp_path, monkeypatch):
    page = Page(live_server)
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_codex_runner(live_server, tmp_path, k1, monkeypatch)
        threading.Timer(1.0, lambda: page.send({"type": "stop"})).start()
        start = time.monotonic()
        result = runner.run("sleep forever")
        assert result.reason == "stopped" and time.monotonic() - start < 10
    page.ws.close()


FAKE_AGY = textwrap.dedent("""
    import json, os, sys, time
    folder = os.path.join(os.getcwd(), ".agents")
    read = lambda *path: open(os.path.join(folder, *path), encoding="utf-8").read()
    with open(os.environ["FAKE_AGY_LOG"], "w") as f:
        json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "key": os.environ.get("GEMINI_API_KEY"), "agent": read("agents", "k1.md"),
                   "servers": json.loads(read("mcp_config.json")), "hooks": json.loads(read("hooks.json"))}, f)
    def step(kind, state="DONE", **more):
        print(json.dumps({"event": "step_update", "step_update": {"state": state, "step_type": kind, **more}}), flush=True)
    usage = {"input_tokens": 2000, "cache_read_tokens": 1000, "output_tokens": 100, "thinking_tokens": 20}
    print(json.dumps({"event": "init", "init": {"model": "gemini-test-low"}}), flush=True)
    step("agent_response", "ACTIVE", text_delta="Looking ")
    step("agent_response", text_delta="first.", usage=usage)
    step("tool", "ACTIVE", tool_name="mcp_k1_observe", tool_info={"name": "mcp_k1_observe"})
    step("tool", tool_name="mcp_k1_observe", tool_info={"name": "mcp_k1_observe", "output": "..."})
    step("tool", tool_name="read_file", tool_info={"name": "read_file", "parameters": {"Path": "/x/media_0.jpg"}})
    step("agent_response", usage=usage)
    if "spend" in " ".join(sys.argv):
        time.sleep(60)
    step("tool", tool_name="mcp_k1_done", tool_info={"name": "mcp_k1_done", "parameters": {"success": True, "summary": "turned"}})
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "The base is turned."}}), flush=True)
""")


def make_agy_runner(live_server, tmp_path, k1, monkeypatch, **options):
    script = tmp_path / "fake_agy.py"
    script.write_text(FAKE_AGY)
    monkeypatch.setenv("FAKE_AGY_LOG", str(tmp_path / "agy.json"))
    monkeypatch.setenv("GEMINI_API_KEY", "should-not-be-passed")
    pricing = Pricing({"gemini-test": {"input": 10.0, "output": 50.0, "cache_read": 1.0, "cache_write": 0.0}})
    return AntigravityRunner(k1, Trace(live_server["runs"], "agy"), live_server["url"], None, ["--allow-motion", "--max-steps", "5"],
                             command=[sys.executable, str(script)], pricing=pricing, **{"model": "gemini-test", "effort": "low", **options})


def test_antigravity_runner(live_server, tmp_path, monkeypatch):
    with K1Client(live_server["url"], live_server["token"]) as k1:
        runner = make_agy_runner(live_server, tmp_path, k1, monkeypatch, max_budget_usd=1)
        result = runner.run("turn the base left")
        assert (result.success, result.reason, result.summary, result.llm_calls) == (True, "done", "turned", 2)
        assert result.cost_usd == pytest.approx(2 * (2000 * 10 + 1000 * 1 + 100 * 50) / 1e6)
        seen = json.loads((tmp_path / "agy.json").read_text())
        argv, server = seen["argv"], seen["servers"]["mcpServers"]["k1"]
        assert argv[argv.index("--model") + 1] == "gemini-test-low" and argv[argv.index("--agent") + 1] == "k1"
        assert "--dangerously-skip-permissions" not in argv and seen["key"] is None
        assert json.loads(argv[argv.index("--settings") + 1])["useG1Credits"] is False
        assert "excludeDefaultComponents: true" in seen["agent"] and "done(success, summary)" in seen["agent"]
        assert server["args"][-4:] == ["--web-operator", "--allow-motion", "--max-steps", "5"] and server["tools"]["done"]["eager"]
        assert seen["hooks"]["k1-gate"]["PreToolUse"][0]["matcher"] == "*"
        assert not os.path.exists(seen["cwd"])      # its folder, with the page's token in it, is gone
        entries = [json.loads(line) for line in open(runner.trace.path)]
        assert [e["text"] for e in entries if e["kind"] == "llm"] == ["Looking first."]
        assert [e["name"] for e in entries if e["kind"] == "tool_call"] == ["observe", "done"]
        assert [e["name"] for e in entries if e["kind"] == "antigravity_tool"] == ["read_file"]


def test_antigravity_ends_at_its_spending_limit(live_server, tmp_path, monkeypatch):
    with K1Client(live_server["url"], live_server["token"]) as k1:
        start = time.monotonic()
        result = make_agy_runner(live_server, tmp_path, k1, monkeypatch, max_budget_usd=0.05).run("spend a lot")
        assert (result.success, result.reason) == (False, "budget") and time.monotonic() - start < 20
        assert result.cost_usd == pytest.approx(0.052)
        with pytest.raises(AntigravityError, match="no price"):
            make_agy_runner(live_server, tmp_path, k1, monkeypatch, model="unknown", max_budget_usd=1)


def test_antigravity_gate(tmp_path):
    own, other = tmp_path / "brain" / "a", tmp_path / "brain" / "b"
    pictures = own / ".system_generated" / "steps"
    (pictures / "2").mkdir(parents=True)
    (pictures / "2" / "media_1.jpg").symlink_to(tmp_path / "secret.jpg")

    def allowed(name, **args):
        event = {"toolCall": {"name": name, "args": args}, "artifactDirectoryPath": str(own)}
        out = subprocess.run([sys.executable, "-I", antigravity_gate.__file__], input=json.dumps(event), capture_output=True, text=True)
        return out.returncode == 0 and json.loads(out.stdout)["decision"] == "auto_approve"

    assert allowed("mcp_k1_observe") and allowed("read_file", Path=str(pictures / "2" / "media_0.jpg"))
    assert allowed("read_file", Path=f"file://{pictures}/2/media_0.jpg")
    for path in (other / ".system_generated" / "steps" / "2" / "media_0.jpg", pictures / ".." / "logs" / "transcript.jsonl",
                 pictures / "2" / "media_1.jpg", pictures / "2" / "output.txt", "/etc/passwd", "relative.jpg", ""):
        assert not allowed("read_file", Path=str(path)), path
    assert not any(allowed(name) for name in ("run_command", "write_file", "mcp_other_tool", "call_mcp_tool", "manage_task", ""))
    broken = subprocess.run([sys.executable, "-I", antigravity_gate.__file__], input="not json", capture_output=True, text=True)
    assert broken.returncode == 0 and json.loads(broken.stdout)["decision"] == "deny"
