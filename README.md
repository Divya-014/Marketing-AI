# Marketing AI – Social Media & Content Automation Platform

## Overview

**Marketing AI** is an AI-powered social media and content automation platform designed for marketing teams to connect social media accounts and blog CMS platforms, maintain consistent brand guidelines, generate and adapt content with AI, manage multi-stage approval workflows, schedule automated publishing, and track post performance.

> **Project Status:** **Milestone 9 (Content Scheduling & Analytics)** — Persistent SQLite scheduling (`ScheduledPublishJob`, `PublishHistory`), APScheduler `BackgroundScheduler` integration (`app/services/scheduler_engine.py`), controlled exponential-backoff retries (`app/services/scheduling_service.py`), and historical analytics tracking (`AnalyticsMetric`, `app/services/analytics_service.py`) are implemented alongside Milestones 1–8. FastAPI endpoints and the frontend dashboard remain **planned** for upcoming milestones.

---

## Problem Statement

Marketing teams manage content across multiple social channels and blog platforms while coordinating writers, reviewers, and publishers. This platform unifies that lifecycle with role-based workflows and AI assistance:

- **User Roles:**
  - **Admin:** Manages workspace configuration, team roles, platform connections, and system settings.
  - **Marketing Manager (Approver):** Reviews submitted drafts, approves or requests revisions, oversees the content calendar, and monitors campaign performance.
  - **Content Creator / Blog Author:** Drafts blog articles and social posts, uses AI assistants for ideation and adaptation, and submits content for approval.
- **Reliability & Edge Cases to Address:**
  - Detect expired or revoked OAuth tokens and prompt users to reconnect.
  - Handle social/CMS API rate limits gracefully.
  - Isolate partial failures so a publishing failure on one platform does not block publishing on other platforms.
  - Enforce strict approval gating (nothing publishes without approval).
  - Respect user time zones for all scheduled publication times.

---

## Planned Features

### Core Platform (Planned)
- **OAuth Social Connections & CMS Integration:** Connect social accounts (e.g., Twitter/X, LinkedIn, Instagram, Facebook) via OAuth and integrate CMS/blog platforms (e.g., WordPress, Ghost, or custom blog APIs). At least one real social platform and one real blog CMS will publish live; additional platforms may use clearly labeled simulated/mock connectors behind the same interface.
- **Brand Profile Management:** Centralize tone of voice, target audience, key products, and approved/restricted hashtags.
- **Multi-Platform Post Composer:** Author posts with text and media alongside per-platform previews enforcing character and media constraints.
- **Approval & Publishing Workflow:** Track articles and social posts through `Draft → In Review → Approved → Scheduled → Published / Failed`.
- **Content Calendar & Background Scheduler:** Schedule approved posts with timezone-aware background jobs and automatic retry logic on transient failures.
- **Performance Analytics:** Collect engagement metrics (likes, comments, shares, reach) per post and per platform from available APIs.

### AI Capabilities (Planned)
- **Brief-to-Post Generation:** Generate platform-adapted social copy in the brand's voice from a short brief.
- **Hashtag & Timing Recommendations:** Suggest relevant hashtags and optimal posting windows.
- **Long-Form Blog Generation & Repackaging:** Draft full blog articles from outlines/briefs and automatically repurpose them into multi-channel social campaigns.
- **Workflow Assistance:** SEO optimization suggestions, automated readability scoring, and multi-channel localization/translation.
- **Optional Visual Generation:** Generate post images from campaign prompts.

### Bonus Capabilities (Planned)
- AI-suggested replies for incoming comments.
- A/B post variant generation.
- Scheduled weekly performance digest emails for managers.
- AI API usage and cost tracking logs.

---

## Target Technology Stack

The following stack is used or planned across milestones (currently wired up: Python 3.10+, `python-dotenv`, `google-genai`, `SQLAlchemy`, `pydantic`, `langgraph`, `langgraph-checkpoint-sqlite`, `mcp` 2.x Streamable HTTP, `requests`, `APScheduler`, and `tzdata`):

