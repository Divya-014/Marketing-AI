"""Business logic, validation, and safe session orchestration for BrandProfile management."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Callable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.brand_profile_repository import BrandProfileRepository
from app.database.database import get_db_session
from app.database.models import BrandProfile


class BrandProfileError(Exception):
    """Base exception for Brand Profile service failures."""


class BrandProfileValidationError(BrandProfileError):
    """Raised when input data or identifier validation fails."""


class BrandProfileDuplicateError(BrandProfileError):
    """Raised when attempting to create or rename a brand with a duplicate brand_name."""


class BrandProfileNotFoundError(BrandProfileError):
    """Raised when a requested BrandProfile record does not exist."""


class BrandProfileDatabaseError(BrandProfileError):
    """Raised when an unexpected database failure occurs."""


def _clean_string_list(values: Optional[list[str]], *, prefix_hash: bool = False) -> list[str]:
    """Strip whitespace, remove empty entries, and deduplicate while preserving order."""
    if values is None:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_item in values:
        item = str(raw_item).strip()
        if not item:
            continue
        if prefix_hash and not item.startswith("#"):
            item = f"#{item}"
        key = item.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


def _require_non_empty_text(value: str, field_name: str) -> str:
    """Validate that a required string field is non-empty after stripping whitespace."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' cannot be empty.")
    return cleaned


class BrandProfileCreate(BaseModel):
    """Validated input schema for creating a brand profile."""

    model_config = ConfigDict(str_strip_whitespace=True)

    brand_name: str = Field(..., min_length=1, max_length=150)
    industry: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1)
    target_audience: str = Field(..., min_length=1)
    brand_tone: str = Field(..., min_length=1, max_length=200)
    products_or_services: list[str] = Field(default_factory=list)
    preferred_keywords: list[str] = Field(default_factory=list)
    preferred_hashtags: list[str] = Field(default_factory=list)
    prohibited_words_or_topics: list[str] = Field(default_factory=list)

    @field_validator("brand_name", "industry", "description", "target_audience", "brand_tone")
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _require_non_empty_text(value, info.field_name)

    @field_validator("products_or_services", "preferred_keywords", "prohibited_words_or_topics")
    @classmethod
    def normalize_lists(cls, value: list[str]) -> list[str]:
        return _clean_string_list(value)

    @field_validator("preferred_hashtags")
    @classmethod
    def normalize_hashtags(cls, value: list[str]) -> list[str]:
        return _clean_string_list(value, prefix_hash=True)


