# NirovaAI — Production Deployment Guide (Cloudflare Workers + AWS EC2)

This guide documents the live, always-on free-tier deployment for **NirovaAI** using:

- **Frontend:** Cloudflare Workers (Static Assets) at `https://nirovaai.app`
- **Backend:** AWS EC2 (`t3.micro`, Mumbai `ap-south-1`) running Docker + Caddy HTTPS at `https://api.nirovaai.app`
- **Database / Cache / AI:** MongoDB Atlas + Upstash Redis + Groq / Gemini / Hugging Face
- **CI/CD:** GitHub Actions (Docker Hub) + Cloudflare auto-builds (**no Docker or Node needed on your PC**)

---

## Architecture Overview

```text
Browser
 ├── https://nirovaai.app       ──► Cloudflare Workers Static Assets (frontend/dist)
 │                                   Built automatically from GitHub `main`
 │
 └── https://api.nirovaai.app   ──► AWS EC2 (3.109.108.105, ap-south-1)
                                     ├── Caddy (:80 / :443, auto Let's Encrypt HTTPS + WebSockets)
                                     └── Docker: mhshuvo20/nirova-backend:latest (127.0.0.1:8000, --workers 1)
                                           ├── MongoDB Atlas (MONGODB_URI)
                                           ├── Upstash Redis (UPSTASH_REDIS_URL / TOKEN)
                                           └── Groq / Gemini / Hugging Face APIs
```

Why this works cleanly:
- `nirovaai.app` and `api.nirovaai.app` are **same-site** (both under `nirovaai.app`), so `HttpOnly` auth cookies with `COOKIE_SECURE=true` and `COOKIE_SAMESITE=lax` work in Chrome, Safari, Firefox, and Brave — including WebSocket `/api/chat/ws`.
- Always-on 24/7 with no 15-minute sleep and no cold starts.

---

## Where API Keys & Secrets Live (Important!)

**Never commit `.env`, API keys, or `.pem` files to GitHub.**

| Secret / Variable | Where it lives | Notes |
|---|---|---|
| `MONGODB_URI`, `MONGODB_DB_NAME` | **EC2 only:** `~/nirova/.env` | Allow `0.0.0.0/0` in MongoDB Atlas → Network Access |
| `SECRET_KEY` | **EC2 only:** `~/nirova/.env` | 32+ random characters (never change unless you want all users logged out) |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `HF_API_KEY` | **EC2 only:** `~/nirova/.env` | Backend calls AI providers — never expose these in frontend |
| `UPSTASH_REDIS_URL`, `UPSTASH_REDIS_TOKEN` | **EC2 only:** `~/nirova/.env` | Optional; falls back cleanly if unavailable |
| `CLOUDINARY_*`, `SMTP_*`, `OPENAI_API_KEY` | **EC2 only:** `~/nirova/.env` | Optional |
| `VITE_API_URL` | **Cloudflare → Worker → Settings → Builds → Variables and secrets** | Public URL only: `https://api.nirovaai.app` (NOT a secret) |
| `DOCKERHUB_TOKEN` | **GitHub → Repo Settings → Secrets and variables → Actions** | Used by `.github/workflows/deploy.yml` to push Docker image |
| `nirovaai-key.pem` | **Your PC only** (e.g. Downloads) | SSH access to EC2 — never upload or share |

> **Security rule:** Anything starting with `VITE_` is baked into public browser JavaScript. Only ever put `VITE_API_URL=https://api.nirovaai.app` in Cloudflare — **never** put API keys or DB URIs there.

---

## DNS Setup (Cloudflare Free Plan)

Registrar (**Name.com**) nameservers point to Cloudflare:
- `clark.ns.cloudflare.com`
- `elisa.ns.cloudflare.com`

Records inside Cloudflare (`nirovaai.app` → **DNS → Records**):

