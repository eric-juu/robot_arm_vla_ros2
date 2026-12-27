"""
Google's Antigravity CLI (`agy`) as the agent's model, signed in with a Google account instead of an API key: the
Antigravity counterpart of claude_code.py and codex.py.

Each task runs one headless session in an empty folder of its own, which holds only its settings (`.agents/`):

    agy -p TASK --agent k1 --model gemini-4-neon-high --output-format stream-json --no-server --settings {...}

Checked with agy 1.6.4:
- The custom agent `k1` leaves out Antigravity's own prompt and tools (`excludeDefaultComponents`); its prompt is AGENTS.md.
- A picture from an MCP tool doesn't reach the model: agy saves it to a file and names the file. So the agent keeps one
  tool of its own, `read_file`, to look at it. That is one more model call for each picture than other agents need.
- `antigravity_gate.py` decides every tool call: the k1 tools and this session's own pictures, nothing else. Permission rules
  alone don't do: some files outside the folder could be read, and a call that needs a person's yes ends the session.
- Nothing is written to this person's Antigravity settings, and bought AI credits are never used (`useG1Credits`).
- agy reports tokens, not cost, and has no spending limit. The cost is worked out from pricing.yaml after every model call,
  and the session is ended once it passes `max_budget_usd`.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

from k1_agent.claude_code import ClaudeCodeRunner, end_session, system_rules
from k1_agent.providers.base import Usage

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "antigravity_gate.py")
PICTURE_NOTE = ("\nPictures: when a k1 tool returns a camera picture, you get the name of a file instead (\"Resource offloaded to "
                "file://...\"). Open it with read_file to see it. You can open nothing else with read_file.")
KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTIGRAVITY_API_KEY")


class AntigravityError(Exception):
    pass


def find_agy(command: str = "agy") -> str:
    path = shutil.which(command)
    if not path:
        raise AntigravityError(f"Antigravity's CLI ({command!r}) is not installed or not on PATH. Install it from "
                               "https://antigravity.google/download, then run `agy login`")
    return path


def login_status(command: str = "agy") -> dict:
    """{"loggedIn": bool}: only a signed-in account has a quota to show."""
    try:
        out = subprocess.run([find_agy(command), "usage"], capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AntigravityError(f"could not read the Antigravity login status: {e}") from e
    return {"loggedIn": out.returncode == 0 and "Remaining" in out.stdout}


class AntigravityRunner(ClaudeCodeRunner):
    """Runs tasks through the Antigravity CLI. Same arguments as ClaudeCodeRunner, plus `pricing` for the cost."""

    name = "antigravity"
    label = "Antigravity"

    def __init__(self, *args, command: str = "agy", pricing=None, **kwargs):
        super().__init__(*args, command=command, **kwargs)
        self.pricing = pricing
        self.workdir: str | None = None
        if self.max_budget_usd and (pricing is None or pricing.row(self.model) is None):
            raise AntigravityError(f"{self.model or 'the default model'} has no price in pricing.yaml, so its spending limit "
                                   "can't be kept")

    def working_dir(self) -> str:
        return self.workdir

    def slug(self) -> str | None:
        """agy's name for the model: the effort is part of it (gemini-4-neon + high -> gemini-4-neon-high)."""
        return f"{self.model}-{self.effort}" if self.model and self.effort else self.model

    def write_agent(self):
        """The session's own agent, MCP server and gate, in the folder it runs in."""
        from k1_agent.tools import ArmToolbox

        folder = os.path.join(self.workdir, ".agents")
        os.makedirs(os.path.join(folder, "agents"))
        with open(os.path.join(folder, "agents", "k1.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: k1\ndescription: Controls the K1 arm with the k1 tools.\nexcludeDefaultComponents: true\n"
                    f"tools:\n  - read_file\nmainAgent: true\nsubagent: false\n---\n\n{system_rules()}{PICTURE_NOTE}\n")
        server = json.loads(self.mcp_config())["mcpServers"]["k1"]
        if self.config_path:        # the server starts in this folder
            server["args"][server["args"].index("--config") + 1] = os.path.abspath(self.config_path)
        server.update(env={"K1_WEB_TOKEN": self.client.token}, timeoutSeconds=max(int(self.timeout), 60),
                      tools={name: {"eager": True, "background": "off"} for name in ArmToolbox.all_tools()})
        hook = {"type": "command", "command": f"{shlex.quote(sys.executable)} -I {shlex.quote(GATE)}", "timeout": 30}
        for name, content in (("mcp_config.json", {"mcpServers": {"k1": server}}),
                              ("hooks.json", {"k1-gate": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}})):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                json.dump(content, f)

    def settings(self) -> str:
        return json.dumps({"trustedWorkspaces": [self.workdir], "useG1Credits": False, "toolPermission": "request-review",
                           "permissions": {"allow": ["mcp(k1/*)"], "deny": ["command(*)", "write_file(*)", "read_url(*)",
                                                                            "execute_url(*)"]}})

    def command_line(self, task: str, mode: str = "tools") -> list[str]:
        prompt = f"Task for the K1 arm: {task}"
        if mode == "code":
            prompt += ("\n\nWork in short, planned sequences: say your plan in a note first, then carry it out, "
                       "checking the frame each motion tool returns.")
        launcher = list(self.command) if isinstance(self.command, (list, tuple)) else [find_agy(self.command)]
        cmd = launcher + ["-p", prompt, "--agent", "k1", "--output-format", "stream-json", "--no-server",
                          "--disable-slash-commands", "--settings", self.settings()]
        return cmd + (["--model", self.slug()] if self.model else [])

    def environment(self) -> dict:
        env = dict(os.environ)
        env.pop("K1_WEB_AGENT_TOKEN", None)
        if not self.use_api_key:        # use the signed-in account's quota, not a key that happens to be set
            for key in KEYS:
                env.pop(key, None)
        return env

    def count(self, usage: dict):
        """Add one model call's tokens and its cost; end the session once it is past its limit."""
        call = Usage(input=usage.get("input_tokens") or 0, output=usage.get("output_tokens") or 0,       # output has the thinking in it
                     cache_read=usage.get("cache_read_tokens") or 0, reasoning=usage.get("thinking_tokens") or 0)
        self.usage = call if self.usage is None else self.usage + call
        self.turns += 1
        cost = self.pricing.cost(self.model, call) if self.pricing else None
        if cost is not None:
            self.cost_usd = (self.cost_usd or 0.0) + cost
        if self.max_budget_usd and (self.cost_usd or 0.0) >= self.max_budget_usd and self.outcome is None:
            self.over_budget = True
            end_session(self.proc)

    def handle_event(self, event: dict) -> str | None:
        """Trace and narrate one stream-json event. Returns the final text when the session ends."""
        kind = event.get("event")
        if kind == "init":
            self.trace.log("antigravity_init", model=(event.get("init") or {}).get("model"))
        elif kind == "step_update":
            step = event.get("step_update") or {}
            state, info = step.get("state"), step.get("tool_info") or {}
            if step.get("step_type") == "tool" and state != "ACTIVE":
                name = step.get("tool_name") or info.get("name") or ""
                if name.startswith("mcp_k1_"):
                    if state == "DONE" or name != "mcp_k1_done":
                        self.tool_call(name.removeprefix("mcp_k1_"), info.get("parameters"))
                else:       # opening a picture, or a refused try at something else: keep a record of it
                    self.trace.log("antigravity_tool", name=name, arguments=info.get("parameters"), error=info.get("error"))
            elif step.get("step_type") == "agent_response":
                self.said += step.get("text_delta") or ""
                if state != "ACTIVE":
                    if self.said.strip():
                        self.trace.log("llm", text=self.said)
                        self.note(self.said.strip())
                    self.said = ""
            if state != "ACTIVE" and step.get("usage"):
                self.count(step["usage"])
        elif kind == "result":
            result = event.get("result") or {}
            self.trace.log("antigravity_result", status=result.get("status"), error=result.get("error"), cost_usd=self.cost_usd,
                           turns=self.turns, usage=self.usage.as_dict() if self.usage else None)
            if result.get("status") != "SUCCESS":
                self.error = str(result.get("error") or result.get("status") or "error")[:500]
                return None
            return result.get("response") or ""
        return None

    def run(self, task: str, mode: str = "tools"):
        self.said, self.usage, self.cost_usd, self.turns, self.over_budget = "", None, None, 0, False
        with tempfile.TemporaryDirectory(prefix="k1-agy-") as workdir:
            self.workdir = os.path.realpath(workdir)
            self.write_agent()
            return super().run(task, mode)
