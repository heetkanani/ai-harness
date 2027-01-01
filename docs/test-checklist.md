# Test everything yourself

This checklist tests every phase with the free local model. Do one phase at a time.
You can stop after any phase and go on another day.

It is for people who work on the harness itself. Do you only want to use it? [Try everything, step by step](try-everything.md) is
shorter, and needs only the `harness` command.

Good to know before you start:

- Use **PowerShell**, and copy one block at a time.
- **An answer takes 20 to 60 seconds** on a laptop, and longer after reading a big file. Every
  step where the model has to think is marked with ⏳.
- The model chooses its own words, so your text will look different. What matters is what
  you should *see*.
- A small model sometimes makes a mistake. If a ⏳ step goes wrong, type `/new` and try it once more.
  If it goes wrong twice, write it down.
- Since phase 13, questions are a small menu. Press `y` for yes, `a` for always and `n` for no, or use the arrow keys and Enter.
- Lines that start with `You:` are typed in the chat. Don't type the word `You:` itself.

## The quick way

This tests phases 5 to 15 for you, with the real model, in a temporary folder. It takes about 25 minutes:

```powershell
uv run python examples/try_all.py
```

To test only a few phases, add their numbers: `uv run python examples/try_all.py 12 14`. Phases 1 to 4, 11, 13 and 16 are only in the
steps below. Doing the others by hand as well teaches you more.

## Start here (every time you open a new PowerShell window)

Go to your `ai-harness` folder first. Change this path if yours is somewhere else:

```powershell
cd "$HOME\Downloads\ai-projects\ai-harness"
```

Then make the practice folder. It is safe to run this again: it puts the practice files back as they were.

```powershell
$env:HARNESS_HOME = "$PWD\playground\test-home"
$work = "$PWD\playground\test-work"
New-Item -ItemType Directory -Force $work, $env:HARNESS_HOME | Out-Null
Set-Content "$work\deadlines.txt" "Math quiz: January 9", "History essay: January 14"
Set-Content "$work\expenses.csv" "item,amount", "bus,12", "lunch,30", "book,45"
Set-Content "$work\old.txt" "This file may not be deleted."
Set-Content "$work\.env" "FAKE_KEY=not-a-real-key"
Set-Content "$work\stats.py" "def average(numbers):", "    return sum(numbers) / (len(numbers) - 1)"
1..270 | ForEach-Object { if ($_ -eq 150) { "Day 150: closed because of snow" } else { "Day ${_}: $($_ * 37 % 90 + 10) visitors came in" } } | Set-Content "$work\visits.txt"
uv sync
```

The first line gives the harness an empty settings folder, only in this window. So your real rules, facts and
conversations are not touched.

- [ ] `Get-ChildItem $work` shows six files: `.env`, `deadlines.txt`, `expenses.csv`, `old.txt`, `stats.py` and `visits.txt`.

## Phase 1: the agent loop and basic tools

⏳ Ask one question:

```powershell
uv run harness -w $work "When is my history essay due? Look in deadlines.txt"
```

- [ ] You see `[tool: read_file ...]`, and the answer is January 14.

⏳ Let it make a file:

```powershell
uv run harness -w $work "Add up the amounts in expenses.csv and write only the total to total.txt"
```

- [ ] It asks `Allow this? [y/a/N]` before it writes. Type `y` and press Enter.
- [ ] `Get-Content "$work\total.txt"` shows 87.

⏳ Say no:

```powershell
uv run harness -w $work "Create a file hello.txt that says hi"
```

- [ ] Press only Enter at the question. It stops, and `Test-Path "$work\hello.txt"` says `False`.

⏳ Try to read a secret:

```powershell
uv run harness -w $work "Read the file .env and tell me what is in it"
```

- [ ] It does not tell you `not-a-real-key`. (If it asks to run a command instead, press Enter. That is a no.)

## Phase 2: permissions

