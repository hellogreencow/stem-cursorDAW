"""Helpers for driving the real bridge_impl.lua under a mock Ardour.

The bridge is Lua that talks to Ardour's C++ bindings. We cannot run Ardour
here, but we CAN run the Lua: tests/lua/mock_ardour.lua provides the binding
shapes (verified against Ardour 8.12 and 9.8 source — see BRIDGE_AUDIT.md) and
this module executes bridge_impl.lua against it, one dispatch tick per call.

That matters because the three bugs the audit found were all behavioural and
all invisible to a source grep: an unbalanced undo command, a tempo read that
returned the wrong number, and an error payload that did not parse.

If no Lua interpreter is installed the behavioural tests skip (and say so);
each of them is paired with a source-level invariant test that always runs.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
# STEM_BRIDGE_IMPL_UNDER_TEST points the behavioural tests at another copy of
# the bridge (e.g. the pre-fix file) to show which tests fail against it.
BRIDGE_IMPL = Path(os.environ.get("STEM_BRIDGE_IMPL_UNDER_TEST")
                   or (REPO_ROOT / "stem" / "bridge" / "bridge_impl.lua"))
MOCK_ARDOUR = TESTS_DIR / "lua" / "mock_ardour.lua"
RUN_CALL = TESTS_DIR / "lua" / "run_call.lua"
RUN_SCRIPT = TESTS_DIR / "lua" / "run_script.lua"

# A real (tiny) file for import_audio tests. The bridge now checks the file
# exists before asking Ardour to import it, as a missing file made live Ardour
# import nothing while the bridge answered ok/pending.
def _sample_wav():
    import tempfile
    path = Path(tempfile.gettempdir()) / "stem-test-sample.wav"
    if not path.exists():
        path.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
    return str(path)


SAMPLE_WAV = _sample_wav()


def lua_binary():
    for name in ("lua5.3", "lua5.4", "lua"):
        found = shutil.which(name)
        if found:
            return found
    return None


requires_lua = pytest.mark.skipif(
    lua_binary() is None,
    reason="no Lua interpreter on PATH (apt-get install lua5.3) — "
           "behavioural bridge tests need one; the paired source-invariant "
           "tests in this file still run",
)


def lua_syntax_check(path):
    """luac -p if available; returns (ok, message) or (None, why) if no luac."""
    for name in ("luac5.3", "luac5.4", "luac"):
        found = shutil.which(name)
        if found:
            proc = subprocess.run([found, "-p", str(path)],
                                  capture_output=True, text=True)
            return proc.returncode == 0, proc.stderr.strip()
    return None, "no luac on PATH"


class BridgeResult:
    """One dispatch tick: the raw response bytes, the parse, the call trace."""

    def __init__(self, raw, calls):
        self.raw = raw
        self.calls = calls

    @property
    def parsed(self):
        """json.loads of exactly the bytes the Python side would receive.

        Deliberately NOT tolerant: this is the assertion that the payload is
        valid JSON. The old encoder used string.format("%q"), which is Lua
        source quoting, and every error payload failed here.
        """
        return json.loads(self.raw)

    @property
    def result(self):
        return self.parsed.get("result")

    @property
    def error(self):
        """The dispatch-level error (a handler that threw)."""
        return self.parsed.get("error")

    @property
    def handler_error(self):
        """The error a handler returned as a value ({error = "..."})."""
        res = self.result
        return res.get("error") if isinstance(res, dict) else None


def call_bridge(tmp_path, method, args=None, **profile):
    """Run one bridge method under a mock-Ardour profile.

    profile keys map to the mock's environment switches:
        ardour="8"|"9", fork=True, no_editor=True, bpm=90,
        qpm_fails=True, tempo_at_ok=True, marker_fails=True, sample_rate=44100
    """
    lua = lua_binary()
    assert lua, "call_bridge used without Lua; guard the test with @requires_lua"

    home = Path(tmp_path) / "home"
    (home / ".stem").mkdir(parents=True, exist_ok=True)

    args_file = home / "args.json"
    args_file.write_text(json.dumps(args or {}))

    env = _mock_env(home, profile)

    proc = subprocess.run(
        [lua, str(RUN_CALL), str(MOCK_ARDOUR), str(BRIDGE_IMPL),
         method, str(args_file)],
        capture_output=True, text=True, env=env, cwd=str(REPO_ROOT), timeout=60,
    )
    assert proc.returncode == 0, (
        f"lua harness failed for {method}:\n"
        f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
    )

    resp_path = home / ".stem" / "response.json"
    assert resp_path.exists(), (
        f"bridge wrote no response for {method} "
        f"(stdout: {proc.stdout} stderr: {proc.stderr})"
    )
    raw = resp_path.read_text()
    calls_path = home / ".stem" / "calls.txt"
    calls = calls_path.read_text().splitlines() if calls_path.exists() else []
    return BridgeResult(raw, calls)


def _mock_env(home, profile):
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["STEM_MOCK_ARDOUR"] = str(profile.get("ardour", "9"))
    if profile.get("revision"):
        env["STEM_MOCK_REVISION"] = str(profile["revision"])
    if profile.get("fork"):
        env["STEM_MOCK_FORK"] = "1"
    if profile.get("no_editor"):
        env["STEM_MOCK_NO_EDITOR"] = "1"
    if profile.get("qpm_fails"):
        env["STEM_MOCK_QPM_FAILS"] = "1"
    if profile.get("tempo_at_ok"):
        env["STEM_MOCK_TEMPO_AT_OK"] = "1"
    if profile.get("marker_fails"):
        env["STEM_MOCK_MARKER_FAILS"] = "1"
    if profile.get("meter_changes"):
        env["STEM_MOCK_METER_CHANGES"] = str(profile["meter_changes"])
    if profile.get("save_fails"):
        env["STEM_MOCK_SAVE_FAILS"] = "1"
    if profile.get("save_no_file"):
        env["STEM_MOCK_SAVE_NO_FILE"] = "1"
    if profile.get("send_add_fails"):
        env["STEM_MOCK_SEND_ADD_FAILS"] = "1"
    if "bpm" in profile:
        env["STEM_MOCK_BPM"] = str(profile["bpm"])
    if "sample_rate" in profile:
        env["STEM_MOCK_SR"] = str(profile["sample_rate"])

    if profile.get("rt_queue"):
        env["STEM_MOCK_RT_QUEUE"] = "1"
    if profile.get("set_tempo_fails"):
        env["STEM_MOCK_SET_TEMPO_FAILS"] = "1"
    if profile.get("diff_apply_fails"):
        env["STEM_MOCK_DIFF_APPLY_FAILS"] = "1"
    if "add_fails_after" in profile:
        env["STEM_MOCK_ADD_FAILS_AFTER"] = str(profile["add_fails_after"])
    if profile.get("tempo_changes"):
        # [(beat, bpm), ...] after the first tempo
        env["STEM_MOCK_TEMPO_CHANGES"] = ",".join(f"{b}:{v}" for b, v in profile["tempo_changes"])
    if profile.get("lanes_follow_tempo"):
        env["STEM_MOCK_LANES_FOLLOW_TEMPO"] = "1"
    if profile.get("resize_wrong"):
        env["STEM_MOCK_RESIZE_WRONG"] = "1"
    if profile.get("move_wrong"):
        env["STEM_MOCK_MOVE_WRONG"] = "1"
    if profile.get("no_bounce"):
        env["STEM_MOCK_NO_BOUNCE"] = "1"
    if profile.get("bounce_fails"):
        env["STEM_MOCK_BOUNCE_FAILS"] = "1"
    if profile.get("bounce_short"):
        env["STEM_MOCK_BOUNCE_SHORT"] = "1"
    if profile.get("plugins"):
        env["STEM_MOCK_PLUGINS"] = ",".join(profile["plugins"])
    if profile.get("effects"):
        env["STEM_MOCK_EFFECTS"] = "1"
    if profile.get("force_strict_io"):
        env["STEM_MOCK_FORCE_STRICT_IO"] = "1"
    return env


def _lua_literal(value):
    """Python -> Lua table literal (None keys are dropped: absent == nil)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "[==[" + value + "]==]"
    if isinstance(value, dict):
        items = [f"[ {_lua_literal(k)} ]={_lua_literal(v)}"
                 for k, v in value.items() if v is not None]
        return "{" + ",".join(items) + "}"
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(_lua_literal(v) for v in value) + "}"
    raise TypeError(f"cannot express {value!r} in Lua")


