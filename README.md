# NirovaAI — নিরোভা 🇧🇩

<div align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=0:0D1117,50:1F6FEB,100:58A6FF&height=130&section=header&text=NirovaAI&fontSize=38&fontColor=ffffff&fontAlignY=65&animation=fadeIn" width="100%" alt="NirovaAI header banner"/>
  <h3>Early disease risk screening and bilingual medical guidance for Bangladesh</h3>
  <p>Web platform in Bangla and English for symptom triage, dengue risk screening, lab and skin image analysis, and RAG-grounded health chat.</p>
</div>

<div align="center">
  <a href="https://nirovaai.app"><img src="https://img.shields.io/badge/Live%20App-nirovaai.app-1f6feb?style=for-the-badge" alt="Live App"/></a>
  <img src="https://img.shields.io/badge/Frontend-Cloudflare%20Workers-f38020?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare Workers"/>
  <img src="https://img.shields.io/badge/Backend-AWS%20EC2%20%7C%20FastAPI-232f3e?style=flat-square&logo=amazonaws&logoColor=white" alt="AWS EC2 and FastAPI"/>
  <a href="https://github.com/MH-SHUVO20/Nirova-Ai/actions/workflows/ci.yml"><img src="https://github.com/MH-SHUVO20/Nirova-Ai/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
  <a href="https://github.com/MH-SHUVO20/Nirova-Ai/actions/workflows/deploy.yml"><img src="https://github.com/MH-SHUVO20/Nirova-Ai/actions/workflows/deploy.yml/badge.svg" alt="Deploy"/></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License"/></a>
</div>

---

## Project Links and Documentation

