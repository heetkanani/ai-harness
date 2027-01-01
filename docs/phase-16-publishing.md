# Phase 16: publishing

This page explains what Phase 16 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. Until now, others had to copy the whole
project from GitHub to use it. Most people expect something shorter:

```shell
uv tool install learn-ai-harness
```

For that, the program must be on **PyPI**, the Python Package Index. That is the public shelf where Python programs
are kept. Tools such as `uv`, `pip` and `pipx` get them from there.

| Word | What it means |
|---|---|
| **Package** | Our code in one file, with a label: name, version, what else it needs |
| **Version** | A number for one exact state of the code, such as `0.2.0` |
| **Release** | The moment you tell the world: this version is ready |
| **Trusted Publishing** | PyPI accepts packages from one exact workflow on GitHub, without a password |

## How it works

You click one button on GitHub. The file `.github/workflows/publish.yml` does the rest:

```mermaid
flowchart TD
    A["You publish a release on GitHub,<br>with the tag v0.2.0"] --> B["All tests run on<br>Windows, Mac and Linux"]
    B --> C["Is the tag the same as the version?<br>Does the changelog have a date?"]
    C --> D["Build the package,<br>install it and start it"]
    D --> E["You approve it"]
    E --> F["GitHub proves to PyPI<br>which workflow this is"]
    F --> G["PyPI shows the new version.<br>Anyone can install it"]
    B -- "something is wrong" --> X["It stops.<br>Nothing is published"]
    C -- "something is wrong" --> X
    D -- "something is wrong" --> X
```

## Two things to know first

- **A version can never be used twice.** You can't replace it, and its number stays used even if you delete it. If you
  find a mistake in `0.2.0`, you publish `0.2.1`.
- **Everyone can see it.** PyPI has no private packages. Others can download and keep a copy, so you can't take it
  back.

## Try it on your own computer first

This uploads nothing. Run it in the `ai-harness` folder:

```shell
uv build
uvx twine check --strict dist/*
uvx --from dist/learn_ai_harness-0.2.0-py3-none-any.whl harness --version
```

The first line makes two files in the folder `dist`. The second one checks the page that people will see on PyPI. The
last one starts the program from the new file, as if it came from PyPI. It should say `learn-ai-harness 0.2.0`.

## Publish the first version

These steps are for the owner of the project. Steps 1 to 3 are only needed once. First merge this phase into `main`.

### 1. Make a PyPI account

