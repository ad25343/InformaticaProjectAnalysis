"""Unit tests for the project YAML config parser."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from app.backend.agents.config_parser import ConfigParseError, parse_project_config
from app.backend.models.schemas import ProjectConfig


def _write_yaml(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "test.project.yaml"
    p.write_text(textwrap.dedent(content))
    return p


def test_parse_minimal_config(tmp_path):
    yaml_path = _write_yaml(
        tmp_path,
        """
        project:
          name: TestProject
          version: "1.0"
        source:
          type: folder
          location: /some/path
        scope:
          mappings:
            include: ["**/*.xml"]
            exclude: []
        settings:
          classify_expressions: false
        """,
    )
    cfg = parse_project_config(yaml_path)
    assert isinstance(cfg, ProjectConfig)
    assert cfg.project.name == "TestProject"
    assert cfg.source.type == "folder"
    assert cfg.source.location == "/some/path"


def test_parse_firstbank_yaml(sample_yaml_path):
    cfg = parse_project_config(sample_yaml_path)
    assert cfg.project.name  # non-empty
    assert cfg.source.type in ("folder", "repo", "zip")


def test_missing_file_raises():
    with pytest.raises((ConfigParseError, FileNotFoundError)):
        parse_project_config(Path("/nonexistent/path/config.yaml"))


def test_invalid_yaml_raises(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("{invalid yaml: [missing bracket")
    with pytest.raises(ConfigParseError):
        parse_project_config(bad)


def test_missing_required_field_raises(tmp_path):
    yaml_path = _write_yaml(
        tmp_path,
        """
        project:
          name: Incomplete
        # missing 'source' block
        """,
    )
    with pytest.raises((ConfigParseError, Exception)):
        parse_project_config(yaml_path)
