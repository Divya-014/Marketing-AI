"""Unit tests for SEOAgent, ContentReviewAgent, deterministic checks, and revision workflow."""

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

from app.agents.blog_generator import BlogContentAgent  # noqa: E402
from app.agents.campaign_orchestrator import CampaignPlan  # noqa: E402
from app.agents.content_review_agent import (  # noqa: E402
    ContentReviewAgent,
    ContentReviewReport,
    run_deterministic_blog_checks,
    run_deterministic_social_checks,
)
from app.agents.content_schemas import BlogArticle, SocialMediaPost  # noqa: E402
from app.agents.improvement_workflow import ContentImprovementWorkflow  # noqa: E402
from app.agents.seo_agent import SEOAgent, SEOAnalysisReport  # noqa: E402
from app.agents.social_generator import SocialMediaContentAgent  # noqa: E402
from app.agents.utils import (  # noqa: E402
    AgentGenerationError,
    AgentGuardrailError,
    AgentInputError,
    AgentOutputValidationError,
)
from app.database.database import create_sqlalchemy_engine, get_db_session, init_db  # noqa: E402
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


def _sample_campaign_plan() -> CampaignPlan:
    return CampaignPlan.model_validate(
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
                    "platform": "X",
                    "content_format": "Short Post",
                    "deliverable_count": 2,
                    "angle": "Quick clean beauty tip with student offer",
                }
            ],
            "suggested_call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit with 20% student savings.",
            "campaign_duration": "4 weeks",
            "reasoning_summary": "Matches college discovery habits with transparent botanical routines.",
            "next_steps": ["Draft blog and social copy.", "Review before scheduling."],
        }
    )


