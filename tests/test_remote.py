"""``./dev remote`` end to end, against a stand-in for the game computer.

Only the edges are fake: ``ssh`` runs its command locally, and small scripts
answer for Windows, Kenshi and ``./dev run``. Git, both halves of the remote
command, process discovery and signals are real.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from kenshi_agent.objective_inbox import ObjectiveInbox
from kenshi_agent.terminal_state import CRASH_WINDOW_TITLES
from kenshi_agent.tooling import dev_cli, remote_host

pytestmark = pytest.mark.skipif(os.name == "nt", reason="./dev remote runs from Linux or WSL")

ROOT = Path(__file__).resolve().parents[1]

SSH = """#!/bin/sh
# Drop the options and the host, then run the rest here, as sshd would.
printf '%s\\n' "$*" >> "$FAKE/ssh.log"
while [ $# -gt 0 ]; do
  case "$1" in
    -E) errors="$2"; shift 2;;
    -o|-p) shift 2;;
    -*) shift;;
    *) break;;
  esac
done
shift
if [ -e "$FAKE/refuse" ]; then
  echo "connect to host 127.0.0.1 port 2222: Connection refused" > "$errors"
  exit 255
fi
case "$*" in
  *'"follow"'*)
    if [ -e "$FAKE/drop-follow" ]; then
      rm "$FAKE/drop-follow"
      sh -c "$*" | head -c 25
      exit 255
    fi;;
esac
cd /
exec sh -c "$*"
"""

UV = """#!/bin/sh
echo "uv $1" >> "$FAKE/steps.log"
[ ! -e "$FAKE/uv-broken" ]
"""

POWERSHELL = """#!/usr/bin/env python3
import json, os, pathlib, shutil, sys
fake = pathlib.Path(os.environ["FAKE"])
appdata = fake / "appdata"
if "-Command" in sys.argv:
    if (fake / "windows-broken").exists():
        sys.exit(1)
    processes = []
    if (fake / "game-open").exists():
        processes.append({"ProcessId": 1, "Name": "Kenshi_x64.exe", "CommandLine": "x"})
    if (fake / "stray-agent").exists():
        processes.append({"ProcessId": 77, "Name": "python.exe",
            "CommandLine": '"C:\\\\v\\\\python.exe" -u -m kenshi_agent.tooling.live_dev run'})
    print(json.dumps({
        "local_app_data": str(appdata),
        "processes": processes,
        "titles": ["Kenshi has crashed - Lo-Fi Games forum - Browser", "Steam - Error"]
            + ((fake / "crash-window").read_text().splitlines()
               if (fake / "crash-window").exists() else []),
    }))
    sys.exit(0)
script = pathlib.Path(sys.argv[sys.argv.index("-File") + 1])
with (fake / "steps.log").open("a") as log:
    log.write(script.name + "\\n")
if script.name == "build_native.ps1":
    if (fake / "build-broken").exists():
        sys.exit(1)
    built = appdata / "KenshiAgent/build/native/bin/KenshiAgentTelemetry.dll"
    built.parent.mkdir(parents=True, exist_ok=True)
    built.write_bytes(pathlib.Path("native/mod.cpp").read_bytes())
if script.name == "stage_native.ps1":
    staged = pathlib.Path("staging/KenshiAgentTelemetry")
    staged.mkdir(parents=True, exist_ok=True)
    shutil.copy(sys.argv[sys.argv.index("-BuiltDll") + 1], staged)
"""

DEV = """#!/usr/bin/env python3
import json, os, pathlib, signal, sys, time
fake = pathlib.Path(os.environ["FAKE"])
command = sys.argv[1]
with (fake / "steps.log").open("a") as log:
    log.write("dev " + " ".join(sys.argv[1:]) + "\\n")
if command == "stop":
    # Like the real thing, it cannot save a game whose mod it does not understand.
    installed = fake.parent / "Kenshi/mods/KenshiAgentTelemetry/KenshiAgentTelemetry.dll"
    if installed.exists() and installed.read_text() != pathlib.Path("native/mod.cpp").read_text():
        sys.exit(4)
    (fake / "game-open").unlink()