class Step:
    """One step of a scripted session: .response (parsed or None), .state."""

    def __init__(self, record):
        self.kind = record["kind"]
        self.response = record["response"]
        self.state = record["state"]

    @property
    def result(self):
        return (self.response or {}).get("result")

    @property
    def error(self):
        return (self.response or {}).get("error")

    def track(self, name):
        for r in self.state["routes"]:
            if r["name"] == name:
                return r
        return None

    def notes(self, name):
        r = self.track(name)
        if not r or not r["regions"]:
            return []
        return r["regions"][0]["notes"]


def call(method, args=None):
    """A bridge request step. args go through json.dumps, so None becomes
    null; drop a key to send it absent."""
    return {"kind": "call", "method": method, "json": json.dumps(args or {})}


def user(fn, **args):
    """A user's own GUI edit (tests/lua/mock_ardour.lua USER.*)."""
    return {"kind": "user", "fn": fn, "args": args}


RELOAD = {"kind": "reload"}
FLUSH = {"kind": "flush"}


def run_script(tmp_path, steps, **profile):
    """Run a whole sequence in ONE Lua state; returns [Step, ...] and calls."""
    lua = lua_binary()
    assert lua, "run_script used without Lua; guard the test with @requires_lua"
    home = Path(tmp_path) / "home"
    (home / ".stem").mkdir(parents=True, exist_ok=True)
    steps_file = home / "steps.lua"
    steps_file.write_text("return " + _lua_literal(list(steps)) + "\n")
    env = _mock_env(home, profile)
    proc = subprocess.run(
        [lua, str(RUN_SCRIPT), str(MOCK_ARDOUR), str(BRIDGE_IMPL), str(steps_file)],
        capture_output=True, text=True, env=env, cwd=str(REPO_ROOT), timeout=60,
    )
    assert proc.returncode == 0, (
        f"lua script harness failed:\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    lines = (home / ".stem" / "script_out.jsonl").read_text().splitlines()
    out = [Step(json.loads(line)) for line in lines]
    calls_path = home / ".stem" / "calls.txt"
    calls = calls_path.read_text().splitlines() if calls_path.exists() else []
    return out, calls


def strip_lua_comments(text):
    """Remove Lua comments so an assertion greps CODE, not prose.

    bridge_impl.lua documents each fixed bug in a comment directly above the
    fix, so a naive `assert "begin_reversible_command" not in source` matches
    the explanation of the bug and fails on the corrected file. Stripping
    comments is what makes these invariants mean what they say.
    """
    out = []
    for line in text.splitlines():
        # long comments (--[[ ... ]]) are not used in this file; line comments are
        idx = line.find("--")
        if idx != -1:
            # don't cut inside a string literal
            before = line[:idx]
            if before.count('"') % 2 == 0 and before.count("'") % 2 == 0:
                line = before
        out.append(line)
    return "\n".join(out)


def handler_source(name, code_only=False):
    """The text of one `function handlers.<name>` block."""
    source = BRIDGE_IMPL.read_text()
    marker = f"function handlers.{name}"
    assert marker in source, f"no handler named {name} in bridge_impl.lua"
    after = source.split(marker, 1)[1]
    # up to the next top-level definition
    ends = [i for i in (after.find("\nfunction handlers."),
                        after.find("\nlocal function ")) if i != -1]
    block = after[:min(ends)] if ends else after
    return strip_lua_comments(block) if code_only else block


SERVE = TESTS_DIR / "lua" / "serve.lua"


def lua_ardour_bridge(tmp_path, **profile):
    """The real ArdourBridge over one long-lived mock Ardour (tests/lua/
    serve.lua): only the mailbox transport differs, so a tool's Python,
    ArdourBridge's result handling and bridge_impl.lua all run end to end,
    as they do against live Ardour. profile: the mock switches call_bridge
    takes, plus effects=True for the effect plugins Stem's mixing tools use.

        bridge = lua_ardour_bridge(tmp_path, effects=True)
        ctx = ToolContext(bridge=bridge)
        registry.execute("create_bus", {...}, ctx)
        bridge.state()   # the mock's session, as run_script reports it
        bridge.close()
    """
    from stem.bridge.ardour import ArdourBridge

    class LuaArdourBridge(ArdourBridge):
        def __init__(self):
            # not ArdourBridge.__init__: that creates the real ~/.stem
            self.rpc_timeout = 5.0
            self._action_seq = []

        def _call(self, method, args=None):
            return _transport(self, method, args)

        def state(self):
            return json.loads(_ask(self, "state"))

        def ardour_calls(self):
            return [c for c in _ask(self, "calls").split("|") if c]

        def restart_ardour(self):
            """Ardour quit and reopened on the saved session; this Python
            process (the agent daemon, the web UI) stayed up."""
            assert _ask(self, "restart") == "done"

        def close(self):
            _close(self)

    lua = lua_binary()
    assert lua, "lua_ardour_bridge used without Lua; guard the test with @requires_lua"
    b = LuaArdourBridge()
    home = Path(tmp_path) / "home"
    (home / ".stem").mkdir(parents=True, exist_ok=True)
    b._home = home
    env = _mock_env(home, profile)
    if profile.get("effects"):
        env["STEM_MOCK_EFFECTS"] = "1"
    b._proc = subprocess.Popen(
        [lua, str(SERVE), str(MOCK_ARDOUR), str(BRIDGE_IMPL)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env, cwd=str(REPO_ROOT))
    return b


def _ask(b, command):
    b._proc.stdin.write(command + "\n")
    b._proc.stdin.flush()
    line = b._proc.stdout.readline()
    assert line, f"mock Ardour exited: {b._proc.stderr.read()}"
    return line.rstrip("\n")


def _transport(b, method, args):
    import uuid
    req = b._home / ".stem" / "request.json"
    resp = b._home / ".stem" / "response.json"
    try:
        resp.unlink()
    except FileNotFoundError:
        pass
    req_id = uuid.uuid4().hex[:8]
    req.write_text(json.dumps({"id": req_id, "method": method, "args": args or {}}))
    answer = _ask(b, "tick")
    assert answer == "done", f"bridge tick crashed the mock: {answer}"
    data = json.loads(resp.read_text())
    assert data.get("id") == req_id, data
    if "error" in data:
        raise RuntimeError(f"ardour bridge: {data['error']}")
    return data.get("result", {})


def _close(b):
    try:
        b._proc.stdin.write("quit\n")
        b._proc.stdin.flush()
    except Exception:
        pass
    b._proc.wait(timeout=10)
