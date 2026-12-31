"""Unit tests for BlogContentAgent, SocialMediaContentAgent, and sequential workflow."""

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
from app.agents.content_schemas import BlogArticle, SocialMediaPost  # noqa: E402
from app.agents.content_workflow import run_content_generation_workflow  # noqa: E402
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
        "brand_tone": "Warm, educational, transparent, and upbeat",
        "products_or_services": ["Dorm-Ready Mini Glow Starter Kit", "Botanical Gel Cleanser"],
        "preferred_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        "preferred_hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "synthetic fillers", "greenwashing"],
    }


def _sample_campaign_plan_dict() -> dict[str, Any]:
    return {
        "campaign_name": "Dorm Glow Essentials",
        "campaign_objective": "Build campus awareness and drive first-time starter kit orders.",
        "product_or_service": "Dorm-Ready Mini Glow Starter Kit",
        "target_audience": "Eco-conscious college students aged 18-24.",
        "key_message": "Simple, transparent organic skincare for busy campus mornings.",
        "brand_tone": "Warm, educational, transparent, and upbeat",
        "suggested_platforms": ["LinkedIn", "Instagram", "Facebook", "X"],
        "content_requirements": [
            {
                "platform": "Instagram",
                "content_format": "Reel",
                "deliverable_count": 4,
                "angle": "3-step dorm morning routine for gentle glow",
            },
            {
                "platform": "X",
                "content_format": "Short Post",
                "deliverable_count": 3,
                "angle": "Quick clean beauty tips and student launch offer",
            },
        ],
        "suggested_call_to_action": "Unlock 20% off your Dorm-Ready Mini Glow Starter Kit today.",
        "campaign_duration": "4 weeks",
        "reasoning_summary": "Targets college students with transparent botanical routines.",
        "next_steps": [
            "Draft blog article and social copy.",
            "Review copy against brand guidelines.",
        ],
    }


def _valid_blog_dict() -> dict[str, Any]:
    return {
        "title": "The College Student's Guide to Simple Organic Skincare",
        "introduction": (
            "Late-night study sessions and dorm air do not have to derail your skin barrier. "
            "Here is how a gentle, transparent botanical routine keeps your morning simple."
        ),
        "sections": [
            {
                "heading": "Why Fewer, Cleaner Ingredients Win on Campus",
                "body": (
                    "Switching to organic skincare built on cold-pressed plant oils helps support "
                    "hydration without harsh clutter in a small dorm bathroom."
                ),
            },
            {
                "heading": "A 3-Step Routine with the Dorm-Ready Mini Glow Starter Kit",
                "body": (
                    "Cleanse gently, lock in moisture, and step out confident with a balanced, "
                    "gentle glow in under three minutes."
                ),
            },
        ],
        "conclusion": (
            "Clean beauty should fit real student schedules and budgets without compromising transparency."
        ),
        "call_to_action": "Unlock 20% off your Dorm-Ready Mini Glow Starter Kit today.",
        "suggested_keywords": ["organic skincare", "clean beauty", "gentle glow"],
    }


def _valid_social_dict(platform: str) -> dict[str, Any]:
    samples: dict[str, dict[str, Any]] = {
        "LinkedIn": {
            "platform": "LinkedIn",
            "post_text": (
                "College students deserve clean beauty without guesswork.\n\n"
                "We built the Dorm-Ready Mini Glow Starter Kit around transparent organic skincare "
                "ingredients that fit busy campus mornings.\n\n"
                "Explore the starter kit and claim your student welcome offer."
            ),
            "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
            "call_to_action": "Claim 20% off your first Dorm-Ready Mini Glow Starter Kit.",
            "character_count": 10,  # Will be recomputed accurately by SocialMediaPost validator
        },
        "Instagram": {
            "platform": "Instagram",
            "post_text": (
                "Early 8 AM lecture? Your skincare can still take 2 minutes.\n\n"
                "Meet the Dorm-Ready Mini Glow Starter Kit—gentle botanicals for a natural glow."
            ),
            "hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
            "call_to_action": "Tap the link in bio for 20% off your starter kit.",
            "character_count": 10,
        },
        "Facebook": {
            "platform": "Facebook",
            "post_text": (
                "Heading back to campus or refreshing your bathroom shelf? Our Dorm-Ready Mini Glow "
                "Starter Kit keeps organic skincare simple and plastic-free. What is your go-to morning step?"
            ),
            "hashtags": ["#CleanBeauty", "#GrowYourGlow"],
            "call_to_action": "Grab your first starter kit with 20% student savings.",
            "character_count": 10,
        },
        "X": {
            "platform": "X",
            "post_text": (
                "Busy campus mornings need simple organic skincare. Meet our Dorm-Ready Mini Glow "
                "Starter Kit—clean beauty with 20% off for first-time student orders! #OrganicSkincare"
            ),
            "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
            "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
            "character_count": 10,
        },
    }
    return samples[platform]