class BrandProfileUpdate(BaseModel):
    """Validated input schema for partially updating an existing brand profile."""

    model_config = ConfigDict(str_strip_whitespace=True)

    brand_name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    industry: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, min_length=1)
    target_audience: Optional[str] = Field(default=None, min_length=1)
    brand_tone: Optional[str] = Field(default=None, min_length=1, max_length=200)
    products_or_services: Optional[list[str]] = None
    preferred_keywords: Optional[list[str]] = None
    preferred_hashtags: Optional[list[str]] = None
    prohibited_words_or_topics: Optional[list[str]] = None

    @field_validator("brand_name", "industry", "description", "target_audience", "brand_tone")
    @classmethod
    def validate_optional_strings(cls, value: Optional[str], info: Any) -> Optional[str]:
        if value is None:
            return None
        return _require_non_empty_text(value, info.field_name)

    @field_validator("products_or_services", "preferred_keywords", "prohibited_words_or_topics")
    @classmethod
    def normalize_optional_lists(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        return _clean_string_list(value)

    @field_validator("preferred_hashtags")
    @classmethod
    def normalize_optional_hashtags(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        return _clean_string_list(value, prefix_hash=True)


SessionFactory = Callable[[], AbstractContextManager[Session]]


class BrandProfileService:
    """Coordinates validation, error translation, and CRUD workflows for brand profiles."""

    def __init__(
        self,
        session_factory: SessionFactory = get_db_session,
        repository: Optional[BrandProfileRepository] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repository = repository or BrandProfileRepository()

    @staticmethod
    def _validate_profile_id(profile_id: Any) -> int:
        if isinstance(profile_id, bool) or not isinstance(profile_id, int) or profile_id <= 0:
            raise BrandProfileValidationError(
                f"Brand profile ID must be a positive integer, got {profile_id!r}."
            )
        return profile_id

    def create_brand_profile(self, payload: BrandProfileCreate | dict[str, Any]) -> BrandProfile:
        """Validate input, check for duplicate brand names, and create a BrandProfile."""
        try:
            validated = (
                payload
                if isinstance(payload, BrandProfileCreate)
                else BrandProfileCreate.model_validate(payload)
            )
        except ValidationError as exc:
            raise BrandProfileValidationError(f"Invalid brand profile data: {exc}") from exc

        try:
            with self._session_factory() as session:
                existing = self._repository.get_by_name(session, validated.brand_name)
                if existing is not None:
                    raise BrandProfileDuplicateError(
                        f"A brand profile named '{validated.brand_name}' already exists "
                        f"(id={existing.id})."
                    )

                profile = BrandProfile(**validated.model_dump())
                return self._repository.create(session, profile)
        except BrandProfileError:
            raise
        except IntegrityError as exc:
            raise BrandProfileDuplicateError(
                f"Brand profile '{validated.brand_name}' violates uniqueness constraints."
            ) from exc
        except SQLAlchemyError as exc:
            raise BrandProfileDatabaseError(f"Database error creating brand profile: {exc}") from exc

    def get_all_brand_profiles(self) -> list[BrandProfile]:
        """Retrieve all stored brand profiles."""
        try:
            with self._session_factory() as session:
                return self._repository.get_all(session)
        except SQLAlchemyError as exc:
            raise BrandProfileDatabaseError(
                f"Database error retrieving brand profiles: {exc}"
            ) from exc

    def get_brand_profile_by_id(self, profile_id: int) -> BrandProfile:
        """Retrieve a single brand profile by ID, raising if invalid or missing."""
        valid_id = self._validate_profile_id(profile_id)
        try:
            with self._session_factory() as session:
                profile = self._repository.get_by_id(session, valid_id)
                if profile is None:
                    raise BrandProfileNotFoundError(
                        f"Brand profile with id={valid_id} was not found."
                    )
                return profile
        except BrandProfileError:
            raise
        except SQLAlchemyError as exc:
            raise BrandProfileDatabaseError(
                f"Database error retrieving brand profile id={valid_id}: {exc}"
            ) from exc

    def update_brand_profile(
        self,
        profile_id: int,
        payload: BrandProfileUpdate | dict[str, Any],
    ) -> BrandProfile:
        """Validate partial updates and update an existing BrandProfile."""
        valid_id = self._validate_profile_id(profile_id)
        try:
            validated = (
                payload
                if isinstance(payload, BrandProfileUpdate)
                else BrandProfileUpdate.model_validate(payload)
            )
        except ValidationError as exc:
            raise BrandProfileValidationError(f"Invalid brand profile update data: {exc}") from exc

        updates = validated.model_dump(exclude_unset=True, exclude_none=True)
        if not updates:
            raise BrandProfileValidationError("At least one valid field must be provided to update.")

        try:
            with self._session_factory() as session:
                profile = self._repository.get_by_id(session, valid_id)
                if profile is None:
                    raise BrandProfileNotFoundError(
                        f"Brand profile with id={valid_id} was not found."
                    )

                if "brand_name" in updates:
                    duplicate = self._repository.get_by_name(session, updates["brand_name"])
                    if duplicate is not None and duplicate.id != valid_id:
                        raise BrandProfileDuplicateError(
                            f"Another brand profile named '{updates['brand_name']}' already exists "
                            f"(id={duplicate.id})."
                        )

                return self._repository.update(session, profile, updates)
        except BrandProfileError:
            raise
        except IntegrityError as exc:
            raise BrandProfileDuplicateError(
                "Update failed due to a duplicate brand_name constraint."
            ) from exc
        except SQLAlchemyError as exc:
            raise BrandProfileDatabaseError(
                f"Database error updating brand profile id={valid_id}: {exc}"
            ) from exc

    def delete_brand_profile(self, profile_id: int) -> bool:
        """Delete an existing BrandProfile by ID."""
        valid_id = self._validate_profile_id(profile_id)
        try:
            with self._session_factory() as session:
                profile = self._repository.get_by_id(session, valid_id)
                if profile is None:
                    raise BrandProfileNotFoundError(
                        f"Brand profile with id={valid_id} was not found."
                    )
                self._repository.delete(session, profile)
                return True
        except BrandProfileError:
            raise
        except SQLAlchemyError as exc:
            raise BrandProfileDatabaseError(
                f"Database error deleting brand profile id={valid_id}: {exc}"
            ) from exc
