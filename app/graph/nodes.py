"""LangGraph node implementations reusing existing Marketing AI agents and services."""

from __future__ import annotations

from typing import Any, Callable, Optional

from langgraph.types import interrupt

from app.agents.blog_generator import BlogContentAgent
from app.agents.campaign_orchestrator import CampaignOrchestratorAgent, CampaignPlan
from app.agents.content_review_agent import ContentReviewAgent
from app.agents.content_schemas import BlogArticle, SocialMediaPost
from app.agents.platform_config import DEFAULT_SOCIAL_PLATFORMS, normalize_platform_name
from app.agents.seo_agent import SEOAgent, SEOAnalysisReport
from app.agents.social_generator import SocialMediaContentAgent
from app.graph.state import MarketingWorkflowState
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService
from app.tools.mcp_client import MCPClientError, MCPPublishingClient


def _failure_update(node_name: str, exc: Exception) -> dict[str, Any]:
    """Build a consistent state update when a node fails."""
    return {
        "workflow_status": "failed",
        "error_info": {
            "node": node_name,
            "error_type": type(exc).__name__,
            "message": str(exc),
        },
    }


def _format_asset_feedback(label: str, review_dict: dict[str, Any]) -> list[str]:
    """Extract actionable issues and suggestions from a single review report dict."""
    lines: list[str] = [
        f"[{label}] Status={review_dict.get('overall_status')} "
        f"(Quality={review_dict.get('quality_score')}, "
        f"Compliance={review_dict.get('brand_compliance_score')})"
    ]
    for issue in review_dict.get("issues_found", []):
        lines.append(
            f"  - [{str(issue.get('severity', 'issue')).upper()} | {issue.get('category')}] "
            f"{issue.get('description')}"
        )
    for suggestion in review_dict.get("improvement_suggestions", []):
        lines.append(f"  - Suggestion: {suggestion}")
    return lines