if command == "recover" and not (fake / "stuck-playing").exists():
    (fake / "playing").unlink(missing_ok=True)
if "--dismiss-crash" in sys.argv and not (fake / "stuck-crash").exists():
    (fake / "crash-window").unlink()
    (fake / "game-open").unlink()
if command == "run":
    def stop(*_):
        if not (fake / "stuck-playing").exists():
            (fake / "playing").unlink(missing_ok=True)
        sys.exit(143)
    signal.signal(signal.SIGTERM, stop)
    events = pathlib.Path("runs", sys.argv[len(sys.argv) - sys.argv[::-1].index("--run-id")])
    events.mkdir(parents=True, exist_ok=True)
    (events / "events.jsonl").write_text('{"event_type":"campaign_scope","event_sequence":1}\\n')
    if (fake / "run-broken").exists():
        print("no model key", flush=True)
        time.sleep(6.5)  # recovery runs before the exit is known
        sys.exit(4)
    (fake / "model").write_text(os.environ.get("KENSHI_AGENT_OPENROUTER_MODEL", "laptop's own"))
    (fake / "game-open").touch()
    (fake / "playing").touch()
    with (events / "events.jsonl").open("a") as log:
        log.write('{"event_type":"run_started","event_sequence":2}\\n')
    for index in range(40):
        print(f"turn {index} of this run", flush=True)
    taken = events / "objective.json"
    while not (fake / "finish").exists():
        if taken.exists() and not (fake / "deaf").exists():
            if (fake / "ends-first").exists():
                break
            sent = json.loads(taken.read_text())
            with (events / "events.jsonl").open("a") as log:
                log.write(json.dumps({"event_type": "objective_shown", **sent}) + "\\n")
            taken = fake / "nothing-more"
        time.sleep(0.05)
    print("the last line", flush=True)
"""


# Windows Python behind the real ``./dev``: a run that fails on request, and a
# recovery that takes long enough to be interrupted.
WINDOWS_PYTHON = """#!/usr/bin/env python3
import os, pathlib, sys, time
fake = pathlib.Path(os.environ["FAKE"])
if "recover" in sys.argv:
    (fake / "recovering").touch()
    time.sleep(2)
    (fake / "playing").unlink(missing_ok=True)
elif "run" in sys.argv:
    (fake / "game-open").touch()
    (fake / "playing").touch()
    events = pathlib.Path("runs", sys.argv[sys.argv.index("--run-id") + 1])
    events.mkdir(parents=True)
    (events / "events.jsonl").write_text('{"event_type":"run_started"}\\n')
    while not (fake / "crash").exists():
        time.sleep(0.05)
    sys.exit(4)
