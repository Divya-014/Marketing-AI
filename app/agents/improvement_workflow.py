"""Bounded sequential content improvement loop: Generate -> SEO -> Review -> Revise."""

from __future__ import annotations

from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field

from app.agents.blog_generator import BlogContentAgent
from app.agents.campaign_orchestrator import CampaignPlan
from app.agents.content_review_agent import ContentReviewAgent, ContentReviewReport
from app.agents.content_schemas import BlogArticle, SocialMediaPost
from app.agents.platform_config import DEFAULT_SOCIAL_PLATFORMS
from app.agents.seo_agent import SEOAgent, SEOAnalysisReport
from app.agents.social_generator import SocialMediaContentAgent
from app.agents.utils import AgentInputError, resolve_brand_context
from app.database.models import BrandProfile
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService


class BlogRevisionAttempt(BaseModel):
    """Snapshot of one blog generation, SEO analysis, and review iteration."""

    attempt_number: int = Field(..., ge=1)
    blog_article: dict[str, Any]
    seo_report: SEOAnalysisReport
    review_report: ContentReviewReport


class SocialRevisionAttempt(BaseModel):
    """Snapshot of one social post generation and review iteration."""

    attempt_number: int = Field(..., ge=1)
    social_post: dict[str, Any]
    review_report: ContentReviewReport


class ReviewedBlogResult(BaseModel):
    """Final blog outcome after bounded SEO and review iterations."""

    final_blog: BlogArticle | dict[str, Any]
    seo_report: SEOAnalysisReport
    review_report: ContentReviewReport
    revisions_performed: int = Field(..., ge=0)
    max_revisions_reached: bool
    history: list[BlogRevisionAttempt]


class ReviewedSocialResult(BaseModel):
    """Final social post outcome after bounded review iterations."""

    platform: str
    final_post: SocialMediaPost | dict[str, Any]
    review_report: ContentReviewReport
    revisions_performed: int = Field(..., ge=0)
    max_revisions_reached: bool
    history: list[SocialRevisionAttempt]


class ContentImprovementWorkflowResult(BaseModel):
    """Combined result across blog and social media improvement loops."""

    reviewed_blog: ReviewedBlogResult
    reviewed_social_posts: list[ReviewedSocialResult]


def _format_revision_feedback(
    review: ContentReviewReport,
    seo_report: Optional[SEOAnalysisReport] = None,
) -> str:
    """Compile specific, actionable revision instructions from review and SEO reports."""
    lines = [
        f"Review status: {review.overall_status} "
        f"(Quality={review.quality_score}, Compliance={review.brand_compliance_score}, "
        f"Readability={review.readability_score})",
    ]
    if review.issues_found:
        lines.append("Issues found:")
        for issue in review.issues_found:
            lines.append(
                f"- [{issue.severity.upper()} | {issue.source} | {issue.category}] {issue.description}"
            )
    if review.improvement_suggestions:
        lines.append("Reviewer improvement suggestions:")
        for suggestion in review.improvement_suggestions:
            lines.append(f"- {suggestion}")
    if seo_report is not None and seo_report.seo_improvement_suggestions:
        lines.append("SEO improvement recommendations:")
        lines.append(f"- Primary keyword: {seo_report.primary_keyword}")
        for suggestion in seo_report.seo_improvement_suggestions[:3]:
            lines.append(f"- {suggestion}")
    return "\n".join(lines)


