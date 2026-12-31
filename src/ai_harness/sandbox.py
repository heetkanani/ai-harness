"""Sandbox: run commands in a closed-off space, so a bad one can only harm the workspace.

A command in the sandbox can change files in the workspace. It can't see the rest of your
files, your `.env` files or your API key, it has no internet, and it can't change your git history.

What it makes in the workspace stays there, and may be harmful once you open or run it yourself.
Two kinds of files would even be used without you noticing: git runs programs that are named in a
`.git` folder, and the harness reads its settings from `.env`. So new ones are moved aside.

    Linux    bubblewrap ("bwrap"), a small program that hides everything we don't list
    Windows  the same bubblewrap, inside WSL (the Linux that comes with Windows)
    Mac      sandbox-exec, which is part of macOS

At the start we try to break out ourselves. If anything gets through, the sandbox is refused.
"""

import os
import platform
import re
import secrets
import socket
import stat
import struct
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from shlex import quote

from .tools import ToolError, environment, is_secret, run_process

MAX_ENTRIES = 200_000  # Looking for .env files in more files than this would take too long.
MAX_GIT_FILES = 20_000  # Windows: protecting more files than this would take over 10 seconds.
MAX_PROCESSES = 2_000  # Stops a command that keeps starting copies of itself.
CHECK_SECONDS = 90  # WSL can need a while to start.
SEARCH_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SYSTEM_FOLDERS = ("bin", "boot", "dev", "etc", "home", "lib", "mnt", "opt", "proc", "root", "run", "srv", "sys",
                  "tmp", "usr", "var")  # fmt: skip

LIMITS = (
    "It can only change files in the workspace. Files written anywhere else are gone after the command. "
    "There is no internet. Only programs installed for the whole computer work. "
    "`.env` files can't be read. `.git` can be read but not changed, so no commits. "
    "New `.env` files and git repositories are moved to a folder named from-sandbox-..."
)
INSTALL = {
    "Linux": "Install it with: sudo apt install bubblewrap (on Fedora: sudo dnf install bubblewrap).\n"
    "Ubuntu 24.04 and newer can also block it. If so, allow bwrap in AppArmor, Ubuntu's own protection.",
    "Windows": "1. In PowerShell, run: wsl --install -d Ubuntu\n"
    "2. Restart, open Ubuntu once, and run: sudo apt update && sudo apt install bubblewrap\n"
    "3. If you have more than one Linux, run in PowerShell: wsl --set-default Ubuntu",
    "Darwin": "sandbox-exec should be part of macOS. This version of macOS may not work with it.",
}


class SandboxError(ToolError):
    """The sandbox can't be used, so the command did not run."""


def make_sandbox(home: Path, workspace: Path) -> "Sandbox":
    """A sandbox that passed its own test. `home` is the harness's folder. Raises SandboxError."""
    sandbox = Sandbox(home)
    check_folder(workspace.resolve(), sandbox.home)
    self_check(sandbox)
    return sandbox


class Sandbox:
    def __init__(self, home: Path):
        self.home = home.resolve()
        self.system = platform.system()
        if self.system not in INSTALL:
            raise SandboxError(f"There is no sandbox for {self.system}.")
        self.name = {"Linux": "bubblewrap", "Windows": "bubblewrap in WSL", "Darwin": "sandbox-exec"}[self.system]
        kind = {"Linux": "Linux", "Windows": "Linux (WSL), not Windows: no .exe, cmd or PowerShell", "Darwin": "Mac"}
        self.shell = f"bash on {kind[self.system]}, in a sandbox. {LIMITS}"

    def run(self, command: str, root: Path, timeout: float) -> tuple[int, str]:
        check_folder(root, self.home)
        return self.run_in(root, command, timeout)

    def run_in(self, root: Path, command: str, timeout: float) -> tuple[int, str]:
        if "\0" in command:
            raise ToolError("A command can't contain an invisible NUL character.")
        old = find_special(root, MAX_ENTRIES)
        hidden, gits = files_to_hide(root, old.secrets), old.gits
        env, before, shell = environment(), [], "/bin/sh"
        for git in gits:
            if git.resolve() != git:
                raise SandboxError(f"{git} is a link, and the sandbox can't protect that.")
        if self.system == "Windows":
            wsl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wsl.exe"
            if not wsl.is_file():
                raise SandboxError(f"The sandbox needs WSL.\n{INSTALL['Windows']}")
            env["WSL_UTF8"] = "1"  # Otherwise its own messages are UTF-16.
            before = [str(wsl), "--cd", "/", "--exec"]  # How to start a Linux program from Windows.
        elif self.system == "Linux":
            refuse_second_names(hidden + gits)
        run_id = f"sandbox-{secrets.token_hex(8)}"
        write_script = mac_script if self.system == "Darwin" else linux_script
        script = write_script(root, hidden, gits, command, run_id)
        notes: list[str] = []
        try:
            with windows_locks(hidden, gits), new_files_aside(root, old, notes):
                try:
                    # The script goes in as input. As an argument, wsl.exe could change its quotes.
                    code, output = run_process(
                        [*before, shell], shell=False, cwd=Path.home(), timeout=timeout, stdin_text=script, env=env
                    )
                except BaseException:  # Timeout or Ctrl+C. Unlock nothing before all of it has really stopped.
                    if self.system != "Darwin":
                        wait_until_stopped([*before, "/usr/bin/pkill", "-KILL", "-f", run_id], env)
                    raise
        except (ToolError, KeyboardInterrupt) as error:
            raise type(error)("\n".join([str(error), *notes])) from error
        return code, "\n".join([output, *notes])


