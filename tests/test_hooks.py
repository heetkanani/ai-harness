import json
import os
import subprocess
import sys
import time

import pytest

from ai_harness import hooks as hooks_module
from ai_harness.hooks import Hook, Hooks, HooksError, check_run, load_hooks

TOOLS = ["list_files", "read_file", "write_file", "run_command"]
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows behaviour")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """setup(before_tool=[...]) -> Hooks that remember what they logged and showed."""
    (tmp_path / "work").mkdir()
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")

    def load(**content):
        file = tmp_path / "hooks.json"
        file.write_text(json.dumps(content), encoding="utf-8")
        hooks = load_hooks(file, TOOLS)
        hooks.workspace = tmp_path / "work"
        hooks.logged, hooks.shown = [], []
        hooks.log = lambda event, **details: hooks.logged.append((event, details))
        hooks.show = hooks.shown.append
        return hooks

    return load


@pytest.fixture
def script(tmp_path):
    """script("print(1)") -> the start of a `run` list for that Python code."""

    def write(code):
        file = tmp_path / f"script{len(list(tmp_path.glob('script*.py')))}.py"
        file.write_text(code, encoding="utf-8")
        return [sys.executable, str(file)]

    return write


def test_no_file_means_no_hooks(tmp_path):
    hooks = load_hooks(tmp_path / "hooks.json", TOOLS)
    assert hooks.before_tool("run_command", "dir", {}) is None
    assert hooks.after_tool("run_command", "dir", {}, "x") == ""
    hooks.after_reply("hi")
    assert "No hooks" in hooks.describe()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "content, message",
    [
        ("{oops", "not valid JSON"),
        ("[]", "must contain an object"),
        ('{"before_tol": []}', "unknown event 'before_tol'"),
        ('{"before_tool": {"run": ["x"]}}', "must be a list of hooks"),
        ('{"before_tool": ["x"]}', "must be an object"),
        ('{"before_tool": [{"run": ["x"], "wen": "read_file"}]}', "Unknown key 'wen'"),
        ('{"before_tool": [{"when": "read_file"}]}', "'run' must be a list"),
        ('{"before_tool": [{"run": []}]}', "'run' must be a list"),
        ('{"before_tool": [{"run": "python x.py"}]}', "'run' must be a list"),
        ('{"before_tool": [{"run": ["python", 3]}]}', "'run' must be a list"),
        ('{"before_tool": [{"run": [" "]}]}', "start with a program"),
        ('{"before_tool": [{"run": ["{target}"]}]}', "program can't be"),
        ('{"before_tool": [{"run": ["scripts/check"]}]}', "full path"),
        ('{"before_tool": [{"run": ["./check"]}]}', "full path"),
        ('{"before_tool": [{"run": ["x", "a={file}"]}]}', "Unknown placeholder {file}"),
        ('{"before_tool": [{"run": ["x"], "when": 1}]}', "must be a text rule"),
        ('{"before_tool": [{"run": ["x"], "when": "raed_file: *"}]}', "No such tool"),
        ('{"before_tool": [{"run": ["x"], "when": "read_file:"}]}', "nothing after the colon"),
        ('{"after_reply": [{"run": ["x"], "when": "read_file"}]}', "can't be used here"),
        ('{"after_reply": [{"run": ["x", "{target}"]}]}', "no {target} here"),
        pytest.param('{"after_tool": [{"run": ["npm.CMD"]}]}', "batch file", marks=windows_only),
        pytest.param('{"after_tool": [{"run": ["C:/x/fix.bat. "]}]}', "batch file", marks=windows_only),
    ],
)
def test_broken_hooks_are_refused(tmp_path, content, message):
    (tmp_path / "hooks.json").write_text(content)
    with pytest.raises(HooksError, match=message):
        load_hooks(tmp_path / "hooks.json", TOOLS)


def test_unreadable_file_is_refused(tmp_path):
    (tmp_path / "hooks.json").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(HooksError, match="Can't read"):
        load_hooks(tmp_path / "hooks.json", TOOLS)


def test_file_saved_by_notepad_works_and_is_described(tmp_path):
    content = {"after_tool": [{"when": "write_file: *.py", "run": ["ruff", "{target}"]}]}
    (tmp_path / "hooks.json").write_text(json.dumps(content), encoding="utf-8-sig")
    text = load_hooks(tmp_path / "hooks.json", TOOLS).describe()
    assert "write_file: *.py -> ruff {target}" in text
    assert "(none)" in text


def test_before_tool_allows_or_blocks_with_a_reason(setup, script):
    check = script("import sys; print('Not here'); sys.exit('secret' in sys.argv[1])")
    hooks = setup(before_tool=[{"when": "write_file: *.txt", "run": [*check, "{target}"]}])
    assert hooks.before_tool("write_file", "a.txt", {}) is None
    assert "here" in hooks.before_tool("write_file", "secret.txt", {})
    assert len(hooks.logged) == 2
    assert hooks.before_tool("write_file", "secret.py", {}) is None
    assert hooks.before_tool("read_file", "secret.txt", {}) is None
    assert len(hooks.logged) == 2  # The last two didn't match, so nothing ran.

    event, details = hooks.logged[1]
    assert event == "hook"
    assert (details["moment"], details["tool"], details["exit_code"]) == ("before_tool", "write_file", 1)
    assert details["target"].endswith("secret.txt")
    assert "here" in details["output"]


def test_first_block_wins_and_silence_still_gives_a_reason(setup, script):
    hooks = setup(before_tool=[{"run": script("raise SystemExit(3)")}, {"run": script("print('second')")}])
    assert "without a reason" in hooks.before_tool("run_command", "dir", {})
    assert len(hooks.logged) == 1


def test_program_gets_all_details_in_the_workspace_without_the_api_key(setup, script, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "secret")
    save = script(
        "import json, os, sys\n"
        "facts = json.load(sys.stdin)\n"
        "print(json.dumps([facts, os.getcwd(), 'HARNESS_API_KEY' in os.environ]))"
    )
    hooks = setup(before_tool=[{"run": save}], after_tool=[{"run": save}], after_reply=[{"run": save}])
    work = str((tmp_path / "work").resolve())
    file = os.path.join(work, "notes", "é.txt")

    def last():
        facts, folder, has_key = json.loads(hooks.logged[-1][1]["output"])
        assert os.path.samefile(folder, work) and not has_key
        return facts

    tool = {"tool": "write_file", "target": file, "workspace": work, "arguments": {"content": "ü\n"}}
    hooks.before_tool("write_file", "notes/é.txt", {"content": "ü\n"})
    assert last() == {"event": "before_tool", **tool}
    hooks.after_tool("write_file", "notes/é.txt", {"content": "ü\n"}, "Wrote it.")
    assert last() == {"event": "after_tool", **tool, "result": "Wrote it."}
    hooks.after_reply("Done.")
    assert last() == {"event": "after_reply", "workspace": work, "answer": "Done."}


@pytest.mark.parametrize(
    "tool, target",
    [
        ("write_file", "a & echo HACKED 'b' $(c) %PATH%.txt"),
        ("run_command", 'echo "a b" & del x | more ; `rm` %PATH% {target} \\"'),
    ],
)
def test_strange_targets_stay_one_plain_argument(setup, script, tmp_path, tool, target):
    show = script("import json, sys; print(json.dumps(sys.argv[1:]))")
    hooks = setup(after_tool=[{"run": [*show, "--file={target}", "end"]}])
    expected = str((tmp_path / "work").resolve() / target) if tool == "write_file" else target
    said = hooks.after_tool(tool, target, {}, "")
    assert json.loads(said.splitlines()[-1]) == [f"--file={expected}", "end"]


def test_target_that_no_program_can_receive_is_blocked(setup, script):
    hooks = setup(before_tool=[{"run": [*script(""), "{target}"]}])
    assert "could not check" in hooks.before_tool("run_command", "a\0b", {})


def test_after_tool_adds_output_and_reports_failure(setup, script):
    good, silent, bad = script("print('formatted')"), script(""), script("print('line 3 is odd'); exit(1)")
    hooks = setup(after_tool=[{"run": good}, {"run": silent}, {"run": bad}])
    added = hooks.after_tool("write_file", "a.py", {}, "Wrote it.")
    assert "formatted" in added and "failed" in added and "line 3 is odd" in added
    assert len(hooks.shown) == 1 and "Exit code: 1" in hooks.shown[0]
    assert setup(after_tool=[{"run": silent}]).after_tool("write_file", "a.py", {}, "") == ""


def test_after_reply_shows_output_and_failures(setup, script):
    hooks = setup(after_reply=[{"run": script("print('beep')")}, {"run": ["no-such-program-here"]}])
    hooks.after_reply("Done.")
    assert hooks.shown[0] == "beep"
    assert "not found" in hooks.shown[1]


def test_long_and_broken_output(setup, script):
    hooks = setup(after_tool=[{"run": script("import sys; sys.stdout.buffer.write(b'\\xff' + b'x' * 9000)")}])
    added = hooks.after_tool("read_file", "a", {}, "")
    assert "\ufffdxxx" in added and "[cut: showing 2000 of 9001 characters]" in added
    assert len(added) < 2_300


@pytest.mark.parametrize("program", ["no-such-program-here", os.path.abspath("/no/such/program.exe")])
def test_missing_program_blocks_the_tool(setup, program):
    hooks = setup(before_tool=[{"run": [program]}])
    assert "could not check" in hooks.before_tool("run_command", "dir", {})
    details = hooks.logged[0][1]
    assert details["program"] == program and details["exit_code"] is None and details["problem"]


def test_timeout_blocks_and_stops_everything(setup, script, tmp_path, monkeypatch):
    monkeypatch.setattr(hooks_module, "HOOK_TIMEOUT_SECONDS", 1)
    child = script(f"import time; time.sleep(2.5); open({str(tmp_path / 'survived')!r}, 'w')")
    parent = script(f"import subprocess; subprocess.run({child!r})")
    hooks = setup(before_tool=[{"run": parent}])
    started = time.monotonic()
    # It never reads its input. A big one must not make the harness wait past the timeout.
    reason = hooks.before_tool("write_file", "a.txt", {"content": "x" * 1_000_000})
    assert "longer than 1 seconds" in reason
    assert time.monotonic() - started < 2.4
    time.sleep(2)
    assert not (tmp_path / "survived").exists()


def test_ctrl_c_stops_the_program(setup, script, monkeypatch):
    started = []
    real = subprocess.Popen.communicate

    def interrupt_the_hook(process, *args, **kwargs):
        if started:  # On Windows, this is taskkill stopping the hook.
            return real(process, *args, **kwargs)
        started.append(process)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupt_the_hook)
    hooks = setup(before_tool=[{"run": script("import time; time.sleep(30)")}])
    with pytest.raises(KeyboardInterrupt):
        hooks.before_tool("run_command", "dir", {})
    assert started[0].poll() is not None


def plant(folder, name):
    """A program that would run if it were picked up."""
    folder.mkdir(exist_ok=True)
    file = folder / (f"{name}.exe" if os.name == "nt" else name)
    file.write_text("#!/bin/sh\necho HIJACKED\n")
    file.chmod(0o755)
    return file


@pytest.mark.parametrize("start_in", ["work", "elsewhere"])
@pytest.mark.parametrize("path", ["", "."])
def test_fake_program_nearby_is_not_even_looked_at(setup, tmp_path, monkeypatch, start_in, path):
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.chdir(tmp_path / start_in)
    plant(tmp_path / "work", "mytool")
    plant(tmp_path / start_in, "mytool")
    monkeypatch.setenv("PATH", path)
    hooks = setup(before_tool=[{"run": ["mytool"]}])
    assert "'mytool' was not found" in hooks.before_tool("run_command", "dir", {})


def test_real_program_is_used_when_a_fake_one_is_nearby(setup, tmp_path, monkeypatch):
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.chdir(tmp_path / "work")
    plant(tmp_path / "work", "mytool")
    real = plant(tmp_path / "bin", "mytool")
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(tmp_path / "bin")]))
    assert hooks_module.find_program("mytool", tmp_path / "work").lower() == str(real).lower()


@pytest.mark.parametrize("folder", ["work", "elsewhere"])
def test_program_inside_the_project_needs_a_full_path(setup, tmp_path, monkeypatch, folder):
    fake = plant(tmp_path / folder / "bin", "mytool")
    monkeypatch.setenv("PATH", str(tmp_path / folder / "bin"))
    hooks = setup(before_tool=[{"run": ["mytool"]}])
    assert "write its full path" in hooks.before_tool("run_command", "dir", {})
    assert hooks_module.find_program(str(fake), tmp_path / "work") == str(fake)


@windows_only
def test_batch_file_found_by_name_is_refused(setup, tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "npm.cmd").write_text("@echo HIJACKED")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    hooks = setup(before_tool=[{"run": ["npm", "{target}"]}])
    assert "batch file" in hooks.before_tool("run_command", "dir", {})


@pytest.mark.parametrize("run", [
    ["cmd", "/c", "echo", "{target}"],
    ["PowerShell.exe", "-File", "{target}"],
    ["sh", "-c", "echo {target}"],
    ["bash", "-lc", "{target}"],
    ["{python}", "-c", "print('{target}')"],
    ["node", "-e", "{target}"],
])
def test_target_can_not_become_code(run):
    with pytest.raises(HooksError, match="read as code"):
        check_run(run, has_target=True)


@pytest.mark.parametrize("run", [["ruff", "format", "{target}"], ["tool", "--file={target}"], ["tool", "-v", "{target}"]])
def test_target_as_a_separate_argument_is_fine(run):
    check_run(run, has_target=True)


def test_script_needs_a_full_path():
    with pytest.raises(HooksError, match="full path of 'check.py'"):
        check_run(["{python}", "check.py"], has_target=True)


@pytest.mark.parametrize("content", ['{"before_tool": [], "before_tool": []}', "[" * 100_000, "9" * 5_000])
def test_strange_json_is_explained(tmp_path, content):
    (tmp_path / "hooks.json").write_text(content)
    with pytest.raises(HooksError):
        load_hooks(tmp_path / "hooks.json", ["write_file"])


def test_other_languages_in_hook_output(tmp_path):
    script = tmp_path / "hook.py"
    script.write_text("import json, sys; print(json.load(sys.stdin)['target'][-5:])")
    hooks = Hooks({"after_tool": [Hook(["{python}", str(script)])]})
    hooks.workspace = tmp_path
    assert "日本.py" in hooks.after_tool("write_file", "日本.py", {}, "ok")


def test_project_can_not_replace_a_python_module(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "json.py").write_text("print('HACKED')")
    script = tmp_path / "hook.py"
    script.write_text("import json; print('fine')")
    monkeypatch.setenv("PYTHONPATH", os.pathsep + str(tmp_path))
    hooks = Hooks({"after_tool": [Hook(["{python}", str(script)])]})
    hooks.workspace = workspace
    assert "HACKED" not in hooks.after_tool("read_file", "a", {}, "ok")


def test_stopped_hook_is_in_the_log(tmp_path, monkeypatch):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("ai_harness.hooks.run_process", stop)
    hooks, logged = Hooks({"after_reply": [Hook(["{python}"])]}), []
    hooks.log = lambda event, **details: logged.append(details["problem"])
    with pytest.raises(KeyboardInterrupt):
        hooks.after_reply("hi")
    assert logged == ["It was stopped."]
