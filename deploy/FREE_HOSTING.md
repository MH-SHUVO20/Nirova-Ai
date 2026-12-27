# NirovaAI — Free Hosting Guide (Cloudflare Pages + Cloud Run)

This deploys the app on free tiers with **no VPS**:

| Piece | Service | Free tier |
|---|---|---|
| Frontend (React SPA) | Cloudflare Pages | Unlimited bandwidth, 500 builds/mo |
| Backend (FastAPI) | Google Cloud Run | 2M requests, 180k vCPU-s, 360k GiB-s / mo |
| Database | MongoDB Atlas M0 | 512MB storage |
| Cache/rate-limit | Upstash Redis | 250MB, 500K commands/mo |
| AI (LLM/vision) | Groq + Gemini free keys | — |

> **Cost warning:** Cloud Run's free tier is a monthly *allowance*, not a hard cap.
> Set a **budget alert at $0** (or a small amount) in Google Cloud before deploying.
> Requires a card for signup, but the allowance covers small demos.

## What changed in the repo for this setup

- `frontend/src/utils/api.js` — API base URL now comes from `VITE_API_URL` at build
  time; empty = same-origin `/api` (unchanged behavior for Docker/nginx/monolith).
- `backend/Dockerfile` — listens on `$PORT` (Cloud Run requirement), defaults to 8000.
- `backend/app/core/rate_limit.py` — rate limiting now reads `X-Forwarded-For`
  (behind Cloud Run every request otherwise shares one IP).
- `backend/app/ai/rag/embedder.py` — heavy `sentence_transformers` import moved
  inside `load_embedder()` so cold starts stay fast; keep `PRELOAD_EMBEDDER=false`.
- `deploy/cloudrun/service.yaml` — Cloud Run service definition (memory, probes,
  WebSocket timeout, secrets).

## Step 1 — MongoDB Atlas (already have) + Upstash (already have)

Your `.env` already has Atlas + Upstash credentials. Nothing to do here.
Keep the Atlas IP access list open (`0.0.0.0/0`) because Cloud Run has no fixed IP.

## Step 2 — Deploy the backend to Cloud Run

1. Go to <https://console.cloud.google.com/> → create a project (e.g. `nirovaai`).
2. Enable **Cloud Run API**, **Cloud Build API**, **Artifact Registry API**,
   **Secret Manager API** (console links appear when you first use each service).
3. **Create the secrets** (Cloud Shell, one per line — paste values when prompted):

   ```bash
   gcloud config set project PROJECT_ID
   read -s MONGODB_URI && gcloud secrets create mongodb-uri --data-file=- <<< "$MONGODB_URI"
   read -s SECRET_KEY && gcloud secrets create secret-key --data-file=- <<< "$SECRET_KEY"
   read -s GROQ_API_KEY && gcloud secrets create groq-api-key --data-file=- <<< "$GROQ_API_KEY"
   read -s GEMINI_API_KEY && gcloud secrets create gemini-api-key --data-file=- <<< "$GEMINI_API_KEY"
   read -s UPSTASH_REDIS_URL && gcloud secrets create upstash-redis-url --data-file=- <<< "$UPSTASH_REDIS_URL"
   read -s UPSTASH_REDIS_TOKEN && gcloud secrets create upstash-redis-token --data-file=- <<< "$UPSTASH_REDIS_TOKEN"
   ```

4. Grant the runtime service account access to all six secrets:

   ```bash
   PROJECT_NUMBER=$(gcloud projects describe PROJECT_ID --format='value(projectNumber)')
   for s in mongodb-uri secret-key groq-api-key gemini-api-key upstash-redis-url upstash-redis-token; do
     gcloud secrets add-iam-policy-binding $s \
       --member "serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
       --role roles/secretmanager.secretAccessor
   done
   ```

