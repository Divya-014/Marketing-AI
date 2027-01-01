"""Unit tests for LangGraph workflow orchestration, HITL interrupts, routing, and SQLite persistence."""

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
    """Verify LangGraph orchestration, routing, checkpointing, and human approval."""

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

    def test_end_to_end_workflow_with_human_approval_and_sqlite_persistence(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        thread_id = "thread-e2e-approve"

        # Phase 1: Run until human approval interrupt(), then close checkpointer/graph.
        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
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
            interrupt_payload = extract_interrupt_payload(graph, thread_id)
            self.assertIsNotNone(interrupt_payload)
            self.assertEqual(interrupt_payload["campaign_name"], "Dorm Glow Essentials")

            # Verify automatic review alone does NOT grant human approval.
            snapshot = graph.get_state(make_thread_config(thread_id))
            self.assertEqual(snapshot.values["approval_status"], "pending")
            self.assertEqual(snapshot.values["review_report"]["overall_status"], "Approved")
            self.assertEqual(snapshot.next, ("human_approval",))

        # Phase 2: Simulate process restart by opening a fresh checkpointer and graph instance.
        with open_sqlite_checkpointer(self.checkpoint_db_path) as reopened_checkpointer:
            reopened_graph = build_marketing_workflow_graph(
                checkpointer=reopened_checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
            )
            persisted_interrupt = extract_interrupt_payload(reopened_graph, thread_id)
            self.assertIsNotNone(persisted_interrupt)

            final_state = resume_marketing_workflow(
                reopened_graph,
                thread_id=thread_id,
                approved=True,
                reviewer_notes="Approved for campus launch.",
            )

        self.assertEqual(final_state["approval_status"], "approved")
        self.assertEqual(final_state["workflow_status"], "approved")
        self.assertEqual(final_state["human_decision"]["reviewer_notes"], "Approved for campus launch.")
        self.assertEqual(final_state["revision_count"], 0)
        self.assertEqual(len(final_state["social_media_content"]), 2)

    def test_human_rejection_resumes_and_marks_rejected(self) -> None:
        mock_gemini = self._build_happy_path_gemini()
        thread_id = "thread-human-reject"

        with open_sqlite_checkpointer(self.checkpoint_db_path) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=self.brand_service,
                gemini_service=mock_gemini,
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
        self.assertEqual(final_state["workflow_status"], "rejected")
        self.assertFalse(final_state["human_decision"]["approved"])

    def test_revision_routing_regenerates_flagged_asset_and_approves(self) -> None:
        review_calls = {"x": 0}
        blog_calls = {"count": 0}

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
            self.assertEqual(blog_calls["count"], 1)  # Passing blog was not needlessly regenerated!
            self.assertIn("Revised:", paused["social_media_content"][0]["post_text"])

            resumed = resume_marketing_workflow(
                graph,
                thread_id="thread-revision-loop",
                approved=True,
            )
            self.assertEqual(resumed["approval_status"], "approved")

    def test_max_revision_limit_stops_loop_and_marks_manual_attention(self) -> None:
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

    def test_agent_failure_stops_workflow_cleanly_with_error_info(self) -> None:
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