"""


class Laptop:
    def __init__(self, root: Path) -> None:
        self.fake = root / "fake"
        self.here = root / "here"
        self.there = root / "there"
        self.kenshi = root / "Kenshi"
        self.settings = root / "remote.toml"
        binaries = self.fake / "bin"
        binaries.mkdir(parents=True)
        self._script(binaries / "ssh", SSH)
        self._script(binaries / "wslpath", '#!/bin/sh\n[ "$1" = -w ] && shift\necho "$1"\n')
        self._script(binaries / "uv", UV)
        self._script(self.fake / "powershell", POWERSHELL)
        self.settings.write_text(
            f'host = "you@127.0.0.1"\nport = 2222\nrepo = "{self.there}"\n'
            f'kenshi_dir = "{self.kenshi}"\npowershell = "{self.fake / "powershell"}"\n'
        )
        self.env = {
            **os.environ,
            "PATH": f"{binaries}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(root),
            "FAKE": str(self.fake),
            "KENSHI_REMOTE_CONFIG": str(self.settings),
            "WSL_DISTRO_NAME": "Test",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        self.kenshi.mkdir()
        (self.kenshi / "kenshi_x64.exe").touch()
        self.here.mkdir()
        self.git(self.here, "init", "-q", "-b", "main")
        self._script(self.here / "dev", DEV)
        for name, text in {
            ".gitignore": "runs/\nstaging/\n",
            "native/mod.cpp": "mod one",
            "pyproject.toml": "[project]\n",
            "uv.lock": "one\n",
            "agent.py": "one\n",
            "src/kenshi_agent/tooling/dev_cli.py": Path(dev_cli.__file__).read_text(),
        }.items():
            self.write(self.here, name, text)
        self.commit("one")
        self.git(root, "clone", "-q", str(self.here), str(self.there))

    def use_the_real_wrapper(self) -> None:
        shutil.copy(ROOT / "dev", self.here / "dev")
        shutil.copytree(
            ROOT / "src/kenshi_agent",
            self.here / "src/kenshi_agent",
            ignore=shutil.ignore_patterns("__pycache__"),
            dirs_exist_ok=True,
        )
        self.write(self.here, ".gitignore", "runs/\nstaging/\n__pycache__/\n")
        self.commit("the real wrapper")
        appdata = self.fake / "appdata"
        self._script(self.fake / "bin/powershell.exe", f'#!/bin/sh\necho "{appdata}"\n')
        python = appdata / "KenshiAgent/venvs/kenshi-agent-env/Scripts/python.exe"
        python.parent.mkdir(parents=True, exist_ok=True)
        self._script(python, WINDOWS_PYTHON)

    @staticmethod
    def _script(path: Path, text: str) -> None:
        path.write_text(text)
        path.chmod(0o755)

    @staticmethod
    def write(repo: Path, name: str, text: str) -> None:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)

    def git(self, repo: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=repo, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, message: str) -> str:
        self.git(self.here, "add", "-A")
        self.git(self.here, "commit", "-q", "-m", message)
        return self.git(self.here, "rev-parse", "HEAD")

    def _argv(self, *arguments: str) -> list[str]:
        # The real wrapper, pointed at the small repository.
        program = (
            "import sys, pathlib, runpy\n"
            f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
            "from kenshi_agent.tooling import dev_cli, remote\n"
            "argv = sys.argv[1:]\n"
            "args = dev_cli.build_parser().parse_args(argv)\n"
            f"sys.exit(remote.run(args, argv, pathlib.Path({str(self.here)!r})))\n"
        )
        return [sys.executable, "-c", program, "remote", *arguments]

    def remote(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self._argv(*arguments), env=self.env, capture_output=True, text=True, timeout=60
        )

    def steps(self) -> list[str]:
        path = self.fake / "steps.log"
        return path.read_text().splitlines() if path.exists() else []

    def head(self) -> str:
        return self.git(self.there, "rev-parse", "HEAD")

    def flag(self, name: str) -> Path:
        path = self.fake / name
        path.touch()
        return path

    def play(self, stop: threading.Event) -> None:
        """Kenshi's mod: write fresh telemetry for as long as the game is open."""

        target = self.fake / "appdata/KenshiAgent/telemetry.latest.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        sequence = 0
        while not stop.is_set():
            if (self.fake / "game-open").exists() and not (self.fake / "mod-silent").exists():
                sequence += 1
                snapshot = {
                    "sequence": sequence,
                    "game": {
                        "loaded": True,
                        "paused": not (self.fake / "playing").exists(),
                        "location_name": "The Hub",
                    },
                    "roster": [
                        {"name": "Ruka", "conscious": False, "can_act": False},
                        {"name": "Zill", "conscious": True, "can_act": False},
                        {"name": "Slowline", "conscious": True, "can_act": True},
                    ],
                }
                temporary = target.with_suffix(".tmp")
                temporary.write_text(json.dumps(snapshot))
                temporary.replace(target)
            stop.wait(0.05)