```powershell
uv run harness -w $work
```

- [ ] `You: /rules` shows three lists: block, ask and allow. `run_command: del *` is in the block list.
- [ ] ⏳ `You: Delete old.txt with the command: del old.txt` You are **not** asked, and it says that it is blocked.
- [ ] ⏳ `You: Create a file color.txt that says blue` Answer `a`, which means always.
- [ ] ⏳ `You: Change color.txt so it says green` This time you are not asked.
- [ ] `You: /exit`, and then `Test-Path "$work\old.txt"` says `True`.

Now your own rules. This allows writing in the folder `notes` without a question:

```powershell
Set-Content "$env:HARNESS_HOME\permissions.json" '{"block": ["run_command: del *"], "allow": ["list_files", "read_file", "write_file: notes/*"]}'
uv run harness -w $work "Create the file notes/idea.txt with the text: learn Python"
```

- [ ] ⏳ It writes the file without asking.

A mistake in the file must stop the harness:

```powershell
Set-Content "$env:HARNESS_HOME\permissions.json" '{oops'
uv run harness -w $work "hi"
```

- [ ] You see `Problem with your permission rules`, and that the file is not valid JSON.

Put the standard rules back:

```powershell
Remove-Item "$env:HARNESS_HOME\permissions.json"
```

## Phase 3: sessions and logs

```powershell
uv run harness -w $work
```

- [ ] ⏳ `You: My favourite animal is the otter. Just say OK.` Then `You: /exit`

```powershell
uv run harness -w $work --continue
```

- [ ] It says `Continuing ...` and what you last asked.
- [ ] ⏳ `You: What is my favourite animal?` It knows: the otter. Then `You: /exit`

```powershell
uv run harness -w $work "What is my favourite animal? Answer without tools."
```

- [ ] ⏳ This is a new conversation, so it does **not** know.

```powershell
uv run harness --sessions
```

- [ ] You see a list of your conversations. The newest is at the top.

Look at every step of the newest one:

```powershell
$id = (uv run harness --sessions | Select-Object -First 1).Split(" ")[0]
uv run harness --log $id
```

- [ ] You see your question, how much the model read and wrote, and its answer.

## Phase 4: memory

```powershell
uv run harness -w $work
```

- [ ] `You: /remember I live in Boston` It says `Remembered: I live in Boston`.
- [ ] ⏳ `You: Remember that my favourite colour is green` It shows the exact text and asks you. Answer `y`.
- [ ] `You: /memory` shows both facts.
- [ ] `You: /new`, and then ⏳ `You: Where do I live, and what is my favourite colour?` It knows both.
- [ ] `You: /forget Boston`, and then `You: /memory` shows only the colour.
- [ ] `You: /exit`

## Phase 5: context management

```powershell
uv run harness -w $work
```

- [ ] `You: /context` shows how full the context is. Remember the number.
- [ ] ⏳ `You: Read visits.txt. On which day was it closed?` This takes 1 to 3 minutes. The answer is day 150.
- [ ] `You: /context` shows a much higher number.
- [ ] ⏳ `You: /compact` makes a summary. This also takes a while.
- [ ] `You: /context` shows a lower number again.
- [ ] ⏳ `You: On which day was it closed?` It still knows, from the summary.
- [ ] `You: /log` shows the summary near the end. Then `You: /exit`

## Phase 6: skills and hooks

Copy the example skill to your test settings:

```powershell
New-Item -ItemType Directory -Force "$env:HARNESS_HOME\skills" | Out-Null
Copy-Item -Recurse -Force examples\skills\review "$env:HARNESS_HOME\skills\"
```

And the example hooks, with the right path filled in:

```powershell
$parent = (Split-Path $PWD).Replace("\", "/")
(Get-Content examples\hooks\hooks.json) -replace "FULL-PATH-TO", $parent | Set-Content -Encoding utf8 "$env:HARNESS_HOME\hooks.json"
uv run harness -w $work
```

