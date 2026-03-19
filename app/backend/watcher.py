"""
Project YAML watcher — polls a directory for *.project.yaml files and
automatically triggers analysis jobs.

Adapted from ConversionFolder/app/backend/watcher.py.

Usage (from lifespan in main.py):
    asyncio.create_task(run_watcher_loop(orchestrator, watch_dir, poll_interval))
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.backend.orchestrator import AnalysisOrchestrator

logger = logging.getLogger(__name__)


async def run_watcher_loop(
    orchestrator: "AnalysisOrchestrator",
    watch_dir: str,
    poll_interval: int = 30,
) -> None:
    """
    Poll watch_dir every poll_interval seconds for *.project.yaml files.

    On detection:
      1. Create an analysis job from the YAML.
      2. Run analysis in a background thread pool worker.
      3. Move the YAML to processed/ (success) or failed/ (error).
    """
    watch_path = Path(watch_dir)
    watch_path.mkdir(parents=True, exist_ok=True)
    (watch_path / "processed").mkdir(exist_ok=True)
    (watch_path / "failed").mkdir(exist_ok=True)

    seen: set[str] = set()  # track in-flight files to avoid double-processing
    logger.info("Watcher started — polling %s every %ds", watch_path, poll_interval)

    while True:
        try:
            yaml_files = sorted(watch_path.glob("*.project.yaml"))
            for yaml_file in yaml_files:
                if yaml_file.name in seen:
                    continue
                seen.add(yaml_file.name)
                logger.info("Watcher: detected %s", yaml_file.name)
                asyncio.get_event_loop().run_in_executor(
                    None, _process_yaml, orchestrator, yaml_file, watch_path
                )
        except Exception as exc:
            logger.error("Watcher loop error: %s", exc, exc_info=True)

        await asyncio.sleep(poll_interval)


def _process_yaml(
    orchestrator: "AnalysisOrchestrator",
    yaml_file: Path,
    watch_path: Path,
) -> None:
    """Process a single project YAML file synchronously (runs in thread pool)."""
    import queue as stdlib_queue

    processed_dir = watch_path / "processed"
    failed_dir = watch_path / "failed"
    now_str = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")

    try:
        job = orchestrator.create_job_from_yaml(str(yaml_file))
        logger.info("Watcher: created job %s for %s", job.job_id, job.project_name)

        q: stdlib_queue.Queue = stdlib_queue.Queue()
        orchestrator.run_analysis_with_progress(job.job_id, q)

        # Move to processed/
        dest = processed_dir / f"{now_str}_{yaml_file.name}"
        shutil.move(str(yaml_file), str(dest))
        logger.info("Watcher: job %s complete → moved to %s", job.job_id, dest.name)

    except Exception as exc:
        logger.error("Watcher: failed to process %s: %s", yaml_file.name, exc, exc_info=True)
        # Write error sidecar
        error_file = failed_dir / f"{now_str}_{yaml_file.stem}.error"
        error_file.write_text(traceback.format_exc())
        # Move YAML to failed/
        dest = failed_dir / f"{now_str}_{yaml_file.name}"
        try:
            shutil.move(str(yaml_file), str(dest))
        except Exception:
            pass
