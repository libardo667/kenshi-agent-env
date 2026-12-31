"""The game computer's half of ``./dev remote``.

``remote.py`` sends this file over SSH and runs it from standard input, so it
works whatever version of the project is checked out there. That is also why it
imports nothing from the package and stays compatible with Python 3.10, the
system Python of the WSL release the live setup uses.

It never infers a state it could not read. A failed Windows query is an error,
not "Kenshi is closed".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SYSTEM32 = "/mnt/c/Windows/System32"
POWERSHELL = f"{SYSTEM32}/WindowsPowerShell/v1.0/powershell.exe"
DEPLOYED_REF = "refs/kae/deployed"
INCOMING_REF = "refs/kae/incoming"
AGENT_COMMAND = re.compile(r"kenshi_agent(?:\.tooling\.live_dev|\.cli)?\"?\s+run\b")
FAILED = 4
OBJECTIVE_WAIT_SECONDS = 30.0

# The windows Kenshi shows only once it has crashed, as in ``terminal_state.py``.
CRASH_WINDOW_TITLES = frozenset(
    {"bad stuff", "kenshi has crashed", "re_kenshi crash reporter"}
)

# A crash window need not be its process's main window, so every visible window
# is read. That takes compiled code, which is only worth it while Kenshi runs.
_VISIBLE_TITLES = (
    "Add-Type 'using System;using System.Collections.Generic;using System.Text;"
    "using System.Runtime.InteropServices;public class KaeWindows{"
    "delegate bool Each(IntPtr w,IntPtr p);"
    "[DllImport(\"user32.dll\")]static extern bool EnumWindows(Each e,IntPtr p);"
    "[DllImport(\"user32.dll\")]static extern bool IsWindowVisible(IntPtr w);"
    "[DllImport(\"user32.dll\",CharSet=CharSet.Unicode)]"
    "static extern int GetWindowText(IntPtr w,StringBuilder s,int n);"
    "public static string[] Titles(){var all=new List<string>();"
    "EnumWindows((w,p)=>{var s=new StringBuilder(512);"
    "if(IsWindowVisible(w)&&GetWindowText(w,s,512)>0)all.Add(s.ToString());return true;},"
    "IntPtr.Zero);return all.ToArray();}}';"
    "$titles=@([KaeWindows]::Titles())"
)

_WINDOWS_QUERY = (
    "$ErrorActionPreference='Stop';"
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "$p=@(Get-CimInstance Win32_Process -Filter "
    "\"Name='Kenshi_x64.exe' OR Name='python.exe'\" |"
    " Select-Object ProcessId,Name,CommandLine);"
    "$titles=@();if($p.Name -contains 'Kenshi_x64.exe'){" + _VISIBLE_TITLES + "};"
    "ConvertTo-Json -Compress -InputObject ([pscustomobject]@{"
    "local_app_data=[Environment]::GetFolderPath('LocalApplicationData');"
    "titles=$titles;"
    "processes=$p})"
)


class HostError(RuntimeError):
    """A plain-language reason this computer could not do what was asked."""


def say(message: str) -> None:
    print(message, flush=True)


class Host:
    def __init__(self, request: dict[str, Any]) -> None:
        self.repo = Path(request["repo"]).expanduser().resolve()
        if not (self.repo / "dev").is_file():
            raise HostError(f"There is no kenshi-agent-env checkout at {self.repo}.")
        self.kenshi_dir = Path(request["kenshi_dir"])
        self.powershell = str(request.get("powershell") or POWERSHELL)
        self.state = self.repo / "runs" / ".remote"
        self._windows: dict[str, Any] | None = None
        os.environ["PATH"] = os.pathsep.join(
            [
                str(Path.home() / ".local" / "bin"),
                os.environ.get("PATH", ""),
                SYSTEM32,
                str(Path(POWERSHELL).parent),
            ]
        )

    # -- Windows ---------------------------------------------------------

    def _query_windows(self) -> dict[str, Any] | None:
        try:
            result = subprocess.run(
                [self.powershell, "-NoProfile", "-Command", _WINDOWS_QUERY],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
            )
            if result.returncode != 0:
                return None
            payload = json.loads(result.stdout.decode("utf-8-sig"))
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        if not isinstance(payload, dict) or not all(
            isinstance(payload.get(key), list) for key in ("processes", "titles")
        ):
            return None
        return payload

    def windows(self, *, refresh: bool = False) -> dict[str, Any]:
        """Kenshi and Python processes on Windows, or an error; never a guess."""

        if self._windows is not None and not refresh:
            return self._windows
        payload = None
        # An SSH session has no Windows bridge of its own, and a run started
        # here must keep one after the session ends. Prefer the oldest: it
        # belongs to WSL itself, while later ones close with their window.
        for socket in sorted(
            Path("/run/WSL").glob("*_interop"),
            key=lambda path: int(path.name.partition("_")[0]),
        ):
            os.environ["WSL_INTEROP"] = str(socket)
            payload = self._query_windows()
            if payload is not None:
                break
        else:
            payload = self._query_windows()
        if payload is None:
            raise HostError(
                "WSL is running but Windows did not answer from it. Open a WSL window "
                "on the laptop, then try again."
            )
        self._windows = payload
        if not os.environ.get("WSL_DISTRO_NAME"):
            root = self._text("wslpath", "-w", "/")
            parts = [part for part in root.split("\\") if part]
            if len(parts) >= 2:
                os.environ["WSL_DISTRO_NAME"] = parts[1]
        return payload

    def game_running(self) -> bool:
        return any(
            str(process.get("Name", "")).lower() == "kenshi_x64.exe"
            for process in self.windows()["processes"]
        )

    def game_crashed(self) -> bool:
        """Whether Kenshi's own crash window is up. The process stays until it is closed."""

        return self.game_running() and any(
            str(title).strip().casefold() in CRASH_WINDOW_TITLES
            for title in self.windows()["titles"]
        )

    def close_crashed_game(self) -> None:
        """Clear a crashed Kenshi away. It holds nothing that could still be saved."""

        self.step(
            "Keep the crash evidence and close Kenshi", "./dev", "recover", "--dismiss-crash"
        )
        self.windows(refresh=True)
        if self.game_running():
            raise HostError("Kenshi crashed and is still open. Close it on the laptop.")

    def windows_agents(self) -> list[int]:
        return [
            int(process["ProcessId"])
            for process in self.windows()["processes"]
            if AGENT_COMMAND.search(str(process.get("CommandLine") or ""))
        ]

    def local_app_data(self) -> Path:
        return Path(self._text("wslpath", self.windows()["local_app_data"]))

    # -- Runs ------------------------------------------------------------

    def wrappers(self) -> dict[int, str | None]:
        """Live ``./dev run`` processes of this checkout, with their run IDs."""

        found: dict[int, str | None] = {}
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                argv = (entry / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
                if Path(os.readlink(entry / "cwd")) != self.repo:
                    continue
            except OSError:
                continue
            # `python3 ./dev run ...`: the script is one of the first two words.
            for index in range(min(2, len(argv) - 1)):
                if Path(argv[index]).name == "dev" and argv[index + 1] == "run":
                    # The last one wins, as it does in argparse.
                    named = [
                        argv[place + 1]
                        for place, word in enumerate(argv[:-1])
                        if word == "--run-id"
                    ]
                    found[int(entry.name)] = named[-1] if named else None
        return found

    def refuse_during_run(self) -> None:
        wrappers = self.wrappers()
        if wrappers or self.windows_agents():
            name = next((run_id for run_id in wrappers.values() if run_id), "An agent run")
            raise HostError(f"{name} is still going. Use './dev remote pause' first.")

    def latest_run(self) -> str | None:
        logs = sorted(self.state.glob("*.log"), key=lambda path: path.stat().st_mtime)
        return logs[-1].stem if logs else None

    def run_being_written(self) -> str | None:
        """The run in progress, for one started without a name of its own.

        Judged by its log growing. The newest folder may be of a run that is
        over, while the one in progress has not made its own yet.
        """

        def sizes() -> dict[Path, int]:
            return {
                path: path.stat().st_size
                for path in (self.repo / "runs").glob("*/events.jsonl")
            }

        before = sizes()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            time.sleep(0.2)
            for path, size in sizes().items():
                if size > before.get(path, 0):
                    return path.parent.name
        return None

    # -- Game state ------------------------------------------------------

    def _read_telemetry(self) -> dict[str, Any] | None:
        path = self.local_app_data() / "KenshiAgent" / "telemetry.latest.json"
        try:
            payload = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def game(self) -> dict[str, Any]:
        """What the game is doing, judged by whether the mod is still writing.

        Comparing two samples avoids trusting that two clocks agree.
        """

        if not self.game_running():
            return {"state": "closed"}
        if self.game_crashed():
            return {"state": "crashed"}
        first = self._read_telemetry()
        deadline = time.monotonic() + 4.0
        latest = first
        while time.monotonic() < deadline:
            time.sleep(0.25)
            latest = self._read_telemetry() or latest
            if first is None:
                first = latest
            elif latest and latest.get("sequence") != first.get("sequence"):
                break
        else:
            return {"state": "silent"}
        assert latest is not None
        world = latest.get("game") or {}
        if not world.get("loaded"):
            return {"state": "no_world"}
        return {
            "state": "paused" if world.get("paused") is True else "playing",
            "location": world.get("location_name"),
            "money": world.get("money"),
            "squad": [
                {
                    "name": member.get("name"),
                    "conscious": member.get("conscious"),
                    "can_act": member.get("can_act"),
                }
                for member in latest.get("roster") or []
            ],
        }

    # -- Code and mod ----------------------------------------------------

    def _text(self, *command: str) -> str:
        result = subprocess.run(
            command, cwd=self.repo, stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
        if result.returncode != 0:
            raise HostError(f"{command[0]} failed: {result.stderr.strip()}")
        return result.stdout.strip()

    def git(self, *arguments: str) -> str:
        return self._text("git", *arguments)

    def step(self, label: str, *command: str) -> None:
        say(f"==> {label}")
        result = subprocess.run(command, cwd=self.repo, stdin=subprocess.DEVNULL)
        if result.returncode != 0:
            raise HostError(f"{label} failed with exit code {result.returncode}.")

    def powershell_script(self, label: str, script: str, *arguments: str) -> None:
        self.step(
            label,
            self.powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            self._text("wslpath", "-w", str(self.repo / "scripts" / script)),
            *arguments,
        )

    def require_kenshi(self) -> None:
        if not any(
            (self.kenshi_dir / name).is_file() for name in ("kenshi_x64.exe", "Kenshi_x64.exe")
        ):
            raise HostError(
                f"Kenshi is not at {self.kenshi_dir}. Set kenshi_dir in remote.local.toml."
            )

    @property
    def mod_directory(self) -> Path:
        return self.kenshi_dir / "mods" / "KenshiAgentTelemetry"

    def _installed_mod_hash(self) -> str | None:
        try:
            dll = (self.mod_directory / "KenshiAgentTelemetry.dll").read_bytes()
        except OSError:
            return None
        return hashlib.sha256(dll).hexdigest()

    def _record(self, name: str) -> dict[str, Any]:
        try:
            payload = json.loads((self.state / f"{name}.json").read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write_record(self, name: str, payload: dict[str, Any]) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        temporary = self.state / f"{name}.json.tmp"
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(self.state / f"{name}.json")

    def _native_tree(self, revision: str) -> str:
        return self.git("rev-parse", f"{revision}:native")

    def _dependencies(self, revision: str) -> dict[str, str]:
        return {
            name: self.git("rev-parse", f"{revision}:{name}")
            for name in ("pyproject.toml", "uv.lock")
        }

    def mod_matches(self, revision: str) -> bool:
        record = self._record("mod")
        return bool(record) and record == {
            "dll": self._installed_mod_hash(),
            "source": self._native_tree(revision),
        }

    def packages_match(self, revision: str) -> bool:
        record = self._record("dependencies")
        return not record or record == self._dependencies(revision)

    def running_mods_commit(self) -> str:
        """A commit that understands the mod Kenshi has open.

        Usually the one checked out. After a deploy that got no further than the
        checkout it is an earlier one.
        """

        head = self.git("rev-parse", "HEAD")
        record = self._record("mod")
        if not record or record["dll"] != self._installed_mod_hash() or self.mod_matches(head):
            return head
        for commit in self.git("log", "--format=%H", head, "--", "native").splitlines():
            if self._native_tree(commit) == record["source"]:
                return commit
        return head

    def quicksave_and_close(self) -> None:
        """Close Kenshi with the code its open mod was built from.

        The new commit may not be able to read what that mod reports, and code
        that cannot read the game cannot save it either.
        """

        commit = self.running_mods_commit()
        if not self.can_quicksave(commit):
            raise HostError(
                "The code Kenshi's mod was built from cannot quicksave before closing it. "
                "Nothing was changed. Save and close Kenshi on the laptop, then deploy again."
            )
        head = self.git("rev-parse", "HEAD")
        if commit != head:
            self.git("checkout", "--quiet", "--force", "--detach", commit)
        try:
            self.step(
                "Quicksave and close Kenshi", "./dev", "stop", "--save", "--timeout", "30"
            )
            self.windows(refresh=True)
            if self.game_running():
                raise HostError("Kenshi is still open, so nothing was replaced.")
        finally:
            if commit != head:
                self.git("checkout", "--quiet", "--force", "--detach", head)

    def can_quicksave(self, revision: str) -> bool:
        """Ask that commit's own ``./dev`` parser, which is what will be run."""

        try:
            parser = self.git("show", f"{revision}:src/kenshi_agent/tooling/dev_cli.py")
        except HostError:
            return False
        return (
            subprocess.run(
                ["python3", "-"],
                input=f"{parser}\nbuild_parser().parse_args(['stop', '--save'])\n",
                capture_output=True,
                text=True,
            ).returncode
            == 0
        )

    def _known_versions(self, target: str, path: str) -> set[str]:
        """Every version of one path the incoming commits contain, "" for absent."""

        known = {
            subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", f"{target}:{path}"],
                cwd=self.repo,
                capture_output=True,
                text=True,
            ).stdout.strip()
        }
        history = self.git(
            "log", "--format=", "--raw", "--no-abbrev", "--no-renames", "-m",
            f"HEAD..{target}", "--", f":(literal){path}",
        )  # fmt: skip
        for line in history.splitlines():
            if line.startswith(":"):
                blob = line.split()[3]
                known.add("" if set(blob) == {"0"} else blob)
        return known

    def _hidden_by_ignore(self, target: str) -> list[str]:
        """Ignored local files standing where the new commit puts its own."""

        added = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z", "HEAD", target],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        found = []
        for path in filter(None, added.split("\0")):
            place = self.repo
            for part in Path(path).parts:
                place = place / part
                if place.is_symlink() or (place.exists() and not place.is_dir()):
                    found.append(str(place.relative_to(self.repo)))
                    break
            else:
                if place.is_dir():
                    found.append(path)
        return [
            path
            for path in found
            if not self.git("ls-files", "--cached", "--", f":(literal){path}")
        ]

    def refuse_to_lose_work(self, target: str) -> None:
        """Allow replacing local files only where the incoming history holds them."""

        if subprocess.run(
            ["git", "diff", "--cached", "--quiet"], cwd=self.repo
        ).returncode != 0:
            raise HostError("The laptop checkout has staged changes. Commit them there first.")
        entries = subprocess.run(
            ["git", "status", "--porcelain=v1", "--no-renames", "--untracked-files=all", "-z"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        paths = [entry[3:] for entry in entries.split("\0") if entry]
        paths += [path for path in self._hidden_by_ignore(target) if path not in paths]
        different = []
        for path in paths:
            local = self.repo / path
            if local.is_file() and not local.is_symlink():
                current = self.git("hash-object", "--", path)
            elif local.exists() or local.is_symlink():
                current = "not a plain file"
            else:
                current = ""
            if current not in self._known_versions(target, path):
                different.append(path)
        if different:
            shown = "\n  ".join(different[:10])
            more = f"\n  and {len(different) - 10} more" if len(different) > 10 else ""
            raise HostError(
                "The laptop has work this commit does not contain, so nothing was changed:"
                f"\n  {shown}{more}"
            )
        holders = self.git("for-each-ref", "--contains", "HEAD", "--format=%(refname)")
        if not holders:
            raise HostError(
                "The laptop has commits that are on no branch. Put them on a branch there first."
            )


def status(host: Host, request: dict[str, Any]) -> int:
    del request
    wrappers = host.wrappers()
    run_id = next(iter(wrappers.values()), None)
    print(
        json.dumps(
            {
                "commit": host.git("log", "-1", "--format=%h %s"),
                "local_changes": len(
                    host.git("status", "--porcelain", "--untracked-files=all").splitlines()
                ),
                "mod_matches": host.mod_matches("HEAD"),
                "packages_match": host.packages_match("HEAD"),
                "agent_running": bool(wrappers or host.windows_agents()),
                "run_id": run_id,
                "latest_run": host.latest_run(),
                "game": host.game(),
            }
        )
    )
    return 0


def locate(host: Host, request: dict[str, Any]) -> int:
    del request
    print(json.dumps({"repo": str(host.repo)}))
    return 0


def install(host: Host, request: dict[str, Any]) -> int:
    target = host.git("rev-parse", "--verify", f"{INCOMING_REF}^{{commit}}")
    if target != request["commit"]:
        raise HostError("The commit that arrived is not the one that was sent. Try again.")
    host.require_kenshi()
    host.refuse_during_run()
    host.refuse_to_lose_work(target)
    build_mod = not host.mod_matches(target)
    if host.game_crashed():
        host.close_crashed_game()
    if build_mod and host.game_running() and not request["close_game"]:
        raise HostError(
            "This commit needs a new build of the mod, and Kenshi has the old one open. "
            "Nothing was changed. Add --close-game to quicksave and close it first."
        )
    if build_mod and host.game_running():
        host.quicksave_and_close()
    dependencies = host._record("dependencies") or host._dependencies("HEAD")
    # Recorded before the checkout moves, so a failure later is still visible.
    host._write_record("dependencies", dependencies)

    host.git("checkout", "--quiet", "--force", "--detach", target)
    host.git("update-ref", DEPLOYED_REF, target)
    say(f"==> Code is at {host.git('log', '-1', '--format=%h %s')}")

    wanted = host._dependencies(target)
    if dependencies != wanted:
        host.step(
            "Update Python packages in WSL",
            "uv", "sync", "--frozen", "--extra", "dev", "--extra", "evogen",
        )
        host.powershell_script(
            "Update Python packages on Windows", "bootstrap_live_windows.ps1", "-WithOpenAI"
        )
        host._write_record("dependencies", wanted)

    if not build_mod:
        say("==> The installed mod already matches this code")
        return 0
    built = host.local_app_data() / "KenshiAgent/build/native/bin/KenshiAgentTelemetry.dll"
    host.powershell_script("Build and test the mod", "build_native.ps1")
    host.powershell_script(
        "Collect the mod files", "stage_native.ps1", "-BuiltDll", host._text(
            "wslpath", "-w", str(built)
        )
    )
    host.mod_directory.mkdir(parents=True, exist_ok=True)
    for staged in sorted((host.repo / "staging" / "KenshiAgentTelemetry").iterdir()):
        shutil.copyfile(staged, host.mod_directory / staged.name)
    host.step(
        "Check the installed mod against its source",
        "uv", "run", "--frozen", "--no-sync", "python", "scripts/check_native_provenance.py",
        "--built", str(built),
        "--installed", str(host.mod_directory / "KenshiAgentTelemetry.dll"),
    )
    host._write_record(
        "mod", {"dll": host._installed_mod_hash(), "source": host._native_tree(target)}
    )
    return 0


def _run_has_started(events: Path) -> bool:
    try:
        with events.open("rb") as handle:
            opening = handle.read(65536)
    except OSError:
        return False
    return any(
        line.startswith(b'{"event_type":"run_started"') for line in opening.splitlines()
    )


def start(host: Host, request: dict[str, Any]) -> int:
    run_id = request["run_id"]
    host.require_kenshi()
    host.refuse_during_run()
    if not host.packages_match("HEAD"):
        raise HostError(
            "The Python packages on the laptop were not updated for its current code. "
            "Run './dev remote deploy' first."
        )
    for path, blob in request["files"].items():
        if not (host.repo / path).is_file() or host.git("hash-object", "--", path) != blob:
            raise HostError(
                f"{path} is not the same on the laptop. Commit it and run './dev remote deploy'."
            )
    if not host.mod_matches("HEAD"):
        raise HostError(
            "The mod installed in Kenshi was not built from the laptop's current code. "
            "Run './dev remote deploy' first."
        )
    host.state.mkdir(parents=True, exist_ok=True)
    log = host.state / f"{run_id}.log"
    if log.exists() or (host.repo / "runs" / run_id).exists():
        raise HostError(f"There is already a run called {run_id}.")
    if host.game_crashed():
        host.close_crashed_game()
    exit_file = host.state / f"{run_id}.exit"
    with log.open("wb") as output:
        subprocess.Popen(
            [
                "sh", "-c", '"$@"; echo $? > "$0"', str(exit_file),
                "python3", "./dev", "run", *request["arguments"],
            ],
            cwd=host.repo,
            env={**os.environ, **request["environment"]},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    say(f"Starting {run_id} from {host.git('log', '-1', '--format=%h %s')}...")
    # Only the run's own run_started event means the agent has the game. A live
    # process may still be launching Kenshi or already recovering from a
    # failure, and the event log exists before setup has been checked.
    events = host.repo / "runs" / run_id / "events.jsonl"
    deadline = time.monotonic() + request["wait"]
    while not _run_has_started(events):
        if exit_file.exists():
            say(log.read_text("utf-8", "replace").rstrip())
            raise HostError(
                f"{run_id} ended before the agent began (exit {exit_file.read_text().strip()})."
            )
        if time.monotonic() > deadline:
            say("It is still launching. './dev remote watch' shows how far it has got.")
            return 0
        if os.getppid() == 1:  # the SSH session is gone; the run is not
            return FAILED
        time.sleep(0.2)
    say("The agent is running.")
    return 0


def follow(host: Host, request: dict[str, Any]) -> int:
    """Copy a run's console output from a byte offset until the run is over."""

    run_id = request["run_id"]
    log = host.state / f"{run_id}.log"
    if not log.is_file():
        raise HostError(f"There is no remote run called {run_id}.")
    exit_file = host.state / f"{run_id}.exit"
    with log.open("rb") as source:
        source.seek(request["offset"])
        absent = 0
        while True:
            # Sampled before reading: output written before the exit is not lost.
            # The exit record lands just after the process goes, so allow for that.
            absent = 0 if run_id in host.wrappers().values() else absent + 1
            over = exit_file.exists() or absent > 4
            while chunk := source.read(65536):
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
            if over:
                break
            if os.getppid() == 1:  # the SSH session is gone
                return FAILED
            time.sleep(0.5)
    return 0


def outcome(host: Host, request: dict[str, Any]) -> int:
    run_id = request["run_id"] or host.latest_run()
    code = None
    if run_id is not None:
        try:
            code = int((host.state / f"{run_id}.exit").read_text())
        except (OSError, ValueError):
            code = None
    print(json.dumps({"run_id": run_id, "exit": code}))
    return 0


def objective(host: Host, request: dict[str, Any]) -> int:
    """Give the agent that is running something else to do."""

    text = " ".join(request["objective"].split())
    if not text:
        raise HostError("The objective is empty.")
    if len(text) > 1000:
        raise HostError(f"The objective is {len(text)} characters long; at most 1000 fit.")
    wrappers = host.wrappers()
    if not wrappers:
        raise HostError("No agent is running. Start one with this as its --objective.")
    run_id = next(iter(wrappers.values())) or host.run_being_written()
    if run_id is None:
        raise HostError("The run is still starting. Try again once the agent is playing.")
    folder = host.repo / "runs" / run_id
    events = folder / "events.jsonl"
    if not _run_has_started(events):
        raise HostError(f"{run_id} is still starting. Try again once the agent is playing.")
    request_id = uuid.uuid4().hex
    heard = events.stat().st_size
    temporary = folder / "objective.json.tmp"
    temporary.write_text(
        json.dumps({"request_id": request_id, "objective": text}), encoding="utf-8"
    )
    temporary.replace(folder / "objective.json")
    deadline = time.monotonic() + request["wait"]
    received = False
    while time.monotonic() < deadline:
        # Looked at before reading: a run may be asked and end straight after.
        over = not host.wrappers()
        with events.open("rb") as handle:
            handle.seek(heard)
            news = [line for line in handle.read().splitlines() if request_id.encode() in line]
        # The run holding it is not the agent having been asked with it.
        if any(b'"objective_shown"' in line for line in news):
            say(f"The agent has it, in {run_id}.")
            return 0
        received = received or bool(news)
        if over:
            raise HostError(
                f"{run_id} ended before the agent was asked with the new objective. "
                "Start another with this as its --objective."
            )
        time.sleep(0.2)
    if received:
        raise HostError(
            f"{run_id} has the new objective but has not put it to the agent yet. It will "
            "when it next asks the agent anything, unless the run ends first."
        )
    raise HostError(
        f"The new objective is waiting for {run_id}, but the run has not picked it up. "
        "It may be running code from before this command existed."
    )


def pause(host: Host, request: dict[str, Any]) -> int:
    wrappers = host.wrappers()
    if wrappers:
        for pid in wrappers:
            os.kill(pid, signal.SIGTERM)
        say("Stopping the agent and pausing Kenshi...")
        deadline = time.monotonic() + request["timeout"]
        while host.wrappers():
            if time.monotonic() > deadline:
                raise HostError(
                    "The agent has not stopped. Press F12 on the laptop to stop it there."
                )
            time.sleep(0.2)
        host.windows(refresh=True)
    if agents := host.windows_agents():
        raise HostError(
            f"An agent is running directly on Windows (process {agents[0]}), outside "
            "./dev. Press F12 on the laptop to stop it."
        )
    game = host.game()
    if game["state"] == "playing":
        host.step("Pause Kenshi", "./dev", "recover")
        game = host.game()
    if game["state"] == "closed":
        say("No agent is running, and Kenshi is closed.")
    elif game["state"] == "crashed":
        say("No agent is running, and Kenshi has crashed. The next start or deploy closes it.")
    elif game["state"] == "paused":
        say("No agent is running, and Kenshi is paused.")
    elif game["state"] == "no_world":
        say("No agent is running, and Kenshi is open with no world loaded.")
    elif game["state"] == "silent":
        raise HostError(
            "No agent is running, but Kenshi is open and the mod has stopped reporting, "
            "so I can't confirm it is paused."
        )
    else:
        raise HostError("The agent stopped but Kenshi is still playing. Pause it on the laptop.")
    return 0


VERBS = {
    "status": status,
    "locate": locate,
    "install": install,
    "start": start,
    "follow": follow,
    "outcome": outcome,
    "objective": objective,
    "pause": pause,
}


def main(argv: list[str]) -> int:
    request = json.loads(argv[0])
    try:
        return VERBS[request["verb"]](Host(request), request)
    except HostError as exc:
        print(str(exc), file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
