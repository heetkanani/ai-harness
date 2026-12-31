from pathlib import Path

import pytest

from ai_harness.skills import (
    CHAT_COMMANDS,
    MAX_INSTRUCTIONS_CHARS,
    MAX_LIST_CHARS,
    Skill,
    SkillProblem,
    load_skills,
    skill_request,
    skill_tool,
    skills_prompt,
)

GOOD = "---\nname: review\ndescription: Checks code.\n---\nRead every file.\n"


@pytest.fixture
def add(tmp_path):
    """add(folder name, content of SKILL.md) puts a skill in tmp_path."""

    def add(name, content=GOOD):
        (tmp_path / name).mkdir()
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        (tmp_path / name / "SKILL.md").write_bytes(data)

    return add


def skill(name="review", description="Checks code.", instructions="Read every file."):
    return Skill(name, description, instructions, Path("SKILL.md"))


def test_a_skill_is_loaded(add, tmp_path):
    add("review")
    expected = Skill("review", "Checks code.", "Read every file.", tmp_path / "review" / "SKILL.md")
    assert load_skills(tmp_path) == ([expected], [])


def test_no_folder_means_no_skills(tmp_path):
    assert load_skills(tmp_path / "missing") == ([], [])


def test_a_file_instead_of_the_folder_is_reported(tmp_path):
    (tmp_path / "skills").write_text("oops")
    skills, problems = load_skills(tmp_path / "skills")
    assert skills == [] and len(problems) == 1


@pytest.mark.parametrize("content", [GOOD.encode("utf-8-sig"), GOOD.replace("\n", "\r\n").encode()])
def test_files_saved_by_windows_programs_work(add, tmp_path, content):
    add("review", content)
    skills, problems = load_skills(tmp_path)
    assert problems == [] and skills[0].description == "Checks code."
    assert skills[0].instructions == "Read every file."


@pytest.mark.parametrize(
    "settings, expected",
    [
        ("description: Use it: always", "Use it: always"),
        ('description: "Has: a colon"', "Has: a colon"),
        ("description: 'It''s fine'", "It's fine"),
        ('description: "Say \\"hi\\""', 'Say "hi"'),
        ('description: "fix" or "repair"', '"fix" or "repair"'),
        ("description: >\n  one\n  two", "one two"),
        ("description: |-\n  one\n\n  two", "one two"),
        ("description: one\n  two: three", "one two: three"),
        ('description:\n  "one\n  two"', "one two"),
        ("# note\nlicense: MIT\nallowed-tools:\n- Read\n- Bash\ndescription: x", "x"),
        ("description: x\nmetadata:\n  name: other\n  description: other", "x"),
        ("description: a\u200bb\u202e\x1b c\U000e0041", "ab c"),
        ("description: " + "x" * 301, "x" * 300),
    ],
)
def test_ways_to_write_a_description(add, tmp_path, settings, expected):
    add("review", f"---\n{settings}\n---\nDo it.\n")  # No name, so the folder's name is used.
    skills, problems = load_skills(tmp_path)
    assert problems == []
    assert (skills[0].name, skills[0].description) == ("review", expected)


def test_a_line_in_the_instructions_is_not_the_end(add, tmp_path):
    add("review", GOOD + "\n---\nname: more\n")
    assert load_skills(tmp_path)[0][0].instructions == "Read every file.\n\n---\nname: more"