@pytest.fixture
def laptop(tmp_path: Path) -> Iterator[Laptop]:
    machine = Laptop(tmp_path)
    stop = threading.Event()
    game = threading.Thread(target=machine.play, args=(stop,))
    game.start()
    try:
        yield machine
    finally:
        for entry in Path("/proc").iterdir():
            try:
                if entry.name.isdigit() and Path(os.readlink(entry / "cwd")) == machine.there:
                    os.kill(int(entry.name), signal.SIGKILL)
            except OSError:
                continue
        stop.set()
        game.join()


def test_status_reports_the_game_and_never_guesses_it_is_closed(laptop: Laptop) -> None:
    closed = laptop.remote("status")
    assert closed.returncode == 0, closed.stderr
    assert "Kenshi  closed" in closed.stdout

    laptop.flag("game-open")
    paused = laptop.remote("status")
    assert (
        "Kenshi  paused at The Hub, with Ruka (unconscious), Zill (cannot act), Slowline\n"
        in paused.stdout
    )

    laptop.flag("mod-silent")
    assert "the mod is not reporting" in laptop.remote("status").stdout

    laptop.flag("windows-broken")
    broken = laptop.remote("status")
    assert broken.returncode != 0
    assert "Windows did not answer" in broken.stderr
    assert "closed" not in broken.stdout


def test_an_unreachable_laptop_is_named_as_such(laptop: Laptop) -> None:
    laptop.flag("refuse")
    result = laptop.remote("status")
    assert result.returncode == 3
    assert "off, asleep or offline, or WSL is not running" in result.stderr


def test_missing_settings_say_how_to_create_them(laptop: Laptop) -> None:
    laptop.settings.unlink()
    result = laptop.remote("status")
    assert result.returncode == 3
    assert "config/remote.example.toml" in result.stderr


def test_deploy_moves_the_code_and_builds_the_mod_only_when_it_changed(laptop: Laptop) -> None:
    first = laptop.remote("deploy")
    assert first.returncode == 0, first.stderr
    installed = laptop.kenshi / "mods/KenshiAgentTelemetry/KenshiAgentTelemetry.dll"
    assert installed.read_text() == "mod one"
    assert laptop.steps() == ["build_native.ps1", "stage_native.ps1", "uv run"]

    laptop.write(laptop.here, "agent.py", "two\n")
    second = laptop.commit("agent only")
    assert laptop.remote("deploy").returncode == 0
    assert laptop.head() == second
    assert (laptop.there / "agent.py").read_text() == "two\n"
    assert len(laptop.steps()) == 3, "an unchanged mod was rebuilt"

    laptop.write(laptop.here, "native/mod.cpp", "mod two")
    laptop.write(laptop.here, "uv.lock", "two\n")
    laptop.commit("mod and packages")
    assert laptop.remote("deploy").returncode == 0
    assert installed.read_text() == "mod two"
    assert laptop.steps()[3:] == [
        "uv sync", "bootstrap_live_windows.ps1", "build_native.ps1", "stage_native.ps1", "uv run",
    ]  # fmt: skip

    installed.write_text("somebody else's build")
    assert "deploy before starting a run" in laptop.remote("status").stdout


def test_a_failed_mod_build_is_not_reported_as_deployed(laptop: Laptop) -> None:
    broken = laptop.flag("build-broken")
    failed = laptop.remote("deploy")
    assert failed.returncode != 0
    assert "Deployed." not in failed.stdout
    assert "deploy before starting a run" in laptop.remote("status").stdout
    assert "Run './dev remote deploy' first" in laptop.remote("start").stderr

    broken.unlink()
    assert laptop.remote("deploy").returncode == 0
    assert "built from this code" in laptop.remote("status").stdout