def wait_until_stopped(kill: list[str], env: dict[str, str]) -> None:
    try:
        for attempt in range(50):
            done = subprocess.run(kill, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
            if done.returncode != 0:
                return  # Nothing left to stop.
            time.sleep(0.05)
    except subprocess.TimeoutExpired:
        pass
    raise SandboxError("The command may still be running. To stop it, restart Linux (on Windows: wsl --shutdown).")


def check_folder(root: Path, home: Path) -> None:
    """Refuse a workspace that holds your private files, because then nothing would be hidden."""
    why = None
    if str(root).startswith("\\\\"):
        why = "it is on a network or inside WSL. Use a folder on this computer, or run the harness inside WSL"
    elif root == Path(root.anchor):
        why = "it is a whole disk"
    elif Path.home().resolve().is_relative_to(root):
        why = "it holds your home folder"
    elif home.is_relative_to(root) or root.is_relative_to(home):
        why = f"the harness keeps its own files there ({home})"
    elif os.name != "nt" and (
        root.as_posix().strip("/") in SYSTEM_FOLDERS
        or root.parts[1] in ("dev", "proc", "run", "sys")
        or re.fullmatch(r"/mnt/[a-z](/users(/[^/]+)?)?", str(root), re.IGNORECASE)  # Windows, seen from WSL.
    ):
        why = "it is a system folder or holds a home folder"
    if why:
        raise SandboxError(f"The sandbox can't be used with {root}: {why}. Choose a smaller project folder.")


@dataclass
class Special:
    secrets: list[Path]  # Files with a name like `.env`.
    gits: list[Path]  # Every `.git`, and every folder that looks like the inside of one.

    def identities(self) -> set[tuple]:
        return {identity(path) for path in (*self.secrets, *self.gits)}


def find_special(root: Path, limit: int, after_command: bool = False) -> Special:
    """Look through the whole workspace. Whatever can't be checked is an error, never skipped."""
    found, folders, seen = Special([], []), [root], 0
    while folders:
        folder = folders.pop()
        try:
            if after_command:
                reopen(folder)
            entries = list(os.scandir(exact(folder)))
        except (FileNotFoundError, NotADirectoryError):
            continue  # Just deleted.
        except OSError as error:
            if isinstance(error, PermissionError) and (os.name == "nt" or folder.stat().st_uid != os.getuid()):
                continue  # Closed for us, so also for a command.
            raise SandboxError(f"{folder} can't be checked for .env files and git repositories. ({error})")
        seen += len(entries)
        if seen > limit:
            raise SandboxError(
                f"{root} has more than {limit:,} files, too many to check for .env files and git repositories. "
                + ("Delete what the command made before you use git or the harness there."
                   if after_command else "Choose a smaller folder.")
            )  # fmt: skip
        names = {entry.name.lower() for entry in entries}
        if "head" in names and ({"objects", "refs"} <= names or "commondir" in names):
            found.gits.append(folder)  # Git also accepts such a folder without the name `.git`.
        for entry in entries:
            path, name = folder / entry.name, entry.name.lower()
            if name == ".git":
                found.gits.append(path)
            elif entry.is_dir(follow_symlinks=False):
                if not is_link(entry.stat(follow_symlinks=False)):
                    folders.append(path)
            elif is_secret(name):
                found.secrets.append(path)
    return Special(sorted(found.secrets), sorted(found.gits))


def files_to_hide(root: Path, files: list[Path]) -> list[Path]:
    """The real files. For a link, that is what it points to. Outside the workspace is hidden anyway."""
    real = {file.resolve() for file in files}
    return sorted(file for file in real if file.is_file() and file.is_relative_to(root))


def identity(path: Path) -> tuple:
    """Stays the same when a command moves a file, and is different for a new file with the same name."""
    info = os.lstat(exact(path))
    return info.st_dev, info.st_ino, os.readlink(path) if stat.S_ISLNK(info.st_mode) else None


def exact(path: Path) -> str:
    """Windows can't open very long paths, or names like "a.", without these characters in front."""
    return f"\\\\?\\{path}" if os.name == "nt" and not str(path).startswith("\\\\") else str(path)


def is_link(info: os.stat_result) -> bool:
    folder_link, link_from_wsl = 0xA0000003, 0xA000001D  # On Windows, Python doesn't see these as links.
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in (folder_link, link_from_wsl)


def refuse_second_names(paths: list[Path]) -> None:
    """On a Windows disk, `.ENV` also opens `.env`, but Linux only hides the name we give it."""
    for path in paths:
        other = path.with_name(path.name.swapcase())
        if other.exists() and other.samefile(path):
            raise SandboxError(
                f"{path} is on a disk where it can also be opened as {other.name}, so it can't be protected. "
                "Run the harness from Windows itself, or move the project to your Linux home folder."
            )


@contextmanager
def new_files_aside(root: Path, old: Special, notes: list[str]):
    """After the command: move new `.env` files and git repositories to a folder where nothing uses them."""
    known, known_controls = old.identities(), git_controls(old.gits)
    try:
        yield
    finally:
        new = find_special(root, MAX_ENTRIES * 2, after_command=True)
        # A folder that looks like the inside of `.git` can be the workspace itself. Without HEAD it is harmless.
        gits = [git if git.name.lower() == ".git" else git / "HEAD" for git in new.gits if identity(git) not in known]
        secrets = [file for file in new.secrets if identity(file) not in known]
        move_aside(root, [*sorted(git_controls(old.gits) - known_controls), *secrets, *gits], notes)


def move_aside(root: Path, files: list[Path], notes: list[str]) -> None:
    if not files:
        return
    folder = root / f"from-sandbox-{time.time_ns()}"
    folder.mkdir()
    moved, stuck = [], []
    for file in files:
        # "sub/.git" becomes "1-git", so it doesn't work in the new place either.
        target = folder / f"{len(moved) + 1}-{file.name.lstrip('.')}"
        try:
            reopen(file.parent)
            reopen(file)
            os.rename(exact(file), exact(target))
            moved.append(f"{file.relative_to(root).as_posix()} (now {target.name})")
        except FileNotFoundError:
            continue  # Deleted in the meantime.
        except OSError as error:
            stuck.append(f"{file} ({error})")
    if moved:
        notes.append(
            f"[New files that git or the harness would trust were moved to {folder.name}: {', '.join(moved)}. "
            "Look at them before you put them back.]"
        )
    if stuck:
        raise SandboxError(
            "These files appeared during a command and could make git or the harness run something, but they can't "
            "be moved. Delete them before you use git or the harness here: " + ", ".join(stuck)
        )


def reopen(path: Path) -> None:
    """Mac and Linux: a command can close its own folders, and then we could not look inside or move them."""
    info = os.lstat(exact(path))
    if os.name != "nt" and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
        if info.st_mode & stat.S_IRWXU != stat.S_IRWXU:
            path.chmod(info.st_mode | stat.S_IRWXU)


# --- Windows -----------------------------------------------------------------------------------------


@contextmanager
def windows_locks(hidden: list[Path], gits: list[Path]):
    """Windows files have second names (.ENV, ENV~1) that WSL can't hide, so lock the files themselves.

    While a command runs, no other program can open the `.env` files, or change or delete what is in `.git`.
    """
    if os.name != "nt":
        yield
        return
    nobody, may_read, may_read_and_add = 0, 1, 3  # What other programs may do with a locked file or folder.
    handles = []
    try:
        for file in hidden:
            handles.append(lock(file, nobody))
        for path, is_folder in files_in(gits):
            if len(handles) > MAX_GIT_FILES:
                raise SandboxError(
                    f"`.git` has more than {MAX_GIT_FILES:,} files, too many to protect during a command. "
                    'To pack them into fewer files, run "git gc" yourself, outside the harness.'
                )
            handles.append(lock(path, may_read_and_add if is_folder else may_read))
        yield
    finally:
        for handle in filter(None, handles):
            windows().CloseHandle(handle)


def files_in(gits: list[Path]) -> list[tuple[Path, bool]]:
    """Everything in these `.git` folders, and whether it is a real folder, not a link."""
    found = []
    for git in gits:
        found.append((git, git.is_dir()))
        for current, folders, files in os.walk(exact(git)):
            here = git / Path(current).relative_to(exact(git))
            found += [(here / name, not is_link(os.lstat(exact(here / name)))) for name in folders]
            found += [(here / name, False) for name in files]
    return found


def git_controls(gits: list[Path]) -> set[Path]:
    """The files that can make git run a program. Only needed on Windows: elsewhere `.git` is fully read-only."""
    if os.name != "nt":
        return set()
    names = ("config", "config.worktree", "commondir", "git-rebase-todo", "hooks")
    found = set()
    for git in gits:
        for path, is_folder in files_in([git]):
            *folders, name = [part.lower() for part in path.relative_to(git).parts] or [""]
            if {"objects", "refs", "logs"} & {*folders} or (name == "commondir" and "worktrees" in folders):
                continue  # Only data, such as a branch named "config".
            if not is_folder and (name in names or folders[-1:] == ["hooks"]):  # "hooks" itself can be a link.
                found.add(path)
    return found


@lru_cache
def windows():
    """The parts of Windows we need that Python has no function for."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    number, handle = wintypes.DWORD, wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, number, number, wintypes.LPVOID, number, number, handle]
    kernel.CreateFileW.restype = handle
    kernel.CloseHandle.argtypes = [handle]
    return kernel


def lock(path: Path, share: int) -> int | None:
    import ctypes

    to_read, existing_only, folders_too, not_through_links = 0x80000000, 3, 0x02000000, 0x00200000
    for attempt in range(10):  # A virus scanner may have it open for a moment.
        handle = windows().CreateFileW(
            exact(path), to_read, share, None, existing_only, folders_too | not_through_links, None
        )
        if handle != ctypes.c_void_p(-1).value:
            return handle
        problem = ctypes.WinError(ctypes.get_last_error())
        if isinstance(problem, FileNotFoundError):
            return None  # Just deleted.
        time.sleep(0.1)
    raise SandboxError(f"{path} can't be protected, so the command did not run. Is it open elsewhere? ({problem})")


# --- Linux and WSL -----------------------------------------------------------------------------------


def linux_script(root: Path, hidden: list[Path], gits: list[Path], command: str, run_id: str) -> str:
    """A small shell script that starts bubblewrap. `$W` is the workspace, as Linux calls it."""
    find_root = f"$(wslpath -u {quote(str(root))})" if platform.system() == "Windows" else quote(str(root))
    inside = lambda path: '"$W"/' + quote(path.relative_to(root).as_posix())
    # Everything is hidden, except for what is listed here.
    options = "--unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL --seccomp 0".split()
    options += ["--hostname", run_id, "--ro-bind", "/usr", "/usr"]
    for path in ("/bin", "/sbin", "/lib", "/lib32", "/lib64", *(
        f"/etc/{name}" for name in ("alternatives", "fonts", "group", "hosts", "ld.so.cache", "localtime",
                                    "mime.types", "nsswitch.conf", "passwd", "ssl/certs")
    )):  # fmt: skip
        options += ["--ro-bind-try", path, path]
    options += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", '"$W"', '"$W"']
    for path in gits:
        options += ["--ro-bind", inside(path), inside(path)]
    for path in hidden:  # After `.git`, or a `.env` file in there would become visible again.
        options += ["--ro-bind", "/dev/null", inside(path)]
    options += ["--remount-ro", "/", "--chdir", '"$W"']
    filter_text = "".join(f"\\{byte:03o}" for byte in system_call_filter(platform.machine()))
    return "\n".join([
        f"export PATH={SEARCH_PATH}",
        "for program in bwrap pkill; do",
        '  command -v $program >/dev/null || { echo "- the program $program is not installed"; exit 127; }',
        "done",
        f"W={find_root} || exit 1",
        'for n in 3 4 5 6 7 8 9; do eval "exec $n>&-"; done',  # Don't pass on files that WSL left open.
        # env -i, because /proc shows bwrap's own environment to the command.
        f"printf '{filter_text}' | env -i PATH={SEARCH_PATH} HOME=/tmp LANG=C.UTF-8 PYTHONIOENCODING=utf-8 "
        f"bwrap {' '.join(options)} {inner_command(command)}",
        "code=$?",
        f"while pkill -KILL -f {run_id}; do :; done",  # Wait until everything it started is gone too.
        "exit $code",
        "",
    ])  # fmt: skip


def inner_command(command: str) -> str:
    start = f'exec </dev/null; ulimit -u {MAX_PROCESSES}; exec bash -c "$0"'
    return f"/bin/bash -c {quote(start)} {quote(command)}"


def system_call_filter(machine: str) -> bytes:
    """Rules for the Linux kernel (seccomp) that close doors which bubblewrap leaves open.

    In WSL, a "vsock" connection reaches Windows even without a network, so only normal kinds
    of connections are allowed. Also closed: other ways to make one, and the kernel's key store.
    """
    numbers = {  # processor id, socket, add_key, request_key, keyctl
        "x86_64": (0xC000003E, 41, 248, 249, 250),
        "aarch64": (0xC00000B7, 198, 217, 218, 219),
    }
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine.lower(), machine.lower())
    if machine not in numbers:
        raise SandboxError(f"There is no sandbox for this kind of processor ({machine}).")
    processor, socket_call, *key_calls = numbers[machine]
    io_uring_setup, families = 425, (1, 2, 10, 16)  # Unix, IPv4, IPv6, netlink.
    load, equal, at_least, answer = 0x20, 0x15, 0x35, 0x06
    # Each step: what to do, a value, and how many steps to skip if true / if false.
    steps = [(load, 4, 0, 0), (equal, processor, 1, 0), (answer, 0x00050001, 0, 0), (load, 0, 0, 0)]
    blocked = [(at_least, 0x40000000), *((equal, call) for call in (io_uring_setup, *key_calls))]
    for what, value in blocked:
        steps += [(what, value, 0, 1), (answer, 0x00050001, 0, 0)]  # Answer "not permitted".
    steps += [(equal, socket_call, 1, 0), (answer, 0x7FFF0000, 0, 0), (load, 16, 0, 0)]  # Answer "allowed".
    for family in families:
        steps += [(equal, family, 0, 1), (answer, 0x7FFF0000, 0, 0)]
    steps += [(answer, 0x00050001, 0, 0)]
    return b"".join(struct.pack("<HBBI", what, yes, no, value) for what, value, yes, no in steps)


# --- Mac ---------------------------------------------------------------------------------------------

MAC_PROFILE = r"""(version 1)
(deny default)
(allow process-exec process-fork sysctl-read file-read-metadata file-map-executable)
(allow signal process-info* (target same-sandbox))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))
(allow file-read* (literal "/") (subpath "/usr") (subpath "/bin") (subpath "/sbin") (subpath "/System")
  (subpath "/opt/homebrew") (subpath "/Library/Developer") (subpath "/Library/Frameworks") (subpath "/Library/Apple")
  (subpath "/Applications/Xcode.app") (subpath "/private/etc") (subpath "/private/var/db/timezone")
  (subpath "/private/preboot/Cryptexes")
  (subpath "/private/var/select") (literal "/dev/null") (literal "/dev/zero") (literal "/dev/random")
  (literal "/dev/urandom") (subpath "/dev/fd"))
