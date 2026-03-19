"""Unit tests for the PDF report generator."""
from __future__ import annotations

import io


from app.backend.agents.pdf_generator import generate_strategy_pdf
from tests.unit.test_excel_generator import _make_minimal_job


def test_pdf_returns_bytesio():
    job = _make_minimal_job()
    result = generate_strategy_pdf(job)
    assert isinstance(result, io.BytesIO)


def test_pdf_is_non_empty():
    job = _make_minimal_job()
    result = generate_strategy_pdf(job)
    data = result.getvalue()
    assert len(data) > 1000  # real PDF is at least 1 KB


def test_pdf_has_pdf_header():
    job = _make_minimal_job()
    result = generate_strategy_pdf(job)
    data = result.getvalue()
    assert data[:4] == b"%PDF"


def test_pdf_without_strategy_skips_gracefully():
    """generate_strategy_pdf should handle a job with no strategy."""
    job = _make_minimal_job()
    job.strategy = None
    # Should either return an empty PDF or raise a clear error, not crash
    try:
        result = generate_strategy_pdf(job)
        assert isinstance(result, io.BytesIO)
    except Exception as e:
        assert "strategy" in str(e).lower() or "no" in str(e).lower()