def test_deploy_keeps_laptop_work_the_commit_does_not_contain(laptop: Laptop) -> None:
    before = laptop.head()
    laptop.write(laptop.here, "agent.py", "two\n")
    laptop.write(laptop.here, "added file.py", "new\n")
    target = laptop.commit("two")

    laptop.write(laptop.there, "agent.py", "written on the laptop\n")
    laptop.write(laptop.there, "added file.py", "new\n")
    refused = laptop.remote("deploy")
    assert refused.returncode != 0
    assert "agent.py" in refused.stderr
    assert "added file.py" not in refused.stderr
    assert laptop.head() == before
    assert (laptop.there / "agent.py").read_text() == "written on the laptop\n"
    assert laptop.steps() == []

    # The same work, uncommitted there and committed here, loses nothing.
    laptop.write(laptop.there, "agent.py", "two\n")
    assert laptop.remote("deploy").returncode == 0
    assert laptop.head() == target
    assert laptop.git(laptop.there, "status", "--porcelain") == ""


def test_deploy_keeps_laptop_commits_that_are_on_no_branch(laptop: Laptop) -> None:
    laptop.git(laptop.there, "checkout", "-q", "--detach")
    laptop.git(laptop.there, "commit", "-q", "--allow-empty", "-m", "only here")
    stranded = laptop.head()
    refused = laptop.remote("deploy")
    assert refused.returncode != 0
    assert "on no branch" in refused.stderr
    assert laptop.head() == stranded


def test_deploy_never_replaces_the_mod_under_an_open_game_unasked(laptop: Laptop) -> None:
    laptop.write(laptop.here, "native/mod.cpp", "mod two")
    target = laptop.commit("mod two")
    before = laptop.head()
    laptop.flag("game-open")

    refused = laptop.remote("deploy")
    assert refused.returncode != 0
    assert "--close-game" in refused.stderr
    assert laptop.head() == before
    assert laptop.steps() == []

    assert laptop.remote("deploy", "--close-game").returncode == 0
    assert laptop.head() == target
    assert laptop.steps()[0] == "dev stop --save --timeout 30"
    assert laptop.steps()[1] == "build_native.ps1"


def _started(laptop: Laptop, run_id: str = "first") -> None:
    assert laptop.remote("deploy").returncode == 0
    started = laptop.remote("start", "--objective", "Say 'hi' & live", "--run-id", run_id)
    assert started.returncode == 0, started.stderr


def test_a_run_outlives_the_command_and_is_stopped_and_paused(laptop: Laptop) -> None:
    _started(laptop)
    assert "dev run --objective Say 'hi' & live --run-id first --run-id first" in laptop.steps()

    state = json.loads(laptop.remote("status", "--json").stdout)
    assert state["agent_running"] is True
    assert state["run_id"] == "first"
    assert state["game"]["state"] == "playing"
    for command in (("deploy",), ("start",)):
        refused = laptop.remote(*command)
        assert refused.returncode != 0
        assert "first is still going" in refused.stderr

    paused = laptop.remote("pause")
    assert paused.returncode == 0, paused.stderr
    assert "Kenshi is paused" in paused.stdout
    after = json.loads(laptop.remote("status", "--json").stdout)
    assert after["agent_running"] is False
    assert after["game"]["state"] == "paused"
    assert "first was stopped" in laptop.remote("watch").stdout


def test_a_running_agent_can_be_given_a_new_objective(laptop: Laptop) -> None:
    assert laptop.remote("deploy").returncode == 0
    nobody = laptop.remote("objective", "Buy food")
    assert nobody.returncode != 0
    assert "No agent is running" in nobody.stderr

    assert laptop.remote("start", "--run-id", "steered").returncode == 0
    given = laptop.remote("objective", "Buy food,\n  then go to “the Hub”")
    assert given.returncode == 0, given.stderr
    assert "The agent has it, in steered." in given.stdout
    # What this side writes is what the agent's own reader takes.
    received = ObjectiveInbox(laptop.there / "runs/steered").take()
    assert received is not None
    assert received.objective == "Buy food, then go to “the Hub”"

    for unusable, why in ((" ", "empty"), ("x" * 1001, "at most 1000")):
        refused = laptop.remote("objective", unusable)
        assert refused.returncode != 0
        assert why in refused.stderr
    assert ObjectiveInbox(laptop.there / "runs/steered").take() == received
    assert laptop.remote("pause").returncode == 0


