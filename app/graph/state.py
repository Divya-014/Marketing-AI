"""Typed workflow state schema for LangGraph marketing content orchestration."""

from __future__ import annotations

from typing import Any, Optional, TypedDict


class MarketingWorkflowState(TypedDict, total=False):
    """Shared state passed between LangGraph nodes and persisted via checkpointing."""

    # Inputs & configuration
    campaign_brief: str
    brand_profile_id: int
    target_platforms: list[str]
    max_revisions: int

    # Retrieved context & generated content artifacts (JSON-serializable dicts)
    brand_profile: dict[str, Any]
    campaign_plan: dict[str, Any]
    blog_content: dict[str, Any]
    social_media_content: list[dict[str, Any]]
    seo_analysis: dict[str, Any]
    review_report: dict[str, Any]
    revision_feedback: Optional[str]

    # Revision, governance, publishing, and workflow lifecycle tracking
    revision_count: int
    approval_status: str
    human_decision: Optional[dict[str, Any]]
    publishing_results: Optional[dict[str, Any]]
    publishing_status: str
    workflow_status: str
    error_info: Optional[dict[str, Any]]