def build_workflow_nodes(
    *,
    brand_profile_service: Optional[BrandProfileService] = None,
    gemini_service: Optional[GeminiService] = None,
    orchestrator_agent: Optional[CampaignOrchestratorAgent] = None,
    blog_agent: Optional[BlogContentAgent] = None,
    social_agent: Optional[SocialMediaContentAgent] = None,
    seo_agent: Optional[SEOAgent] = None,
    review_agent: Optional[ContentReviewAgent] = None,
    mcp_client: Optional[MCPPublishingClient] = None,
) -> dict[str, Callable[[MarketingWorkflowState], dict[str, Any]]]:
    """Construct LangGraph node callables backed by existing modular agents."""
    brand_service = brand_profile_service or BrandProfileService()
    orchestrator = orchestrator_agent or CampaignOrchestratorAgent(
        brand_profile_service=brand_service,
        gemini_service=gemini_service,
    )
    blog_gen = blog_agent or BlogContentAgent(
        gemini_service=gemini_service,
        brand_profile_service=brand_service,
    )
    social_gen = social_agent or SocialMediaContentAgent(
        gemini_service=gemini_service,
        brand_profile_service=brand_service,
    )
    seo = seo_agent or SEOAgent(
        gemini_service=gemini_service,
        brand_profile_service=brand_service,
    )
    reviewer = review_agent or ContentReviewAgent(
        gemini_service=gemini_service,
        brand_profile_service=brand_service,
    )
    publisher_client = mcp_client or MCPPublishingClient()

    def campaign_planning_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 1: Retrieve BrandProfile and produce a validated CampaignPlan."""
        try:
            brief = state.get("campaign_brief", "")
            brand_id = state.get("brand_profile_id")
            if brand_id is None:
                raise ValueError("'brand_profile_id' is required to start the workflow.")

            result = orchestrator.orchestrate(brief, brand_id)
            return {
                "brand_profile": result.brand_context,
                "campaign_plan": result.campaign_plan.model_dump(),
                "target_platforms": list(state.get("target_platforms") or DEFAULT_SOCIAL_PLATFORMS),
                "max_revisions": int(state.get("max_revisions", 2)),
                "revision_count": int(state.get("revision_count", 0)),
                "approval_status": "pending",
                "publishing_status": "not_started",
                "workflow_status": "planned",
                "error_info": None,
            }
        except Exception as exc:
            return _failure_update("campaign_planning", exc)

    def content_generation_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 2: Generate (or selectively revise) blog and social media content."""
        try:
            plan_dict = state.get("campaign_plan")
            brand_dict = state.get("brand_profile")
            if not plan_dict or not brand_dict:
                raise ValueError("Missing 'campaign_plan' or 'brand_profile' for content generation.")

            plan = CampaignPlan.model_validate(plan_dict)
            platforms = list(state.get("target_platforms") or DEFAULT_SOCIAL_PLATFORMS)
            revision_feedback = state.get("revision_feedback")
            prior_review = state.get("review_report") or {}

            # On initial run, generate blog; on revision, regenerate blog only if review flagged it.
            existing_blog = state.get("blog_content")
            blog_review = prior_review.get("blog_review") or {}
            should_generate_blog = (
                not existing_blog
                or bool(blog_review.get("revision_required", False))
            )
            if should_generate_blog:
                generated_blog = blog_gen.generate_blog(
                    plan,
                    brand_dict,
                    revision_feedback=revision_feedback,
                    previous_draft=existing_blog,
                )
                blog_payload = generated_blog.model_dump()
            else:
                blog_payload = dict(existing_blog)

            # On revision, regenerate only social posts whose prior review required changes.
            existing_posts_by_platform: dict[str, dict[str, Any]] = {}
            for post_dict in state.get("social_media_content") or []:
                canonical = normalize_platform_name(str(post_dict.get("platform", "")))
                existing_posts_by_platform[canonical] = dict(post_dict)

            social_reviews_by_platform: dict[str, dict[str, Any]] = dict(
                prior_review.get("social_reviews") or {}
            )

            updated_posts: list[dict[str, Any]] = []
            for raw_platform in platforms:
                canonical_platform = normalize_platform_name(raw_platform)
                prev_post = existing_posts_by_platform.get(canonical_platform)
                prev_post_review = social_reviews_by_platform.get(canonical_platform) or {}
                needs_post_gen = (
                    prev_post is None
                    or bool(prev_post_review.get("revision_required", False))
                )
                if needs_post_gen:
                    post = social_gen.generate_post(
                        plan,
                        brand_dict,
                        canonical_platform,
                        revision_feedback=revision_feedback,
                        previous_draft=prev_post,
                    )
                    updated_posts.append(post.model_dump())
                else:
                    updated_posts.append(prev_post)

            return {
                "blog_content": blog_payload,
                "social_media_content": updated_posts,
                "workflow_status": "generated",
                "error_info": None,
            }
        except Exception as exc:
            return _failure_update("content_generation", exc)

    def seo_analysis_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 3: Run SEO analysis on the generated blog article."""
        try:
            blog_dict = state.get("blog_content")
            brand_dict = state.get("brand_profile")
            if not blog_dict or not brand_dict:
                raise ValueError("Missing 'blog_content' or 'brand_profile' for SEO analysis.")

            article = BlogArticle.model_validate(blog_dict)
            seo_report = seo.analyze_blog(article, brand_dict)
            return {
                "seo_analysis": seo_report.model_dump(),
                "workflow_status": "seo_analyzed",
                "error_info": None,
            }
        except Exception as exc:
            return _failure_update("seo_analysis", exc)

    def content_review_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 4: Run hybrid deterministic + Gemini review across blog and social posts."""
        try:
            blog_dict = state.get("blog_content")
            social_list = state.get("social_media_content")
            brand_dict = state.get("brand_profile")
            seo_dict = state.get("seo_analysis")
            if not blog_dict or social_list is None or not brand_dict:
                raise ValueError("Missing content or brand profile for content review.")

            seo_model = SEOAnalysisReport.model_validate(seo_dict) if seo_dict else None
            blog_review = reviewer.review_blog(blog_dict, brand_dict, seo_report=seo_model)
            blog_review_dict = blog_review.model_dump()

            social_reviews: dict[str, dict[str, Any]] = {}
            all_reviews = [blog_review_dict]
            for post_dict in social_list:
                validated_or_raw: SocialMediaPost | dict[str, Any] = post_dict
                post_review = reviewer.review_social_post(validated_or_raw, brand_dict)
                post_review_dict = post_review.model_dump()
                platform_key = post_review.platform or str(post_dict.get("platform", "Social"))
                social_reviews[platform_key] = post_review_dict
                all_reviews.append(post_review_dict)

            statuses = [r["overall_status"] for r in all_reviews]
            if "Rejected" in statuses:
                aggregate_status = "Rejected"
            elif "Needs Revision" in statuses:
                aggregate_status = "Needs Revision"
            else:
                aggregate_status = "Approved"

            revision_required = any(bool(r["revision_required"]) for r in all_reviews)

            combined_issues: list[dict[str, Any]] = []
            combined_suggestions: list[str] = []
            seen_suggestions: set[str] = set()
            for r in all_reviews:
                combined_issues.extend(r.get("issues_found", []))
                for suggestion in r.get("improvement_suggestions", []):
                    key = suggestion.strip().lower()
                    if key and key not in seen_suggestions:
                        seen_suggestions.add(key)
                        combined_suggestions.append(suggestion)

            review_report = {
                "overall_status": aggregate_status,
                "revision_required": revision_required,
                "blog_review": blog_review_dict,
                "social_reviews": social_reviews,
                "issues_found": combined_issues,
                "improvement_suggestions": combined_suggestions,
                "summary": (
                    f"Aggregate automatic review: {aggregate_status}. "
                    f"Blog={blog_review_dict['overall_status']}; "
                    + ", ".join(
                        f"{plat}={rev['overall_status']}"
                        for plat, rev in social_reviews.items()
                    )
                ),
            }

            return {
                "review_report": review_report,
                "workflow_status": "reviewed",
                "error_info": None,
            }
        except Exception as exc:
            return _failure_update("content_review", exc)

    def revision_handling_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 5a: Compile targeted revision feedback and increment revision_count."""
        review_report = state.get("review_report") or {}
        seo_dict = state.get("seo_analysis") or {}
        next_revision_count = int(state.get("revision_count", 0)) + 1

        feedback_lines: list[str] = [
            f"Revision Cycle #{next_revision_count}",
        ]
        blog_review = review_report.get("blog_review") or {}
        if blog_review.get("revision_required"):
            feedback_lines.extend(_format_asset_feedback("Blog", blog_review))
            seo_suggestions = seo_dict.get("seo_improvement_suggestions") or []
            if seo_suggestions:
                feedback_lines.append("  - SEO Recommendations:")
                for item in seo_suggestions[:3]:
                    feedback_lines.append(f"    * {item}")

        for platform, social_rev in (review_report.get("social_reviews") or {}).items():
            if social_rev.get("revision_required"):
                feedback_lines.extend(_format_asset_feedback(platform, social_rev))

        return {
            "revision_feedback": "\n".join(feedback_lines),
            "revision_count": next_revision_count,
            "workflow_status": "revising",
        }

    def manual_attention_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 5b: Halt automatic revisions when max_revisions is exhausted."""
        return {
            "approval_status": "manual_attention_required",
            "workflow_status": "manual_attention_required",
        }

    def human_approval_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 6: Pause via LangGraph interrupt() for explicit human approval or rejection."""
        plan = state.get("campaign_plan") or {}
        blog = state.get("blog_content") or {}
        seo_info = state.get("seo_analysis") or {}
        review = state.get("review_report") or {}
        social_posts = state.get("social_media_content") or []

        interrupt_payload = {
            "message": "Content passed automated review and is awaiting human approval.",
            "campaign_name": plan.get("campaign_name"),
            "blog_title": blog.get("title"),
            "seo_primary_keyword": seo_info.get("primary_keyword"),
            "social_platforms": [post.get("platform") for post in social_posts],
            "automated_review_summary": review.get("summary"),
            "revision_count": int(state.get("revision_count", 0)),
            "expected_resume_format": {"approved": True, "reviewer_notes": "Optional feedback"},
        }

        decision = interrupt(interrupt_payload)

        if isinstance(decision, bool):
            approved = decision
            notes = ""
        elif isinstance(decision, dict) and isinstance(decision.get("approved"), bool):
            approved = decision["approved"]
            notes = str(decision.get("reviewer_notes", "")).strip()
        else:
            approved = False
            notes = f"Rejected due to invalid human decision payload: {decision!r}"

        human_decision_record = {
            "approved": approved,
            "reviewer_notes": notes,
        }

        if approved:
            return {
                "approval_status": "approved",
                "workflow_status": "approved",
                "human_decision": human_decision_record,
            }
        return {
            "approval_status": "rejected",
            "publishing_status": "skipped_unapproved",
            "workflow_status": "rejected",
            "human_decision": human_decision_record,
        }

    def publishing_node(state: MarketingWorkflowState) -> dict[str, Any]:
        """Step 7: Publish human-approved content through MCP tools with partial-failure isolation."""
        if state.get("approval_status") != "approved":
            return {
                "publishing_status": "skipped_unapproved",
                "workflow_status": "failed",
                "error_info": {
                    "node": "publishing",
                    "error_type": "ApprovalRequiredError",
                    "message": "Publishing blocked: content has not received human approval.",
                },
            }

        blog_dict = state.get("blog_content")
        social_list = list(state.get("social_media_content") or [])
        seo_dict = state.get("seo_analysis") or {}
        blog_slug = str(seo_dict.get("suggested_url_slug", "")).strip()

        try:
            mcp_output = publisher_client.publish_campaign_assets(
                blog_article=blog_dict,
                social_posts=social_list,
                blog_slug=blog_slug,
            )
        except MCPClientError as exc:
            return {
                "publishing_status": "failed",
                "publishing_results": {
                    "discovered_tools": [],
                    "blog": None,
                    "social": {},
                },
                "workflow_status": "failed",
                "error_info": {
                    "node": "publishing",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
            }

        outcomes: list[dict[str, Any]] = []
        if mcp_output.get("blog") is not None:
            outcomes.append(mcp_output["blog"])
        for social_res in (mcp_output.get("social") or {}).values():
            outcomes.append(social_res)

        if not outcomes:
            return {
                "publishing_results": mcp_output,
                "publishing_status": "failed",
                "workflow_status": "failed",
                "error_info": {
                    "node": "publishing",
                    "error_type": "EmptyPublishTargetsError",
                    "message": "No blog or social assets were available to publish.",
                },
            }

        succeeded = [o for o in outcomes if o.get("status") in ("published", "simulated")]
        failed = [o for o in outcomes if o.get("status") == "failed"]

        if failed and succeeded:
            pub_status = "partially_published"
            wf_status = "partially_published"
            err_info: Optional[dict[str, Any]] = {
                "node": "publishing",
                "error_type": "PartialPublishFailure",
                "message": (
                    f"{len(succeeded)} asset(s) succeeded, {len(failed)} failed: "
                    + "; ".join(f"{f.get('platform')}: {f.get('message')}" for f in failed)
                ),
            }
        elif failed and not succeeded:
            pub_status = "failed"
            wf_status = "failed"
            err_info = {
                "node": "publishing",
                "error_type": "PublishFailed",
                "message": "; ".join(f"{f.get('platform')}: {f.get('message')}" for f in failed),
            }
        else:
            all_simulated = all(bool(o.get("is_simulated")) for o in succeeded)
            pub_status = "simulated" if all_simulated else "published"
            wf_status = "simulated_published" if all_simulated else "published"
            err_info = None

        return {
            "publishing_results": mcp_output,
            "publishing_status": pub_status,
            "workflow_status": wf_status,
            "error_info": err_info,
        }

    return {
        "campaign_planning": campaign_planning_node,
        "content_generation": content_generation_node,
        "seo_analysis": seo_analysis_node,
        "content_review": content_review_node,
        "revision_handling": revision_handling_node,
        "manual_attention": manual_attention_node,
        "human_approval": human_approval_node,
        "publishing": publishing_node,
    }