def test_an_objective_the_agent_did_not_take_is_not_called_given(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch
) -> None:
    laptop.remote("deploy")
    assert laptop.remote("start", "--run-id", "ending").returncode == 0
    laptop.flag("ends-first")
    ended = laptop.remote("objective", "Buy food")
    assert ended.returncode != 0
    assert "ended before the agent was asked" in ended.stderr
    (laptop.fake / "ends-first").unlink()

    assert laptop.remote("start", "--run-id", "deaf").returncode == 0
    laptop.flag("deaf")
    monkeypatch.setenv("PATH", laptop.env["PATH"])
    monkeypatch.setenv("FAKE", laptop.env["FAKE"])
    host = remote_host.Host({"repo": str(laptop.there), "kenshi_dir": str(laptop.kenshi)})
    with pytest.raises(remote_host.HostError, match="has not picked it up"):
        remote_host.objective(host, {"objective": "Buy food", "wait": 0.5})
    assert laptop.remote("pause").returncode == 0


def test_an_unnamed_run_is_told_apart_from_an_older_one(tmp_path: Path) -> None:
    for name in ("over", "going"):
        folder = tmp_path / "runs" / name
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text('{"event_type":"run_started"}\n')
    host = remote_host.Host.__new__(remote_host.Host)
    host.repo = tmp_path
    going = tmp_path / "runs/going/events.jsonl"
    os.utime(going, (1, 1))

    writer = threading.Timer(0.5, lambda: going.write_text(going.read_text() + "{}\n"))
    writer.start()
    assert host.run_being_written() == "going"
    writer.join()
    assert host.run_being_written() is None


def _crash(laptop: Laptop, title: str = "Kenshi has crashed") -> None:
    laptop.flag("game-open")
    laptop.flag("mod-silent")
    laptop.flag("crash-window").write_text(title)


def test_both_halves_know_the_same_crash_windows() -> None:
    assert remote_host.CRASH_WINDOW_TITLES == CRASH_WINDOW_TITLES


@pytest.mark.parametrize("title", ["Bad stuff", "RE_Kenshi Crash Reporter"])
def test_a_crashed_game_is_named_and_never_in_the_way(laptop: Laptop, title: str) -> None:
    laptop.remote("deploy")
    laptop.flag("game-open")
    laptop.flag("mod-silent")
    assert "crashed" not in laptop.remote("status").stdout
    _crash(laptop, title)
    assert "Kenshi  crashed" in laptop.remote("status").stdout
    paused = laptop.remote("pause")
    assert paused.returncode == 0, paused.stderr
    assert "Kenshi has crashed" in paused.stdout

    started = laptop.remote("start", "--run-id", "after-a-crash")
    assert started.returncode == 0, started.stderr
    steps = laptop.steps()
    assert steps.index("dev recover --dismiss-crash") < next(
        index for index, step in enumerate(steps) if step.startswith("dev run")
    )


def test_deploy_clears_a_crashed_game_without_being_asked_to_save_it(laptop: Laptop) -> None:
    _crash(laptop)
    laptop.flag("stuck-crash")
    stuck = laptop.remote("deploy")
    assert stuck.returncode != 0
    assert "crashed and is still open" in stuck.stderr

    (laptop.fake / "stuck-crash").unlink()
    result = laptop.remote("deploy")
    assert result.returncode == 0, result.stderr
    assert not any(step.startswith("dev stop") for step in laptop.steps())

    # The same commit again needs no new mod, and still clears the crash away.
    _crash(laptop)
    assert laptop.remote("deploy").returncode == 0
    assert "Kenshi  crashed" not in laptop.remote("status").stdout


def test_pause_does_not_claim_a_pause_it_cannot_see(laptop: Laptop) -> None:
    _started(laptop)
    laptop.flag("stuck-playing")
    still_playing = laptop.remote("pause")
    assert still_playing.returncode != 0
    assert "still playing" in still_playing.stderr

    laptop.flag("mod-silent")
    unseen = laptop.remote("pause")
    assert unseen.returncode != 0
    assert "can't confirm" in unseen.stderr


