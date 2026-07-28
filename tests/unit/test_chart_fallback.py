"""Tests for the deterministic chart heuristic (research.md R8).

The fallback converts a class of model-output failures into a slightly less clever
chart instead of a failed request.
"""

from __future__ import annotations

from app.db.query_tool import QueryResult
from app.graph.nodes import _parse_analysis_json, build_chart_spec_fallback


def _result(columns: list[str], rows: list[dict]) -> QueryResult:
    return QueryResult(columns=columns, rows=rows)


def test_categorical_and_numeric_gives_bar() -> None:
    result = _result(
        ["product_name", "total_sales"],
        [{"product_name": f"p{i}", "total_sales": i} for i in range(5)],
    )
    spec = build_chart_spec_fallback(result)
    assert spec.chart_type == "bar"
    assert spec.x == "product_name"
    assert spec.y == "total_sales"


def test_temporal_x_gives_line() -> None:
    result = _result(
        ["order_date", "revenue"],
        [{"order_date": "2026-01-01", "revenue": 10}, {"order_date": "2026-01-02", "revenue": 20}],
    )
    assert build_chart_spec_fallback(result).chart_type == "line"


def test_single_row_gives_table() -> None:
    result = _result(["total"], [{"total": 42}])
    assert build_chart_spec_fallback(result).chart_type == "table"


def test_no_numeric_column_gives_table() -> None:
    result = _result(
        ["name", "city"],
        [{"name": "a", "city": "x"}, {"name": "b", "city": "y"}],
    )
    assert build_chart_spec_fallback(result).chart_type == "table"


def test_empty_result_gives_table() -> None:
    assert build_chart_spec_fallback(_result([], [])).chart_type == "table"


def test_many_rows_is_not_a_bar_chart() -> None:
    """A 200-bar chart is unreadable; past 25 categories a line reads better."""
    result = _result(
        ["label", "value"],
        [{"label": f"l{i}", "value": i} for i in range(40)],
    )
    assert build_chart_spec_fallback(result).chart_type != "bar"


def test_fallback_only_names_real_columns() -> None:
    result = _result(
        ["a", "b"], [{"a": "x", "b": 1}, {"a": "y", "b": 2}]
    )
    spec = build_chart_spec_fallback(result)
    assert set(spec.referenced_columns()) <= set(result.columns)


def test_booleans_are_not_treated_as_numeric() -> None:
    result = _result(
        ["name", "is_active"],
        [{"name": "a", "is_active": True}, {"name": "b", "is_active": False}],
    )
    assert build_chart_spec_fallback(result).chart_type == "table"


# ---------------------------------------------------------------------------
# Lenient JSON parsing
# ---------------------------------------------------------------------------


def test_parses_bare_json() -> None:
    assert _parse_analysis_json('{"analysis": "ok"}') == {"analysis": "ok"}


def test_parses_fenced_json() -> None:
    raw = '```json\n{"analysis": "ok"}\n```'
    assert _parse_analysis_json(raw) == {"analysis": "ok"}


def test_parses_json_with_surrounding_prose() -> None:
    raw = 'Sure! Here is the summary:\n{"analysis": "ok"}\nLet me know if you need more.'
    assert _parse_analysis_json(raw) == {"analysis": "ok"}


def test_returns_none_for_non_json() -> None:
    assert _parse_analysis_json("Widget A is the best seller.") is None


def test_returns_none_for_malformed_json() -> None:
    assert _parse_analysis_json('{"analysis": ') is None


# ---------------------------------------------------------------------------
# Validating the model's own chart suggestion
# ---------------------------------------------------------------------------


def _numeric_result() -> QueryResult:
    return _result(
        ["product_name", "total"],
        [{"product_name": "A", "total": 10}, {"product_name": "B", "total": 4}],
    )


def test_accepts_a_sound_suggestion() -> None:
    from app.graph.nodes import _coerce_chart_spec

    spec = _coerce_chart_spec(
        {"chart_type": "bar", "x": "product_name", "y": "total"}, _numeric_result()
    )
    assert spec is not None and spec.y == "total"


def test_rejects_a_non_numeric_y_axis() -> None:
    """Regression: a single-column text result ("which countries…") produced
    `{"chart_type": "bar", "y": "country"}`.

    Every referenced column existed, so the FR-013 check passed — but there is
    nothing to measure on the y-axis, and the client rendered an empty chart.
    """
    from app.graph.nodes import _coerce_chart_spec

    result = _result(["country"], [{"country": "Egypt"}, {"country": "Germany"}])
    assert _coerce_chart_spec({"chart_type": "bar", "x": "country", "y": "country"}, result) is None


def test_rejects_unknown_columns() -> None:
    from app.graph.nodes import _coerce_chart_spec

    assert _coerce_chart_spec(
        {"chart_type": "bar", "x": "nope", "y": "total"}, _numeric_result()
    ) is None


def test_rejects_scatter_with_a_non_numeric_x() -> None:
    from app.graph.nodes import _coerce_chart_spec

    assert _coerce_chart_spec(
        {"chart_type": "scatter", "x": "product_name", "y": "total"}, _numeric_result()
    ) is None


def test_table_suggestion_is_always_allowed() -> None:
    """A table needs no plottable axis, so the numeric rule must not reject it."""
    from app.graph.nodes import _coerce_chart_spec

    result = _result(["country"], [{"country": "Egypt"}])
    spec = _coerce_chart_spec({"chart_type": "table"}, result)
    assert spec is not None and spec.chart_type == "table"


def test_booleans_do_not_count_as_a_numeric_axis() -> None:
    from app.graph.nodes import _coerce_chart_spec

    result = _result(["name", "active"], [{"name": "a", "active": True}])
    assert _coerce_chart_spec({"chart_type": "bar", "x": "name", "y": "active"}, result) is None


def test_nulls_are_tolerated_when_other_rows_are_numeric() -> None:
    from app.graph.nodes import _coerce_chart_spec

    result = _result(
        ["name", "total"], [{"name": "a", "total": None}, {"name": "b", "total": 5}]
    )
    assert _coerce_chart_spec({"chart_type": "bar", "x": "name", "y": "total"}, result) is not None


def test_an_all_null_column_is_not_plottable() -> None:
    from app.graph.nodes import _coerce_chart_spec

    result = _result(["name", "total"], [{"name": "a", "total": None}])
    assert _coerce_chart_spec({"chart_type": "bar", "x": "name", "y": "total"}, result) is None
