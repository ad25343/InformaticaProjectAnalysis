"""Unit tests for the Informatica XML mapping parser."""
from __future__ import annotations

import pytest

from app.backend.agents.mapping_parser import MappingParseError, parse_mapping_xml
from app.backend.models.schemas import MappingParseResult


def test_parse_simple_xml(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    assert isinstance(result, MappingParseResult)
    assert result.mapping_name  # non-empty
    assert result.file_hash     # SHA-256 populated


def test_parse_result_has_transformations(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    # Every real mapping has at least a Source Qualifier
    assert len(result.transformations) >= 1


def test_parse_result_has_sources_and_targets(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    assert len(result.sources) >= 1
    assert len(result.targets) >= 1


def test_parse_medium_xml(sample_xml_medium):
    result = parse_mapping_xml(sample_xml_medium)
    assert result.mapping_name
    assert len(result.transformations) >= 1


def test_parse_nonexistent_file_raises():
    with pytest.raises((MappingParseError, FileNotFoundError)):
        parse_mapping_xml("/nonexistent/file.xml")


def test_parse_invalid_xml_raises(tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<<not xml>>")
    with pytest.raises((MappingParseError, Exception)):
        parse_mapping_xml(bad)


def test_file_hash_is_deterministic(sample_xml_path):
    r1 = parse_mapping_xml(sample_xml_path)
    r2 = parse_mapping_xml(sample_xml_path)
    assert r1.file_hash == r2.file_hash


def test_parse_all_sample_xmls():
    """Smoke-test: all 50 sample XMLs must parse without error."""
    from tests.conftest import SAMPLE_DIR
    xml_files = list(SAMPLE_DIR.glob("*.xml"))
    assert len(xml_files) >= 10, "Expected sample XMLs in all_mappings/"
    for f in xml_files:
        result = parse_mapping_xml(f)
        assert result.mapping_name, f"Empty mapping_name for {f.name}"
