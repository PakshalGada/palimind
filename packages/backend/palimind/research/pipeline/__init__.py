"""Multi-agent deep-research pipeline (v2)."""

from palimind.research.pipeline.orchestrator import (
    PipelineConfig,
    ResearchOrchestrator,
    run_research_pipeline,
)
from palimind.research.pipeline.registry import QueryLog, SourceRegistry, normalize_url
from palimind.research.pipeline.schema import (
    extract_json,
    validate_clarifier,
    validate_plan,
    validate_subagent,
    validate_verdict,
)
from palimind.research.pipeline.trace import RunTrace

__all__ = [
    "PipelineConfig",
    "ResearchOrchestrator",
    "run_research_pipeline",
    "QueryLog",
    "SourceRegistry",
    "normalize_url",
    "extract_json",
    "validate_clarifier",
    "validate_plan",
    "validate_subagent",
    "validate_verdict",
    "RunTrace",
]
