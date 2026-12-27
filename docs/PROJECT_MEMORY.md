# NirovaAI Project Memory

Last updated: 2026-12-27
Status: Live production reference (secret-free)

This file records NirovaAI's live architecture, rejected hosting choices, verified AI models, required environment variable names, local workflow constraints, and governance rules so future developers and AI agents do not re-decide settled questions or introduce dead models.

For step-by-step DNS, EC2 bootstrap, Docker commands, and troubleshooting, see [AWS_CLOUDFLARE_DEPLOYMENT.md](../deploy/AWS_CLOUDFLARE_DEPLOYMENT.md). For the approved 7-agent audit phases and clinical sign-off checklist, see [AUDIT_ROADMAP.md](./AUDIT_ROADMAP.md).

## Live Architecture

NirovaAI runs on two same-site hosts under `nirovaai.app`:

- Frontend: `https://nirovaai.app` on Cloudflare Workers Static Assets (`frontend/dist`, configured in [wrangler.jsonc](../frontend/wrangler.jsonc)). Builds run automatically from GitHub `main`.
- Backend: `https://api.nirovaai.app` on AWS EC2 `t3.micro` (2 vCPU, 1 GiB RAM, `ap-south-1` Mumbai, Credit specification `Standard`, 20 GiB `gp3`, 2 GB swap file). Docker runs `mhshuvo20/nirova-backend:latest` bound to `127.0.0.1:8000` with `--workers 1` to stay within 1 GiB RAM.
- Reverse proxy and TLS: Caddy handles `:80` and `:443` with automatic Let's Encrypt HTTPS and WebSocket proxying (`/api/chat/ws`). Cloudflare DNS for `api` must stay DNS-only (grey cloud) so Caddy can renew certificates.
- Database and cache: MongoDB Atlas (`MONGODB_URI`, `MONGODB_DB_NAME`) for persistence and Upstash Redis (`UPSTASH_REDIS_URL`, `UPSTASH_REDIS_TOKEN`) for caching/rate limiting, with in-memory fallback when Redis is unavailable.
- Cookies and auth: Because `nirovaai.app` and `api.nirovaai.app` share the root site, `HttpOnly` cookies with `COOKIE_SECURE=true` and `COOKIE_SAMESITE=lax` work across REST and WebSocket requests.

## Rejected Hosting Options

Do not propose or migrate back to these providers without new funding or quota changes:

| Option | Reason rejected |
|---|---|
| Render (free tier) | Sleeps after 15 minutes of inactivity and caps RAM at 512 MB, too tight for FastAPI plus ML dependencies. |
| InfinityFree | No Python or Docker runtime support. |
| Hugging Face Spaces (Docker) | Docker Spaces require a paid PRO plan. |
| Oracle Cloud | Account signup was blocked. |
| Azure for Students | Student credits were exhausted (legacy Bicep templates still sit in `infrastructure/`). |

## Verified Live AI and Email Stack

Check this section before changing model IDs in prompts, routers, or configs.

| Role | Provider | Active identifier / config |
|---|---|---|
| Primary LLM | Groq | `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` |
| Fallback LLM and vision | Google Gemini | `gemini-2.5-flash`, `gemini-2.5-flash-lite` (`models/...` prefix in `vision.py`) |
| Optional LLM fallback | Hugging Face | `HF_MODEL` defaults to `Qwen/Qwen2.5-32B-Instruct` (`llm_router.py` also lists `Qwen/Qwen2.5-72B-Instruct`); currently needs key rotation or blanking |
| Embeddings (RAG) | Jina AI | `jina-embeddings-v3`, 512 dimensions, Bangla and English, zero local RAM (`PRELOAD_EMBEDDER=false`) |
| Transactional email | Gmail SMTP | `nirovaai.support@gmail.com` via `smtp.gmail.com:587` with TLS |

Note on routing defaults: `backend/app/core/config.py` defaults `LLM_ROUTING_MODE` to `auto`; the production deployment guide sets `LLM_ROUTING_MODE=cloud_first` and `CHAT_ORCHESTRATION_MODE=langgraph`.

Retired or dead model names (do not reintroduce):

- `llama-3.3-70b-versatile`
- `gemini-2.0-flash`
- `gemini-1.5-flash`

## Environment Variable Names

Names only. Never commit or paste real values, tokens, passwords, or `.pem` contents into repository docs, issues, or chat logs. Backend values live only in EC2 `~/nirova/.env`; public frontend build config lives in Cloudflare Workers Build Variables; CI/CD secrets live in GitHub Actions Secrets.