def test_pause_reports_an_agent_it_does_not_own(laptop: Laptop) -> None:
    laptop.flag("stray-agent")
    result = laptop.remote("pause")
    assert result.returncode != 0
    assert "process 77" in result.stderr


def test_pause_stops_a_game_left_playing_with_no_agent(laptop: Laptop) -> None:
    laptop.flag("game-open")
    laptop.flag("playing")
    result = laptop.remote("pause")
    assert result.returncode == 0, result.stderr
    assert laptop.steps() == ["dev recover"]


def test_watch_shows_every_line_once_across_a_dropped_link(laptop: Laptop) -> None:
    _started(laptop)
    laptop.flag("drop-follow")
    watcher = subprocess.Popen(
        laptop._argv("watch"),
        env=laptop.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(3.0)
    laptop.flag("finish")
    output, errors = watcher.communicate(timeout=30)
    assert "Connection lost" in errors
    expected = [f"turn {index} of this run" for index in range(40)] + ["the last line"]
    assert output.splitlines()[:41] == expected
    assert "first ended (exit 0)" in output
    assert watcher.returncode == 0


def test_a_run_that_dies_at_once_is_a_failed_start(laptop: Laptop) -> None:
    assert laptop.remote("deploy").returncode == 0
    laptop.flag("run-broken")
    result = laptop.remote("start")
    assert result.returncode != 0
    assert "no model key" in result.stdout
    assert "ended before the agent began (exit 4)" in result.stderr


def test_pausing_during_recovery_lets_the_recovery_finish(laptop: Laptop) -> None:
    laptop.use_the_real_wrapper()
    _started(laptop)
    laptop.flag("crash")
    while not (laptop.fake / "recovering").exists():
        time.sleep(0.02)
    result = laptop.remote("pause")
    assert not (laptop.fake / "playing").exists(), "the game was left without a controller"
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in (laptop.there / "runs/.remote/first.log").read_text()
    assert "first ended (exit 4)" in laptop.remote("watch").stdout


def test_a_wrong_kenshi_folder_is_refused_before_anything_changes(laptop: Laptop) -> None:
    (laptop.kenshi / "kenshi_x64.exe").unlink()
    laptop.write(laptop.here, "agent.py", "two\n")
    laptop.commit("two")
    before = laptop.head()
    result = laptop.remote("deploy")
    assert result.returncode != 0
    assert "Set kenshi_dir" in result.stderr
    assert laptop.head() == before
    assert not (laptop.kenshi / "mods").exists()


def test_a_failed_package_update_blocks_runs_until_it_is_fixed(laptop: Laptop) -> None:
    assert laptop.remote("deploy").returncode == 0
    laptop.write(laptop.here, "uv.lock", "two\n")
    laptop.commit("new lock file")
    broken = laptop.flag("uv-broken")
    assert laptop.remote("deploy").returncode != 0
    assert "packages are out of date" in laptop.remote("status").stdout
    refused = laptop.remote("start")
    assert refused.returncode != 0
    assert "packages on the laptop were not updated" in refused.stderr

    broken.unlink()
    assert laptop.remote("deploy").returncode == 0
    assert "packages" not in laptop.remote("status").stdout


def test_deploy_accepts_uncommitted_work_an_earlier_incoming_commit_holds(
    laptop: Laptop,
) -> None:
    for text in ("two\n", "three\n"):
        laptop.write(laptop.here, "agent.py", text)
        target = laptop.commit(text)
    laptop.write(laptop.there, "agent.py", "two\n")
    result = laptop.remote("deploy")
    assert result.returncode == 0, result.stderr
    assert laptop.head() == target
    assert (laptop.there / "agent.py").read_text() == "three\n"


def test_deploy_keeps_ignored_laptop_files_a_commit_would_replace(laptop: Laptop) -> None:
    laptop.write(laptop.there, "staging/notes.txt", "mine\n")
    laptop.write(laptop.here, "staging/notes.txt", "theirs\n")
    laptop.git(laptop.here, "add", "-f", "staging/notes.txt")
    laptop.commit("track notes")
    refused = laptop.remote("deploy")
    assert refused.returncode != 0
    assert "staging/notes.txt" in refused.stderr
    assert (laptop.there / "staging/notes.txt").read_text() == "mine\n"


def _without_quicksave(laptop: Laptop) -> None:
    parser = "src/kenshi_agent/tooling/dev_cli.py"
    text = (laptop.here / parser).read_text()
    laptop.write(laptop.here, parser, text.replace('"--save"', '"--other"'))


def test_a_game_that_the_laptops_code_cannot_save_is_left_open(laptop: Laptop) -> None:
    _without_quicksave(laptop)
    laptop.commit("before stop --save")
    assert laptop.remote("deploy").returncode == 0
    before = laptop.head()
    laptop.write(laptop.here, "native/mod.cpp", "mod two")
    laptop.commit("mod two")
    game = laptop.flag("game-open")

    refused = laptop.remote("deploy", "--close-game")

    assert refused.returncode != 0
    assert "cannot quicksave" in refused.stderr
    assert laptop.head() == before
    assert game.exists()


@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("older", [False, True])
def test_an_open_game_is_saved_by_code_that_understands_its_mod(
    laptop: Laptop, interrupted: bool, older: bool
) -> None:
    assert laptop.remote("deploy").returncode == 0
    laptop.write(laptop.here, "native/mod.cpp", "mod two")
    if older:
        _without_quicksave(laptop)
    target = laptop.commit("mod two")
    if interrupted:
        # The code arrived, the mod did not, and Kenshi was opened again.
        broken = laptop.flag("build-broken")
        assert laptop.remote("deploy").returncode != 0
        assert laptop.head() == target
        broken.unlink()
    game = laptop.flag("game-open")

    result = laptop.remote("deploy", "--close-game")

    assert result.returncode == 0, result.stdout + result.stderr
    assert not game.exists()
    assert laptop.head() == target
    installed = laptop.kenshi / "mods/KenshiAgentTelemetry/KenshiAgentTelemetry.dll"
    assert installed.read_text() == "mod two"


def test_start_carries_this_computers_run_settings(laptop: Laptop, tmp_path: Path) -> None:
    laptop.write(laptop.here, "prompts/mine.md", "be brave\n")
    laptop.commit("prompt")
    assert laptop.remote("deploy").returncode == 0

    outside = tmp_path / "elsewhere.md"
    outside.write_text("x")
    refused = laptop.remote("start", "--prompt-file", str(outside))
    assert refused.returncode == 3
    assert "outside the project" in refused.stderr

    prompt = laptop.here / "prompts/mine.md"
    prompt.write_text("edited since\n")
    assert "not the same on the laptop" in laptop.remote(
        "start", "--prompt-file", str(prompt)
    ).stderr

    prompt.write_text("be brave\n")
    laptop.env["KENSHI_AGENT_OPENROUTER_MODEL"] = "chosen/here"
    # The stand-in shares one environment; a real SSH session does not.
    ssh = laptop.fake / "bin/ssh"
    ssh.write_text(ssh.read_text().replace(
        "exec sh", "unset KENSHI_AGENT_OPENROUTER_MODEL\nexec sh"))
    started = laptop.remote("start", "--prompt-file", str(prompt), "--run-id", "chosen")
    assert started.returncode == 0, started.stderr
    assert (laptop.fake / "model").read_text() == "chosen/here"
    run = next(step for step in laptop.steps() if step.startswith("dev run"))
    assert run.endswith("--prompt-file prompts/mine.md")


def test_the_laptop_half_runs_alone_on_its_older_python() -> None:
    source = Path(remote_host.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 10))
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for name in (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else ["." if node.level else node.module or ""]
        )
    }
    assert imported <= set(sys.stdlib_module_names)
