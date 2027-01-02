"""LangGraph StateGraph compilation, conditional routing, SQLite checkpointing, and runner helpers."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Iterable, Optional

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.blog_generator import BlogContentAgent
from app.agents.campaign_orchestrator import CampaignOrchestratorAgent
from app.agents.content_review_agent import ContentReviewAgent
from app.agents.platform_config import DEFAULT_SOCIAL_PLATFORMS
from app.agents.seo_agent import SEOAgent
from app.agents.social_generator import SocialMediaContentAgent
from app.graph.nodes import build_workflow_nodes
from app.graph.state import MarketingWorkflowState
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService
from app.tools.mcp_client import MCPPublishingClient

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CHECKPOINT_DB_PATH = PROJECT_ROOT / "data" / "langgraph_checkpoints.db"


@contextmanager
def open_sqlite_checkpointer(
    db_path: Optional[Path | str] = None,
) -> Generator[SqliteSaver, None, None]:
    """Open a persistent SQLite-backed LangGraph checkpointer and close it cleanly."""
    resolved = str(db_path) if db_path is not None else str(DEFAULT_CHECKPOINT_DB_PATH)
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(resolved, check_same_thread=False)
    try:
        saver = SqliteSaver(conn)
        saver.setup()
        yield saver
    finally:
        conn.close()


def _route_after_node(next_node: str):
    """Route to next_node on success, or END immediately if a node failed."""

    def router(state: MarketingWorkflowState) -> str:
        if state.get("workflow_status") == "failed" or state.get("error_info"):
            return END
        return next_node

    return router


def route_after_review(state: MarketingWorkflowState) -> str:
    """Route after Content Review to human approval, revision loop, or manual attention."""
    if state.get("workflow_status") == "failed" or state.get("error_info"):
        return END

    review_report = state.get("review_report") or {}
    revision_required = bool(review_report.get("revision_required", True))
    if not revision_required:
        return "human_approval"

    revision_count = int(state.get("revision_count", 0))
    max_revisions = int(state.get("max_revisions", 2))
    if revision_count < max_revisions:
        return "revision_handling"
    return "manual_attention"


def route_after_human_approval(state: MarketingWorkflowState) -> str:
    """Publish ONLY after explicit human approval; otherwise end without publishing."""
    if state.get("approval_status") == "approved":
        return "publishing"
    return END


def build_marketing_workflow_graph(
    *,
    checkpointer: Optional[Any] = None,
    brand_profile_service: Optional[BrandProfileService] = None,
    gemini_service: Optional[GeminiService] = None,
    orchestrator_agent: Optional[CampaignOrchestratorAgent] = None,
    blog_agent: Optional[BlogContentAgent] = None,
    social_agent: Optional[SocialMediaContentAgent] = None,
    seo_agent: Optional[SEOAgent] = None,
    review_agent: Optional[ContentReviewAgent] = None,
    mcp_client: Optional[MCPPublishingClient] = None,
):
    """Build and compile the end-to-end Marketing AI LangGraph StateGraph."""
    nodes = build_workflow_nodes(
        brand_profile_service=brand_profile_service,
        gemini_service=gemini_service,
        orchestrator_agent=orchestrator_agent,
        blog_agent=blog_agent,
        social_agent=social_agent,
        seo_agent=seo_agent,
        review_agent=review_agent,
        mcp_client=mcp_client,
    )

    builder = StateGraph(MarketingWorkflowState)
    for node_name, node_fn in nodes.items():
        builder.add_node(node_name, node_fn)

    builder.add_edge(START, "campaign_planning")
    builder.add_conditional_edges(
        "campaign_planning",
        _route_after_node("content_generation"),
        {"content_generation": "content_generation", END: END},
    )
    builder.add_conditional_edges(
        "content_generation",
        _route_after_node("seo_analysis"),
        {"seo_analysis": "seo_analysis", END: END},
    )
    builder.add_conditional_edges(
        "seo_analysis",
        _route_after_node("content_review"),
        {"content_review": "content_review", END: END},
    )
    builder.add_conditional_edges(
        "content_review",
        route_after_review,
        {
            "human_approval": "human_approval",
            "revision_handling": "revision_handling",
            "manual_attention": "manual_attention",
            END: END,
        },
    )
    builder.add_edge("revision_handling", "content_generation")
    builder.add_edge("manual_attention", END)
    builder.add_conditional_edges(
        "human_approval",
        route_after_human_approval,
        {"publishing": "publishing", END: END},
    )
    builder.add_edge("publishing", END)

    return builder.compile(checkpointer=checkpointer)


def make_thread_config(thread_id: str) -> dict[str, dict[str, str]]:
    """Build a LangGraph runnable config scoped to a specific workflow thread."""
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id must be a non-empty string.")
    return {"configurable": {"thread_id": thread_id.strip()}}


def extract_interrupt_payload(graph: Any, thread_id: str) -> Optional[Any]:
    """Inspect the checkpointed state and return the active interrupt payload, if paused."""
    snapshot = graph.get_state(make_thread_config(thread_id))
    for task in getattr(snapshot, "tasks", ()) or ():
        interrupts = getattr(task, "interrupts", ()) or ()
        if interrupts:
            return interrupts[0].value
    return None


def start_marketing_workflow(
    graph: Any,
    *,
    thread_id: str,
    campaign_brief: str,
    brand_profile_id: int,
    target_platforms: Iterable[str] = DEFAULT_SOCIAL_PLATFORMS,
    max_revisions: int = 2,
) -> dict[str, Any]:
    """Invoke the workflow until completion or a human-approval interrupt."""
    initial_state: MarketingWorkflowState = {
        "campaign_brief": campaign_brief,
        "brand_profile_id": brand_profile_id,
        "target_platforms": list(target_platforms),
        "max_revisions": max_revisions,
        "revision_count": 0,
        "approval_status": "pending",
        "workflow_status": "initialized",
    }
    return graph.invoke(initial_state, config=make_thread_config(thread_id))


def resume_marketing_workflow(
    graph: Any,
    *,
    thread_id: str,
    approved: bool,
    reviewer_notes: str = "",
) -> dict[str, Any]:
    """Resume a paused workflow thread with a human approval or rejection decision."""
    return graph.invoke(
        Command(resume={"approved": bool(approved), "reviewer_notes": reviewer_notes}),
        config=make_thread_config(thread_id),
    )
