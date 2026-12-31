"""Minimal integration script to verify the Gemini service with a marketing prompt."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running directly (`python tests/test_gemini_integration.py`) as well as `-m`.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.gemini_service import (  # noqa: E402
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiService,
)

SAMPLE_MARKETING_PROMPT = (
    "Generate three social media campaign ideas for a new organic skincare brand."
)


def main() -> int:
    """Run a single live prompt against Gemini and print the result."""
    try:
        service = GeminiService()
        print(f"Using Gemini model: {service.model_name}")
        print(f"Sending prompt: {SAMPLE_MARKETING_PROMPT!r}\n")

        output = service.generate_text(SAMPLE_MARKETING_PROMPT)
        print("Gemini Response:\n")
        print(output)
        return 0
    except GeminiConfigurationError as exc:
        print(f"[Configuration Error] {exc}", file=sys.stderr)
        return 1
    except GeminiAPIError as exc:
        print(f"[API Error] {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"[Input Error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[Unexpected Error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