| Group | Variable names |
|---|---|
| Core app and CORS | `APP_NAME`, `DEBUG`, `FRONTEND_URL`, `ALLOWED_ORIGINS`, `CORS_ORIGIN_REGEX`, `VITE_API_URL` (Cloudflare build-time only; never put secrets in `VITE_*`) |
| Database and cache | `MONGODB_URI`, `MONGODB_DB_NAME`, `MONGO_INSECURE_TLS`, `UPSTASH_REDIS_URL`, `UPSTASH_REDIS_TOKEN`, `REDIS_URL` |
| Auth, cookies, reset | `SECRET_KEY`, `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `AUTH_COOKIE_NAME`, `COOKIE_SECURE`, `COOKIE_SAMESITE`, `PASSWORD_RESET_EXPIRE_MINUTES`, `PASSWORD_RESET_PATH`, `ENABLE_RESET_TOKEN_PREVIEW`, `ALLOW_PASSWORD_RESET_KBA_FALLBACK`, `FORGOT_PASSWORD_EMAIL_LIMIT_PER_HOUR`, `FORGOT_PASSWORD_IP_LIMIT_PER_HOUR`, `RESET_PASSWORD_IP_LIMIT_PER_HOUR`, `RESET_PASSWORD_TOKEN_LIMIT_PER_HOUR` |
| Admin panel | `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_COOKIE_NAME`, `ADMIN_TOKEN_EXPIRE_MINUTES`, `ADMIN_LOGIN_LIMIT_PER_HOUR`, `ADMIN_EMAILS` |
| AI, RAG, orchestration | `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `HF_API_KEY`, `HF_MODEL`, `HF_TIMEOUT_SECONDS`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT_SECONDS`, `LLM_ROUTING_MODE`, `LLM_PROVIDER_COOLDOWN_SECONDS`, `RAG_TOP_K`, `RAG_CANDIDATE_LIMIT`, `RAG_KB_MAX_CHARS`, `CHAT_ORCHESTRATION_MODE`, `PRELOAD_EMBEDDER`, `JINA_API_KEY`, `JINA_EMBED_MODEL`, `JINA_EMBED_DIMENSIONS` |
| SMTP email | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS` |
| Optional file storage | `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` |
| GitHub Actions secrets | `DOCKERHUB_TOKEN`, `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`, optional `VITE_API_URL`, optional `DEPLOY_WEBHOOK_URL` |

## Open External Setup Items

These require action in external dashboards or EC2 `~/nirova/.env`, not application code edits:

- [ ] Confirm `JINA_API_KEY` is provisioned and set in EC2 `~/nirova/.env` so Jina v3 embeddings run instead of lexical-only fallback.
- [ ] Rotate or blank out the expired `HF_API_KEY` in EC2 `~/nirova/.env` so fallback requests stop hitting invalid credentials.
- [ ] Verify Upstash Redis connectivity, credentials, and free-tier command usage.
- [ ] Confirm an AWS Billing budget alert is active for the $100 / 184-day Free Plan credit window.

## Solo-Founder Local Constraints

The founder's local Windows PC does not have local Python, Node/npm, Docker, or `gh` CLI installed.

- Do not assume local `pytest`, `npm run build`, `docker build`, or `gh` commands can run on the PC.
- Frontend builds execute on Cloudflare Workers CI on push to `main`.
- Backend Docker image builds and pushes execute in GitHub Actions ([deploy.yml](../.github/workflows/deploy.yml)).
- Server maintenance uses AWS EC2 Instance Connect (browser terminal) when SSH secrets are not configured.

## CEO Governance Rule

All engineering, security, clinical, and documentation work follows this gate:

1. Read-only audit
2. Proposal
3. CEO approval
4. Implement approved slice
5. Verify
6. CEO push approval

Do not skip approval steps, do not push directly to `main` without explicit CEO sign-off, and keep changes small and reversible.

## Known Documentation Drift

Flagged during the 2026-12-27 audit (cleanup scheduled in Phase 3 of [AUDIT_ROADMAP.md](./AUDIT_ROADMAP.md)):

- `README.md` still shows Azure Container Apps badges and outdated stack references instead of Cloudflare Workers and AWS EC2.
- `.env.example` carries a Hostinger VPS header and omits 25 keys present in `backend/app/core/config.py` (including `UPSTASH_REDIS_*`, `JINA_*`, and `ADMIN_*`).
- `deploy/AWS_CLOUDFLARE_DEPLOYMENT.md` does not yet list `JINA_*`, `ADMIN_*`, or the live Gmail SMTP configuration.
- `deploy/FREE_HOSTING.md`, `deploy/hostinger-setup.sh`, `deploy/nginx-hostinger.conf`, and `infrastructure/*.bicep` describe superseded hosting paths.