- **Live Frontend:** [https://nirovaai.app](https://nirovaai.app) (Cloudflare Workers Static Assets)
- **Production API:** [https://api.nirovaai.app](https://api.nirovaai.app) (`/health` liveness, `/ready` readiness)
- **GitHub Repository:** [github.com/MH-SHUVO20/Nirova-Ai](https://github.com/MH-SHUVO20/Nirova-Ai)
- **Project Memory:** [docs/PROJECT_MEMORY.md](docs/PROJECT_MEMORY.md) (live architecture, verified AI stack, env var names, governance)
- **Audit Roadmap:** [docs/AUDIT_ROADMAP.md](docs/AUDIT_ROADMAP.md) (verified findings and phased remediation checklist)
- **Deployment Guide:** [deploy/AWS_CLOUDFLARE_DEPLOYMENT.md](deploy/AWS_CLOUDFLARE_DEPLOYMENT.md) (EC2, Caddy, DNS, and Cloudflare Workers runbook)
- **Academic Docs:** [Project Proposal](https://docs.google.com/document/d/1lHR8M3vpf8BGUelYZNe87DpABMs_j7W8iWiebr5IxOw/edit?usp=sharing) | [Final Report](https://docs.google.com/document/d/18EAp14PDXJyHnaqIcLgNo2S9NDRckopE_1rZGbjKJU0/edit?usp=sharing)

> **Medical notice:** NirovaAI provides informational support only. It does not diagnose disease, prescribe medication, or replace a licensed doctor. In a medical emergency in Bangladesh, call **999** (Emergency) or **16263** (Shastho Batayon).

---

## Features

| Feature | What it does |
|---|---|
| Authentication and password reset | Registration, login, logout, and email OTP password reset using `HttpOnly` JWT cookies |
| Symptom checker | Disease classification across 41 diseases and 131 symptoms, with user-managed excluded-disease filtering |
| Dengue risk predictor | Separate 9-feature classifier trained on Bangladesh hospital dengue data |
| Bilingual health chat | REST and WebSocket (`/api/chat/ws`) Q&A in Bangla and English, orchestrated with LangGraph and grounded via RAG |
| Vision analysis | Gemini Vision upload analysis for skin photos, lab reports, and prescriptions (JPEG, PNG, WebP, and PDF for docs) |
| Health timeline and alerts | History charts, active disease alerts with resolve tracking, and monthly summaries |
| Language utilities | Language detection, user preference storage, medical term lookup, and translation endpoints |
| Admin console | Protected panel for user management, LLM/chat/audit logs, provider health checks, and RAG knowledge uploads |
| Caching and rate limiting | SlowAPI rate limits and Redis caching with automatic in-memory fallback when Redis is unavailable |

---

## Production Architecture

NirovaAI runs on two same-site hosts under `nirovaai.app` so `HttpOnly` session cookies (`COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`) work across REST and WebSocket requests:

```text
Browser
  ├── https://nirovaai.app      -> Cloudflare Workers Static Assets (frontend/dist)
  └── https://api.nirovaai.app  -> Cloudflare DNS-only (grey cloud)
                                     └── AWS EC2 t3.micro (ap-south-1, 1 GiB RAM, 2 GB swap)
                                           └── Caddy (:80/:443, automatic TLS + WebSocket proxy)
                                                 └── Docker (mhshuvo20/nirova-backend:<sha>)
                                                       FastAPI on 127.0.0.1:8000 (--workers 1)
                                                         ├── MongoDB Atlas (persistence)
                                                         ├── Upstash Redis (cache/rate limits)
                                                         ├── Groq / Gemini / Hugging Face (LLMs & Vision)
                                                         ├── Jina AI (512-dim RAG embeddings)
                                                         └── Gmail SMTP (password reset emails)
```

Legacy Azure Container Apps / Bicep templates remain in `infrastructure/` for reference only and are not used in production.

### Application and Infrastructure Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite 5, Tailwind CSS 3, Cloudflare Workers Static Assets (`frontend/wrangler.jsonc`) |
| Backend | FastAPI 0.111, Uvicorn 0.29, Python 3.11, Pydantic 2, SlowAPI |
| Database and cache | MongoDB Atlas (Motor 3.4 / PyMongo 4.7), Upstash Redis (in-memory fallback) |
| Containerization | Multi-stage Docker (`node:20-alpine` frontend build + `python:3.11-slim` runtime, non-root `appuser`, `--workers 1`) |
| Reverse proxy and TLS | Caddy on AWS EC2 `t3.micro` with automatic Let's Encrypt HTTPS and WebSocket proxying |
| CI/CD and scanning | GitHub Actions, Docker Hub (`mhshuvo20/nirova-backend`), Ruff, pytest, Trivy, Gitleaks |

### Live AI and ML Stack

| Role | Provider / Library | Active Model or Configuration |
|---|---|---|
| Primary LLM | Groq | `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` |
| Fallback LLM and Vision | Google Gemini | `gemini-2.5-flash`, `gemini-2.5-flash-lite` |
| Optional LLM fallback | Hugging Face | `HF_MODEL` (defaults to `Qwen/Qwen2.5-32B-Instruct`) |
| RAG embeddings | Jina AI | `jina-embeddings-v3`, 512 dimensions, Bangla and English (`PRELOAD_EMBEDDER=false` keeps local RAM free) |
| Chat orchestration | LangGraph | `langgraph==0.2.39` (`CHAT_ORCHESTRATION_MODE=langgraph`) |
| Classical ML | XGBoost / scikit-learn | `xgboost==2.0.3`, `scikit-learn==1.5.0` (41-disease classifier + 9-feature dengue model) |
| Transactional email | Gmail SMTP | `smtp.gmail.com:587` with TLS |

`sentence-transformers` is excluded from `backend/requirements.txt` to avoid multi-gigabyte PyTorch bloat on the 1 GiB RAM server.

---

## Project Structure

```text
Nirova-Ai/
├── .github/workflows/
│   ├── ci.yml                  # Backend lint/tests, frontend build, Docker build check
│   ├── deploy.yml              # Docker Hub push + SSH deploy to AWS EC2 + /ready check
│   ├── rollback.yml            # Manual rollback to :previous or a specific SHA tag
│   └── security.yml            # pip-audit, npm audit, Trivy scan, Gitleaks
├── backend/
│   ├── Dockerfile              # Python 3.11 backend image (used by docker-compose)
│   ├── requirements.txt        # FastAPI, ML, LangGraph, Redis, LLM SDK dependencies
│   ├── tests/
│   │   └── test_smoke_health.py
│   └── app/
│       ├── main.py             # FastAPI app, middleware, /health, /ready, router mounts
│       ├── api/
│       │   ├── admin.py        # Admin panel endpoints (/api/admin/*)
│       │   ├── analytics.py    # Health metrics and risk scoring (/api/analytics/*)
│       │   ├── auth.py         # Auth and OTP password reset (/api/auth/*)
│       │   ├── chat.py         # RAG chat and WebSocket (/api/chat/*)
│       │   ├── health.py       # Timeline, alerts, summaries (/api/health/*)
│       │   ├── language.py     # Detection and translation (/api/language/*)
│       │   ├── symptoms.py     # Disease and dengue prediction (/api/symptoms/*)
│       │   └── vision.py       # Skin, lab report, prescription (/api/vision/*)
│       ├── core/
│       │   ├── analytics.py
│       │   ├── auth.py
│       │   ├── config.py
│       │   ├── database.py
│       │   ├── errors.py
│       │   ├── language_detector.py
│       │   ├── monitoring.py
│       │   ├── rate_limit.py   # SlowAPI limiter configuration
│       │   ├── redis_client.py # Redis connection with fallback
│       │   └── translations.py
│       ├── ai/
│       │   ├── agents/         # langgraph_orchestrator.py
│       │   ├── ml/             # disease_model.py, dengue_model.py
│       │   ├── rag/            # embedder.py (Jina v3), retriever.py
│       │   ├── vision/         # skin_model.py
│       │   ├── llm_router.py
│       │   └── llm_verifier.py
│       ├── models/             # Serialized ML models and feature schemas
│       └── tasks/              # health_timeline.py
├── frontend/
│   ├── Dockerfile              # Multi-stage node:20-alpine -> Nginx image
│   ├── wrangler.jsonc          # Cloudflare Workers Static Assets config
│   ├── package.json
│   ├── vite.config.js
│   └── src/
│       ├── components/         # Layout, ErrorBoundary, EmergencyHospitals, GlobalChatWidget, LanguageSelector
│       ├── context/            # AuthContext, LanguageContext, ThemeContext
│       ├── pages/              # Landing, Auth, Dashboard, Symptoms, Dengue, Chat, Skin, LabReport, Prescription, Timeline, Admin
│       └── utils/              # api.js, location.js
├── deploy/
│   ├── AWS_CLOUDFLARE_DEPLOYMENT.md
│   └── ...                     # Earlier VPS / Cloud Run guides and configs
├── docs/
│   ├── PROJECT_MEMORY.md       # Canonical production and env var reference
│   └── AUDIT_ROADMAP.md        # Approved phased audit roadmap
├── infrastructure/             # Legacy Azure Bicep templates (inactive)
├── scripts/
│   ├── ingest_rag.py           # One-time RAG PDF ingestion script
│   └── smoke_apis.ps1          # API smoke check script
├── Dockerfile                  # Production combined image (node:20-alpine + python:3.11-slim)
├── docker-compose.yml          # Local full-stack Compose setup
└── .env.example                # Environment variable template (never commit .env)
```

---

## Local Setup

### 1. Clone the repository

```bash
git clone https://github.com/MH-SHUVO20/Nirova-Ai.git
cd Nirova-Ai
```

### 2. Create a local environment file

```bash
cp .env.example .env
```

Fill in the required variables in `.env` (never commit `.env` or paste real keys into issues or docs). `docker-compose.yml` requires `MONGO_INITDB_ROOT_PASSWORD` and `REDIS_PASSWORD` to be set. For production (`DEBUG=false`), `SECRET_KEY` must be a strong random value (at least 16 characters; 32+ recommended). See [docs/PROJECT_MEMORY.md](docs/PROJECT_MEMORY.md) for the complete list of environment variable names.

### 3. Start the stack with Docker Compose

```bash
docker compose up --build
```

| Service | URL | Notes |
|---|---|---|
| Frontend (Nginx container) | `http://localhost` | Vite dev server runs at `http://localhost:5173` via `npm run dev` inside `frontend/` |
| Backend API | `http://localhost:8000` | Single Uvicorn worker (`--workers 1`) |
| Swagger UI | `http://localhost:8000/docs` | Enabled only when `DEBUG=true` |
| MongoDB | `localhost:27017` | Bound to `127.0.0.1` |
| Redis | `localhost:6379` | Bound to `127.0.0.1` |

### 4. Ingest RAG knowledge documents (optional, one-time)

Place verified medical PDFs (for example, WHO, DGHS, or IEDCR guidelines) in `data/`, then run:

```bash
python scripts/ingest_rag.py
```

### 5. Run API smoke checks

```powershell
pwsh ./scripts/smoke_apis.ps1
```

---

## API Reference

All application routers are mounted under `/api`. Liveness (`/health`) and readiness (`/ready`) endpoints live at the root. Interactive Swagger UI (`/docs`) and ReDoc (`/redoc`) are disabled in production (`DEBUG=false`) and are not exposed on `https://nirovaai.app` or `https://api.nirovaai.app`.

Authenticated routes accept the `HttpOnly` JWT session cookie set by `/api/auth/login` (or `/api/admin/login` for admin endpoints).

### Status

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | No | Liveness check (`status`, `mode`, `mongo_connected`) |
| GET | `/ready` | No | Readiness check (`200` when MongoDB is connected, `503` otherwise) |

### Auth (`/api/auth`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/auth/health` | No | Auth subsystem status |
| POST | `/api/auth/register` | No | Register a new user account |
| POST | `/api/auth/login` | No | Sign in and set session cookie |
| POST | `/api/auth/logout` | No | Clear session cookie |
| GET | `/api/auth/me` | User | Get current user profile |
| POST | `/api/auth/forgot-password` | No | Request a password reset OTP email |
| POST | `/api/auth/verify-reset-code` | No | Verify the password reset code |
| POST | `/api/auth/reset-password` | No | Set a new password using the verified code |

### Symptoms (`/api/symptoms`)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/symptoms/log` | User | Log symptoms and store prediction |
| POST | `/api/symptoms/predict` | User | Run 41-disease symptom classifier |
| POST | `/api/symptoms/predict-dengue` | User | Run 9-feature dengue risk classifier |
| GET | `/api/symptoms/history` | User | Symptom log history (`?limit=30`) |
| GET | `/api/symptoms/latest` | User | Most recent symptom entry |
| GET | `/api/symptoms/timeline` | User | Symptom history formatted for timeline views |
| GET | `/api/symptoms/excluded-diseases` | User | List user-excluded diseases |
| POST | `/api/symptoms/excluded-diseases` | User | Add a disease to the exclusion list |
| DELETE | `/api/symptoms/excluded-diseases/{disease}` | User | Remove a disease from the exclusion list |

### Chat (`/api/chat`)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/chat/ask` | User | RAG-grounded bilingual chat response |
| GET | `/api/chat/history` | User | Recent chat history (`?limit=10&agent_mode=chat`) |
| GET | `/api/chat/context-preview` | User | Preview assembled patient context (`?agent_mode=general`) |
| POST | `/api/chat/clear-session` | User | Clear active chat session |
| POST | `/api/chat/clear-context` | User | Clear stored chat context |
| POST | `/api/chat/logout-cleanup` | User | Clean up session state on logout |
| WS | `/api/chat/ws` | User | Streaming WebSocket chat endpoint |

### Health Timeline (`/api/health`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/health/timeline` | User | Health history for charts (`?days=30`) |
| GET | `/api/health/alerts` | User | List active disease alerts |
| PATCH | `/api/health/alerts/{alert_id}/resolve` | User | Mark an alert as resolved |
| GET | `/api/health/summary` | User | Generate monthly health summary |

### Vision (`/api/vision`)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/vision/skin` | User | Multipart upload (`file`) for skin photo analysis |
| POST | `/api/vision/lab-report` | User | Multipart upload (`file`) for lab report OCR and explanation |
| POST | `/api/vision/prescription` | User | Multipart upload (`file`) for prescription extraction and safety notes |

### Language (`/api/language`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/language/supported` | No | List supported languages |
| POST | `/api/language/detect` | No | Detect language of input text |
| GET | `/api/language/preference` | User | Get saved user language preference |
| POST | `/api/language/preference` | User | Update user language preference |
| POST | `/api/language/translate` | No | Translate text to a target language |
| POST | `/api/language/translate/medical-term` | No | Translate a medical term |
| POST | `/api/language/health-guidance` | No | Retrieve localized health guidance |
| GET | `/api/language/medical-terms` | No | List medical term mappings |
| GET | `/api/language/health-check` | No | Language module health check |

### Analytics (`/api/analytics`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/analytics/health-metrics` | User | Aggregated user health metrics |
| GET | `/api/analytics/health-score` | User | Calculated health score |
| GET | `/api/analytics/risk-assessment` | User | Risk assessment summary |
| GET | `/api/analytics/trend-analysis` | User | Symptom and risk trends |
| GET | `/api/analytics/personalized-insights` | User | Insights from recorded history |
| GET | `/api/analytics/dashboard` | User | Combined dashboard analytics payload |
| GET | `/api/analytics/health-check` | No | Analytics module health check |

### Admin (`/api/admin`)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/admin/login` | No | Admin sign-in (separate admin cookie) |
| POST | `/api/admin/logout` | No | Clear admin session cookie |
| GET | `/api/admin/me` | Admin | Current admin identity |
| GET | `/api/admin/overview` | Admin | Platform counts and provider overview |
| GET | `/api/admin/users` | Admin | Search and paginate users (`q`, `status`, `limit`, `skip`) |
| GET | `/api/admin/users/{user_id}` | Admin | User detail view |
| PATCH | `/api/admin/users/{user_id}/status` | Admin | Enable or disable a user (`is_disabled`) |
| DELETE | `/api/admin/users/{user_id}` | Admin | Delete a user account |
| GET | `/api/admin/llm-logs` | Admin | Filter LLM call logs (`provider`, `status`, `limit`) |
| DELETE | `/api/admin/llm-logs` | Admin | Clear LLM logs |
| POST | `/api/admin/providers/reset` | Admin | Reset provider cooldown timers |
| POST | `/api/admin/providers/test` | Admin | Run live connectivity tests against configured providers |
| GET | `/api/admin/chat-logs` | Admin | Search chat sessions (`q`, `agent_mode`, `limit`) |
| DELETE | `/api/admin/chat-logs/{session_id}` | Admin | Delete a chat session log |
| GET | `/api/admin/audit-logs` | Admin | Retrieve admin audit log entries (`limit`) |
| GET | `/api/admin/knowledge` | Admin | List indexed RAG knowledge sources |
| POST | `/api/admin/knowledge/upload` | Admin | Upload a document (`file`, `source`, `category`) |
| POST | `/api/admin/knowledge/text` | Admin | Add raw knowledge text |
| DELETE | `/api/admin/knowledge` | Admin | Delete indexed entries by `?source=` |

---

## Deployment, CI/CD, and Rollback

- **Frontend deploys** run automatically on Cloudflare Workers when changes land on `main` (configured in [frontend/wrangler.jsonc](frontend/wrangler.jsonc)). Only the public build variable `VITE_API_URL` is set in Cloudflare Build Variables; never store secrets in `VITE_*` variables.
- **Backend deploys** run via GitHub Actions to Docker Hub (`mhshuvo20/nirova-backend`) and AWS EC2 over SSH. Runtime secrets live exclusively in EC2 `~/nirova/.env` and GitHub Actions Secrets (`DOCKERHUB_TOKEN`, `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`, optional `VITE_API_URL`).

| Workflow | Trigger | Behavior |
|---|---|---|
| [.github/workflows/ci.yml](.github/workflows/ci.yml) | Push/PR to `main` and `develop` | Runs Ruff lint, FastAPI import check, pytest (skips only if 0 tests collected), `npm ci` + `npm run build` with `VITE_API_URL=https://api.nirovaai.app`, and Docker build validation (no push) |
| [.github/workflows/deploy.yml](.github/workflows/deploy.yml) | After `NirovaAI CI` succeeds on `main`, or manual dispatch | Builds and pushes `mhshuvo20/nirova-backend:<sha>` (plus `:latest`, short SHA, timestamp), tags the running EC2 image as `:previous`, restarts `nirovaai-backend` with `--workers 1` on `127.0.0.1:8000`, polls `/ready` for up to 60s, verifies `https://api.nirovaai.app/ready`, and prunes only dangling layers |
| [.github/workflows/security.yml](.github/workflows/security.yml) | Push/PR to `main`, Monday 06:00 UTC schedule, manual | Runs `pip-audit`, `npm audit --production`, Trivy container scan (report-only), and Gitleaks secret scanning |
| [.github/workflows/rollback.yml](.github/workflows/rollback.yml) | Manual `workflow_dispatch` (`image_tag`, default `previous`) | Restores the local `:previous` image or pulls a specified Docker Hub SHA tag on EC2, restarts with `--workers 1`, and verifies local and public `/health` |

Step-by-step setup, DNS rules, Caddy config, and troubleshooting are documented in [deploy/AWS_CLOUDFLARE_DEPLOYMENT.md](deploy/AWS_CLOUDFLARE_DEPLOYMENT.md). Architectural decisions, rejected hosting options, and known audit work live in [docs/PROJECT_MEMORY.md](docs/PROJECT_MEMORY.md) and [docs/AUDIT_ROADMAP.md](docs/AUDIT_ROADMAP.md).

---

## Medical Safety Disclaimer

> **English:** NirovaAI is for informational support only. It is not a medical diagnosis, prescription, or substitute for a licensed physician. Do not delay urgent care based on app output. In Bangladesh, call **999** for emergencies or **16263** (Shastho Batayon) for health advice, or visit the nearest hospital.
>
> **বাংলা:** নিরোভা এআই শুধুমাত্র তথ্যগত সহায়তা দেয়। এটি রোগ নির্ণয়, প্রেসক্রিপশন বা নিবন্ধিত চিকিৎসকের পরামর্শের বিকল্প নয়। জরুরি অবস্থায় দেরি না করে **৯৯৯** (জরুরি সেবা) অথবা **১৬২৬৩** (স্বাস্থ্য বাতায়ন) নম্বরে কল করুন, কিংবা নিকটস্থ হাসপাতালে যান।

---

## License and Author

Licensed under the MIT License. See [LICENSE](LICENSE) for details.

**Md. Mehedi Hasan Shuvo** ([GitHub: @MH-SHUVO20](https://github.com/MH-SHUVO20))

For bug reports or questions, open an issue in [MH-SHUVO20/Nirova-Ai](https://github.com/MH-SHUVO20/Nirova-Ai/issues).
