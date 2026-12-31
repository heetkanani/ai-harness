# Phase 8: sharing

This page explains what Phase 8 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. Until now it only had to
work on one computer: yours. Phase 8 gets it ready for people you have never met.

A stranger who finds your project has four questions. Each one needs its own answer:

| Their question | The answer |
|---|---|
| Am I allowed to use this? | A **license** |
| Why doesn't it work on my computer? | A **setup check** |
| Does the code really work? | **Automatic tests** on GitHub |
| How can I help, or report a danger? | `CONTRIBUTING.md` and `SECURITY.md` |

## The parts

**The license.** Without one, others may look at your code but not use it, because everything you write is
protected by copyright. We chose the MIT license, which is short and very common. It says: do what you want
with this, keep my name in it, and don't blame me if it breaks.

**The setup check.** This command tests one thing after another, and tells you how to fix what is wrong:

```shell
uv run harness --check
```

```text
OK   Ollama is running
FIX  The model ai-harness does not exist yet.
     Run this in the ai-harness folder: ollama create ai-harness -f Modelfile
```

**Automatic tests.** The file `.github/workflows/tests.yml` tells GitHub to run all tests after each change, on
Windows, Mac and Linux. This is called CI, for "continuous integration". You see a green check mark or a red cross
next to your pull request. The tests use a fake model, so they need no key and cost nothing.

**The README.** We followed it as a stranger would, and wrote down every place where we got stuck. That is
why it now explains how to install `uv`, and that the first answer can take a minute.

## Choices worth understanding

**Why does each person need their own key?** If you put your key in the project, everyone would use it, and you would
pay. So the key is in a file called `.env`, which Git ignores. Others make their own, or use the free local model.

**Why not only write good instructions?** People skip instructions, and computers differ. A program that looks
at the real situation can say exactly what is missing.

**Why does the check ask the model to use a tool?** Some models can chat, but can't ask for tools. Everything would look
fine, but the harness would be useless. Only a real request shows this.

**Is anything private in the project?** We searched all files and the whole Git history for keys, passwords
and addresses, and found none in the files. Git does store the name and email address of whoever makes a commit, and
everyone can see those in a public project. GitHub can hide your address: see **Settings**, then **Emails**.

## Good to know

- Your rules, memory and conversations are in your home folder, not in the project. They are never shared.
- To let people report a security problem in private, switch it on once. On GitHub, open the project's
  **Settings**, then **Advanced Security**, and enable **Private vulnerability reporting**.
- This is a program people start in a terminal, not a plugin for Claude Code. Your skills use the same file format as
  Claude Code, so you can copy simple ones to it.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/doctor.py` | **New.** The setup check. Start here |
| `LICENSE` | **New.** The MIT license |
| `.github/workflows/tests.yml` | **New.** Runs the tests on GitHub |
| `CONTRIBUTING.md`, `SECURITY.md` | **New.** How to help, and how to report a danger |
| `docs/test-checklist.md` | **New.** Steps to try every phase by hand |
| `README.md`, `pyproject.toml` | Clearer setup steps, and information about the project |

## Try it yourself

1. Run `uv run harness --check`. Is everything OK?
2. Close Ollama and run it again. What does it tell you to do?
3. On GitHub, open the **Actions** tab. Click on a run and look at the results for each system.
