"""Unit tests for the pattern grouper."""
from __future__ import annotations


from app.backend.agents.mapping_parser import parse_mapping_xml
from app.backend.agents.pattern_grouper import group_mappings
from app.backend.agents.spine_extractor import extract_spine
from app.backend.models.schemas import AnalysisSettings, PatternGroup, UniqueMapping
from tests.conftest import SAMPLE_DIR


def _load_results_and_spines(n: int = 20):
    """Parse up to n sample XMLs and extract their spines."""
    results = []
    for xml in sorted(SAMPLE_DIR.glob("*.xml"))[:n]:
        try:
            results.append(parse_mapping_xml(xml))
        except Exception:
            pass
    spines = [extract_spine(r) for r in results]
    return results, spines


def test_grouper_returns_groups_and_uniques():
    results, spines = _load_results_and_spines()
    assert results, "No parse results loaded"
    settings = AnalysisSettings()
    groups, uniques = group_mappings(results, spines, settings)
    assert isinstance(groups, list)
    assert isinstance(uniques, list)
    assert len(groups) + len(uniques) > 0


def test_all_mappings_accounted_for():
    results, spines = _load_results_and_spines()
    settings = AnalysisSettings()
    groups, uniques = group_mappings(results, spines, settings)
    in_groups = sum(len(g.members) for g in groups)
    total = in_groups + len(uniques)
    assert total == len(results)


def test_groups_have_required_fields():
    results, spines = _load_results_and_spines()
    settings = AnalysisSettings()
    groups, _ = group_mappings(results, spines, settings)
    for g in groups:
        assert isinstance(g, PatternGroup)
        assert g.group_name
        assert g.spine_signature
        assert len(g.members) >= settings.min_group_size


def test_unique_mappings_have_reason():
    results, spines = _load_results_and_spines()
    settings = AnalysisSettings()
    _, uniques = group_mappings(results, spines, settings)
    for u in uniques:
        assert isinstance(u, UniqueMapping)
        assert u.mapping_name
        assert u.reason  # uniqueness reason is set


def test_confidence_assigned():
    results, spines = _load_results_and_spines()
    settings = AnalysisSettings()
    groups, _ = group_mappings(results, spines, settings)
    valid_levels = {"HIGH", "MEDIUM", "LOW", "UNCLASSIFIED"}
    for g in groups:
        for m in g.members:
            assert m.confidence.value in valid_levels
