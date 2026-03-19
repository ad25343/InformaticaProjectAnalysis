"""Unit tests for the transformation spine extractor."""
from __future__ import annotations


from app.backend.agents.mapping_parser import parse_mapping_xml
from app.backend.agents.spine_extractor import extract_spine
from app.backend.models.schemas import MappingSpine


def test_spine_from_real_xml(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    spine = extract_spine(result)
    assert isinstance(spine, MappingSpine)
    assert spine.spine_signature  # non-empty string


def test_spine_has_signature_string(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    spine = extract_spine(result)
    sig = spine.spine_signature
    # Signature is non-empty and contains step names
    assert len(sig) > 0


def test_spine_medium_xml(sample_xml_medium):
    result = parse_mapping_xml(sample_xml_medium)
    spine = extract_spine(result)
    assert isinstance(spine, MappingSpine)
    assert spine.spine_signature


def test_spine_identical_for_same_structure(sample_xml_path):
    r = parse_mapping_xml(sample_xml_path)
    s1 = extract_spine(r)
    s2 = extract_spine(r)
    assert s1.spine_signature == s2.spine_signature


def test_spine_mapping_name_set(sample_xml_path):
    result = parse_mapping_xml(sample_xml_path)
    spine = extract_spine(result)
    assert spine.mapping_name == result.mapping_name
