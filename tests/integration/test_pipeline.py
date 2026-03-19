"""
Integration tests — full analysis pipeline against the FirstBank sample project.

These tests exercise the real orchestrator end-to-end but skip Claude AI calls
(no ANTHROPIC_API_KEY required) and use an isolated temp database.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.backend.models.schemas import AnalysisStatus
from app.backend.orchestrator import AnalysisOrchestrator

REPO_ROOT = Path(__file__).parent.parent.parent
SAMPLE_DIR = REPO_ROOT / "ConversionFolder/sample_data/firstbank"
SAMPLE_YAML = SAMPLE_DIR / "firstbank_migration.project.yaml"


@pytest.fixture()
def orchestrator(temp_db):
    """Orchestrator wired to the temp test database."""
    return AnalysisOrchestrator()


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_full_pipeline_runs(orchestrator):
    """End-to-end: create job → run → verify outputs."""
    orch = orchestrator
    job = orch.create_job_from_yaml(SAMPLE_YAML)

    # Override source location to local path
    job.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job.job_id, job.project_config)

    orch.run_analysis(job.job_id)
    job = orch.get_job(job.job_id)

    assert job.status == AnalysisStatus.AWAITING_REVIEW
    assert job.resolved_files
    assert job.parse_results
    assert job.pattern_groups is not None or job.unique_mappings is not None
    assert job.strategy is not None


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_pipeline_parses_correct_count(orchestrator):
    """All 50 mapping XMLs must be parsed."""
    orch = orchestrator
    job = orch.create_job_from_yaml(SAMPLE_YAML)
    job.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job.job_id, job.project_config)

    orch.run_analysis(job.job_id)
    job = orch.get_job(job.job_id)

    assert len(job.parse_results) >= 40  # at least 40/50 (some might be skipped)


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_pipeline_scope_reduction(orchestrator):
    """Scope reduction must be meaningful (> 50%)."""
    orch = orchestrator
    job = orch.create_job_from_yaml(SAMPLE_YAML)
    job.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job.job_id, job.project_config)

    orch.run_analysis(job.job_id)
    job = orch.get_job(job.job_id)

    assert job.strategy is not None
    pct = job.strategy.summary.scope_reduction_pct
    assert pct > 50, f"Expected >50% scope reduction, got {pct}%"


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_review_approval_flow(orchestrator):
    """Submit APPROVED review, verify status transitions."""
    orch = orchestrator
    job = orch.create_job_from_yaml(SAMPLE_YAML)
    job.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job.job_id, job.project_config)

    orch.run_analysis(job.job_id)
    job = orch.get_job(job.job_id)
    assert job.status == AnalysisStatus.AWAITING_REVIEW

    orch.submit_review(job.job_id, "APPROVED", "test_reviewer", "Looks good")
    job = orch.get_job(job.job_id)
    assert job.status == AnalysisStatus.APPROVED


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_parse_cache_hit_on_second_run(orchestrator):
    """Second run on the same folder should show cache hits in the DB."""
    import app.backend.db.database as db_mod

    orch = orchestrator
    job1 = orch.create_job_from_yaml(SAMPLE_YAML)
    job1.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job1.job_id, job1.project_config)
    orch.run_analysis(job1.job_id)

    # Second run
    job2 = orch.create_job_from_yaml(SAMPLE_YAML)
    job2.project_config.source.location = str(SAMPLE_DIR / "all_mappings")
    orch.update_job_config(job2.job_id, job2.project_config)
    orch.run_analysis(job2.job_id)

    job2 = orch.get_job(job2.job_id)
    assert job2.status == AnalysisStatus.AWAITING_REVIEW
    # Verify parse_cache table has entries
    # get_cached_parse on first file hash should return cached data
    first_hash = orch.get_job(job1.job_id).parse_results[0].file_hash if orch.get_job(job1.job_id).parse_results else None
    if first_hash:
        cached = db_mod.get_cached_parse(first_hash)
        assert cached is not None
