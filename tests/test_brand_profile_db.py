"""Unit tests for SQLite initialization and BrandProfile CRUD operations."""

from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from sqlalchemy import inspect
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database.database import create_sqlalchemy_engine, get_db_session, init_db  # noqa: E402
from app.services.brand_profile_service import (  # noqa: E402
    BrandProfileDuplicateError,
    BrandProfileNotFoundError,
    BrandProfileService,
    BrandProfileValidationError,
)


def _sample_skincare_payload() -> dict[str, object]:
    return {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": (
            "Small-batch botanical skincare crafted with cold-pressed plant oils "
            "and recyclable glass packaging."
        ),
        "target_audience": "Eco-conscious millennials and Gen Z shoppers seeking clean beauty.",
        "brand_tone": "Warm, transparent, educational, and earth-first",
        "products_or_services": [
            "Rosehip Barrier Serum",
            "Chamomile Cream Cleanser",
            "Botanical Cloud Moisturizer",
        ],
        "preferred_keywords": ["organic skincare", "cold-pressed botanicals", "clean beauty"],
        "preferred_hashtags": ["OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "anti-aging chemicals", "greenwashing"],
    }


class TestBrandProfileDatabase(unittest.TestCase):
    """Verify database initialization, CRUD lifecycle, and validation/error handling."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temp_dir.name) / "test_marketing_ai.db"
        self.engine = create_sqlalchemy_engine(f"sqlite:///{self.db_path.as_posix()}")
        init_db(target_engine=self.engine)

        local_session_factory = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

        @contextmanager
        def test_session_scope() -> Generator[Session, None, None]:
            with get_db_session(local_session_factory) as session:
                yield session

        self.service = BrandProfileService(session_factory=test_session_scope)

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    def test_init_db_creates_brand_profiles_table(self) -> None:
        inspector = inspect(self.engine)
        tables = inspector.get_table_names()
        self.assertIn("brand_profiles", tables)

    def test_full_crud_lifecycle(self) -> None:
        # 1. Create
        created = self.service.create_brand_profile(_sample_skincare_payload())
        self.assertIsNotNone(created.id)
        self.assertEqual(created.brand_name, "Verdant Glow Organics")
        self.assertEqual(
            created.preferred_hashtags,
            ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        )

        # 2. Retrieve all & by ID
        all_profiles = self.service.get_all_brand_profiles()
        self.assertEqual(len(all_profiles), 1)
        fetched = self.service.get_brand_profile_by_id(created.id)
        self.assertEqual(fetched.brand_name, "Verdant Glow Organics")
        self.assertEqual(fetched.products_or_services[0], "Rosehip Barrier Serum")

        # 3. Update
        updated = self.service.update_brand_profile(
            created.id,
            {
                "brand_tone": "Calm, transparent, science-backed botanical voice",
                "preferred_hashtags": ["#BareFaceEra", "#OrganicSkincare"],
            },
        )
        self.assertEqual(
            updated.brand_tone,
            "Calm, transparent, science-backed botanical voice",
        )
        self.assertEqual(updated.preferred_hashtags, ["#BareFaceEra", "#OrganicSkincare"])
        self.assertGreaterEqual(updated.updated_at, updated.created_at)

        # 4. Delete
        deleted = self.service.delete_brand_profile(created.id)
        self.assertTrue(deleted)
        self.assertEqual(self.service.get_all_brand_profiles(), [])

        with self.assertRaises(BrandProfileNotFoundError):
            self.service.get_brand_profile_by_id(created.id)

    def test_duplicate_brand_name_rejected(self) -> None:
        self.service.create_brand_profile(_sample_skincare_payload())
        duplicate_payload = _sample_skincare_payload()
        duplicate_payload["brand_name"] = "verdant glow organics"  # Case-insensitive duplicate

        with self.assertRaises(BrandProfileDuplicateError):
            self.service.create_brand_profile(duplicate_payload)

    def test_validation_and_invalid_ids(self) -> None:
        invalid_payload = _sample_skincare_payload()
        invalid_payload["brand_name"] = "   "
        with self.assertRaises(BrandProfileValidationError):
            self.service.create_brand_profile(invalid_payload)

        with self.assertRaises(BrandProfileValidationError):
            self.service.get_brand_profile_by_id(0)

        with self.assertRaises(BrandProfileValidationError):
            self.service.get_brand_profile_by_id(-5)

        with self.assertRaises(BrandProfileValidationError):
            self.service.update_brand_profile(1, {})

        with self.assertRaises(BrandProfileNotFoundError):
            self.service.get_brand_profile_by_id(9999)

        with self.assertRaises(BrandProfileNotFoundError):
            self.service.delete_brand_profile(9999)


if __name__ == "__main__":
    unittest.main(verbosity=2)
