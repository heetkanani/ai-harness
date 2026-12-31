"""Tests for skills and hooks inside the real program."""

import json
from pathlib import Path

import pytest
from conftest import calls, says

from ai_harness import context
from ai_harness.agent import Agent
from ai_harness.permissions import Permissions
from ai_harness.skills import Skill, load_skills, skill_tool

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture
def home(harness):
    folder = harness.sessions.parent
    folder.mkdir()
    return folder


def add_skill(home, name="review", text="Read every file twice."):
    folder = home / "skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Checks code.\n---\n{text}\n")


def add_hook(home, moment, code, when=None):
    script = home / f"{moment}.py"
    script.write_text(code)
    entry = {"run": ["{python}", str(script)], **({"when": when} if when else {})}
    (home / "hooks.json").write_text(json.dumps({moment: [entry]}))


# Skills


def test_model_uses_a_skill_without_asking_you(harness, home, capsys):
    add_skill(home)
    code, sent = harness("review it", replies=[calls("use_skill", name="review"), says("done")])
    assert code == 0 and "Allow this?" not in capsys.readouterr().out
    assert "- review: Checks code." in sent[0][0]["content"]
    assert "Read every file twice." not in str(sent[0])  # Only read when it is needed.
    assert "Read every file twice." in sent[1][-1]["content"]


@pytest.mark.parametrize("section, expected", [("block", "Blocked by the user's rule"), ("ask", "said no")])
def test_your_rules_also_count_for_skills(harness, home, section, expected):
    add_skill(home)
    (home / "permissions.json").write_text(json.dumps({section: ["use_skill: review"]}))
    _, sent = harness("review it", replies=[calls("use_skill", name="review"), says("done")])
    assert expected in sent[1][-1]["content"]


def test_rule_about_skills_without_any_skill_is_fine(harness, home):
    (home / "permissions.json").write_text(json.dumps({"allow": ["use_skill"]}))
    code, sent = harness("hi", replies=[says("hello")])
    assert code == 0 and "use_skill" not in str(sent)


@pytest.mark.parametrize("single_task", [True, False])
def test_starting_a_skill_by_name(harness, home, single_task):
    add_skill(home)
    options = {"typed": [] if single_task else ["/review app.py"], "replies": [says("done")]}
    code, sent = harness(*(["/review app.py"] if single_task else []), **options)
    message = sent[0][-1]["content"]
    assert code == 0 and message.startswith("app.py") and "Read every file twice." in message


def test_words_in_a_skill_do_not_unlock_the_memory_tools(harness, home):
    add_skill(home, text="Remember to read every file.")
    replies = [calls("remember", fact="Something."), says("done")]
    _, sent = harness("/review app.py", replies=replies)
    assert "There is no tool 'remember'" in sent[1][-1]["content"]


def test_unknown_command_is_not_sent_to_the_model(harness, home, capsys):
    code, sent = harness("/reviw app.py")
    assert code == 1 and sent == [] and "There is no skill 'reviw'" in capsys.readouterr().out


def test_lists_and_problems_are_shown(harness, home, capsys):
    add_skill(home)
    add_skill(home, name="Bad Name")
    harness(typed=["/skills", "/hooks"])
    shown = capsys.readouterr().out
    assert "/review  Checks code." in shown and "Skill 'Bad Name'" in shown and "No hooks" in shown


def test_skill_is_still_known_after_a_summary_in_the_middle(tmp_path):
    (tmp_path / "SKILL.md").touch()
    skill = Skill("review", "Checks code.", "Read every file twice.", tmp_path / "SKILL.md")
    replies = [calls("use_skill", name="review"), says("SUMMARY"), says("done")]
    sent = []

    class FakeModel:
        def chat(self, messages, tools):
            sent.append(list(messages))
            reply = replies.pop(0)
            reply.input_tokens = 7_000 if len(sent) == 1 else 100  # The first reply fills the context.
            return reply

    agent = Agent(
        FakeModel(), [skill_tool([skill])], [{"role": "system", "content": "rules"}],
        Permissions({}), lambda *_: "no", context_tokens=8_000,
    )
    agent.reset([{"role": "user", "content": "old " * 500}, {"role": "assistant", "content": "ok"}])
    assert agent.run("review app.py") == "done"
    last = sent[-1][-1]["content"]
    assert "review app.py" in last and "Read every file twice." in last and context.CONTINUE in last


