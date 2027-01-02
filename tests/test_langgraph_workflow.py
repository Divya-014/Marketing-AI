"""Unit tests for LangGraph workflow orchestration, HITL interrupts, routing, and fake MCP publishing."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator
from unittest.mock import MagicMock

from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agents.campaign_orchestrator import CampaignPlan  # noqa: E402
from app.agents.content_review_agent import LLMReviewEvaluation  # noqa: E402
from app.agents.content_schemas import BlogArticle, SocialMediaPost  # noqa: E402
from app.agents.seo_agent import SEOAnalysisReport  # noqa: E402
from app.database.database import create_sqlalchemy_engine, get_db_session, init_db  # noqa: E402
from app.graph.nodes import build_workflow_nodes  # noqa: E402
from app.graph.workflow import (  # noqa: E402
    build_marketing_workflow_graph,
    extract_interrupt_payload,
    make_thread_config,
    open_sqlite_checkpointer,
    resume_marketing_workflow,
    start_marketing_workflow,
)
from app.services.brand_profile_service import BrandProfileService  # noqa: E402
from app.services.gemini_service import GeminiAPIError  # noqa: E402
from app.tools.mcp_client import MCPClientError  # noqa: E402


class FakeMCPPublishingClient:
    """Lightweight fake MCP client for deterministic LangGraph unit tests."""

    def __init__(
        self,
        *,
        fail_blog: bool = False,
        fail_platforms: set[str] | None = None,
        raise_connection_error: bool = False,
        simulated: bool = True,
    ) -> None:
        self.fail_blog = fail_blog
        self.fail_platforms = set(fail_platforms or set())
        self.raise_connection_error = raise_connection_error
        self.simulated = simulated
        self.calls: list[dict[str, Any]] = []

    def publish_campaign_assets(
        self,
        *,
        blog_article: dict[str, Any] | None,
        social_posts: list[dict[str, Any]],
        blog_slug: str = "",
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "blog_article": blog_article,
                "social_posts": social_posts,
                "blog_slug": blog_slug,
            }
        )
        if self.raise_connection_error:
            raise MCPClientError("Simulated MCP connection failure")

        blog_res = None
        if blog_article is not None:
            if self.fail_blog:
                blog_res = {
                    "platform": "WordPress",
                    "content_type": "blog",
                    "status": "failed",
                    "is_simulated": self.simulated,
                    "external_id": None,
                    "external_url": None,
                    "message": "Simulated WordPress API failure (HTTP 500).",
                    "error_type": "ConnectorAPIError",
                }
            else:
                blog_res = {
                    "platform": "WordPress (Simulated)" if self.simulated else "WordPress",
                    "content_type": "blog",
                    "status": "simulated" if self.simulated else "published",
                    "is_simulated": self.simulated,
                    "external_id": "fake-blog-1",
                    "external_url": None if self.simulated else "https://example.com/fake-blog-1",
                    "message": "[SIMULATED] Blog published." if self.simulated else "Blog published.",
                }

        social_res: dict[str, dict[str, Any]] = {}
        for post in social_posts:
            platform = str(post.get("platform", "Social"))
            if platform in self.fail_platforms:
                social_res[platform] = {
                    "platform": platform,
                    "content_type": "social",
                    "status": "failed",
                    "is_simulated": self.simulated,
                    "external_id": None,
                    "external_url": None,
                    "message": f"{platform} authentication failed (HTTP 401).",
                    "error_type": "ConnectorAuthError",
                }
            else:
                social_res[platform] = {
                    "platform": f"{platform} (Simulated)" if self.simulated else platform,
                    "content_type": "social",
                    "status": "simulated" if self.simulated else "published",
                    "is_simulated": self.simulated,
                    "external_id": f"fake-{platform.lower()}-1",
                    "external_url": None,
                    "message": (
                        f"[SIMULATED] {platform} published."
                        if self.simulated
                        else f"{platform} published."
                    ),
                }

        return {
            "discovered_tools": ["publish_blog", "publish_social_post", "get_publish_status"],
            "blog": blog_res,
            "social": social_res,
        }


def _sample_brand_payload() -> dict[str, Any]:
    return {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": "Botanical skincare crafted with cold-pressed plant oils.",
        "target_audience": "Eco-conscious Gen Z and college skincare shoppers.",
        "brand_tone": "Warm, educational, transparent, and approachable",
        "products_or_services": ["Dorm-Ready Mini Glow Starter Kit", "Botanical Gel Cleanser"],
        "preferred_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        "preferred_hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "synthetic fillers", "greenwashing"],
    }


def _campaign_plan_json() -> str:
    return json.dumps(
        {
            "campaign_name": "Dorm Glow Essentials",
            "campaign_objective": "Increase awareness and drive starter-kit orders among college students.",
            "product_or_service": "Dorm-Ready Mini Glow Starter Kit",
            "target_audience": "Eco-conscious college students aged 18-24.",
            "key_message": "Simple organic skincare for busy dorm mornings.",
            "brand_tone": "Warm, educational, transparent, and approachable",
            "suggested_platforms": ["LinkedIn", "X"],
            "content_requirements": [
                {
                    "platform": "LinkedIn",
                    "content_format": "Carousel Post",
                    "deliverable_count": 2,
                    "angle": "Sustainable dorm beauty",
                },
                {
                    "platform": "X",
                    "content_format": "Short Post",
                    "deliverable_count": 2,
                    "angle": "Quick clean beauty routine",
                },
            ],
            "suggested_call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
            "campaign_duration": "4 weeks",
            "reasoning_summary": "Targets student habits with transparent botanical routines.",
            "next_steps": ["Draft blog and social copy.", "Review and approve."],
        }
    )


def _blog_json(title: str = "Simple Organic Skincare for College Dorms") -> str:
    return json.dumps(
        {
            "title": title,
            "introduction": "Busy college mornings deserve simple organic skincare with a gentle glow.",
            "sections": [
                {
                    "heading": "Why Clean Beauty Matters in a Dorm",
                    "body": "Cold-pressed botanicals keep clean beauty effortless in small dorm spaces.",
                },
                {
                    "heading": "Inside the Starter Kit",
                    "body": "The Dorm-Ready Mini Glow Starter Kit simplifies morning hydration.",
                },
            ],
            "conclusion": "Healthy habits start with transparent botanical ingredients.",
            "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
            "suggested_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        }
    )


def _social_json(platform: str, text: str | None = None) -> str:
    defaults = {
        "LinkedIn": (
            "College routines can stay simple and sustainable. Meet our Dorm-Ready Mini Glow "
            "Starter Kit for clean beauty and a gentle glow on campus."
        ),
        "X": "Busy dorm mornings? Simplify organic skincare with our Dorm-Ready Mini Glow Starter Kit! #OrganicSkincare",
    }
    return json.dumps(
        {
            "platform": platform,
            "post_text": text or defaults[platform],
            "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
            "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
            "character_count": 10,
        }
    )


def _seo_json() -> str:
    return json.dumps(
        {
            "primary_keyword": "organic skincare",
            "secondary_keywords": ["clean beauty", "gentle glow"],
            "seo_title": "Simple Organic Skincare for College Dorms",
            "meta_description": "A clean beauty guide to organic skincare for busy college students.",
            "suggested_url_slug": "simple-organic-skincare-college-dorms",
            "content_readability_feedback": "Clear, readable structure for students.",
            "keyword_placement_recommendations": ["Keep organic skincare in H1 and intro."],
            "heading_structure_recommendations": ["Use H2 tags for main sections."],
            "internal_linking_suggestions": ["Link to Dorm-Ready Mini Glow Starter Kit."],
            "seo_improvement_suggestions": ["Keep concise subheadings."],
        }
    )


def _llm_review_json(*, approved: bool = True, note: str = "Looks great.") -> str:
    return json.dumps(
        {
            "quality_score": 90 if approved else 62,
            "brand_compliance_score": 94 if approved else 68,
            "readability_score": 88 if approved else 70,
            "tone_consistent": approved,
            "audience_relevant": True,
            "cta_effective": approved,
            "misleading_claims_detected": False,
            "issues": []
            if approved
            else [
                {
                    "category": "brand_tone",
                    "severity": "important",
                    "description": "Tone needs warmer student-friendly phrasing.",
                }
            ],
            "improvement_suggestions": [] if approved else ["Make the tone warmer and clearer."],
            "review_summary": note,
        }
    )


class TestLangGraphWorkflow(unittest.TestCase):
    """Verify LangGraph orchestration, HITL approval gating, and fake MCP publishing."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        app_db_path = Path(self._temp_dir.name) / "app.db"
        self.checkpoint_db_path = Path(self._temp_dir.name) / "checkpoints.db"

        self.engine = create_sqlalchemy_engine(f"sqlite:///{app_db_path.as_posix()}")
        init_db(target_engine=self.engine)
        session_factory = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

        @contextmanager
        def session_scope() -> Generator[Session, None, None]:
            with get_db_session(session_factory) as session:
                yield session

        self.brand_service = BrandProfileService(session_factory=session_scope)
        self.brand = self.brand_service.create_brand_profile(_sample_brand_payload())

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    def _build_happy_path_gemini(self) -> MagicMock:
        def router(prompt: str, **kwargs: Any) -> str:
            schema = kwargs.get("response_schema")
            if schema is CampaignPlan:
                return _campaign_plan_json()
            if schema is BlogArticle:
                return _blog_json()
            if schema is SocialMediaPost:
                if "PLATFORM RULES (LinkedIn)" in prompt:
                    return _social_json("LinkedIn")
                if "PLATFORM RULES (X)" in prompt:
                    return _social_json("X")
            if schema is SEOAnalysisReport:
                return _seo_json()
            if schema is LLMReviewEvaluation:
                return _llm_review_json(approved=True)
            raise AssertionError(f"Unexpected call: schema={schema}")

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = router
        return mock_gemini

    def test_end_to_end_workflow_with_human_approval_and_successful_publishing(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        fake_mcp = FakeMCPPublishingClient(simulated=True)
        thread_id = "thread-e2e-approve"

        # Phase 1: Run until human approval interrupt(), verify NOT published yet.
        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            paused_result = start_marketing_workflow(
                graph,
                thread_id=thread_id,
                campaign_brief="Launch organic skincare for college students.",
                brand_profile_id=self.brand.id,
                target_platforms=("LinkedIn", "X"),
                max_revisions=2,
            )

            self.assertIn("__interrupt__", paused_result)
            self.assertEqual(len(fake_mcp.calls), 0)  # Must NOT publish before human approval
            interrupt_payload = extract_interrupt_payload(graph, thread_id)
            self.assertIsNotNone(interrupt_payload)
            self.assertEqual(interrupt_payload["campaign_name"], "Dorm Glow Essentials")

            snapshot = graph.get_state(make_thread_config(thread_id))
            self.assertEqual(snapshot.values["approval_status"], "pending")
            self.assertEqual(snapshot.values["publishing_status"], "not_started")
            self.assertEqual(snapshot.next, ("human_approval",))

        # Phase 2: Reopen checkpoint DB and resume with human approval -> triggers publishing.
        with open_sqlite_checkpointer(self.checkpoint_db_path) as reopened_checkpointer:
            reopened_graph = build_marketing_workflow_graph(
                checkpointer=reopened_checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            final_state = resume_marketing_workflow(
                reopened_graph,
                thread_id=thread_id,
                approved=True,
                reviewer_notes="Approved for campus launch.",
            )

        self.assertEqual(len(fake_mcp.calls), 1)
        self.assertEqual(final_state["approval_status"], "approved")
        self.assertEqual(final_state["publishing_status"], "simulated")
        self.assertEqual(final_state["workflow_status"], "simulated_published")
        self.assertEqual(final_state["publishing_results"]["blog"]["status"], "simulated")
        self.assertEqual(final_state["publishing_results"]["social"]["LinkedIn"]["status"], "simulated")
        self.assertEqual(final_state["publishing_results"]["social"]["X"]["status"], "simulated")

    def test_human_rejection_blocks_publishing(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        fake_mcp = FakeMCPPublishingClient()
        thread_id = "thread-human-reject"

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            start_marketing_workflow(
                graph,
                thread_id=thread_id,
                campaign_brief="Launch organic skincare for college students.",
                brand_profile_id=self.brand.id,
                target_platforms=("LinkedIn", "X"),
            )
            final_state = resume_marketing_workflow(
                graph,
                thread_id=thread_id,
                approved=False,
                reviewer_notes="Please align timing with finals week.",
            )

        self.assertEqual(final_state["approval_status"], "rejected")
        self.assertEqual(final_state["publishing_status"], "skipped_unapproved")
        self.assertEqual(final_state["workflow_status"], "rejected")
        self.assertEqual(len(fake_mcp.calls), 0)

    def test_publishing_node_directly_blocks_when_approval_not_granted(self) -> None:
        fake_mcp = FakeMCPPublishingClient()
        nodes = build_workflow_nodes(
            brand_profile_service=self.brand_service,
            gemini_service=MagicMock(),
            mcp_client=fake_mcp,
        )
        result = nodes["publishing"](
            {
                "approval_status": "pending",
                "blog_content": {"title": "Draft"},
                "social_media_content": [],
            }
        )
        self.assertEqual(result["publishing_status"], "skipped_unapproved")
        self.assertEqual(result["workflow_status"], "failed")
        self.assertEqual(result["error_info"]["error_type"], "ApprovalRequiredError")
        self.assertEqual(len(fake_mcp.calls), 0)

    def test_publishing_failure_sets_failed_status_and_error_info(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        fake_mcp = FakeMCPPublishingClient(raise_connection_error=True)

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            start_marketing_workflow(
                graph,
                thread_id="thread-pub-fail",
                campaign_brief="Launch organic skincare for college students.",
                brand_profile_id=self.brand.id,
                target_platforms=("LinkedIn",),
            )
            final_state = resume_marketing_workflow(
                graph,
                thread_id="thread-pub-fail",
                approved=True,
            )

        self.assertEqual(final_state["publishing_status"], "failed")
        self.assertEqual(final_state["workflow_status"], "failed")
        self.assertEqual(final_state["error_info"]["node"], "publishing")
        self.assertEqual(final_state["error_info"]["error_type"], "MCPClientError")

    def test_partial_publishing_failure_isolates_failed_platform(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        fake_mcp = FakeMCPPublishingClient(fail_platforms={"LinkedIn"}, simulated=False)

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            start_marketing_workflow(
                graph,
                thread_id="thread-partial-publish",
                campaign_brief="Launch organic skincare for college students.",
                brand_profile_id=self.brand.id,
                target_platforms=("LinkedIn",),
            )
            final_state = resume_marketing_workflow(
                graph,
                thread_id="thread-partial-publish",
                approved=True,
            )

        self.assertEqual(final_state["publishing_status"], "partially_published")
        self.assertEqual(final_state["workflow_status"], "partially_published")
        self.assertEqual(final_state["publishing_results"]["blog"]["status"], "published")
        self.assertEqual(final_state["publishing_results"]["social"]["LinkedIn"]["status"], "failed")
        self.assertEqual(final_state["error_info"]["error_type"], "PartialPublishFailure")

    def test_revision_routing_regenerates_flagged_asset_and_approves(self) -> None:
        review_calls = {"x": 0}
        blog_calls = {"count": 0}
        fake_mcp = FakeMCPPublishingClient(simulated=True)

        def router(prompt: str, **kwargs: Any) -> str:
            schema = kwargs.get("response_schema")
            if schema is CampaignPlan:
                return _campaign_plan_json()
            if schema is BlogArticle:
                blog_calls["count"] += 1
                return _blog_json()
            if schema is SocialMediaPost:
                if "PLATFORM RULES (X)" in prompt:
                    if "REVISION FEEDBACK TO ADDRESS" in prompt:
                        return _social_json("X", "Revised: Clean dorm glow with organic skincare! #OrganicSkincare")
                    return _social_json("X", "Initial X post draft for dorms. #OrganicSkincare")
            if schema is SEOAnalysisReport:
                return _seo_json()
            if schema is LLMReviewEvaluation:
                if "SOCIAL POST (JSON):" in prompt and '"platform": "X"' in prompt:
                    review_calls["x"] += 1
                    if review_calls["x"] == 1:
                        return _llm_review_json(approved=False, note="X post needs warmer tone.")
                return _llm_review_json(approved=True)
            raise AssertionError(f"Unexpected call: schema={schema}")

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = router

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            paused = start_marketing_workflow(
                graph,
                thread_id="thread-revision-loop",
                campaign_brief="Launch organic skincare for students.",
                brand_profile_id=self.brand.id,
                target_platforms=("X",),
                max_revisions=2,
            )

            self.assertIn("__interrupt__", paused)
            self.assertEqual(paused["revision_count"], 1)
            self.assertEqual(blog_calls["count"], 1)
            self.assertIn("Revised:", paused["social_media_content"][0]["post_text"])

            resumed = resume_marketing_workflow(
                graph,
                thread_id="thread-revision-loop",
                approved=True,
            )
            self.assertEqual(resumed["approval_status"], "approved")
            self.assertEqual(resumed["publishing_status"], "simulated")

    def test_max_revision_limit_stops_loop_and_marks_manual_attention(self) -> None:
        fake_mcp = FakeMCPPublishingClient()

        def router(prompt: str, **kwargs: Any) -> str:
            schema = kwargs.get("response_schema")
            if schema is CampaignPlan:
                return _campaign_plan_json()
            if schema is BlogArticle:
                return _blog_json()
            if schema is SocialMediaPost:
                return _social_json("X")
            if schema is SEOAnalysisReport:
                return _seo_json()
            if schema is LLMReviewEvaluation:
                return _llm_review_json(approved=False, note="Still needs manual copy polish.")
            raise AssertionError(f"Unexpected call: schema={schema}")

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = router

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            result = start_marketing_workflow(
                graph,
                thread_id="thread-max-revisions",
                campaign_brief="Launch organic skincare for students.",
                brand_profile_id=self.brand.id,
                target_platforms=("X",),
                max_revisions=2,
            )

        self.assertNotIn("__interrupt__", result)
        self.assertEqual(result["revision_count"], 2)
        self.assertEqual(result["approval_status"], "manual_attention_required")
        self.assertEqual(result["workflow_status"], "manual_attention_required")
        self.assertEqual(len(fake_mcp.calls), 0)

    def test_agent_failure_stops_workflow_cleanly_with_error_info(self) -> None:
        fake_mcp = FakeMCPPublishingClient()

        def router(prompt: str, **kwargs: Any) -> str:
            schema = kwargs.get("response_schema")
            if schema is CampaignPlan:
                return _campaign_plan_json()
            if schema is BlogArticle:
                return _blog_json()
            if schema is SocialMediaPost:
                return _social_json("X")
            if schema is SEOAnalysisReport:
                raise GeminiAPIError("SEO endpoint unavailable (503)")
            raise AssertionError("content_review must not run after seo_analysis fails")

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = router

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
                mcp_client=fake_mcp,
            )
            result = start_marketing_workflow(
                graph,
                thread_id="thread-failure-handling",
                campaign_brief="Launch organic skincare for students.",
                brand_profile_id=self.brand.id,
                target_platforms=("X",),
            )

        self.assertEqual(result["workflow_status"], "failed")
        self.assertIsNotNone(result["error_info"])
        self.assertEqual(result["error_info"]["node"], "seo_analysis")
        self.assertIn("503", result["error_info"]["message"])
        self.assertNotIn("review_report", result)
        self.assertEqual(len(fake_mcp.calls), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