class ContentImprovementWorkflow:
    """Runs Generate -> SEO -> Review with a strict cap on revision iterations."""

    def __init__(
        self,
        *,
        max_revisions: int = 2,
        blog_agent: Optional[BlogContentAgent] = None,
        social_agent: Optional[SocialMediaContentAgent] = None,
        seo_agent: Optional[SEOAgent] = None,
        review_agent: Optional[ContentReviewAgent] = None,
        brand_profile_service: Optional[BrandProfileService] = None,
        gemini_service: Optional[GeminiService] = None,
    ) -> None:
        if isinstance(max_revisions, bool) or not isinstance(max_revisions, int) or max_revisions < 0:
            raise AgentInputError(
                f"max_revisions must be a non-negative integer, got {max_revisions!r}."
            )
        if max_revisions > 5:
            raise AgentInputError("max_revisions cannot exceed 5 to prevent excessive LLM loops.")

        self.max_revisions = max_revisions
        self._brand_service = brand_profile_service or BrandProfileService()
        self._blog_agent = blog_agent or BlogContentAgent(
            gemini_service=gemini_service,
            brand_profile_service=self._brand_service,
        )
        self._social_agent = social_agent or SocialMediaContentAgent(
            gemini_service=gemini_service,
            brand_profile_service=self._brand_service,
        )
        self._seo_agent = seo_agent or SEOAgent(
            gemini_service=gemini_service,
            brand_profile_service=self._brand_service,
        )
        self._review_agent = review_agent or ContentReviewAgent(
            gemini_service=gemini_service,
            brand_profile_service=self._brand_service,
        )

    def improve_blog(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        initial_blog: Optional[BlogArticle | dict[str, Any]] = None,
        model_name: Optional[str] = None,
    ) -> ReviewedBlogResult:
        """Analyze and review a blog article, revising up to max_revisions times if needed."""
        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        current_blog: BlogArticle | dict[str, Any] = (
            initial_blog
            if initial_blog is not None
            else self._blog_agent.generate_blog(campaign_plan, brand_context, model_name=model_name)
        )

        history: list[BlogRevisionAttempt] = []
        revisions_performed = 0

        while True:
            seo_report = self._seo_agent.analyze_blog(
                current_blog,
                brand_context,
                model_name=model_name,
            )
            review_report = self._review_agent.review_blog(
                current_blog,
                brand_context,
                seo_report=seo_report,
                model_name=model_name,
            )

            blog_snapshot = (
                current_blog.model_dump()
                if isinstance(current_blog, BlogArticle)
                else dict(current_blog)
            )
            history.append(
                BlogRevisionAttempt(
                    attempt_number=len(history) + 1,
                    blog_article=blog_snapshot,
                    seo_report=seo_report,
                    review_report=review_report,
                )
            )

            if not review_report.revision_required or review_report.overall_status == "Approved":
                return ReviewedBlogResult(
                    final_blog=current_blog,
                    seo_report=seo_report,
                    review_report=review_report,
                    revisions_performed=revisions_performed,
                    max_revisions_reached=False,
                    history=history,
                )

            if revisions_performed >= self.max_revisions:
                return ReviewedBlogResult(
                    final_blog=current_blog,
                    seo_report=seo_report,
                    review_report=review_report,
                    revisions_performed=revisions_performed,
                    max_revisions_reached=True,
                    history=history,
                )

            feedback = _format_revision_feedback(review_report, seo_report=seo_report)
            current_blog = self._blog_agent.generate_blog(
                campaign_plan,
                brand_context,
                model_name=model_name,
                revision_feedback=feedback,
                previous_draft=current_blog,
            )
            revisions_performed += 1

    def improve_social_post(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        platform: str,
        *,
        initial_post: Optional[SocialMediaPost | dict[str, Any]] = None,
        model_name: Optional[str] = None,
    ) -> ReviewedSocialResult:
        """Review a social post and revise up to max_revisions times when feedback requires it."""
        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        current_post: SocialMediaPost | dict[str, Any] = (
            initial_post
            if initial_post is not None
            else self._social_agent.generate_post(
                campaign_plan,
                brand_context,
                platform,
                model_name=model_name,
            )
        )

        history: list[SocialRevisionAttempt] = []
        revisions_performed = 0

        while True:
            review_report = self._review_agent.review_social_post(
                current_post,
                brand_context,
                model_name=model_name,
            )
            post_snapshot = (
                current_post.model_dump()
                if isinstance(current_post, SocialMediaPost)
                else dict(current_post)
            )
            history.append(
                SocialRevisionAttempt(
                    attempt_number=len(history) + 1,
                    social_post=post_snapshot,
                    review_report=review_report,
                )
            )

            resolved_platform = review_report.platform or str(post_snapshot.get("platform", platform))
            if not review_report.revision_required or review_report.overall_status == "Approved":
                return ReviewedSocialResult(
                    platform=resolved_platform,
                    final_post=current_post,
                    review_report=review_report,
                    revisions_performed=revisions_performed,
                    max_revisions_reached=False,
                    history=history,
                )

            if revisions_performed >= self.max_revisions:
                return ReviewedSocialResult(
                    platform=resolved_platform,
                    final_post=current_post,
                    review_report=review_report,
                    revisions_performed=revisions_performed,
                    max_revisions_reached=True,
                    history=history,
                )

            feedback = _format_revision_feedback(review_report)
            current_post = self._social_agent.generate_post(
                campaign_plan,
                brand_context,
                resolved_platform,
                model_name=model_name,
                revision_feedback=feedback,
                previous_draft=current_post,
            )
            revisions_performed += 1

    def run(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        platforms: Iterable[str] = DEFAULT_SOCIAL_PLATFORMS,
        model_name: Optional[str] = None,
    ) -> ContentImprovementWorkflowResult:
        """Run bounded generation, SEO analysis, review, and revision across blog and social posts."""
        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        reviewed_blog = self.improve_blog(
            campaign_plan,
            brand_context,
            model_name=model_name,
        )
        reviewed_social_posts = [
            self.improve_social_post(
                campaign_plan,
                brand_context,
                platform_name,
                model_name=model_name,
            )
            for platform_name in platforms
        ]
        return ContentImprovementWorkflowResult(
            reviewed_blog=reviewed_blog,
            reviewed_social_posts=reviewed_social_posts,
        )
