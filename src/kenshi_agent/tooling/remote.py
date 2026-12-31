"""``./dev remote``: work on one computer, play on the one that has Kenshi.

The agent always runs beside the game. This side only sends commits, starts
runs, follows them and stops them, so losing the connection never leaves the
game without its controller. The work on the far side is in ``remote_host.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .dev_cli import RUN_OVERRIDES
from .remote_host import INCOMING_REF, OBJECTIVE_WAIT_SECONDS

HOST_SCRIPT = Path(__file__).with_name("remote_host.py")
SETTINGS_FILE = "remote.local.toml"
SSH_FAILED = 255
RECONNECT_SECONDS = 300.0
START_WAIT_SECONDS = 600.0
_SSH_OPTIONS = (
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=8",
    "-o", "ServerAliveInterval=10",
    "-o", "ServerAliveCountMax=2",
)  # fmt: skip


class RemoteError(RuntimeError):
    """A plain-language reason the remote command stopped."""


class LinkDown(RemoteError):
    """The other computer could not be reached."""


@dataclass(frozen=True, slots=True)
class RemoteSettings:
    host: str
    repo: str
    port: int | None = None
    kenshi_dir: str = "/mnt/c/Program Files (x86)/Steam/steamapps/common/Kenshi"
    powershell: str | None = None


def load_settings(repo_dir: Path) -> RemoteSettings:
    path = Path(os.environ.get("KENSHI_REMOTE_CONFIG") or repo_dir / SETTINGS_FILE)
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RemoteError(
            f"No remote settings at {path}. Copy config/remote.example.toml there and "
            "fill in the address of the computer that runs Kenshi."
        ) from None
    except tomllib.TOMLDecodeError as exc:
        raise RemoteError(f"{path} is not valid TOML: {exc}") from exc
    types = {"host": str, "repo": str, "port": int, "kenshi_dir": str, "powershell": str}
    for name, value in values.items():
        if name not in types:
            raise RemoteError(f"{path} has an unknown setting: {name}")
        if type(value) is not types[name]:
            raise RemoteError(f"{path}: {name} must be {types[name].__name__}")
    for name in ("host", "repo"):
        if not values.get(name):
            raise RemoteError(f"{path} must set {name}")
    if not re.fullmatch(r"[A-Za-z0-9_.@:\[\]][A-Za-z0-9_.@:\[\]-]*", values["host"]):
        raise RemoteError(f"{path}: host must be a plain SSH destination")
    return RemoteSettings(**values)


class Link:
    """Run ``remote_host.py`` on the other computer."""

    def __init__(self, settings: RemoteSettings) -> None:
        self.settings = settings

    def _ssh(self) -> list[str]:
        port = ["-p", str(self.settings.port)] if self.settings.port is not None else []
        return ["ssh", *_SSH_OPTIONS, *port]

    def _explain(self, detail: str) -> LinkDown:
        where = self.settings.host
        if self.settings.port is not None:
            where += f" port {self.settings.port}"
        if "refused" in detail:
            return LinkDown(
                f"Nothing is listening at {where}. The laptop is off, asleep or offline, "
                "or WSL is not running on it."
            )
        if "timed out" in detail or "banner exchange" in detail:
            return LinkDown(
                f"{where} accepted the connection but the laptop did not answer. "
                "It has probably just gone to sleep."
            )
        return LinkDown(f"Could not connect to {where}: {detail or 'the connection closed'}")

    def command(self, log: Path, verb: str, **fields: Any) -> list[str]:
        request = json.dumps(
            {
                "verb": verb,
                "repo": self.settings.repo,
                "kenshi_dir": self.settings.kenshi_dir,
                "powershell": self.settings.powershell,
                **fields,
            }
        )
        # -E keeps SSH's own errors apart from what the other side prints.
        return [
            *self._ssh(), "-E", str(log), self.settings.host,
            f"python3 -u - {shlex.quote(request)}",
        ]  # fmt: skip

    def run(self, verb: str, *, capture: bool = False, **fields: Any) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "ssh.log"
            with HOST_SCRIPT.open("rb") as script:
                result = subprocess.run(
                    self.command(log, verb, **fields),
                    stdin=script,
                    stdout=subprocess.PIPE if capture else None,
                    text=True,
                    encoding="utf-8",
                )
            detail = log.read_text("utf-8", "replace").strip() if log.exists() else ""
        if result.returncode == SSH_FAILED:
            raise self._explain(detail)
        return result.returncode, result.stdout or ""

    def ask(self, verb: str, **fields: Any) -> dict[str, Any]:
        code, output = self.run(verb, capture=True, **fields)
        if code != 0:
            # The other side has already said why on standard error.
            raise SystemExit(code)
        payload = json.loads(output)
        if not isinstance(payload, dict):
            raise RemoteError("The laptop sent an answer this version does not understand.")
        return payload

    def push(self, repo_dir: Path, commit: str, remote_repo: str) -> None:
        port = f":{self.settings.port}" if self.settings.port is not None else ""
        result = subprocess.run(
            [
                "git", "push", "--quiet", "--no-verify",
                f"ssh://{self.settings.host}{port}{remote_repo}",
                f"+{commit}:{INCOMING_REF}",
            ],
            cwd=repo_dir,
            env={**os.environ, "GIT_SSH_COMMAND": shlex.join(["ssh", *_SSH_OPTIONS])},
            capture_output=True,
            text=True,
        )  # fmt: skip
        if result.returncode != 0:
            raise RemoteError(f"Could not send the commit: {result.stderr.strip()}")


def _status(link: Link, args: argparse.Namespace) -> int:
    state = link.ask("status")
    if args.json:
        print(json.dumps(state))
        return 0
    print("\n".join(render_status(state)))
    return 0


def render_status(state: dict[str, Any]) -> list[str]:
    game = state["game"]
    if game["state"] in {"paused", "playing"}:
        described = "paused" if game["state"] == "paused" else "playing"
        if game.get("location"):
            described += f" at {game['location']}"
        squad = ", ".join(
            member["name"]
            + (
                " (unconscious)"
                if not member["conscious"]
                else " (cannot act)"
                if member.get("can_act") is False
                else ""
            )
            for member in game["squad"]
        )
        if squad:
            described += f", with {squad}"
    else:
        described = {
            "closed": "closed",
            "crashed": "crashed; the next start or deploy closes it",
            "no_world": "open with no world loaded",
            "silent": "open, but the mod is not reporting",
        }[game["state"]]
    if state["agent_running"]:
        agent = f"running {state['run_id'] or '(not started from here)'}"
    else:
        agent = "not running"
        if state["latest_run"]:
            agent += f"; last remote run was {state['latest_run']}"
    changes = state["local_changes"]
    code = state["commit"]
    if changes:
        code += f", plus {changes} uncommitted file{'' if changes == 1 else 's'}"
    return [
        "Laptop  connected",
        f"Kenshi  {described}",
        f"Agent   {agent}",
        f"Code    {code}",
        "Mod     "
        + (
            "built from this code"
            if state["mod_matches"]
            else "not known to match this code; deploy before starting a run"
        ),
        *(
            []
            if state["packages_match"]
            else ["Python  packages are out of date for this code; deploy before starting a run"]
        ),
    ]


def _deploy(link: Link, args: argparse.Namespace, repo_dir: Path) -> int:
    resolved = subprocess.run(
        [
            "git", "rev-parse", "--verify", "--quiet", "--end-of-options",
            f"{args.revision}^{{commit}}",
        ],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )  # fmt: skip
    if resolved.returncode != 0:
        raise RemoteError(f"There is no commit called {args.revision} here.")
    commit = resolved.stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo_dir, capture_output=True, text=True, check=True
    ).stdout
    if dirty:
        print("Uncommitted changes here are not part of the deploy.", file=sys.stderr)
    link.push(repo_dir, commit, str(link.ask("locate")["repo"]))
    code, _ = link.run("install", commit=commit, close_game=args.close_game)
    if code == 0:
        print("Deployed.")
    return code


def _shared_file(path: Path, repo_dir: Path) -> tuple[str, str]:
    """One project file as the laptop will see it: relative path and content ID."""

    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise RemoteError(f"There is no file at {path}.")
    try:
        relative = resolved.relative_to(repo_dir.resolve()).as_posix()
    except ValueError:
        raise RemoteError(
            f"{path} is outside the project, so the laptop does not have it. "
            "Add it to the project, commit and deploy."
        ) from None
    blob = subprocess.run(
        ["git", "hash-object", "--", relative],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return relative, blob


def _start(
    link: Link, args: argparse.Namespace, run_arguments: list[str], repo_dir: Path
) -> int:
    run_id = args.run_id
    if run_id is None:
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-remote")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", run_id):
        raise RemoteError("A run ID may use letters, numbers, dots, dashes and underscores.")
    # The last spelling of an option wins, so these replace what was typed.
    arguments = [*run_arguments, "--run-id", run_id]
    files: dict[str, str] = {}
    for option, path in (
        ("--prompt-file", args.prompt_file),
        ("--advisor-corpus-file", args.advisor_corpus_file),
    ):
        if path is not None:
            relative, blob = _shared_file(path, repo_dir)
            files[relative] = blob
            arguments += [option, relative]
    environment = {name: os.environ[name] for name in RUN_OVERRIDES if name in os.environ}
    for name, value in environment.items():
        print(f"Using {name}={value} from this computer.")
    try:
        code, _ = link.run(
            "start",
            run_id=run_id,
            arguments=arguments,
            files=files,
            environment=environment,
            wait=START_WAIT_SECONDS,
        )
    except LinkDown as exc:
        raise LinkDown(
            f"{exc}\nIf it had already said 'Starting {run_id}', the run continues on the "
            "laptop. Check with './dev remote status' before starting another."
        ) from None
    if code == 0:
        print("Follow it with './dev remote watch'. It keeps going if this connection drops.")
    return code


def _watch(link: Link, args: argparse.Namespace) -> int:
    run_id = link.ask("outcome", run_id=args.run_id)["run_id"]
    if run_id is None:
        raise RemoteError("No run has been started from here yet.")
    offset = 0
    last_contact = time.monotonic()
    while True:
        began = time.monotonic()
        code, received = _follow(link, run_id, offset)
        offset += received
        if code is not None:
            break
        now = time.monotonic()
        # A quiet run sends nothing for a while, so a held connection counts too.
        if received or now - began > 15.0:
            last_contact = now
            print(
                "\nConnection lost. The run continues on the laptop. Reconnecting...",
                file=sys.stderr,
                flush=True,
            )
        elif now - last_contact > RECONNECT_SECONDS:
            raise LinkDown(
                "Gave up reconnecting after five minutes. The run may still be going; "
                "use './dev remote watch' again once the laptop is reachable."
            )
        time.sleep(2.0)
    if code != 0:
        return code
    finished = link.ask("outcome", run_id=run_id)["exit"]
    if finished is None:
        raise RemoteError(f"{run_id} stopped without finishing. The laptop may have restarted.")
    if finished == 143:
        print(f"\n{run_id} was stopped.")
        return 0
    print(f"\n{run_id} ended (exit {finished}).")
    return 0 if finished == 0 else 1


def _follow(link: Link, run_id: str, offset: int) -> tuple[int | None, int]:
    """Stream one connection's worth; ``None`` means the link dropped."""

    received = 0
    with HOST_SCRIPT.open("rb") as script:
        process = subprocess.Popen(
            link.command(Path(os.devnull), "follow", run_id=run_id, offset=offset),
            stdin=script,
            stdout=subprocess.PIPE,
        )
    assert process.stdout is not None
    try:
        while chunk := os.read(process.stdout.fileno(), 65536):
            received += len(chunk)
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        code = process.wait()
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.terminate()
            process.wait()
    return (None if code == SSH_FAILED else code), received


def run(args: argparse.Namespace, raw_argv: list[str], repo_dir: Path) -> int:
    """Run one parsed ``./dev remote`` command."""

    try:
        link = Link(load_settings(repo_dir))
        if args.remote_action == "status":
            return _status(link, args)
        if args.remote_action == "deploy":
            return _deploy(link, args, repo_dir)
        if args.remote_action == "start":
            # Already validated by the same parser `./dev run` uses there.
            return _start(link, args, raw_argv[raw_argv.index("start") + 1 :], repo_dir)
        if args.remote_action == "watch":
            return _watch(link, args)
        if args.remote_action == "objective":
            return link.run("objective", objective=args.objective, wait=OBJECTIVE_WAIT_SECONDS)[0]
        if args.remote_action == "pause":
            return link.run("pause", timeout=args.timeout)[0]
        raise AssertionError(args.remote_action)
    except RemoteError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130
