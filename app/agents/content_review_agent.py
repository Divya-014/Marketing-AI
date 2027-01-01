"""Hybrid Content Review Agent combining deterministic rules and Gemini qualitative review."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.agents.content_schemas import BlogArticle, SocialMediaPost
from app.agents.platform_config import get_platform_spec, normalize_platform_name
from app.agents.seo_agent import SEOAnalysisReport
from app.agents.utils import (
    AgentGenerationError,
    AgentInputError,
    parse_and_validate_json,
    resolve_brand_context,
)
from app.database.models import BrandProfile
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService, GeminiServiceError

ReviewStatus = Literal["Approved", "Needs Revision", "Rejected"]
IssueSeverity = Literal["critical", "important", "minor"]
CheckSource = Literal["rule_based", "llm_evaluation"]


class ReviewIssue(BaseModel):
    """Single quality, brand, or compliance issue found during review."""

    model_config = ConfigDict(str_strip_whitespace=True)

    category: str = Field(..., min_length=1)
    severity: IssueSeverity
    source: CheckSource
    description: str = Field(..., min_length=1)


class RuleCheckResult(BaseModel):
    """Outcome of a single deterministic rule-based check."""

    rule_name: str
    passed: bool
    severity_on_fail: IssueSeverity
    details: str


class LLMReviewEvaluation(BaseModel):
    """Structured qualitative evaluation returned by Gemini (before policy enforcement)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    quality_score: int = Field(..., ge=0, le=100)
    brand_compliance_score: int = Field(..., ge=0, le=100)
    readability_score: int = Field(..., ge=0, le=100)
    tone_consistent: bool
    audience_relevant: bool
    cta_effective: bool
    misleading_claims_detected: bool
    issues: list[ReviewIssue] = Field(default_factory=list)
    improvement_suggestions: list[str] = Field(default_factory=list)
    review_summary: str = Field(..., min_length=1)

    @field_validator("issues", mode="before")
    @classmethod
    def coerce_source(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        normalized = []
        for item in value:
            if isinstance(item, dict):
                copied = dict(item)
                copied["source"] = "llm_evaluation"
                normalized.append(copied)
            else:
                normalized.append(item)
        return normalized


class ContentReviewReport(BaseModel):
    """Final hybrid review report combining deterministic checks and LLM qualitative analysis."""

    content_type: Literal["blog", "social"]
    platform: Optional[str] = None
    overall_status: ReviewStatus
    quality_score: int = Field(..., ge=0, le=100)
    brand_compliance_score: int = Field(..., ge=0, le=100)
    readability_score: int = Field(..., ge=0, le=100)
    rule_based_checks: list[RuleCheckResult]
    issues_found: list[ReviewIssue] = Field(default_factory=list)
    improvement_suggestions: list[str] = Field(default_factory=list)
    revision_required: bool
    review_summary: str


REVIEW_SYSTEM_INSTRUCTION = """
You are a strict Marketing Content Review & Brand Governance Agent.
Evaluate the supplied content against the BrandProfile and channel requirements across:
1. Brand tone consistency
2. Target audience relevance
3. Grammar and readability
4. Marketing message clarity
5. Call-to-action (CTA) effectiveness
6. Prohibited words and topics
7. Platform-specific requirements (if social media)
8. Potentially misleading, exaggerated, or unsupported claims (e.g., miracle cures, unverified statistics)

Scoring guidance (0-100):
- Set brand_compliance_score <= 20 if prohibited topics, off-brand voice, or misleading claims appear.
- Classify severity strictly:
  - "critical": prohibited words/topics, deceptive/unsupported health or factual claims, severe brand violation.
  - "important": weak/missing CTA, off-tone voice, mismatched target audience, unclear message, poor readability.
  - "minor": small phrasing, pacing, or polish improvements.

Return ONLY valid JSON matching the requested schema. Do not include markdown fences or extra text.
""".strip()


def find_prohibited_terms(texts: list[str], prohibited_terms: list[str]) -> list[str]:
    """Deterministically detect prohibited words or phrases using word-boundary matching."""
    if not prohibited_terms:
        return []
    combined = "\n".join(t for t in texts if t).lower()
    matched: list[str] = []
    for raw_term in prohibited_terms:
        term = str(raw_term).strip()
        if not term:
            continue
        pattern = rf"(?<!\w){re.escape(term.lower())}(?!\w)"
        if re.search(pattern, combined):
            matched.append(term)
    return matched


def compute_deterministic_readability_score(text: str) -> int:
    """Compute a deterministic 0-100 readability score from sentence length and word length."""
    cleaned = text.strip()
    if not cleaned:
        return 0

    words = re.findall(r"[A-Za-z0-9']+", cleaned)
    if not words:
        return 0

    sentences = [s for s in re.split(r"[.!?]+", cleaned) if s.strip()]
    sentence_count = max(len(sentences), 1)
    avg_sentence_len = len(words) / sentence_count
    avg_word_len = sum(len(w) for w in words) / len(words)

    # Ideal marketing prose averages ~10-20 words/sentence and ~4.0-5.5 chars/word.
    score = 100.0
    if avg_sentence_len > 22:
        score -= (avg_sentence_len - 22) * 2.0
    elif avg_sentence_len < 5 and len(words) >= 15:
        score -= 8.0

    if avg_word_len > 5.8:
        score -= (avg_word_len - 5.8) * 12.0

    return max(10, min(100, round(score)))


def run_deterministic_blog_checks(
    article: BlogArticle,
    brand_context: dict[str, Any],
) -> tuple[list[RuleCheckResult], list[ReviewIssue], list[str], int]:
    """Run deterministic rule-based checks on a BlogArticle independently of Gemini."""
    checks: list[RuleCheckResult] = []
    issues: list[ReviewIssue] = []
    suggestions: list[str] = []

    all_texts = [
        article.title,
        article.introduction,
        article.conclusion,
        article.call_to_action,
        *article.suggested_keywords,
    ]
    for sec in article.sections:
        all_texts.extend([sec.heading, sec.body])

    # 1. Prohibited words / topics (critical policy check)
    prohibited_hits = find_prohibited_terms(
        all_texts,
        brand_context.get("prohibited_words_or_topics", []),
    )
    if prohibited_hits:
        msg = f"Prohibited words/topics detected: {', '.join(prohibited_hits)}."
        checks.append(
            RuleCheckResult(
                rule_name="prohibited_topics",
                passed=False,
                severity_on_fail="critical",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="prohibited_topics",
                severity="critical",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append(
            f"Remove prohibited terms ({', '.join(prohibited_hits)}) and rewrite with brand-safe language."
        )
    else:
        checks.append(
            RuleCheckResult(
                rule_name="prohibited_topics",
                passed=True,
                severity_on_fail="critical",
                details="No prohibited brand words or topics detected.",
            )
        )

    # 2. Structural depth & CTA check
    has_sufficient_sections = len(article.sections) >= 2
    if not has_sufficient_sections:
        msg = f"Blog article has only {len(article.sections)} section(s); expected at least 2 structured sections."
        checks.append(
            RuleCheckResult(
                rule_name="blog_structure",
                passed=False,
                severity_on_fail="important",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="structure",
                severity="important",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append("Expand the article to include at least 2-3 clear body sections.")
    else:
        checks.append(
            RuleCheckResult(
                rule_name="blog_structure",
                passed=True,
                severity_on_fail="important",
                details=f"Article contains {len(article.sections)} structured sections and a non-empty CTA.",
            )
        )

    # 3. Preferred keyword alignment check
    preferred = [str(k).strip() for k in brand_context.get("preferred_keywords", []) if str(k).strip()]
    combined_lower = "\n".join(all_texts).lower()
    if preferred:
        matched_keywords = [kw for kw in preferred if kw.lower() in combined_lower]
        if not matched_keywords:
            msg = "None of the brand's preferred_keywords appear in the blog article."
            checks.append(
                RuleCheckResult(
                    rule_name="preferred_keywords",
                    passed=False,
                    severity_on_fail="important",
                    details=msg,
                )
            )
            issues.append(
                ReviewIssue(
                    category="brand_keywords",
                    severity="important",
                    source="rule_based",
                    description=msg,
                )
            )
            suggestions.append(
                f"Naturally incorporate at least one preferred keyword: {', '.join(preferred[:3])}."
            )
        else:
            checks.append(
                RuleCheckResult(
                    rule_name="preferred_keywords",
                    passed=True,
                    severity_on_fail="important",
                    details=f"Matched brand preferred keywords: {', '.join(matched_keywords)}.",
                )
            )

    # 4. Deterministic readability check
    prose = "\n".join(
        [article.introduction, *(sec.body for sec in article.sections), article.conclusion]
    )
    det_readability = compute_deterministic_readability_score(prose)
    readability_ok = det_readability >= 55
    checks.append(
        RuleCheckResult(
            rule_name="readability_baseline",
            passed=readability_ok,
            severity_on_fail="important",
            details=f"Deterministic readability score: {det_readability}/100.",
        )
    )
    if not readability_ok:
        issues.append(
            ReviewIssue(
                category="readability",
                severity="important",
                source="rule_based",
                description=f"Deterministic readability score ({det_readability}/100) is below 55.",
            )
        )
        suggestions.append("Shorten overly long sentences and use simpler phrasing for scannability.")

    return checks, issues, suggestions, det_readability


def _normalize_social_payload(post: SocialMediaPost | dict[str, Any]) -> dict[str, Any]:
    """Extract social post fields without rejecting oversized text so the reviewer can flag it."""
    if isinstance(post, SocialMediaPost):
        return post.model_dump()
    if isinstance(post, dict):
        platform_raw = str(post.get("platform", "")).strip()
        post_text = str(post.get("post_text", "")).strip()
        cta = str(post.get("call_to_action", "")).strip()
        hashtags = post.get("hashtags", [])
        if not platform_raw or not post_text:
            raise AgentInputError(
                "Social post dictionary must include non-empty 'platform' and 'post_text'."
            )
        if not isinstance(hashtags, list):
            raise AgentInputError("'hashtags' must be a list of strings.")
        try:
            canonical_platform = normalize_platform_name(platform_raw)
        except ValueError as exc:
            raise AgentInputError(str(exc)) from exc
        return {
            "platform": canonical_platform,
            "post_text": post_text,
            "hashtags": [str(h).strip() for h in hashtags if str(h).strip()],
            "call_to_action": cta,
            "character_count": len(post_text),
        }
    raise AgentInputError(
        f"social_post must be a SocialMediaPost or dict, got {type(post).__name__}."
    )


def run_deterministic_social_checks(
    post_data: dict[str, Any],
    brand_context: dict[str, Any],
) -> tuple[list[RuleCheckResult], list[ReviewIssue], list[str], int]:
    """Run deterministic rule-based checks on a social post independently of Gemini."""
    checks: list[RuleCheckResult] = []
    issues: list[ReviewIssue] = []
    suggestions: list[str] = []

    platform = post_data["platform"]
    spec = get_platform_spec(platform)
    post_text = post_data["post_text"]
    hashtags = list(post_data.get("hashtags") or [])
    cta = str(post_data.get("call_to_action") or "").strip()

    # 1. Prohibited words / topics (critical policy check)
    prohibited_hits = find_prohibited_terms(
        [post_text, cta, *hashtags],
        brand_context.get("prohibited_words_or_topics", []),
    )
    if prohibited_hits:
        msg = f"Prohibited words/topics detected: {', '.join(prohibited_hits)}."
        checks.append(
            RuleCheckResult(
                rule_name="prohibited_topics",
                passed=False,
                severity_on_fail="critical",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="prohibited_topics",
                severity="critical",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append(
            f"Remove prohibited terms ({', '.join(prohibited_hits)}) from the {platform} post."
        )
    else:
        checks.append(
            RuleCheckResult(
                rule_name="prohibited_topics",
                passed=True,
                severity_on_fail="critical",
                details="No prohibited brand words or topics detected.",
            )
        )

    # 2. Platform character limit check
    char_len = len(post_text)
    within_char_limit = char_len <= spec.max_characters
    if not within_char_limit:
        msg = (
            f"{platform} post exceeds character limit: {char_len} characters "
            f"(max allowed: {spec.max_characters})."
        )
        checks.append(
            RuleCheckResult(
                rule_name="platform_character_limit",
                passed=False,
                severity_on_fail="important",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="platform_limits",
                severity="important",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append(
            f"Shorten the {platform} post_text from {char_len} to <= {spec.max_characters} characters."
        )
    else:
        checks.append(
            RuleCheckResult(
                rule_name="platform_character_limit",
                passed=True,
                severity_on_fail="important",
                details=f"Within {platform} character limit ({char_len}/{spec.max_characters}).",
            )
        )

    # 3. Platform hashtag limit check
    within_hashtag_limit = len(hashtags) <= spec.max_hashtags
    if not within_hashtag_limit:
        msg = f"{platform} post uses {len(hashtags)} hashtags (max configured: {spec.max_hashtags})."
        checks.append(
            RuleCheckResult(
                rule_name="platform_hashtag_limit",
                passed=False,
                severity_on_fail="important",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="platform_limits",
                severity="important",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append(f"Reduce hashtags to at most {spec.max_hashtags} for {platform}.")
    else:
        checks.append(
            RuleCheckResult(
                rule_name="platform_hashtag_limit",
                passed=True,
                severity_on_fail="important",
                details=f"Within {platform} hashtag limit ({len(hashtags)}/{spec.max_hashtags}).",
            )
        )

    # 4. CTA presence check
    if not cta:
        msg = "Call-to-action (call_to_action) is missing."
        checks.append(
            RuleCheckResult(
                rule_name="cta_presence",
                passed=False,
                severity_on_fail="important",
                details=msg,
            )
        )
        issues.append(
            ReviewIssue(
                category="cta",
                severity="important",
                source="rule_based",
                description=msg,
            )
        )
        suggestions.append("Add a clear, action-oriented CTA.")
    else:
        checks.append(
            RuleCheckResult(
                rule_name="cta_presence",
                passed=True,
                severity_on_fail="important",
                details="Call-to-action is present.",
            )
        )

    det_readability = compute_deterministic_readability_score(post_text)
    checks.append(
        RuleCheckResult(
            rule_name="readability_baseline",
            passed=det_readability >= 55,
            severity_on_fail="minor",
            details=f"Deterministic readability score: {det_readability}/100.",
        )
    )

    return checks, issues, suggestions, det_readability


class ContentReviewAgent:
    """Evaluates blog and social content via deterministic rules + Gemini review."""

    APPROVAL_MIN_QUALITY = 75
    APPROVAL_MIN_COMPLIANCE = 75
    APPROVAL_MIN_READABILITY = 65

    def __init__(
        self,
        gemini_service: Optional[GeminiService] = None,
        brand_profile_service: Optional[BrandProfileService] = None,
    ) -> None:
        self._gemini_service = gemini_service
        self._brand_service = brand_profile_service or BrandProfileService()

    def _get_gemini_service(self) -> GeminiService:
        if self._gemini_service is None:
            self._gemini_service = GeminiService()
        return self._gemini_service

    @staticmethod
    def _validate_blog_input(blog_article: BlogArticle | dict[str, Any]) -> BlogArticle:
        if isinstance(blog_article, BlogArticle):
            return blog_article
        if isinstance(blog_article, dict):
            try:
                return BlogArticle.model_validate(blog_article)
            except ValidationError as exc:
                raise AgentInputError(f"Invalid blog_article provided for review: {exc}") from exc
        raise AgentInputError(
            f"blog_article must be a BlogArticle or dict, got {type(blog_article).__name__}."
        )

    @staticmethod
    def _build_blog_review_prompt(
        article: BlogArticle,
        brand_context: dict[str, Any],
        seo_report: Optional[SEOAnalysisReport],
    ) -> str:
        seo_block = (
            f"\nSEO ANALYSIS CONTEXT (JSON):\n{json.dumps(seo_report.model_dump(), indent=2)}\n"
            if seo_report is not None
            else ""
        )
        return (
            "Review the following blog article against the BrandProfile guidelines.\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"BLOG ARTICLE (JSON):\n{json.dumps(article.model_dump(), indent=2)}\n"
            f"{seo_block}\n"
            "Evaluate brand tone consistency, target audience relevance, grammar/readability, "
            "message clarity, CTA effectiveness, prohibited topics, and any unsupported or misleading claims."
        )

    @staticmethod
    def _build_social_review_prompt(
        post_data: dict[str, Any],
        brand_context: dict[str, Any],
    ) -> str:
        spec = get_platform_spec(post_data["platform"])
        return (
            f"Review the following {spec.name} social media post against BrandProfile and platform rules.\n\n"
            f"PLATFORM REQUIREMENTS ({spec.name}):\n"
            f"- Max characters: {spec.max_characters}\n"
            f"- Max hashtags: {spec.max_hashtags}\n"
            f"- Tone guidance: {spec.tone_guidance}\n"
            f"- Formatting rules: {spec.formatting_rules}\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"SOCIAL POST (JSON):\n{json.dumps(post_data, indent=2)}\n\n"
            "Evaluate brand tone consistency, audience relevance, grammar/readability, message clarity, "
            "CTA effectiveness, platform fit, prohibited topics, and any misleading or unsupported claims."
        )

    @classmethod
    def _apply_policy(
        cls,
        *,
        content_type: Literal["blog", "social"],
        platform: Optional[str],
        rule_checks: list[RuleCheckResult],
        rule_issues: list[ReviewIssue],
        rule_suggestions: list[str],
        det_readability: int,
        llm_eval: LLMReviewEvaluation,
    ) -> ContentReviewReport:
        """Merge deterministic rules with LLM evaluation using a non-overridable safety policy."""
        combined_issues = [*rule_issues, *llm_eval.issues]
        combined_suggestions: list[str] = []
        seen_suggestions: set[str] = set()
        for item in [*rule_suggestions, *llm_eval.improvement_suggestions]:
            cleaned = item.strip()
            if cleaned and cleaned.lower() not in seen_suggestions:
                seen_suggestions.add(cleaned.lower())
                combined_suggestions.append(cleaned)

        has_prohibited_violation = any(
            not check.passed and check.rule_name == "prohibited_topics" for check in rule_checks
        )
        has_critical = any(issue.severity == "critical" for issue in combined_issues) or (
            llm_eval.misleading_claims_detected
        )
        has_important = any(issue.severity == "important" for issue in combined_issues)

        # Blend deterministic readability with LLM readability so pure length/complexity counts.
        blended_readability = round((det_readability * 0.4) + (llm_eval.readability_score * 0.6))
        quality_score = llm_eval.quality_score
        compliance_score = llm_eval.brand_compliance_score

        # Policy guardrail: never let a generous LLM score mask critical/prohibited violations.
        if has_prohibited_violation:
            compliance_score = min(compliance_score, 15)
            quality_score = min(quality_score, 35)
        elif has_critical:
            compliance_score = min(compliance_score, 35)
            quality_score = min(quality_score, 50)
        elif has_important:
            quality_score = min(quality_score, 74)

        if has_critical or has_prohibited_violation:
            overall_status: ReviewStatus = "Rejected"
            revision_required = True
        elif (
            has_important
            or not llm_eval.tone_consistent
            or not llm_eval.audience_relevant
            or not llm_eval.cta_effective
            or quality_score < cls.APPROVAL_MIN_QUALITY
            or compliance_score < cls.APPROVAL_MIN_COMPLIANCE
            or blended_readability < cls.APPROVAL_MIN_READABILITY
        ):
            overall_status = "Needs Revision"
            revision_required = True
        else:
            overall_status = "Approved"
            revision_required = False

        summary_prefix = f"[{overall_status}]"
        if has_prohibited_violation:
            summary = (
                f"{summary_prefix} Critical brand safety failure: prohibited word/topic detected. "
                f"{llm_eval.review_summary}"
            )
        else:
            summary = f"{summary_prefix} {llm_eval.review_summary}"

        return ContentReviewReport(
            content_type=content_type,
            platform=platform,
            overall_status=overall_status,
            quality_score=quality_score,
            brand_compliance_score=compliance_score,
            readability_score=blended_readability,
            rule_based_checks=rule_checks,
            issues_found=combined_issues,
            improvement_suggestions=combined_suggestions,
            revision_required=revision_required,
            review_summary=summary,
        )

    def _run_llm_review(self, prompt: str, label: str, model_name: Optional[str]) -> LLMReviewEvaluation:
        gemini = self._get_gemini_service()
        try:
            raw_response = gemini.generate_text(
                prompt,
                model_name=model_name,
                system_instruction=REVIEW_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=LLMReviewEvaluation,
                temperature=0.2,
            )
        except GeminiServiceError as exc:
            raise AgentGenerationError(f"Content review failed for {label}: {exc}") from exc

        return parse_and_validate_json(raw_response, LLMReviewEvaluation, f"{label} LLMReviewEvaluation")

    def review_blog(
        self,
        blog_article: BlogArticle | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        seo_report: Optional[SEOAnalysisReport] = None,
        model_name: Optional[str] = None,
    ) -> ContentReviewReport:
        """Review a BlogArticle with deterministic rules and Gemini qualitative evaluation."""
        validated_article = self._validate_blog_input(blog_article)
        brand_context = resolve_brand_context(brand_profile, self._brand_service)

        rule_checks, rule_issues, rule_suggestions, det_readability = run_deterministic_blog_checks(
            validated_article,
            brand_context,
        )
        prompt = self._build_blog_review_prompt(validated_article, brand_context, seo_report)
        llm_eval = self._run_llm_review(prompt, "BlogArticle", model_name)

        return self._apply_policy(
            content_type="blog",
            platform=None,
            rule_checks=rule_checks,
            rule_issues=rule_issues,
            rule_suggestions=rule_suggestions,
            det_readability=det_readability,
            llm_eval=llm_eval,
        )

    def review_social_post(
        self,
        social_post: SocialMediaPost | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        model_name: Optional[str] = None,
    ) -> ContentReviewReport:
        """Review a SocialMediaPost (or raw post dict) with deterministic rules and Gemini review."""
        post_data = _normalize_social_payload(social_post)
        brand_context = resolve_brand_context(brand_profile, self._brand_service)

        rule_checks, rule_issues, rule_suggestions, det_readability = run_deterministic_social_checks(
            post_data,
            brand_context,
        )
        prompt = self._build_social_review_prompt(post_data, brand_context)
        llm_eval = self._run_llm_review(prompt, f"{post_data['platform']} post", model_name)

        return self._apply_policy(
            content_type="social",
            platform=post_data["platform"],
            rule_checks=rule_checks,
            rule_issues=rule_issues,
            rule_suggestions=rule_suggestions,
            det_readability=det_readability,
            llm_eval=llm_eval,
        )