1. Open [pypi.org/account/register](https://pypi.org/account/register/) and make an account.
2. Click the link in the email you get. Without a verified email address you can't publish.
3. Log in and open **Account settings**. PyPI requires two-factor authentication (2FA): a second proof that it is you.
4. Click **Generate recovery codes** and keep them in a safe place, such as a password manager. PyPI asks you to type
   one of them, to be sure that you saved them.
5. Choose **Add 2FA with authentication application**. Scan the code with an app such as Google Authenticator, and
   type the six numbers that the app shows.

### 2. Make the environment on GitHub

An environment is a gate in front of a job. Ours makes sure that nothing is published before you say yes.

1. On GitHub, open the project and go to **Settings**, then **Environments**.
2. Click **New environment**, type `pypi` and click **Configure environment**.
3. Select **Required reviewers** and add yourself. Leave **Prevent self-review** off, or you can't approve your own
   release.
4. Click **Save protection rules**.

### 3. Tell PyPI to trust the workflow

1. On PyPI, open [Publishing](https://pypi.org/manage/account/publishing/) in the menu of your account.
2. Go to the form for a new pending publisher, and choose **GitHub**. "Pending" means that the project doesn't exist
   yet.
3. Fill in exactly this, and click **Add**:

| Field | Value |
|---|---|
| PyPI Project Name | `learn-ai-harness` |
| Owner | `heetkanani` |
| Repository name | `ai-harness` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

This does **not** reserve the name. Until your first release, someone else can still take it. So don't wait weeks
between this step and the next ones.

### 4. Write the date in the changelog

In `CHANGELOG.md`, change `## 0.2.0 (not released yet)` to the date of today, such as `## 0.2.0 (2027-01-15)`. Commit
it and get it into `main`. If you forget this, the workflow stops and tells you.

### 5. Make the release

1. On GitHub, open **Releases** on the right side of the project page, and click **Draft a new release**.
2. Open **Choose a tag**, type `v0.2.0` and click **Create new tag**. Don't forget the `v`.
3. Leave **Target** on `main`.
4. Use `v0.2.0` as the title, and copy the part about 0.2.0 from `CHANGELOG.md` into the description.
5. Click **Publish release**.

### 6. Approve it and check it

1. Open the **Actions** tab and click on the run named **Publish**. The tests take some minutes.
2. When it waits for you, click **Review deployments**, select `pypi` and click **Approve and deploy**.
3. Open [pypi.org/project/learn-ai-harness](https://pypi.org/project/learn-ai-harness/). Click a few links on the
   page.
4. Install it as a stranger would. Do this in another folder than the project:

```shell
uvx learn-ai-harness@latest --version
```

## When it stops

| What you see | What to do |
|---|---|
| The tag must be `v0.2.0` | Delete the release and the tag on GitHub. Make them again with the right name |
| The changelog says "not released yet" | Write the date. Then do the same as after a failed test |
| A test fails | Fix it in `main`. Then delete the release and the tag, and make them again |
| `invalid-publisher` or `invalid-pending-publisher` | Correct the values of step 3, and click **Re-run failed jobs** |
| `Filename has been previously used` | This version is already on PyPI. Use the next number |

As long as nothing is on PyPI, you can try the same version again.

## Publish the next version

1. Choose the number. For small fixes, `0.2.0` becomes `0.2.1`. For new features it becomes `0.3.0`.
2. Run `uv version 0.2.1`. This changes `pyproject.toml` and `uv.lock`.
3. Change the version in `CLIENT` in `src/ai_harness/mcp.py`. The harness tells it to MCP servers.
4. Add a part at the top of `CHANGELOG.md`, such as `## 0.2.1 (2027-02-01)`.
5. Run `uv run pytest tests/test_package.py`. It fails if you forgot one of these places.
6. Get it into `main`, and do steps 5 and 6 from above again, with the new number.

**Is a version broken?** Publish a better one first. Then open the project on PyPI, go to **Manage**, then
**Releases**, and choose **Options**, then **Yank** next to the bad one. People who ask for the newest version don't
get that one anymore.

## How others install it

They need [uv](https://docs.astral.sh/uv/), and for the free local model also [Ollama](https://ollama.com/download).

```shell
uv tool install learn-ai-harness
harness --setup
harness
```

| They want to | Command |
|---|---|
| Try it without installing | `uvx learn-ai-harness` |
| Use `pipx` and not `uv` | `pipx install learn-ai-harness` |
| Get the newest version | `uv tool upgrade learn-ai-harness` |
| Remove it | `uv tool uninstall learn-ai-harness` |

## Choices worth understanding

**Why is it called `learn-ai-harness`?** Each name on PyPI exists once, and someone else already has `ai-harness`.
Only the name to install is different. The commands are still `harness` and `harness-eval`. There is one extra
command, `learn-ai-harness`, which does the same as `harness`. `uvx` needs it, because it looks for a command with the
name of the package.

**Why no password or key?** A key that is stored somewhere can be stolen, and it works until someone notices. With
Trusted Publishing there is nothing to steal. For each release, GitHub signs a short message: "this is `publish.yml`
in `heetkanani/ai-harness`". PyPI checks it, and gives a key that only works for some minutes.

**Why are building and publishing separate jobs?** To build and test, we run our own code and code of others. If one
of those were bad, it should not be able to publish. So only the last job can speak to PyPI, and it runs no code of
ours.

**Why does the README look different on PyPI?** It has links such as `docs/phase-1-loop-and-tools.md`. On GitHub they
work, but on PyPI there is no such file. So while building, each one becomes a full address on GitHub, for exactly
this version. You don't have to do anything for that, and `README.md` itself stays short.

**Why a list of what goes in the package?** The other way is a list of what stays out. Then one forgotten line can
publish your private notes. Now, forgetting something only means that a file is missing.

## Good to know

- The package has the program, not the whole project. For the examples, the evals and these pages, people still go to
  GitHub. `harness-eval` says so if it finds no evals.
- Your email address is not in the package. The page on PyPI only shows the name `heetkanani`.
- If you rename the project or `publish.yml`, also change it on PyPI. Otherwise PyPI doesn't trust it anymore.

## Where the code is

| File | What changed |
|---|---|
| `.github/workflows/publish.yml` | **New.** Tests, builds and publishes. Start here |
| `pyproject.toml` | The name, the version, what goes in the package, and the links for PyPI |
| `CHANGELOG.md` | **New.** What changed in each version |
| `tests/test_package.py` | **New.** Finds mistakes that only others would notice |
| `src/ai_harness/cli.py` | `harness --version` |
| `src/ai_harness/evals.py` | A clear message if there are no evals |
| `.github/workflows/tests.yml` | One line, so `publish.yml` can run the same tests |

## Try it yourself

1. Run `uv run harness --version`.
2. Run the three commands from "Try it on your own computer first". Then open `dist/learn_ai_harness-0.2.0.tar.gz` and
   look what is in it.
3. Change the version in `pyproject.toml` to `0.9.9` and run `uv run pytest tests/test_package.py`. What does it say?
   Then change it back.
