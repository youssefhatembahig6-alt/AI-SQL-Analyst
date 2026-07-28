"""JSON coercion of MySQL values (research.md R10).

Without this pass the first `SUM()` query fails serialisation, because MySQL
returns Decimal and json cannot encode it.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from app.db.query_tool import coerce_row, coerce_value


@pytest.mark.parametrize(
    "raw,expected",
    [
        # Integral Decimals stay integers: SUM(quantity) should read 23, not 23.0.
        (Decimal("23"), 23),
        (Decimal("0"), 0),
        (Decimal("-5"), -5),
        (Decimal("1420.00"), 1420),
        # Genuinely fractional values become floats.
        (Decimal("49.99"), 49.99),
        (Decimal("0.5"), 0.5),
    ],
)
def test_decimal_coercion(raw: Decimal, expected: object) -> None:
    result = coerce_value(raw)
    assert result == expected
    assert type(result) is type(expected)


def test_temporal_values_become_iso_strings() -> None:
    assert coerce_value(date(2026, 7, 27)) == "2026-07-27"
    assert coerce_value(datetime(2026, 7, 27, 22, 5)) == "2026-07-27T22:05:00"
    assert coerce_value(time(9, 30)) == "09:30:00"


def test_timedelta_is_stringified() -> None:
    assert coerce_value(timedelta(hours=2)) == "2:00:00"


def test_binary_is_replaced_not_dumped() -> None:
    """Raw bytes are neither JSON-serialisable nor useful in a chart."""
    assert coerce_value(b"\x00\x01\x02") == "<binary>"


def test_passthrough_types_are_untouched() -> None:
    for value in (None, "text", 42, 3.14, True, False):
        assert coerce_value(value) is value


def test_row_coercion_preserves_keys() -> None:
    row = {"name": "Widget", "qty": Decimal("7"), "price": Decimal("19.95")}
    assert coerce_row(row) == {"name": "Widget", "qty": 7, "price": 19.95}


def test_coerced_rows_are_json_serialisable() -> None:
    import json

    row = {
        "n": Decimal("23"),
        "money": Decimal("49.99"),
        "when": datetime(2026, 7, 27, 12, 0),
        "blob": b"\xff",
    }
    json.dumps(coerce_row(row))  # must not raise
