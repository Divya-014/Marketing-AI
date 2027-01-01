# Marketing AI – Social Media & Content Automation Platform

## Overview

**Marketing AI** is an AI-powered social media and content automation platform designed for marketing teams to connect social media accounts and blog CMS platforms, maintain consistent brand guidelines, generate and adapt content with AI, manage multi-stage approval workflows, schedule automated publishing, and track post performance.

> **Project Status:** **Milestone 7 (LangGraph Workflow Orchestration)** — End-to-end stateful orchestration (`app/graph/`) connects `CampaignOrchestratorAgent`, `BlogContentAgent`, `SocialMediaContentAgent`, `SEOAgent`, and `ContentReviewAgent` with conditional revision routing, SQLite checkpointing (`langgraph-checkpoint-sqlite`), and `interrupt()`/`Command(resume=...)` human-in-the-loop approval. MCP tooling, FastAPI endpoints, OAuth/CMS publishing, scheduling, and the frontend remain **planned** for upcoming milestones.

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

The following stack is used or planned across milestones (currently wired up: Python 3.10+, `python-dotenv`, `google-genai`, `SQLAlchemy`, `pydantic`, `langgraph`, and `langgraph-checkpoint-sqlite`):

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
├── requirements.txt     # Python dependencies (python-dotenv, google-genai, SQLAlchemy, pydantic, langgraph)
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
7. **Milestone 7 — LangGraph Workflow Orchestration (Current):** Typed `MarketingWorkflowState` (`app/graph/state.py`), modular graph nodes (`app/graph/nodes.py`), conditional routing & `SqliteSaver` checkpointing (`app/graph/workflow.py`), `interrupt()` human approval pause/resume, unit tests (`tests/test_langgraph_workflow.py`), and live demo (`tests/demo_langgraph_workflow.py`).
8. **Upcoming Milestones:** MCP tooling, FastAPI endpoints, OAuth/CMS connectors, scheduling, analytics, and frontend UI.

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