@pytest.mark.parametrize(
    "content, problem",
    [
        ("", "must start with"),
        ("Just text.", "must start with"),
        ("Hi\n" + GOOD, "must start with"),
        ("---\ndescription: x\nNever closed.", "must start with"),
        ("---\ndescription: x\nno colon here\n---\nDo it.", "no colon here"),
        ("---\n  lost\ndescription: x\n---\nDo it.", "lost"),
        ("---\nname: bad\n---\nDo it.", "needs a description"),
        ("---\ndescription: ''\n---\nDo it.", "needs a description"),
        ("---\ndescription: \u200b\n---\nDo it.", "needs a description"),
        ("---\ndescription: x\n---\n \n", "no instructions"),
        ("---\nname: other\ndescription: x\n---\nDo it.", "same as the folder"),
        ("---\nname: Not Good\ndescription: x\n---\nDo it.", "a-z"),
        ("---\ndescription: x\n---\n" + "x" * (MAX_INSTRUCTIONS_CHARS + 1), "12001"),
        (b"---\ndescription: \xff\n---\nDo it.", "decode"),
    ],
)
def test_one_bad_skill_does_not_stop_the_others(add, tmp_path, content, problem):
    add("a-good", GOOD.replace("review", "a-good"))
    add("bad", content)
    add("review")
    skills, problems = load_skills(tmp_path)
    assert [s.name for s in skills] == ["a-good", "review"]
    assert len(problems) == 1 and "'bad'" in problems[0] and problem in problems[0]


def test_the_longest_allowed_instructions(add, tmp_path):
    add("long", "---\ndescription: x\n---\n" + "x" * MAX_INSTRUCTIONS_CHARS)
    assert len(load_skills(tmp_path)[0]) == 1


BAD_NAMES = ["Review", "my skill", "my_skill", "-x", "caf\u00e9", "x" * 65]


@pytest.mark.parametrize("name", [*BAD_NAMES, *sorted(CHAT_COMMANDS)])
def test_names_that_are_not_allowed(add, tmp_path, name):
    add(name, "---\ndescription: x\n---\nDo it.")
    skills, problems = load_skills(tmp_path)
    assert skills == [] and len(problems) == 1


def test_missing_and_unreadable_files_are_reported(add, tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    (tmp_path / "folder" / "SKILL.md").mkdir(parents=True)
    add("locked")
    add("review")
    read = Path.read_text

    def refuse(self, *args, **options):
        if self.parent.name == "locked":
            raise PermissionError("no access")
        return read(self, *args, **options)

    monkeypatch.setattr(Path, "read_text", refuse)
    skills, problems = load_skills(tmp_path)
    assert [s.name for s in skills] == ["review"] and len(problems) == 3
    assert "no SKILL.md" in problems[0] and "no access" in problems[2]


def test_files_and_hidden_folders_are_ignored(add, tmp_path):
    (tmp_path / "notes.txt").write_text("hi")
    add(".git", "bad")
    add("_draft", "bad")
    assert load_skills(tmp_path) == ([], [])


def test_the_prompt_lists_skills_but_not_their_instructions():
    text = skills_prompt([skill(), skill("tests", "Writes tests.")])
    assert "- review: Checks code.\n- tests: Writes tests." in text
    assert "use_skill" in text and "Read every file" not in text and "not shown" not in text
    assert skills_prompt([]) == ""


def test_the_prompt_has_a_size_limit():
    text = skills_prompt([skill(f"s{n}", "x" * 300) for n in range(50)])
    shown = text.count("\n- ")
    assert 0 < shown < 50 and f"({50 - shown} more skills" in text
    assert len(text) < MAX_LIST_CHARS + 400


@pytest.mark.parametrize("name", ["review", " Review ", "/review", "/REVIEW\n"])
def test_the_tool_gives_the_instructions(name):
    tool = skill_tool([skill("other", instructions="No."), skill()])
    tool.check_arguments({"name": name})
    assert tool.target({"name": name}) == "review"
    first, _, rest = tool.function(name="review").partition("\n\n")
    assert "user's instructions" in first and rest == "Read every file."


@pytest.mark.parametrize("name", ["", "/", "rev", "../review"])
def test_an_unknown_skill_lists_the_real_ones(name):
    with pytest.raises(SkillProblem, match="review, tests"):
        skill_tool([skill(), skill("tests")]).target({"name": name})


def test_no_skills_means_no_tool():
    assert skill_tool([]) is None


def test_starting_a_skill_yourself():
    message = skill_request(skill(), " check app.py ")
    assert message.startswith("check app.py")  # So lists of old conversations stay readable.
    assert message.endswith("Read every file.")
    assert skill_request(skill(), "  ").startswith("Use my instructions for 'review'")
