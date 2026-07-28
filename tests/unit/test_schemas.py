"""Contract tests for the Pydantic models.

`AnalystResponse` is fixed by Constitution Principle II; these tests are what keep
it from drifting.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models.schemas import (
    ERROR_STATUS,
    AnalystResponse,
    AskRequest,
    ChartSpec,
    ErrorCategory,
)


# ---------------------------------------------------------------------------
# AskRequest
# ---------------------------------------------------------------------------


def test_accepts_a_real_question() -> None:
    assert AskRequest(question="Show the best-selling products").question


@pytest.mark.parametrize("blank", ["", "   ", "\n\t ", "  \r\n  "])
def test_rejects_blank_questions(blank: str) -> None:
    """`min_length=1` alone accepts "   ", which is why the validator exists."""
    with pytest.raises(ValidationError):
        AskRequest(question=blank)


def test_rejects_overlong_question() -> None:
    with pytest.raises(ValidationError):
        AskRequest(question="x" * 1001)


# ---------------------------------------------------------------------------
# AnalystResponse — the five-field contract
# ---------------------------------------------------------------------------


def _valid_payload() -> dict:
    return {
        "sql": "SELECT product_name, total_sales FROM v",
        "columns": ["product_name", "total_sales"],
        "rows": [{"product_name": "Widget A", "total_sales": 1420}],
        "analysis": "Widget A leads with 1,420 units.",
        "chart_spec": {"chart_type": "bar", "x": "product_name", "y": "total_sales"},
    }


def test_accepts_the_contract_example() -> None:
    """The example in contracts/service-a-openapi.yaml must validate."""
    response = AnalystResponse.model_validate(_valid_payload())
    assert set(response.model_dump()) == {
        "sql",
        "columns",
        "rows",
        "analysis",
        "chart_spec",
    }


def test_rejects_a_sixth_field() -> None:
    """Principle II fixes the contract at exactly five fields."""
    payload = _valid_payload() | {"error": "something went wrong"}
    with pytest.raises(ValidationError):
        AnalystResponse.model_validate(payload)


def test_rejects_more_than_two_hundred_rows() -> None:
    payload = _valid_payload()
    payload["rows"] = [{"product_name": f"p{i}", "total_sales": i} for i in range(201)]
    with pytest.raises(ValidationError):
        AnalystResponse.model_validate(payload)


def test_accepts_exactly_two_hundred_rows() -> None:
    payload = _valid_payload()
    payload["rows"] = [{"product_name": f"p{i}", "total_sales": i} for i in range(200)]
    assert len(AnalystResponse.model_validate(payload).rows) == 200


def test_rejects_chart_referencing_unknown_column() -> None:
    """FR-013 — a chart naming a column that was never returned renders an empty axis."""
    payload = _valid_payload()
    payload["chart_spec"] = {"chart_type": "bar", "x": "nonexistent", "y": "total_sales"}
    with pytest.raises(ValidationError):
        AnalystResponse.model_validate(payload)


def test_rejects_row_key_not_in_columns() -> None:
    payload = _valid_payload()
    payload["rows"] = [{"product_name": "A", "surprise": 1}]
    with pytest.raises(ValidationError):
        AnalystResponse.model_validate(payload)


def test_accepts_empty_result_with_table_chart() -> None:
    payload = _valid_payload()
    payload["rows"] = []
    payload["columns"] = []
    payload["chart_spec"] = {"chart_type": "table"}
    assert AnalystResponse.model_validate(payload).rows == []


def test_rejects_empty_analysis() -> None:
    payload = _valid_payload() | {"analysis": ""}
    with pytest.raises(ValidationError):
        AnalystResponse.model_validate(payload)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


def test_every_error_category_has_a_status() -> None:
    missing = [c for c in ErrorCategory if c not in ERROR_STATUS]
    assert not missing, f"ErrorCategory values with no HTTP status: {missing}"


def test_error_statuses_are_not_success_codes() -> None:
    """A failure must never be reported as 2xx (FR-020a)."""
    for category, status in ERROR_STATUS.items():
        assert status >= 400, f"{category} maps to a success status {status}"


def test_chart_spec_reports_referenced_columns() -> None:
    spec = ChartSpec(chart_type="bar", x="a", y="b", series=None)
    assert spec.referenced_columns() == ["a", "b"]