5. **Deploy from the console** (easiest): Cloud Run → *Create Service* →
   *Continuously deploy from a repository* → connect GitHub `MH-SHUVO20/Nirova-Ai`.
   - Build type: **Dockerfile**
   - Source location: **`backend/Dockerfile`** (this directory is the build context)
   - Region: `us-central1` (cheapest free-tier coverage)
   - Ingress: all
   - Authentication: **Allow unauthenticated requests**
   - After creation: edit the service → set **Memory 1GiB, CPU 2**, **min instances 0**,
     **Request timeout 3600s**, **Session affinity on** (WebSockets), and add the
     env vars/secrets from `deploy/cloudrun/service.yaml` (or just run
     `gcloud run services replace deploy/cloudrun/service.yaml` from Cloud Shell
     after replacing `PROJECT_ID`).

6. Note the service URL: `https://nirovaai-backend-<hash>-uc.a.run.app`

## Step 3 — Deploy the frontend to Cloudflare Pages

1. <https://dash.cloudflare.com> → Workers & Pages → *Create* → *Pages* →
   *Connect to Git* → pick `MH-SHUVO20/Nirova-Ai`.
2. Build settings:
   - **Root directory:** `frontend`
   - **Build command:** `npm run build`
   - **Build output directory:** `dist`
   - **Environment variable (Production):** `VITE_API_URL` =
     your Cloud Run URL from Step 2 (e.g. `https://nirovaai-backend-xxxx.uc.a.run.app`)
3. Deploy. You get `https://nirovaai.pages.dev` (add a custom domain later if you like).

## Step 4 — Point the backend at the frontend

In Cloud Run (console → your service → *Edit & Deploy New Revision* → Variables):

- `FRONTEND_URL` = `https://nirovaai.pages.dev`
- `ALLOWED_ORIGINS` = `https://nirovaai.pages.dev`
- `COOKIE_SECURE` = `true`
- `COOKIE_SAMESITE` = `none`   ← required for cross-site cookies (Pages → Cloud Run)

Redeploy. Login cookies now work across the two origins.

## Step 5 — Verify

```bash
curl https://<cloud-run-url>/health          # {"status":"healthy",...}
curl -X POST https://<cloud-run-url>/api/auth/register -H "Content-Type: application/json" \
  -d '{"name":"Test","email":"t@example.com","password":"testpass123","age":20}'
```

Then open the Pages URL, register, and send a chat message (tests WebSocket + Groq).

## Updating

- **Frontend:** push to `main` → Cloudflare Pages rebuilds automatically.
- **Backend:** push to `main` → Cloud Run rebuilds automatically (if you chose
  continuous deployment in Step 2.5), or run `gcloud run deploy` from Cloud Shell.

## Troubleshooting

| Symptom | Fix |
|---|---|
| CORS errors in browser console | `ALLOWED_ORIGINS` on Cloud Run must exactly match the Pages URL (no trailing slash) |
| Login works but "Not authenticated" on next request | `COOKIE_SAMESITE` must be `none` **and** `COOKIE_SECURE` `true` for cross-site cookies |
| First request after idle takes ~10-30s | Normal — Cloud Run scaled to zero and is cold-starting |
| WebSocket disconnects | Cloud Run caps connections at the request timeout; the frontend already falls back to REST `/api/chat/ask` |
| 429 rate-limit errors for everyone | Fixed by the `X-Forwarded-For` change in `rate_limit.py` |
| OOM / crash on cold start | Raise memory to 2Gi; keep `PRELOAD_EMBEDDER=false` |
| RAG answers feel generic | Knowledge base is empty — run `python scripts/ingest_rag.py` locally against Atlas to load PDFs |

## Why not Render/Railway free for the backend?

Render free = 512MB RAM and sleeps after 15 min. This backend (FastAPI + XGBoost +
scikit-learn + pandas) idles around 400-600MB — it fits, but tightly, and every
cold start reloads the models. Cloud Run's free allowance is more generous and
scales to zero without the 15-minute sleep behavior.
