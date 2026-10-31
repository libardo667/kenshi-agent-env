"""Client-size validation for live host diagnostics."""

from __future__ import annotations

import pytest

from kenshi_agent.control.calibration import validate_expected_client_size


def test_matching_client_size_is_accepted() -> None:
    validate_expected_client_size(
        1920,
        1080,
        expected_width=1920,
        expected_height=1080,
    )


def test_unconfigured_client_size_is_accepted() -> None:
    validate_expected_client_size(
        1280,
        720,
        expected_width=None,
        expected_height=None,
    )


def test_incomplete_expected_client_size_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="incomplete"):
        validate_expected_client_size(
            1920,
            1080,
            expected_width=1920,
            expected_height=None,
        )


def test_mismatched_client_size_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="does not match calibrated 1920x1080"):
        validate_expected_client_size(
            1280,
            720,
            expected_width=1920,
            expected_height=1080,
        )