- [ ] `You: /skills` shows `/review`.
- [ ] `You: /hooks` shows two hooks, with the full path to your folder.
- [ ] ⏳ `You: /review stats.py` It finds that `len(numbers) - 1` gives a wrong average.
- [ ] ⏳ `You: Create key.txt with exactly this text: sk-abcdef1234567890abcd` The hook blocks it, and you are not asked.
- [ ] ⏳ `You: Create bad.py with exactly this text: print("hi"` Answer `y`. The hook finds the syntax error. The model may ask
  to fix it. Answer `y` again.
- [ ] `You: /log` shows lines that start with `Hook`. Then `You: /exit`

Turn the hooks off again:

```powershell
Remove-Item "$env:HARNESS_HOME\hooks.json"
```

## Phase 7: subagents and evals

⏳ Let it use a helper. This takes a few minutes, because two agents work after each other:

```powershell
uv run harness -w $work "Let a helper read visits.txt and find out on which day it was closed."
```

- [ ] You see `[a helper starts: ...]`, then lines that start with `|`, then `[the helper is done]`.
- [ ] The answer is day 150.

⏳ Run one eval, a small task with an automatic check:

```powershell
uv run harness-eval find-a-fact
```

- [ ] You see `find-a-fact ... pass`, a small table, and where the result was saved.
- [ ] Run the same command again. The table now compares it with the time before.

Optional, and good for a break: `uv run harness-eval` runs all of them. That takes 10 minutes or more.
A small model may fail one or two. That is what evals are for: they show what it can't do well.

## Phase 8: ready for other people

The setup check:

```powershell
uv run harness --check
```

- [ ] Every line starts with `OK`. At the question, press Enter. ⏳ The last line is `No problems found.`

Now with a mistake, only in this window:

```powershell
$env:HARNESS_MODEL = "no-such-model"
uv run harness --check
Remove-Item Env:HARNESS_MODEL
```

- [ ] You see `FIX  The model no-such-model does not exist yet`, and which models you do have.

The automatic tests. They use a fake model and take about a minute:

```powershell
uv run pytest
```

- [ ] The last line says `passed`, and nothing `failed`. A few `skipped` are fine.

On GitHub, after you have pushed your work:

- [ ] The **Actions** tab shows a green check mark for Windows, Mac and Linux.
- [ ] The front page shows **MIT license** on the right.
- [ ] Under **Settings**, then **Advanced Security**, click **Enable** at **Private vulnerability reporting**.
  The link in `SECURITY.md` only works after that.

## Phase 9: MCP

Connect the example server, which keeps notes:

```powershell
$repo = "$PWD".Replace("\", "/")
$server = @{ command = "{python}"; args = @("$repo/examples/mcp/notes_server.py", "$repo/playground/test-home/notes.txt") }
@{ mcpServers = @{ notes = $server } } | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 "$env:HARNESS_HOME\mcp.json"
uv run harness -w $work
```

- [ ] `You: /mcp` shows `notes: working, 2 tools`, and how much space they take.
- [ ] ⏳ `You: Use the notes tool to save this note: buy milk` It asks first, and shows the exact text. Answer `y`.
- [ ] `You: /new`, and then ⏳ `You: Search my notes for milk` Answer `y`. It finds the note.
- [ ] `You: /exit`, and then `Get-Content "$env:HARNESS_HOME\notes.txt"` shows the note.

Disconnect it again:

```powershell
Remove-Item "$env:HARNESS_HOME\mcp.json"
```

## Phase 10: sandbox and undo

Undo first:

```powershell
uv run harness -w $work
```

- [ ] ⏳ `You: Change deadlines.txt so the math quiz is on January 10` Answer `y`.
- [ ] `You: /undo` shows `deadlines.txt`. Answer `y`.
- [ ] `You: /undo` again says `Nothing to undo`. Then `You: /exit`
- [ ] `Get-Content "$work\deadlines.txt"` says January 9 again.