| Type | Name | Target / Value | Proxy status | Purpose |
|---|---|---|---|---|
| Worker Custom Domain | `nirovaai.app` | Worker `nirovaai` | Managed by Cloudflare | React SPA + free HTTPS |
| `A` | `api` | `3.109.108.105` | **DNS only** (grey cloud) | EC2 backend + Caddy Let's Encrypt HTTPS + WebSockets |

> **Note:** Keep `api` set to **DNS only** (grey cloud) so Caddy can issue and renew Let's Encrypt certificates cleanly. If you ever stop and start EC2 (not reboot), the Public IP changes unless you attach an **Elastic IP** — update the `A` record if the IP changes.

---

## Frontend Setup (Cloudflare Workers)

Config file: [`frontend/wrangler.jsonc`](../frontend/wrangler.jsonc)

Cloudflare Worker (`nirovaai`) → **Settings → Builds**:
- **Repository:** `MH-SHUVO20/Nirova-Ai` (branch `main`)
- **Build command:** `npm run build`
- **Deploy command:** `npx wrangler deploy`
- **Root directory:** `frontend`
- **Builds → Variables and secrets:**
  - `VITE_API_URL` = `https://api.nirovaai.app`

> Put `VITE_API_URL` under **Builds → Variables and secrets** (build-time), **not** Runtime variables.

---

## Backend Setup (AWS EC2)

Instance details:
- **Region:** `ap-south-1` (Mumbai)
- **Instance type:** `t3.micro` (2 vCPU, 1 GiB RAM, `x86_64`, **Credit specification: Standard**)
- **OS:** Ubuntu Server 26.04 LTS (`amd64`)
- **Storage:** 20 GiB `gp3`
- **Firewall (Security Group):** TCP `22` (SSH), `80` (HTTP), `443` (HTTPS)
- **Container image:** `mhshuvo20/nirova-backend:latest` (public `amd64` image built by GitHub Actions)

### Initial Server Setup (one-time)

```bash
set -e
# 1) 2 GB swap file (prevents OOM on 1 GB RAM)
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee -a /etc/sysctl.conf && sudo sysctl -p

# 2) Install Docker & Caddy
sudo apt-get update
sudo apt-get install -y docker.io caddy
sudo systemctl enable --now docker caddy

# 3) Configure Caddy (automatic HTTPS + WebSockets)
sudo tee /etc/caddy/Caddyfile > /dev/null <<'EOF'
api.nirovaai.app {
    reverse_proxy 127.0.0.1:8000
}
EOF
sudo systemctl reload caddy

# 4) Pull backend image
mkdir -p ~/nirova
sudo docker pull mhshuvo20/nirova-backend:latest
```

### Environment File on EC2 (`~/nirova/.env`)

Create/edit with `nano ~/nirova/.env` (paste values from your local `.env`, ensuring these production settings):

```env
APP_NAME=NirovaAI
DEBUG=false
MONGO_INSECURE_TLS=false
FRONTEND_URL=https://nirovaai.app
ALLOWED_ORIGINS=https://nirovaai.app,https://www.nirovaai.app
COOKIE_SECURE=true
COOKIE_SAMESITE=lax
PRELOAD_EMBEDDER=false
LLM_ROUTING_MODE=cloud_first
CHAT_ORCHESTRATION_MODE=langgraph

MONGODB_URI=<your_atlas_uri>
MONGODB_DB_NAME=nirovaai
SECRET_KEY=<your_32+_char_secret>
GROQ_API_KEY=<your_groq_key>
GEMINI_API_KEY=<your_gemini_key>
HF_API_KEY=<your_hf_key>
HF_MODEL=Qwen/Qwen2.5-32B-Instruct
UPSTASH_REDIS_URL=<your_upstash_url>
UPSTASH_REDIS_TOKEN=<your_upstash_token>
```

> To save in `nano`: `Ctrl+O` → `Enter` → `Ctrl+X`.

### Start the Backend Container