- **Language & Runtime:** Python 3.10+
- **AI / LLM:** Google Gemini API
- **Agent Orchestration:** LangGraph
- **Tooling & Integrations:** Model Context Protocol (MCP) tools & platform SDKs/REST APIs
- **Backend API & Scheduling:** Python web API framework (e.g., FastAPI) + background job scheduler
- **Database:** Local relational database for development (SQLite) / SQLAlchemy ORM
- **Frontend:** Web UI under `frontend/`
- **Testing:** `pytest`

---

## High-Level Architecture

```text
Marketing-AI/
│
├── app/
│   ├── agents/          # Specialized AI agents (copywriting, SEO, blog repurposing)
│   ├── graph/           # LangGraph state machines and multi-step content workflows
│   ├── tools/           # MCP and agent tools (brand lookup, readability, platform formatting)
│   ├── services/        # Business logic, OAuth/CMS connectors, scheduler, analytics sync
│   ├── database/        # Database models, session management, and migrations
│   └── api/             # HTTP API routes, request/response schemas, auth & RBAC
│
├── frontend/            # User interface (composer, calendar, approval queue, analytics)
│
├── data/
│   └── brand_guidelines/ # Brand profile documents, tone rules, and sample assets
│
├── tests/               # Unit, integration, and workflow tests
│
├── .env.example         # Environment variable template (no real secrets)
├── .gitignore           # Excludes secrets, venv, caches, and local DB files
├── requirements.txt     # Python dependencies (Gemini, SQLAlchemy, LangGraph, MCP, APScheduler, requests)
└── README.md            # Project documentation and roadmap
```

---

## Development Roadmap

1. **Milestone 1 — Project Setup (Done):** Modular folder structure, Python `venv`, `requirements.txt`, `.env.example`, `.gitignore`, and project documentation.
2. **Milestone 2 — Gemini API Integration (Done):** `google-genai` SDK installation, secure `.env` loading via `python-dotenv`, reusable `app/services/gemini_service.py`, and live integration verification (`tests/test_gemini_integration.py`).
3. **Milestone 3 — Database Setup & Brand Profile Management (Done):** SQLite engine/session setup (`app/database/`), `BrandProfile` SQLAlchemy model, repository/service separation (`brand_profile_repository.py` & `brand_profile_service.py`), Pydantic validation, and CRUD tests (`tests/test_brand_profile_db.py`, `tests/demo_brand_profile.py`).
4. **Milestone 4 — Campaign Orchestrator Agent (Done):** Structured campaign Pydantic schemas (`CampaignPlan`, `ContentRequirement`), brand-grounded reasoning via `app/agents/campaign_orchestrator.py`, unit tests with mocked Gemini (`tests/test_campaign_orchestrator.py`), and live orchestration demo (`tests/demo_campaign_orchestrator.py`).
5. **Milestone 5 — AI Content Generation Agents (Done):** Centralized platform specifications (`app/agents/platform_config.py`), Pydantic content schemas (`BlogArticle`, `SocialMediaPost`), `BlogContentAgent`, `SocialMediaContentAgent`, sequential workflow integration (`app/agents/content_workflow.py`), unit tests (`tests/test_content_generation.py`), and live end-to-end demo (`tests/demo_content_generation.py`).
6. **Milestone 6 — SEO Agent & Content Review Agent (Done):** `SEOAgent` (`app/agents/seo_agent.py`), hybrid deterministic + Gemini `ContentReviewAgent` (`app/agents/content_review_agent.py`), bounded revision loop (`app/agents/improvement_workflow.py`), unit tests (`tests/test_seo_and_review.py`), and live demo (`tests/demo_seo_and_review.py`).
7. **Milestone 7 — LangGraph Workflow Orchestration (Done):** Typed `MarketingWorkflowState` (`app/graph/state.py`), modular graph nodes (`app/graph/nodes.py`), conditional routing & `SqliteSaver` checkpointing (`app/graph/workflow.py`), `interrupt()` human approval pause/resume, unit tests (`tests/test_langgraph_workflow.py`), and live demo (`tests/demo_langgraph_workflow.py`).
8. **Milestone 8 — MCP Integration & Publishing Tools (Done):** Official `mcp` Streamable HTTP server (`app/tools/mcp_publishing_server.py`), `MCPPublishingClient` (`app/tools/mcp_client.py`), WordPress REST & LinkedIn Posts API connectors plus clearly labeled simulated connectors (`app/services/connectors/`), post-approval LangGraph publishing node, and automated tests (`tests/test_mcp_publishing.py`).
9. **Milestone 9 — Content Scheduling & Analytics (Current):** Persistent scheduling & history models (`ScheduledPublishJob`, `PublishHistory`), `SchedulingService` with timezone validation & retry policy, `PublishingSchedulerEngine` (`APScheduler`), `AnalyticsMetric` & `AnalyticsService` with clearly labeled `SimulatedAnalyticsConnector`, and tests (`tests/test_scheduling_and_analytics.py`).
10. **Upcoming Milestones:** FastAPI endpoints, authentication/RBAC, and frontend dashboard UI.