def _sample_blog_article() -> BlogArticle:
    return BlogArticle.model_validate(
        {
            "title": "Simple Organic Skincare for Busy College Mornings",
            "introduction": (
                "College schedules move fast, and your skincare routine should stay simple. "
                "With organic skincare built on botanicals, you can nurture a gentle glow daily."
            ),
            "sections": [
                {
                    "heading": "Keep Clean Beauty Simple in a Dorm",
                    "body": (
                        "A streamlined routine protects your skin barrier without cluttering a "
                        "small dorm shelf."
                    ),
                },
                {
                    "heading": "Inside the Dorm-Ready Mini Glow Starter Kit",
                    "body": (
                        "Cold-pressed plant oils hydrate gently while keeping clean beauty routines "
                        "affordable for students."
                    ),
                },
            ],
            "conclusion": "Healthy routines start with simple, transparent ingredients.",
            "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit with 20% student savings.",
            "suggested_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        }
    )


def _valid_seo_dict() -> dict[str, Any]:
    return {
        "primary_keyword": "organic skincare",
        "secondary_keywords": ["clean beauty", "college skincare routine", "gentle glow"],
        "seo_title": "Simple Organic Skincare for College Mornings | Verdant Glow",
        "meta_description": (
            "Discover a simple, eco-friendly organic skincare routine for college dorm life with "
            "cold-pressed botanicals and clean beauty essentials."
        ),
        "suggested_url_slug": "Simple Organic Skincare College Guide!",
        "content_readability_feedback": "Clear short paragraphs and scannable headings suitable for students.",
        "keyword_placement_recommendations": [
            "Include 'organic skincare' once in the H1 title and opening paragraph.",
            "Weave 'clean beauty' naturally into the second subheading.",
        ],
        "heading_structure_recommendations": [
            "Keep one H1 for the article title and H2 tags for main sections.",
        ],
        "internal_linking_suggestions": [
            "Link 'Dorm-Ready Mini Glow Starter Kit' to the starter kit product page.",
        ],
        "seo_improvement_suggestions": [
            "Add an FAQ subheading answering dorm skincare storage questions.",
        ],
    }


def _valid_llm_review_dict(
    *,
    quality: int = 88,
    compliance: int = 90,
    readability: int = 86,
    tone_consistent: bool = True,
    audience_relevant: bool = True,
    cta_effective: bool = True,
    misleading: bool = False,
    issues: list[dict[str, Any]] | None = None,
    suggestions: list[str] | None = None,
    summary: str = "Well-aligned with brand voice, audience, and campaign CTA.",
) -> dict[str, Any]:
    return {
        "quality_score": quality,
        "brand_compliance_score": compliance,
        "readability_score": readability,
        "tone_consistent": tone_consistent,
        "audience_relevant": audience_relevant,
        "cta_effective": cta_effective,
        "misleading_claims_detected": misleading,
        "issues": issues or [],
        "improvement_suggestions": suggestions or [],
        "review_summary": summary,
    }


class TestSEOAndContentReview(unittest.TestCase):
    """Test SEOAgent, ContentReviewAgent, deterministic checks, and revision loops."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self._temp_dir.name) / "test_seo_review.db"
        self.engine = create_sqlalchemy_engine(f"sqlite:///{db_path.as_posix()}")
        init_db(target_engine=self.engine)

        local_session_factory = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

        @contextmanager
        def session_scope() -> Generator[Session, None, None]:
            with get_db_session(local_session_factory) as session:
                yield session

        self.brand_service = BrandProfileService(session_factory=session_scope)
        self.brand = self.brand_service.create_brand_profile(_sample_brand_payload())
        self.brand_context = _sample_brand_payload()
        self.plan = _sample_campaign_plan()
        self.article = _sample_blog_article()

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    # --- SEO Agent Tests ---

    def test_seo_keyword_title_meta_and_slug_generation(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(_valid_seo_dict())

        seo_agent = SEOAgent(gemini_service=mock_gemini, brand_profile_service=self.brand_service)
        report = seo_agent.analyze_blog(self.article, self.brand.id)

        self.assertIsInstance(report, SEOAnalysisReport)
        self.assertEqual(report.primary_keyword, "organic skincare")
        self.assertIn("clean beauty", report.secondary_keywords)
        self.assertTrue(report.seo_title)
        self.assertTrue(report.meta_description)
        self.assertEqual(report.suggested_url_slug, "simple-organic-skincare-college-guide")

        prompt_sent = mock_gemini.generate_text.call_args.args[0]
        self.assertIn("preferred_keywords", prompt_sent)
        self.assertIn("miracle cure", prompt_sent)

    def test_missing_seo_fields_raises_validation_error(self) -> None:
        broken_seo = _valid_seo_dict()
        del broken_seo["meta_description"]
        broken_seo["secondary_keywords"] = []

        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(broken_seo)

        seo_agent = SEOAgent(gemini_service=mock_gemini, brand_profile_service=self.brand_service)
        with self.assertRaises(AgentOutputValidationError):
            seo_agent.analyze_blog(self.article, self.brand.id)

    def test_seo_rejects_prohibited_topic_in_output(self) -> None:
        unsafe_seo = _valid_seo_dict()
        unsafe_seo["seo_title"] = "Miracle Cure Organic Skincare Routine"

        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(unsafe_seo)

        seo_agent = SEOAgent(gemini_service=mock_gemini, brand_profile_service=self.brand_service)
        with self.assertRaises(AgentGuardrailError):
            seo_agent.analyze_blog(self.article, self.brand.id)

    def test_seo_handles_gemini_api_failure(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.side_effect = GeminiAPIError("API timeout (504)")

        seo_agent = SEOAgent(gemini_service=mock_gemini, brand_profile_service=self.brand_service)
        with self.assertRaises(AgentGenerationError):
            seo_agent.analyze_blog(self.article, self.brand.id)

    # --- Standalone Deterministic Checks (No Gemini Required) ---

    def test_deterministic_checks_work_without_gemini_and_detect_prohibited_and_limits(self) -> None:
        unsafe_blog = self.article.model_copy(
            update={"introduction": "Try our miracle cure for instant dorm skin."}
        )
        checks, issues, suggestions, readability = run_deterministic_blog_checks(
            unsafe_blog,
            self.brand_context,
        )
        self.assertGreater(readability, 0)
        self.assertTrue(any(c.rule_name == "prohibited_topics" and not c.passed for c in checks))
        self.assertTrue(any(i.severity == "critical" and i.source == "rule_based" for i in issues))
        self.assertTrue(suggestions)

        oversized_x_post = {
            "platform": "X",
            "post_text": "B" * 295,
            "hashtags": ["#OrganicSkincare", "#CleanBeauty", "#ExtraTag"],
            "call_to_action": "",
        }
        s_checks, s_issues, _, _ = run_deterministic_social_checks(
            oversized_x_post,
            self.brand_context,
        )
        failed_rules = {c.rule_name for c in s_checks if not c.passed}
        self.assertIn("platform_character_limit", failed_rules)
        self.assertIn("platform_hashtag_limit", failed_rules)
        self.assertIn("cta_presence", failed_rules)
        self.assertTrue(all(i.source == "rule_based" for i in s_issues))

    # --- Content Review Agent Tests ---

    def test_review_approval_for_clean_blog(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(_valid_llm_review_dict())

        reviewer = ContentReviewAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        report = reviewer.review_blog(self.article, self.brand.id)

        self.assertIsInstance(report, ContentReviewReport)
        self.assertEqual(report.overall_status, "Approved")
        self.assertFalse(report.revision_required)
        self.assertGreaterEqual(report.quality_score, 75)

    def test_prohibited_topic_forces_rejected_even_if_llm_scores_high(self) -> None:
        # Even if Gemini mistakenly gives 99/100 and says no issues, rule check forces Rejected.
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(
            _valid_llm_review_dict(quality=99, compliance=99, readability=98)
        )

        unsafe_blog = self.article.model_copy(
            update={"conclusion": "Forget greenwashing and shop cleanly."}
        )
        reviewer = ContentReviewAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        report = reviewer.review_blog(unsafe_blog, self.brand.id)

        self.assertEqual(report.overall_status, "Rejected")
        self.assertTrue(report.revision_required)
        self.assertLessEqual(report.brand_compliance_score, 15)
        self.assertLessEqual(report.quality_score, 35)
        self.assertTrue(any(i.category == "prohibited_topics" for i in report.issues_found))

    def test_brand_tone_violation_triggers_needs_revision(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(
            _valid_llm_review_dict(
                quality=68,
                compliance=60,
                tone_consistent=False,
                issues=[
                    {
                        "category": "brand_tone",
                        "severity": "important",
                        "description": "Tone is overly aggressive instead of warm and educational.",
                    }
                ],
                suggestions=["Soften phrasing to match the brand's warm educational tone."],
            )
        )

        reviewer = ContentReviewAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        report = reviewer.review_blog(self.article, self.brand.id)

        self.assertEqual(report.overall_status, "Needs Revision")
        self.assertTrue(report.revision_required)
        self.assertTrue(any(i.source == "llm_evaluation" for i in report.issues_found))

    def test_platform_character_limit_violation_flagged_by_review(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(_valid_llm_review_dict())

        oversized_x = {
            "platform": "X",
            "post_text": "Clean organic skincare for busy students! " * 8,  # > 280 chars
            "hashtags": ["#OrganicSkincare"],
            "call_to_action": "Shop the starter kit today.",
        }
        reviewer = ContentReviewAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        report = reviewer.review_social_post(oversized_x, self.brand.id)

        self.assertEqual(report.overall_status, "Needs Revision")
        self.assertTrue(report.revision_required)
        self.assertTrue(any(i.category == "platform_limits" for i in report.issues_found))

    def test_invalid_content_and_gemini_failure_in_review_and_seo(self) -> None:
        mock_gemini = MagicMock()
        reviewer = ContentReviewAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentInputError):
            reviewer.review_blog({"title": ""}, self.brand.id)
        with self.assertRaises(AgentInputError):
            reviewer.review_social_post({"platform": "X", "post_text": ""}, self.brand.id)
        mock_gemini.generate_text.assert_not_called()

        mock_gemini.generate_text.side_effect = GeminiAPIError("Service unavailable (503)")
        with self.assertRaises(AgentGenerationError):
            reviewer.review_blog(self.article, self.brand.id)

    # --- Content Improvement & Revision Loop Tests ---

    def test_revision_loop_revises_with_feedback_and_stops_on_approval(self) -> None:
        blog_agent = MagicMock(spec=BlogContentAgent)
        revised_article = self.article.model_copy(
            update={"title": "Revised: Simple Organic Skincare for College Dorms"}
        )
        blog_agent.generate_blog.side_effect = [self.article, revised_article]

        seo_agent = MagicMock(spec=SEOAgent)
        seo_agent.analyze_blog.return_value = SEOAnalysisReport.model_validate(_valid_seo_dict())

        needs_revision_report = ContentReviewReport(
            content_type="blog",
            overall_status="Needs Revision",
            quality_score=65,
            brand_compliance_score=82,
            readability_score=74,
            rule_based_checks=[],
            issues_found=[],
            improvement_suggestions=["Strengthen student-focused CTA in the conclusion."],
            revision_required=True,
            review_summary="[Needs Revision] Strengthen CTA.",
        )
        approved_report = ContentReviewReport(
            content_type="blog",
            overall_status="Approved",
            quality_score=90,
            brand_compliance_score=92,
            readability_score=88,
            rule_based_checks=[],
            issues_found=[],
            improvement_suggestions=[],
            revision_required=False,
            review_summary="[Approved] Ready for next stage.",
        )
        review_agent = MagicMock(spec=ContentReviewAgent)
        review_agent.review_blog.side_effect = [needs_revision_report, approved_report]

        workflow = ContentImprovementWorkflow(
            max_revisions=2,
            blog_agent=blog_agent,
            seo_agent=seo_agent,
            review_agent=review_agent,
            brand_profile_service=self.brand_service,
        )
        result = workflow.improve_blog(self.plan, self.brand.id)

        self.assertEqual(result.review_report.overall_status, "Approved")
        self.assertEqual(result.revisions_performed, 1)
        self.assertFalse(result.max_revisions_reached)
        self.assertEqual(len(result.history), 2)

        # Confirm feedback from review + SEO reached the second generate_blog call.
        second_call_kwargs = blog_agent.generate_blog.call_args_list[1].kwargs
        self.assertIn("Strengthen student-focused CTA", second_call_kwargs["revision_feedback"])
        self.assertIs(second_call_kwargs["previous_draft"], self.article)

    def test_max_revisions_caps_loop_and_prevents_infinite_retries(self) -> None:
        with self.assertRaises(AgentInputError):
            ContentImprovementWorkflow(max_revisions=-1, brand_profile_service=self.brand_service)

        social_agent = MagicMock(spec=SocialMediaContentAgent)
        valid_x = SocialMediaPost.model_validate(
            {
                "platform": "X",
                "post_text": "Clean organic skincare for dorm mornings! #OrganicSkincare",
                "hashtags": ["#OrganicSkincare"],
                "call_to_action": "Shop starter kit.",
            }
        )
        social_agent.generate_post.return_value = valid_x

        always_needs_revision = ContentReviewReport(
            content_type="social",
            platform="X",
            overall_status="Needs Revision",
            quality_score=60,
            brand_compliance_score=70,
            readability_score=75,
            rule_based_checks=[],
            issues_found=[],
            improvement_suggestions=["Make hook punchier."],
            revision_required=True,
            review_summary="[Needs Revision] Hook too generic.",
        )
        review_agent = MagicMock(spec=ContentReviewAgent)
        review_agent.review_social_post.return_value = always_needs_revision

        workflow = ContentImprovementWorkflow(
            max_revisions=2,
            social_agent=social_agent,
            review_agent=review_agent,
            brand_profile_service=self.brand_service,
        )
        result = workflow.improve_social_post(self.plan, self.brand.id, "X")

        # 1 initial generation + 2 revisions = 3 total attempts, then stops cleanly.
        self.assertEqual(result.revisions_performed, 2)
        self.assertTrue(result.max_revisions_reached)
        self.assertEqual(len(result.history), 3)
        self.assertEqual(social_agent.generate_post.call_count, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