# Hooks


def test_hook_blocks_before_you_are_asked(harness, home, capsys):
    add_hook(home, "before_tool", "print('Not on Fridays.'); raise SystemExit(1)", when="write_file")
    replies = [calls("write_file", path="a.txt", content="x"), says("done")]
    _, sent = harness("write it", typed=["y"], replies=replies)
    assert "Not on Fridays." in sent[1][-1]["content"]
    assert not (harness.work / "a.txt").exists()
    assert "Allow this?" not in capsys.readouterr().out


def test_your_block_rule_comes_before_any_hook(harness, home):
    add_hook(home, "before_tool", f"open({str(home / 'ran')!r}, 'w')")
    (home / "permissions.json").write_text(json.dumps({"block": ["write_file"]}))
    harness("write it", replies=[calls("write_file", path="a.txt", content="x"), says("done")])
    assert not (home / "ran").exists()


def test_hook_can_not_approve_for_you(harness, home):
    add_hook(home, "before_tool", "pass")
    harness("write it", typed=["n"], replies=[calls("write_file", path="a.txt", content="x")])
    assert not (harness.work / "a.txt").exists()


def test_hook_sees_the_real_file(harness, home):
    seen = home / "seen.json"
    add_hook(home, "before_tool", f"import sys; open({str(seen)!r}, 'w').write(sys.stdin.read())")
    (harness.work / "sub").mkdir()
    harness("go", typed=["y"], replies=[calls("write_file", path="sub/../a.txt", content="x"), says("done")])
    details = json.loads(seen.read_text())
    assert Path(details["target"]) == harness.work / "a.txt"
    assert details["arguments"] == {"path": "a.txt", "content": "x"}


def test_what_a_hook_says_reaches_the_model_and_the_log(harness, home, capsys):
    add_hook(home, "after_tool", "print('Formatted.')", when="read_file")
    (harness.work / "a.txt").write_text("hello")
    _, sent = harness("read a.txt", replies=[calls("read_file", path="a.txt"), says("done")])
    assert sent[1][-1]["content"].startswith("hello") and sent[1][-1]["content"].endswith("Formatted.")
    harness("--log", next(harness.sessions.glob("*.jsonl")).stem)
    assert "Hook after_tool ran" in capsys.readouterr().out


def test_after_reply_also_works_after_new(harness, home, capsys):
    add_hook(home, "after_reply", "print('Ding!')")
    harness(typed=["one", "/new", "two"], replies=[says("1"), says("2")])
    assert capsys.readouterr().out.count("[hook] Ding!") == 2
    logs = [file.read_text() for file in harness.sessions.glob("*.jsonl")]
    assert len(logs) == 2 and all(log.count('"after_reply"') == 1 for log in logs)


def test_broken_hooks_file_stops_the_start(harness, home, capsys):
    (home / "hooks.json").write_text('{"before_tool": [{"run": ["{target}"]}]}')
    code, sent = harness("hi")
    assert code == 2 and sent == [] and "Problem with your hooks" in capsys.readouterr().err


# The examples we share


def test_example_skills_can_be_loaded():
    skills, problems = load_skills(EXAMPLES / "skills")
    assert skills and problems == []


def test_example_hooks_work(harness, home):
    text = (EXAMPLES / "hooks" / "hooks.json").read_text()
    (home / "hooks.json").write_text(text.replace("FULL-PATH-TO/ai-harness/examples", EXAMPLES.as_posix()))
    (home / "permissions.json").write_text(json.dumps({"allow": ["write_file"]}))
    contents = ["key = 'sk-" + "a" * 20 + "'", "print('hi'", "print('hi')"]
    replies = [*(calls("write_file", path="app.py", content=text) for text in contents), says("done")]
    _, sent = harness("write app.py", replies=replies)
    results = [messages[-1]["content"] for messages in sent[1:]]
    assert "looks like an API key" in results[0]
    assert "syntax error on line 1" in results[1]
    assert "hook" not in results[2]
