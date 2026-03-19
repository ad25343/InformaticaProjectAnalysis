"""
Reconciliation AI Annotator — v1.1

Optional AI pass that enriches MappingReconciliation entries with caveats
and notes for mappings that have SQL overrides or complex expression logic.

Gated by settings.anthropic_api_key. Non-fatal — annotation failures leave
the manifest intact with ai_annotated=False.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob, ReconciliationManifest

logger = logging.getLogger(__name__)


def _is_complex(mapping_name: str, job: "AnalysisJob") -> bool:
    """Return True if the mapping has SQL overrides or complex expression classifications."""
    for pr in job.parse_results:
        if pr.mapping_name != mapping_name:
            continue
        # Has a SQL override on any Source Qualifier
        for t in pr.transformations:
            if t.type == "Source Qualifier" and t.sql_query:
                return True
        # Has any AI-classified non-trivial expression
        for label in pr.expression_classifications.values():
            if label not in ("SIMPLE_CALC", "UNKNOWN"):
                return True
        # Has SQL interpretations
        if pr.sql_interpretations:
            return True
    return False


def _build_prompt(mapping_name: str, job: "AnalysisJob") -> str:
    """Build a concise context string for Claude to annotate."""
    lines = [f"Mapping: {mapping_name}"]
    for pr in job.parse_results:
        if pr.mapping_name != mapping_name:
            continue

        if pr.source_table_names:
            lines.append(f"Sources: {', '.join(pr.source_table_names)}")
        if pr.target_table_names:
            lines.append(f"Targets: {', '.join(pr.target_table_names)}")

        for t in pr.transformations:
            if t.type == "Source Qualifier" and t.sql_query:
                lines.append(f"SQL override:\n{t.sql_query[:400]}")

        if pr.expression_classifications:
            lines.append("Expression classifications: " +
                         str(dict(list(pr.expression_classifications.items())[:5])))

        if pr.sql_interpretations:
            interp_summary = {k: v.get("business_intent", "") for k, v in
                              list(pr.sql_interpretations.items())[:3]}
            lines.append(f"SQL interpretations: {json.dumps(interp_summary)}")
        break

    return "\n".join(lines)


async def annotate_reconciliation_manifest(
    manifest: "ReconciliationManifest",
    job: "AnalysisJob",
) -> "ReconciliationManifest":
    """
    Enrich complex mapping reconciliation entries with AI-generated caveats.

    For each mapping with SQL overrides or complex expressions, ask Claude
    to add a short note about what additional validation is recommended
    beyond a simple row-count check.

    Returns the same manifest with notes populated on complex mappings.
    """
    from app.backend.agents._client import make_client
    from app.backend.agents.retry import claude_with_retry
    from app.backend.config import settings

    # Index manifest entries by mapping name for fast lookup
    manifest_index = {m.mapping_name: m for m in manifest.mappings}

    # Collect only the complex mappings that need annotation
    to_annotate = [
        m for m in manifest.mappings
        if not m.ai_annotated and _is_complex(m.mapping_name, job)
    ]

    if not to_annotate:
        logger.info("Reconciliation annotator: no complex mappings to annotate")
        return manifest

    logger.info("Reconciliation annotator: annotating %d complex mappings", len(to_annotate))

    client = make_client()

    # Process in batches of 10 (each gets its own message for focused output)
    for entry in to_annotate:
        context = _build_prompt(entry.mapping_name, job)
        prompt = (
            f"You are a data migration test consultant.\n\n"
            f"Given this Informatica mapping analysis, write a 1-3 sentence note "
            f"describing what additional reconciliation checks are recommended beyond "
            f"a simple row-count comparison. Be specific about join cardinality, "
            f"intermediate tables, or expression logic that the test plan should cover.\n\n"
            f"Context:\n{context}\n\n"
            f"Respond with ONLY the note text — no preamble, no bullet points."
        )

        try:
            response = await claude_with_retry(
                client=client,
                model=settings.claude_model,
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}],
            )
            note = response.content[0].text.strip()
            if note:
                manifest_index[entry.mapping_name].notes = note
                manifest_index[entry.mapping_name].ai_annotated = True
        except Exception as exc:
            logger.warning("AI annotation failed for %s (non-fatal): %s", entry.mapping_name, exc)

    annotated_count = sum(1 for m in manifest.mappings if m.ai_annotated)
    logger.info("Reconciliation annotator: annotated %d/%d mappings",
                annotated_count, len(to_annotate))
    return manifest
