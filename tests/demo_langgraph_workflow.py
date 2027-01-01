"""Live demonstration of LangGraph workflow with SQLite checkpointing and HITL approval."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database import init_db  # noqa: E402
from app.graph.workflow import (  # noqa: E402
    DEFAULT_CHECKPOINT_DB_PATH,
    build_marketing_workflow_graph,
    extract_interrupt_payload,
    make_thread_config,
    open_sqlite_checkpointer,
    resume_marketing_workflow,
    start_marketing_workflow,
)
from app.services.brand_profile_service import (  # noqa: E402
    BrandProfileError,
    BrandProfileService,
)
from app.services.gemini_service import GeminiService  # noqa: E402

EXAMPLE_BRIEF = (
    "Launch a new organic skincare product targeting college students. "
    "The campaign should increase awareness and encourage first-time purchases."
)


def main() -> int:
    """Run the LangGraph workflow, pause at human approval, reload checkpoint, and approve."""
    init_db()
    brand_service = BrandProfileService()
    created_brand_id: int | None = None
    thread_id = f"demo-workflow-{uuid.uuid4().hex[:8]}"

    sample_brand = {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": (
            "Botanical skincare formulated with cold-pressed plant oils in plastic-free packaging."
        ),
        "target_audience": "Eco-conscious Gen Z and millennial shoppers seeking clean beauty.",
        "brand_tone": "Warm, educational, transparent, and approachable",
        "products_or_services": [
            "Botanical Gel Cleanser",
            "Rosehip Barrier Serum",
            "Dorm-Ready Mini Glow Starter Kit",
        ],
        "preferred_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        "preferred_hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "synthetic fillers", "greenwashing"],
    }

    try:
        profile = brand_service.create_brand_profile(sample_brand)
        created_brand_id = profile.id
        gemini_service = GeminiService()

        print(f"=== PHASE 1: RUN WORKFLOW (thread_id={thread_id}) ===", flush=True)
        with open_sqlite_checkpointer(DEFAULT_CHECKPOINT_DB_PATH) as checkpointer:
            graph = build_marketing_workflow_graph(
                checkpointer=checkpointer,
                brand_profile_service=brand_service,
                gemini_service=gemini_service,
            )
            paused_result = start_marketing_workflow(
                graph,
                thread_id=thread_id,
                campaign_brief=EXAMPLE_BRIEF,
                brand_profile_id=profile.id,
                target_platforms=("LinkedIn", "X"),
                max_revisions=2,
            )

            if paused_result.get("workflow_status") == "failed":
                print(f"[Workflow Failed] {paused_result.get('error_info')}", file=sys.stderr)
                return 1

            snapshot = graph.get_state(make_thread_config(thread_id))
            interrupt_payload = extract_interrupt_payload(graph, thread_id)
            if interrupt_payload is None:
                print(
                    f"Workflow ended without interrupt: status={paused_result.get('workflow_status')}, "
                    f"revisions={paused_result.get('revision_count')}",
                    flush=True,
                )
                return 0

            print(f"Paused at next node(s): {snapshot.next}", flush=True)
            print(f"Current approval_status before human action: {snapshot.values.get('approval_status')}", flush=True)
            print("Interrupt payload for human approver:", flush=True)
            print(json.dumps(interrupt_payload, indent=2), flush=True)

        print("\n=== PHASE 2: REOPEN SQLITE CHECKPOINT & RESUME WITH HUMAN APPROVAL ===", flush=True)
        with open_sqlite_checkpointer(DEFAULT_CHECKPOINT_DB_PATH) as reopened_checkpointer:
            reopened_graph = build_marketing_workflow_graph(
                checkpointer=reopened_checkpointer,
                brand_profile_service=brand_service,
                gemini_service=gemini_service,
            )
            final_state = resume_marketing_workflow(
                reopened_graph,
                thread_id=thread_id,
                approved=True,
                reviewer_notes="Approved after reviewing SEO metadata and social drafts.",
            )

        print(f"Final workflow_status: {final_state.get('workflow_status')}", flush=True)
        print(f"Final approval_status: {final_state.get('approval_status')}", flush=True)
        print(f"Revision count: {final_state.get('revision_count')}", flush=True)
        print(f"Human decision: {json.dumps(final_state.get('human_decision'), indent=2)}", flush=True)
        print(f"SEO primary keyword: {final_state.get('seo_analysis', {}).get('primary_keyword')}", flush=True)
        print(f"Blog title: {final_state.get('blog_content', {}).get('title')}", flush=True)
        for post in final_state.get("social_media_content") or []:
            print(
                f"Social [{post['platform']} | {post['character_count']} chars]: {post['post_text']}",
                flush=True,
            )
        return 0
    except BrandProfileError as exc:
        print(f"[Error] {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        if created_brand_id is not None:
            try:
                brand_service.delete_brand_profile(created_brand_id)
            except BrandProfileError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