class TestContentGenerationAgents(unittest.TestCase):
    """Verify BlogContentAgent, SocialMediaContentAgent, guardrails, and failure modes."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self._temp_dir.name) / "test_content_agents.db"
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
        self.plan = CampaignPlan.model_validate(_sample_campaign_plan_dict())

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    def test_blog_article_generation_and_tone_grounding(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(_valid_blog_dict())

        agent = BlogContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        article = agent.generate_blog(self.plan, self.brand.id)

        self.assertIsInstance(article, BlogArticle)
        self.assertEqual(len(article.sections), 2)
        self.assertIn("organic skincare", article.suggested_keywords)

        prompt_sent = mock_gemini.generate_text.call_args.args[0]
        self.assertIn("Warm, educational, transparent, and upbeat", prompt_sent)
        self.assertIn("miracle cure", prompt_sent)
        self.assertIs(mock_gemini.generate_text.call_args.kwargs["response_schema"], BlogArticle)

    def test_social_generation_for_all_four_platforms(self) -> None:
        def fake_generate(prompt: str, **kwargs: Any) -> str:
            for platform in ("LinkedIn", "Instagram", "Facebook", "X"):
                if f"PLATFORM RULES ({platform})" in prompt:
                    return json.dumps(_valid_social_dict(platform))
            raise AssertionError("Unexpected platform prompt")

        mock_gemini = MagicMock()
        mock_gemini.generate_text.side_effect = fake_generate

        agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        posts = agent.generate_all_posts(self.plan, self.brand.id)

        self.assertEqual([p.platform for p in posts], ["LinkedIn", "Instagram", "Facebook", "X"])
        for post in posts:
            self.assertIsInstance(post, SocialMediaPost)
            self.assertEqual(post.character_count, len(post.post_text))
        x_post = posts[-1]
        self.assertLessEqual(x_post.character_count, 280)

    def test_twitter_alias_normalizes_to_x(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(_valid_social_dict("X"))

        agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        post = agent.generate_post(self.plan, self.brand, "Twitter")
        self.assertEqual(post.platform, "X")

    def test_character_limit_validation_rejects_oversized_x_post(self) -> None:
        oversized = _valid_social_dict("X")
        oversized["post_text"] = "A" * 281

        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(oversized)

        agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentOutputValidationError):
            agent.generate_post(self.plan, self.brand, "X")

    def test_prohibited_topic_in_generated_output_raises_guardrail_error(self) -> None:
        unsafe_social = _valid_social_dict("Instagram")
        unsafe_social["post_text"] = "Try our miracle cure serum for instant campus glow!"

        mock_gemini = MagicMock()
        mock_gemini.generate_text.return_value = json.dumps(unsafe_social)

        agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentGuardrailError):
            agent.generate_post(self.plan, self.brand, "Instagram")

        unsafe_blog = _valid_blog_dict()
        unsafe_blog["introduction"] = "Forget greenwashing claims—here is our story."
        mock_gemini.generate_text.return_value = json.dumps(unsafe_blog)

        blog_agent = BlogContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentGuardrailError):
            blog_agent.generate_blog(self.plan, self.brand)

    def test_invalid_campaign_plan_and_unsupported_platform(self) -> None:
        mock_gemini = MagicMock()
        blog_agent = BlogContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentInputError):
            blog_agent.generate_blog({"campaign_name": ""}, self.brand)

        social_agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentInputError):
            social_agent.generate_post(self.plan, self.brand, "Snapchat")
        mock_gemini.generate_text.assert_not_called()

    def test_gemini_api_failure_and_invalid_json_output(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.generate_text.side_effect = GeminiAPIError("Service unavailable (503)")

        blog_agent = BlogContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentGenerationError):
            blog_agent.generate_blog(self.plan, self.brand)

        mock_gemini.generate_text.side_effect = None
        mock_gemini.generate_text.return_value = "{not valid json"

        social_agent = SocialMediaContentAgent(
            gemini_service=mock_gemini,
            brand_profile_service=self.brand_service,
        )
        with self.assertRaises(AgentOutputValidationError):
            social_agent.generate_post(self.plan, self.brand, "LinkedIn")

    def test_end_to_end_sequential_workflow_with_mocked_gemini(self) -> None:
        def router(prompt: str, **kwargs: Any) -> str:
            if kwargs.get("response_schema") is CampaignPlan:
                return json.dumps(_sample_campaign_plan_dict())
            if kwargs.get("response_schema") is BlogArticle:
                return json.dumps(_valid_blog_dict())
            for platform in ("LinkedIn", "Instagram", "Facebook", "X"):
                if f"PLATFORM RULES ({platform})" in prompt:
                    return json.dumps(_valid_social_dict(platform))
            raise AssertionError("Unexpected workflow prompt")

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = router

        package = run_content_generation_workflow(
            "Launch an organic skincare campaign for college students.",
            self.brand.id,
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )

        self.assertEqual(package.brand_name, "Verdant Glow Organics")
        self.assertEqual(package.campaign_plan.campaign_name, "Dorm Glow Essentials")
        self.assertEqual(package.blog_article.title, "The College Student's Guide to Simple Organic Skincare")
        self.assertEqual(len(package.social_posts), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