---

## Local Setup & Verification

1. Activate the virtual environment (Windows PowerShell):
   ```powershell
   .\venv\Scripts\Activate.ps1
   ```
2. Create a local `.env` file from the template and populate your API key (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
3. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
4. Verify the Gemini API integration:
   ```powershell
   python tests/test_gemini_integration.py
   ```
5. Run unit tests and demonstrations:
   ```powershell
   python -m unittest discover -s tests -p "test_*.py" -v
   python tests/demo_brand_profile.py
   python tests/demo_campaign_orchestrator.py
   python tests/demo_content_generation.py
   python tests/demo_seo_and_review.py
   python tests/demo_langgraph_workflow.py
   ```

---

## MCP Publishing Architecture & Local Usage (Milestone 8)

### Server, Client, and LangGraph Responsibilities
- **MCP Publishing Server (`app/tools/mcp_publishing_server.py`):** Standalone `MCPServer` (Streamable HTTP transport, default `http://127.0.0.1:8001/mcp`) exposing:
  - `publish_blog` — Validates blog fields and delegates to `WordPressConnector` or `MockBlogPublisherConnector`.
  - `publish_social_post` — Validates social fields and delegates to `LinkedInConnector` or `MockSocialPublisherConnector`.
  - `get_publish_status` — Queries real post status or the local simulated publish registry.
- **MCP Client (`app/tools/mcp_client.py`):** `MCPPublishingClient` connects over `streamable_http_client`, discovers tools dynamically via `list_tools()`, and handles timeouts/connection errors cleanly. (Unit tests in `tests/test_langgraph_workflow.py` use a lightweight `FakeMCPPublishingClient`.)
- **LangGraph App (`app/graph/`):** `publishing_node` executes **only** after `human_approval` sets `approval_status == "approved"` and isolates partial platform failures (`publishing_status="partially_published"`).

### Connector Configuration & Environment Variables
Set in your local `.env` (never commit `.env`):
- `CONNECTOR_MODE=mock` (clearly labeled simulated publishing, `is_simulated=True`) or `real`
- `WORDPRESS_SITE_URL`, `WORDPRESS_USERNAME`, `WORDPRESS_APP_PASSWORD` (for `CONNECTOR_MODE=real`)
- `LINKEDIN_ACCESS_TOKEN`, `LINKEDIN_AUTHOR_URN`, `LINKEDIN_API_VERSION=202610` (for `CONNECTOR_MODE=real`)
- `MCP_SERVER_HOST=127.0.0.1`, `MCP_SERVER_PORT=8001`, `MCP_STREAMABLE_HTTP_PATH=/mcp`, `MCP_SERVER_URL=http://127.0.0.1:8001/mcp`

### Starting the MCP Server & Testing Locally (Windows PowerShell)
1. **Terminal 1 — Start the Streamable HTTP MCP server:**
   ```powershell
   .\venv\Scripts\Activate.ps1
   python -m app.tools.mcp_publishing_server
   ```
2. **Terminal 2 — Test dynamic tool discovery and mock publishing via Streamable HTTP:**
   ```powershell
   .\venv\Scripts\Activate.ps1
   python tests/demo_mcp_publishing.py
   ```
3. **Run the automated Streamable HTTP integration test (starts and stops its own local MCP server):**
   ```powershell
   python -m unittest tests.integration_mcp_streamable_http -v
   ```

---

## Content Scheduling & Analytics (Milestone 9)

### Scheduling Architecture & Lifecycle
- **Database Models (`app/database/models.py`):**
  - `ScheduledPublishJob`: Stores approved payloads, `scheduled_at_utc`, IANA `timezone_name`, `status` (`scheduled`, `publishing`, `published`, `simulated`, `failed`, `cancelled`), `max_retries`, `retry_count`, `next_retry_at_utc`, unique `idempotency_key`, and `apscheduler_job_id`.
  - `PublishHistory`: Append-only attempt trail per job and platform capturing scheduled vs. actual timestamps, `external_id`, `external_url`, `is_simulated`, `error_type`, and `error_message`.
  - `AnalyticsMetric`: Historical timestamped engagement snapshots (`likes`, `comments`, `shares`, `reach`, `impressions`, `engagement_rate`, `is_simulated`, `data_source`).
- **Scheduling Service (`app/services/scheduling_service.py`):** Enforces `approval_status == "approved"`, localizes times with `zoneinfo.ZoneInfo` (`tzdata`), supports independent per-platform jobs, rescheduling, cancellation, and aggregate `partially_published` summaries.
- **APScheduler Engine (`app/services/scheduler_engine.py`):** Uses `BackgroundScheduler` (`DateTrigger`), **never** starts on module import, reloads pending `"scheduled"` jobs from SQLite on `start()` without duplicating existing job IDs, and delegates execution to `MCPPublishingClient`.
- **Retry Strategy (`RetryPolicy`):** Exponential backoff (`base_delay_seconds * (backoff_factor ** (retry_attempt - 1))`) on transient failures (`429`, `5xx`, `TimeoutError`, `ConnectorAPIError`, `MCPClientError`); zero retries on permanent errors (`ValidationError`, `ConnectorAuthError`, `ConnectorConfigurationError`); checks `PublishHistory` and probes `get_publish_status()` for tentative IDs after uncertain timeouts to prevent duplicate posts.

### Analytics Calculations & Simulated Metrics
- **Engagement Rate Formula (`calculate_engagement_rate`):**
  - `((likes + comments + shares) / reach) * 100` (rounded to 2 decimals), falling back to `impressions` when `reach == 0`, or `0.0` when both are `0`.
- **Simulated vs. Real Analytics:** Because live platform analytics APIs are not connected yet, `SimulatedAnalyticsConnector` (`app/services/analytics_connectors.py`) generates clearly labeled simulated snapshots (`is_simulated=True`, `data_source="simulated_analytics"`). Campaign and platform summaries report `contains_simulated_data` and `all_simulated` explicitly.

### Starting/Stopping the Scheduler & Running Milestone 9 Tests (Windows PowerShell)
```python
from app.database import init_db
from app.services.scheduler_engine import PublishingSchedulerEngine
from app.services.scheduling_service import SchedulingService

init_db()
engine = PublishingSchedulerEngine(SchedulingService())
engine.start(reload_pending=True)   # Explicit start + reloads pending DB jobs
# ... application runs ...
engine.shutdown(wait=True)          # Clean shutdown
```

```powershell
python -m unittest tests.test_scheduling_and_analytics -v
```
