"""Unit tests for CampaignOrchestratorAgent with isolated SQLite and mocked Gemini responses."""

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

from app.agents.campaign_orchestrator import (  # noqa: E402
    CampaignBrandNotFoundError,
    CampaignGenerationError,
    CampaignInputError,
    CampaignOrchestratorAgent,
    CampaignOutputValidationError,
    CampaignPlan,
)
from app.database.database import create_sqlalchemy_engine, get_db_session, init_db  # noqa: E402
from app.services.brand_profile_service import BrandProfileService  # noqa: E402
from app.services.gemini_service import GeminiAPIError  # noqa: E402


def _sample_brand_payload() -> dict[str, Any]:
    return {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": "Botanical skincare crafted with cold-pressed oils in recyclable packaging.",
        "target_audience": "Eco-conscious Gen Z and millennial skincare shoppers.",
        "brand_tone": "Warm, educational, transparent, and upbeat",
        "products_or_services": ["Botanical Gel Cleanser", "Rosehip Barrier Serum"],
        "preferred_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        "preferred_hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GlowNaturally"],
        "prohibited_words_or_topics": ["miracle cure", "bleaching", "synthetic perfection"],
    }


def _valid_campaign_plan_dict() -> dict[str, Any]:
    return {
        "campaign_name": "Campus Clean Glow Launch",
        "campaign_objective": (
            "Drive brand awareness among college students and generate first-time starter-kit purchases."
        ),
        "product_or_service": "Botanical Gel Cleanser",
        "target_audience": "Eco-conscious college students aged 18-24 seeking affordable clean skincare.",
        "key_message": "Simple, transparent organic skincare that keeps up with busy campus mornings.",
        "brand_tone": "Warm, educational, transparent, and upbeat",
        "suggested_platforms": ["TikTok", "Instagram Reels", "Campus Newsletter / Blog"],
        "content_requirements": [
            {
                "platform": "TikTok",
                "content_format": "Short-Form Video",
                "deliverable_count": 4,
                "angle": "60-second dorm-room morning routine featuring Botanical Gel Cleanser",
            },
            {
                "platform": "Instagram",
                "content_format": "Educational Carousel",
                "deliverable_count": 3,
                "angle": "Cold-pressed ingredient breakdown with clean beauty tips",
            },
        ],
        "suggested_call_to_action": "Claim 20% off your first Botanical Gel Cleanser with your student email.",
        "campaign_duration": "4 weeks (1-week teaser + 3-week campus launch push)",
        "reasoning_summary": (
            "Selected TikTok and Instagram Reels to reach college students where skincare discovery "
            "happens visually, anchored in the brand's transparent tone and starter cleanser."
        ),
        "next_steps": [
            "Finalize student discount landing page and promo code.",
            "Generate platform-specific post copy and video scripts from content_requirements.",
            "Schedule teaser and launch-week deliverables after manager approval.",
        ],
    }


class TestCampaignOrchestratorAgent(unittest.TestCase):
    """Verify CampaignOrchestratorAgent planning, context grounding, and error handling."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self._temp_dir.name) / "test_orchestrator.db"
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

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    def test_orchestrate_valid_brief_and_brand_profile(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.return_value = json.dumps(_valid_campaign_plan_dict())

        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        brief = (
            "Launch a new organic skincare product targeting college students. "
            "The campaign should increase awareness and encourage first-time purchases."
        )

        result = agent.orchestrate(brief, self.brand.id)

        self.assertEqual(result.brand_profile_id, self.brand.id)
        self.assertEqual(result.brand_name, "Verdant Glow Organics")
        self.assertIsInstance(result.campaign_plan, CampaignPlan)
        self.assertEqual(result.campaign_plan.campaign_name, "Campus Clean Glow Launch")
        self.assertEqual(len(result.campaign_plan.content_requirements), 2)

        # Verify Gemini was called with brand context and structured schema settings.
        mock_gemini.generate_text.assert_called_once()
        sent_prompt = mock_gemini.generate_text.call_args.args[0]
        sent_kwargs = mock_gemini.generate_text.call_args.kwargs
        self.assertIn("Verdant Glow Organics", sent_prompt)
        self.assertIn("#OrganicSkincare", sent_prompt)
        self.assertIn("miracle cure", sent_prompt)
        self.assertIn("college students", sent_prompt)
        self.assertEqual(sent_kwargs["response_mime_type"], "application/json")
        self.assertIs(sent_kwargs["response_schema"], CampaignPlan)

    def test_markdown_fenced_json_is_parsed_cleanly(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.return_value = f"```json\n{json.dumps(_valid_campaign_plan_dict())}\n```"

        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        plan = agent.create_campaign_plan("Promote our cleanser to students.", self.brand.id)
        self.assertEqual(plan.product_or_service, "Botanical Gel Cleanser")

    def test_invalid_brand_profile_id_raises_input_error(self) -> None:
        mock_gemini = MagicMock()
        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        for bad_id in (0, -3, True):
            with self.assertRaises(CampaignInputError):
                agent.orchestrate("Launch a skincare campaign.", bad_id)  # type: ignore[arg-type]
        mock_gemini.generate_text.assert_not_called()

    def test_missing_brand_profile_raises_not_found(self) -> None:
        mock_gemini = MagicMock()
        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        with self.assertRaises(CampaignBrandNotFoundError):
            agent.orchestrate("Launch a skincare campaign.", 99999)
        mock_gemini.generate_text.assert_not_called()

    def test_empty_marketing_brief_raises_input_error(self) -> None:
        mock_gemini = MagicMock()
        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        with self.assertRaises(CampaignInputError):
            agent.orchestrate("   ", self.brand.id)
        mock_gemini.generate_text.assert_not_called()

    def test_gemini_api_failure_raises_generation_error(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.side_effect = GeminiAPIError("Rate limit exceeded (429)")

        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        with self.assertRaises(CampaignGenerationError):
            agent.orchestrate("Launch a skincare campaign.", self.brand.id)

    def test_invalid_json_output_raises_validation_error(self) -> None:
        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.return_value = "Here is your plan: {not valid json"

        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        with self.assertRaises(CampaignOutputValidationError):
            agent.orchestrate("Launch a skincare campaign.", self.brand.id)

    def test_incomplete_structured_output_is_rejected(self) -> None:
        incomplete_payload = _valid_campaign_plan_dict()
        del incomplete_payload["suggested_call_to_action"]
        incomplete_payload["next_steps"] = []

        mock_gemini = MagicMock()
        mock_gemini.model_name = "gemini-3.8-flash"
        mock_gemini.generate_text.return_value = json.dumps(incomplete_payload)

        agent = CampaignOrchestratorAgent(
            brand_profile_service=self.brand_service,
            gemini_service=mock_gemini,
        )
        with self.assertRaises(CampaignOutputValidationError):
            agent.orchestrate("Launch a skincare campaign.", self.brand.id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
