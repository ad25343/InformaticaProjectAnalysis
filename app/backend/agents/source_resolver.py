"""
Source resolver — resolves project config source to a list of mapping XML files.

Phase 1, Step 1.1: Scan the source location using scope globs.

Supported source types:
  folder — local directory
  repo   — git repository URL (cloned to temp dir via GitPython)
  zip    — ZIP archive (extracted to temp dir)
  s3     — not yet supported
"""

from __future__ import annotations

import atexit
import logging
import shutil
import tempfile
import zipfile
from pathlib import Path

from app.backend.models.schemas import ProjectConfig

logger = logging.getLogger(__name__)


class SourceResolutionError(Exception):
    """Raised when source location cannot be resolved."""


def resolve_source(config: ProjectConfig) -> list[Path]:
    """
    Resolve the source location to a list of XML file paths.

    Returns:
        Sorted list of Path objects to mapping XML files.
    """
    source_type = config.source.type

    if source_type == "folder":
        return _resolve_folder(config)
    elif source_type == "repo":
        return _resolve_repo(config)
    elif source_type == "zip":
        return _resolve_zip(Path(config.source.location), job_id="adhoc")
    elif source_type == "s3":
        raise SourceResolutionError("S3 source type not yet supported")
    else:
        raise SourceResolutionError(f"Unknown source type: {source_type}")


def _resolve_folder(config: ProjectConfig) -> list[Path]:
    """Resolve a local folder source using scope globs."""
    root = Path(config.source.location)

    if not root.exists():
        raise SourceResolutionError(f"Source folder not found: {root}")

    if not root.is_dir():
        raise SourceResolutionError(f"Source path is not a directory: {root}")

    # Reject symlinks for security
    if root.is_symlink():
        raise SourceResolutionError(f"Symlinks not allowed: {root}")

    # Collect files matching include globs
    include_patterns = config.scope.mappings.include
    exclude_patterns = config.scope.mappings.exclude

    if not include_patterns:
        # Default: find all XML files
        include_patterns = ["**/*.xml"]

    included: set[Path] = set()
    for pattern in include_patterns:
        for match in root.glob(pattern):
            if match.is_file() and not match.is_symlink():
                included.add(match.resolve())

    # Remove excluded files
    excluded: set[Path] = set()
    for pattern in exclude_patterns:
        for match in root.glob(pattern):
            excluded.add(match.resolve())

    result = sorted(included - excluded)

    logger.info(
        "Resolved %d mapping files from %s (included=%d, excluded=%d)",
        len(result),
        root,
        len(included),
        len(excluded),
    )

    return result


def _resolve_repo(config: ProjectConfig) -> list[Path]:
    """Clone a git repository to a temp dir and resolve XML files from it."""
    try:
        import git
    except ImportError:
        raise SourceResolutionError(
            "GitPython not installed. Add 'gitpython>=3.1,<4.0' to requirements.txt"
        )

    url = config.source.location
    branch = config.source.branch or "main"
    subpath = config.source.path or ""

    tmp_dir = tempfile.mkdtemp(prefix="ipa_repo_")
    atexit.register(shutil.rmtree, tmp_dir, ignore_errors=True)

    logger.info("Cloning %s (branch=%s) to %s", url, branch, tmp_dir)
    try:
        git.Repo.clone_from(url, tmp_dir, branch=branch, depth=1, no_single_branch=True)
    except Exception as exc:
        raise SourceResolutionError(f"Failed to clone {url}: {exc}") from exc

    root = Path(tmp_dir) / subpath if subpath else Path(tmp_dir)
    if not root.exists():
        raise SourceResolutionError(f"Subpath not found in repo: {subpath}")

    # Reuse folder logic with a mock config pointing to tmp root
    include_patterns = config.scope.mappings.include or ["**/*.xml"]
    exclude_patterns = config.scope.mappings.exclude

    included: set[Path] = set()
    for pattern in include_patterns:
        for match in root.glob(pattern):
            if match.is_file() and not match.is_symlink():
                included.add(match.resolve())

    excluded: set[Path] = set()
    for pattern in exclude_patterns:
        for match in root.glob(pattern):
            excluded.add(match.resolve())

    result = sorted(included - excluded)
    logger.info("Repo source: resolved %d XML files from %s", len(result), url)
    return result


def _resolve_zip(zip_path: Path, job_id: str) -> list[Path]:
    """Extract a ZIP archive to a temp dir and resolve XML files from it."""
    from app.backend.config import settings

    if not zip_path.exists():
        raise SourceResolutionError(f"ZIP file not found: {zip_path}")

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    extract_dir = Path(settings.output_dir) / "uploads" / job_id
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            # Security: check total uncompressed size and path traversal
            total_size = sum(info.file_size for info in zf.infolist())
            if total_size > max_bytes:
                raise SourceResolutionError(
                    f"ZIP uncompressed size ({total_size // 1024 // 1024} MB) "
                    f"exceeds limit ({settings.max_upload_size_mb} MB)"
                )
            for member in zf.namelist():
                # Path traversal check
                resolved = (extract_dir / member).resolve()
                if not str(resolved).startswith(str(extract_dir.resolve())):
                    raise SourceResolutionError(f"Path traversal detected in ZIP: {member}")
            zf.extractall(extract_dir)
    except zipfile.BadZipFile as exc:
        raise SourceResolutionError(f"Invalid ZIP file: {exc}") from exc

    included = sorted(
        f for f in extract_dir.rglob("*.xml")
        if f.is_file() and not f.is_symlink()
    )
    logger.info("ZIP source: resolved %d XML files from %s", len(included), zip_path.name)
    return included