```bash
sudo docker rm -f nirovaai-backend 2>/dev/null || true
sudo docker run -d --name nirovaai-backend --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  --env-file ~/nirova/.env \
  mhshuvo20/nirova-backend:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

> `--workers 1` is intentional on `t3.micro` (1 GB RAM) — the Dockerfile default `--workers 2` doubles memory usage.
> Binding to `127.0.0.1:8000` ensures all external traffic goes through Caddy HTTPS.

---

## How to Release Updates (No Docker Needed on Your PC)

### Updating the Frontend
1. Make changes locally and run `git add`, `git commit`, `git push` to `main`.
2. Cloudflare automatically builds and deploys `https://nirovaai.app` in ~1 minute.

### Updating the Backend
1. Push your changes to `main`.
2. Wait for **GitHub Actions** (`NirovaAI Deploy`) to finish building & pushing `mhshuvo20/nirova-backend:latest` to Docker Hub.
3. Open **AWS EC2 Instance Connect** (browser terminal) and run:

```bash
sudo docker pull mhshuvo20/nirova-backend:latest
sudo docker rm -f nirovaai-backend
sudo docker run -d --name nirovaai-backend --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  --env-file ~/nirova/.env \
  mhshuvo20/nirova-backend:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
sudo docker image prune -f
```

> `sudo docker image prune -f` cleans up the old ~4 GB image so the 20 GiB disk stays healthy.

### Updating an API Key / Env Variable
- Edit `nano ~/nirova/.env` on EC2, then recreate the container (the `docker rm -f` + `docker run` lines above — no pull needed).
- Notice: changing an API key never requires rebuilding Docker or pushing to GitHub.

---

## AWS Free Plan Cost Guardrails

- **Plan:** AWS Free Plan (**$100 USD credit**, **184 days**, hard cap — no surprise charges).
- **`t3.micro` + 20 GiB `gp3` + 1 Public IPv4** in `ap-south-1`: roughly **~$13.50/month** (~$81 for 6 months), fitting comfortably inside the $100 credit.
- Keep **Credit specification** set to **`Standard`** (not `Unlimited`) so CPU spikes never incur burst charges.
- Set a **billing alert** in AWS Billing → Budgets so you're emailed before credits run low.
- You can earn extra AWS credits (up to +$100) via AWS's beginner Free Plan tasks if you later want to upgrade to `t3.small` (2 GiB RAM).

---

## Verification & Troubleshooting

```bash
# Check container status & logs
sudo docker ps
sudo docker logs --tail 100 nirovaai-backend

# Check local & HTTPS health endpoints
curl -s http://127.0.0.1:8000/health
curl -s https://api.nirovaai.app/health

# Check Caddy HTTPS status
sudo systemctl status caddy
sudo journalctl -u caddy -n 50 --no-pager

# Check RAM, swap, and disk space
free -h
df -h /
```

| Problem | Fix |
|---|---|
| `api.nirovaai.app` HTTPS fails / cert error | Confirm Cloudflare `A` record `api` → `3.109.108.105` is **DNS only** (grey cloud), and ports `80`/`443` are open in EC2 Security Group. Then `sudo systemctl reload caddy`. |
| CORS error in browser | Confirm `ALLOWED_ORIGINS=https://nirovaai.app,https://www.nirovaai.app` (no trailing slashes) in `~/nirova/.env` and restart container. |
| Login succeeds, next request is 401 | Confirm `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, frontend is `https://nirovaai.app`, backend is `https://api.nirovaai.app`. |
| Disk fills up on EC2 | Run `sudo docker image prune -a -f` (keeps running container's image, frees old ~4 GB pulls). |
| `"mongo_connected": false` on `/health` | Check `MONGODB_URI` in `~/nirova/.env` and confirm MongoDB Atlas Network Access allows `0.0.0.0/0`. |
| API requests still hit wrong URL | Set `VITE_API_URL=https://api.nirovaai.app` under **Cloudflare → Builds → Variables and secrets** and click **Retry deployment**. |
