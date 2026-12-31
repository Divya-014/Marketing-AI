"""Reusable Google Gemini API service for Marketing AI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors

# Default to a fast, cost-efficient stable Flash model; override via GEMINI_MODEL.
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class GeminiServiceError(Exception):
    """Base exception raised by the Gemini service layer."""


class GeminiConfigurationError(GeminiServiceError):
    """Raised when required Gemini configuration (such as GEMINI_API_KEY) is missing."""


class GeminiAPIError(GeminiServiceError):
    """Raised when a request to the Gemini API fails or returns an empty response."""


def _load_environment(env_file: Optional[Path | str] = None) -> None:
    """Load environment variables from a local .env file if present."""
    dotenv_path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
    load_dotenv(dotenv_path=dotenv_path)


class GeminiService:
    """Encapsulates Gemini client initialization and text generation."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        env_file: Optional[Path | str] = None,
    ) -> None:
        """Initialize the Gemini client with an API key and configurable default model."""
        _load_environment(env_file=env_file)

        resolved_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")).strip()
        if not resolved_key:
            raise GeminiConfigurationError(
                "GEMINI_API_KEY is missing or empty. Set it in your local .env file "
                "(copied from .env.example) or export GEMINI_API_KEY in your environment."
            )

        configured_model = model_name or os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        self.model_name = configured_model.strip()
        if not self.model_name:
            raise GeminiConfigurationError("Configured Gemini model name cannot be empty.")

        self.client = genai.Client(api_key=resolved_key)

    def generate_text(self, prompt: str, model_name: Optional[str] = None) -> str:
        """Send a text prompt to Gemini and return the generated text response."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt must be a non-empty string.")

        target_model = (model_name or self.model_name).strip()
        if not target_model:
            raise GeminiConfigurationError("Target Gemini model name cannot be empty.")

        try:
            response = self.client.models.generate_content(
                model=target_model,
                contents=prompt.strip(),
            )
        except genai_errors.APIError as exc:
            status_code = getattr(exc, "code", None)
            details = getattr(exc, "message", None) or str(exc)
            prefix = f"Gemini API error (status {status_code})" if status_code else "Gemini API error"
            raise GeminiAPIError(f"{prefix}: {details}") from exc
        except Exception as exc:
            raise GeminiAPIError(
                f"Unexpected error while communicating with Gemini API ({type(exc).__name__}): {exc}"
            ) from exc

        generated_text = (getattr(response, "text", None) or "").strip()
        if not generated_text:
            raise GeminiAPIError(
                f"Gemini model '{target_model}' returned an empty text response."
            )

        return generated_text


def generate_text(prompt: str, model_name: Optional[str] = None) -> str:
    """Convenience helper to generate text using environment-configured Gemini settings."""
    service = GeminiService(model_name=model_name)
    return service.generate_text(prompt=prompt)