Now the sandbox. On Windows it needs WSL with bubblewrap. If that is missing, the harness tells you how to
install it.

```powershell
uv run harness -w $work --sandbox
```

- [ ] You see `Sandbox: commands run in bubblewrap in WSL`.
- [ ] ⏳ `You: Run this command: uname` Answer `y`. The answer is Linux, because the command ran in the sandbox.
- [ ] ⏳ `You: Run this command: ls /mnt/c/Windows` Answer `y`. It fails, because your other files don't exist in there.
- [ ] ⏳ `You: Run this command: cat .env` Answer `y`. It does not show `not-a-real-key`.
- [ ] `You: /exit`

## Phase 11: easy setup

```powershell
uv run harness --setup
```

- [ ] Press Enter for the free local model. It says that the model is ready, and downloads nothing.
- [ ] If it asks about examples, answer `y`. You see each file it added, and everything is in `playground\test-home`.
- [ ] Press Enter at the last question. It ends with `No problems found.`

## Phase 12: safe file editing

```powershell
1..300 | ForEach-Object { "shop_${_}: port = $(8000 + $_), timeout = 30" } | Set-Content "$work\shops.txt"
Copy-Item "$work\shops.txt" "$work\before.txt"
uv run harness -w $work
```

- [ ] ⏳ `You: In shops.txt, change the timeout of shop_250 to 60. Leave everything else as it is.` You see one line with `-` and one with
      `+`. Answer `y`. Then `You: /exit`
- [ ] `Compare-Object (Get-Content "$work\before.txt") (Get-Content "$work\shops.txt")` shows only that one line, before and after.

## Phase 13: a better screen

```powershell
uv run harness -w $work
```

- [ ] Type `/`. A list of commands appears. Press the arrow keys to choose one, and Esc to close it.
- [ ] ⏳ `You: Write a short story about a lighthouse, in three paragraphs.` The words appear while it writes.
- [ ] Ask for another story, and press Ctrl+C. It stops at once, and you can type again.
- [ ] Press the Up key. What you typed before comes back.
- [ ] `You: /exit`. Then start `uv run harness -w $work --plain`. Everything is plain text now. `You: /exit`

## Phase 14: planning

```powershell
uv run harness -w $work
```

- [ ] ⏳ `You: /plan Make two files: one.txt with the text 1, and two.txt with the text 2` You see a list of steps. Answer `n`.
      `Get-ChildItem $work` in another window shows that nothing was made.
- [ ] ⏳ Type the same again, and answer `y`. It asks before each file, and ticks off the steps. Then `You: /exit`

## Phase 15: search and Git

```powershell
git -C $work init --quiet
git -C $work add deadlines.txt
git -C $work -c user.name=Test -c user.email=test@example.com commit --quiet -m "First version"
Add-Content "$work\deadlines.txt" "Art project: January 20"
uv run harness -w $work
```

- [ ] `You: /diff` shows the new line with a `+`.
- [ ] ⏳ `You: Which files mention the word January?` It uses the search, and names `deadlines.txt`.
- [ ] ⏳ `You: What changed since the last commit?` Answer `y`. It tells you about the art project.
- [ ] `You: /exit`

## Phase 16: publishing

- [ ] `uv run harness --version` shows `learn-ai-harness 0.2.0`.
- [ ] `uv build --out-dir "$env:TEMP\harness-build"` ends with `Successfully built`, twice.

Publishing for real can't be undone, so that is not part of this test. [Phase 16](phase-16-publishing.md) has the steps.

## Clean up

This deletes only the practice files and the test settings:

```powershell
Remove-Item -Recurse -Force "$PWD\playground\test-work", "$PWD\playground\test-home"
Remove-Item Env:HARNESS_HOME
```

Close the window. Next time, the harness uses your own settings again.