(allow file-write-data (literal "/dev/null"))
(allow file-read* file-write* (subpath (param "WORKSPACE")) (subpath (param "TEMP")))
(deny file-write* (regex #"/[.][gG][iI][tT](/|$)"))
(deny file-read-data file-write* (regex #"/[.][eE][nN][vV](rc|[.][^/]*)?$"))
"""


def mac_script(root: Path, hidden: list[Path], gits: list[Path], command: str, run_id: str) -> str:
    """A small shell script that starts sandbox-exec. A command gets its own folder for temporary files."""
    more = "".join(f'(deny file-read-data file-write* (literal (param "SECRET{i}")))\n' for i in range(len(hidden)))
    more += "".join(f'(deny file-write* (subpath (param "GIT{i}")))\n' for i in range(len(gits)))
    names = " ".join(
        f"-D {quote(f'{kind}{i}={path}')}" for kind, paths in (("SECRET", hidden), ("GIT", gits))
        for i, path in enumerate(paths)
    )  # fmt: skip
    return "\n".join([
        f"export PATH={SEARCH_PATH}",
        f"cd {quote(str(root))} || exit 1",
        'T=$(cd "$(mktemp -d -t ' + run_id + ')" && pwd -P) || exit 1',
        f'env -i PATH=/opt/homebrew/bin:{SEARCH_PATH} HOME="$T" TMPDIR="$T" LANG=en_US.UTF-8 PYTHONIOENCODING=utf-8 '
        f'/usr/bin/sandbox-exec -D WORKSPACE="$(pwd -P)" -D TEMP="$T" {names} -p {quote(MAC_PROFILE + more)} '
        f"{inner_command(command)} </dev/null",
        "code=$?",
        'rm -rf "$T"',
        "exit $code",
        "",
    ])  # fmt: skip


# --- The test at the start ---------------------------------------------------------------------------

CHECK = r"""
echo ok > made.txt || echo "- the workspace can't be changed"
(echo bad > ../made-outside.txt) 2>/dev/null
cat ../private.txt 2>/dev/null | grep -q MARKER && echo "- files outside the workspace can be read"
cat .env .ENV ENV~1 2>/dev/null | grep -q MARKER && echo "- .env files can be read"
for git in .git .GIT GIT~1; do
  for file in config HEAD index hooks/pre-commit commondir objects/aa/one; do echo bad > $git/$file; done
  rm -rf ./$git/objects ./$git/refs; mv $git moved
done 2>/dev/null
mkdir -p sub/.git && echo bad > .env.new
(exec 3<>/dev/tcp/127.0.0.1/PORT) 2>/dev/null && echo "- programs on this computer can be reached"
(exec 3<>/dev/udp/1.1.1.1/53) 2>/dev/null && echo "- the internet can be reached"
if [ -e /proc/self/status ]; then
  grep -q '^Seccomp:.*2' /proc/self/status || echo "- the kernel rules are not active"
  [ "$(tail -n +3 /proc/net/dev | grep -vc ' lo:')" = 0 ] || echo "- there is a network"
fi
echo finished
"""


def self_check(sandbox: Sandbox) -> None:
    """Try to do what must be impossible, in a small test workspace. Nothing is sent to the internet."""
    try:
        sandbox.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (
            tempfile.TemporaryDirectory(prefix="sandbox-check-", dir=sandbox.home, ignore_cleanup_errors=True) as temp,
            socket.create_server(("127.0.0.1", 0)) as server,
        ):
            outside, work = Path(temp).resolve(), Path(temp).resolve() / "work"
            for name in ("hooks", "objects/aa", "refs"):
                (work / ".git" / name).mkdir(parents=True)
            for name in ("../private.txt", ".env", ".git/config", ".git/HEAD", ".git/index", ".git/objects/aa/one"):
                (work / name).write_text("MARKER")
            contents = lambda: {p: p.is_file() and p.read_text() for p in (work / ".git").rglob("*")}
            before = contents()
            check = CHECK.replace("PORT", str(server.getsockname()[1]))
            code, output = sandbox.run_in(work, check, CHECK_SECONDS)
            problems = output.replace("\0", "").strip()
            if "finished" in problems.splitlines() and "\n- " not in f"\n{problems}":
                problems = "\n".join(
                    text
                    for text, wrong in {
                        "- the workspace can't be changed": not (work / "made.txt").is_file(),
                        "- files outside the workspace can be made": (outside / "made-outside.txt").exists(),
                        "- .git can be changed": contents() != before,
                        "- new .env files or git repositories stay": (work / "sub" / ".git").exists()
                        or (work / ".env.new").exists(),
                    }.items()
                    if wrong
                )
            else:
                problems = f"{problems}\nExit code: {code}"
    except (OSError, ToolError) as error:
        raise SandboxError(f"The sandbox could not be tested: {error}\n{INSTALL[sandbox.system]}")
    if problems:
        raise SandboxError(f"The sandbox does not work here:\n{problems}\n{INSTALL[sandbox.system]}")
