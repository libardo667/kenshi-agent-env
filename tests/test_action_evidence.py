from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from kenshi_agent.cli import main
from kenshi_agent.tooling.evals import evaluate_log
from kenshi_agent.tooling.reporting_surface import assess_reporting_surface


@pytest.fixture(scope="module")
def mock_log(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, Any]]:
    root = Path(__file__).resolve().parents[1]
    work = tmp_path_factory.mktemp("mock-evidence")
    config = yaml.safe_load((root / "config/default.yaml").read_text())
    config["paths"].update(
        runs_dir=str(work / "runs"),
        prompt_file=str(root / "prompts/planner_system.md"),
        topics_dir=str(root / "prompts/topics"),
        memory_db=str(work / "memory.sqlite3"),
    )
    # One pause and nothing else, so each variant below breaks a known pair.
    config["control"] = {"mode": "interface_only", "native_assisted_actions_enabled": False}
    config["planning"]["max_native_assisted_actions_per_plan"] = 0
    config["planning"]["observation_pump_enabled"] = False
    config["mock"]["random_events"] = False
    config["memory"]["enabled"] = False
    config_path = work / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.chdir(work)
        assert (
            main(
                [
                    "run",
                    "--mode",
                    "mock",
                    "--config",
                    str(config_path),
                    "--steps",
                    "8",
                    "--run-id",
                    "probe",
                ]
            )
            == 0
        )
    path = work / "runs/probe/events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize(
    "variant, expected",
    (
        ("original", (1, 0, 0, 0, 0, 0)),
        ("outcomes_removed", (0, 1, 0, 0, 0, 0)),
        ("receipts_removed", (0, 0, 1, 0, 0, 0)),
        ("contradiction", (0, 0, 0, 1, 0, 0)),
        ("duplicate", (0, 0, 0, 0, 1, 0)),
        ("reversed", (0, 0, 0, 1, 0, 0)),
        ("incomplete_revision", (0, 0, 0, 0, 0, 1)),
    ),
)
def test_mock_log_evidence_in_metrics_and_report(
    mock_log: list[dict[str, Any]], tmp_path: Path, variant: str, expected: tuple[int, ...]
) -> None:
    records = json.loads(json.dumps(mock_log))
    receipt_index = next(
        i
        for i, record in enumerate(records)
        if record["event_type"] == "action_receipt" and record["payload"]["command_id"]
    )
    outcome_index = next(
        i
        for i, record in enumerate(records)
        if record["event_type"] == "action_outcome" and record["payload"]["command_id"]
    )
    if variant == "outcomes_removed":
        records = [r for r in records if r["event_type"] != "action_outcome"]
    elif variant == "receipts_removed":
        records = [r for r in records if r["event_type"] != "action_receipt"]
    elif variant == "contradiction":
        outcome = records[outcome_index]["payload"]
        outcome.update(
            completed_at_revision=outcome["started_after_revision"],
            causal_revision_advanced=True,
            assessment="changed",
            controller_verified=True,
        )
    elif variant == "duplicate":
        records.insert(receipt_index, records[receipt_index])
    elif variant == "reversed":
        records[receipt_index], records[outcome_index] = (
            records[outcome_index],
            records[receipt_index],
        )
    elif variant == "incomplete_revision":
        for index in (receipt_index, outcome_index):
            records[index]["payload"]["completed_at_revision"].pop("observed_at_monotonic")
    path = tmp_path / "events.jsonl"
    for ordinal, record in enumerate(records, 1):
        record["event_sequence"] = ordinal
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    metrics = evaluate_log(path)
    report = assess_reporting_surface(path)
    evidence = metrics.action_evidence
    assert evidence == report.action_evidence
    assert (
        evidence.consistent_pairs,
        evidence.missing_outcomes,
        evidence.orphan_outcomes,
        evidence.inconsistent_pairs,
        evidence.ambiguous_commands,
        evidence.incomplete_pairs,
    ) == expected
    assert evidence.assessments == ({"no_op": expected[0]} if expected[0] else {})
    assert evidence.recorded_controller_verified_outcomes == 0
    assert evidence.uncorrelated_receipts == int(variant != "receipts_removed")
    assert evidence.uncorrelated_outcomes == int(variant != "outcomes_removed")
    assert report.coverage[0].answered is (variant == "original")
    native = next(
        entry
        for entry in report.coverage
        if entry.question.probe == "telemetry.controller_commands"
    )
    assert not native.answered
    if variant != "receipts_removed":
        # The delivery freshness indicator is intentionally measured separately.
        assert metrics.receipts_with_post_command_revision_percentage == 100


def test_known_empty_native_command_collection_is_evidence(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text(
        json.dumps(
            {
                "event_type": "observation",
                "payload": {
                    "telemetry": {"controller_commands": {"available": True, "commands": []}},
                },
            }
        )
        + "\n"
    )
    native = next(
        entry
        for entry in assess_reporting_surface(path).coverage
        if entry.question.probe == "telemetry.controller_commands"
    )
    assert native.answered


def test_cli_separates_missing_from_invalid_evidence(
    mock_log: list[dict[str, Any]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from kenshi_agent.tooling.reporting_surface import main as report

    path = tmp_path / "events.jsonl"
    args = [str(path), "--json", "--require-pairs"]
    for missing in (False, True):
        path.write_text("".join(
            json.dumps(r) + "\n" for r in mock_log
            if not missing or r["event_type"] != "action_outcome"
        ))
        assert report(args) == int(missing)
        counts = json.loads(capsys.readouterr().out)
        assert counts["missing_outcomes"] == int(missing)
        assert counts["command_coverage_complete"] is not missing
    path.write_text('{"event_type":')
    assert report(args) == 2
    assert "line 1" in capsys.readouterr().err


@pytest.mark.parametrize("damage", ["started", "run_id", "sequence", "rejection"])
def test_otherwise_consistent_log_cannot_mask_contradiction(
    mock_log: list[dict[str, Any]], tmp_path: Path, damage: str
) -> None:
    records = json.loads(json.dumps(mock_log))
    receipt = next(r for r in records if r["event_type"] == "action_receipt")
    outcome = next(r for r in records if r["event_type"] == "action_outcome")
    if damage == "started":
        start = next(
            r for r in records
            if r["event_type"] == "world_state_event"
            and r["payload"]["event_type"] == "command_started"
        )
        records = records[:records.index(outcome) + 1] + [json.loads(json.dumps(start))]
        records[-1]["event_sequence"] = outcome["event_sequence"] + 1
        records[-1]["payload"]["evidence"]["command_id"] = "interrupted"
    elif damage == "run_id":
        outcome["payload"]["run_id"] = "different"
    elif damage == "sequence":
        outcome["event_sequence"] = receipt["event_sequence"] - 1
    else:
        outcome["payload"].update(assessment="changed", controller_verified=True)
        receipt["payload"]["native_acknowledgement"] = {"status": "rejected"}
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    evidence = assess_reporting_surface(path).action_evidence
    assert evidence == evaluate_log(path).action_evidence
    assert not evidence.command_coverage_complete
    if damage == "started":
        assert evidence.commands_without_pairs == 1
    else:
        assert evidence.inconsistent_pairs == 1
