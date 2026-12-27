# NirovaAI Audit Roadmap

Approved: 2026-12-27
Status: Approved by CEO; execute in small, verifiable slices (no push to `main` without CEO push approval)
Source: Read-only 7-agent parallel audit of `g:\Nirova Ai` (zero files, configs, secrets, or running services were modified; zero secret values were read or printed)

Related docs: [PROJECT_MEMORY.md](./PROJECT_MEMORY.md) | [AWS_CLOUDFLARE_DEPLOYMENT.md](../deploy/AWS_CLOUDFLARE_DEPLOYMENT.md)

## Six P0 Blockers Identified Across All 7 Agents

1. **OOM crash risk on 1 GB RAM `t3.micro`:** If Gemini Vision fails or returns empty text, `/lab-report` and `/prescription` attempt to load `microsoft/trocr-base-printed` (PyTorch, ~1.3 GB weights) inside the request handler. `sentence-transformers` also inflates the Docker image to ~4 GB even though Jina AI handles embeddings.
2. **WebSocket `/chat/ws` safety, auth, and persistence gaps:** Bypasses LangGraph emergency triage (`999`/`16263`), `_sanitize_user_input`, safety dosing checks, token revocation (`is_token_blacklisted`), `is_disabled` checks, `Origin` validation (CSWSH), and rate limits. Also double-writes turns to MongoDB with conflicting schemas (`session_id: "None"` bug).
3. **Broken emergency map links and empty timeline:** Emergency banners link to placeholder URLs (`goo.gl/maps/6Qw6v8v8v8v8v8v8A`). `GET /symptoms/timeline` returns 0 entries because `symptoms.py` writes `"date"` while `health_timeline.py` and `admin.py` query and sort by `"created_at"`.
4. **Silent clinical and AI context failures:** Probability-only triage can mark `Heart attack`, `Paralysis`, or `Pneumonia` as `"green"` when confidence is below `0.5`, and `excluded_diseases` lets users exclude `Heart attack` or `Dengue`. `_llm_fallback` asks for `"emergency drug suggestions"` and crashes with HTTP 500 on string `"confidence"`. Key mismatches in `chat.py` silently drop dengue predictions, lab findings, and prescription safety warnings; cross-mode `_allow_pooling` leaks records across pages; `_sanitize_structured_sections` truncates bullets to `[:2]`, dropping Red Flag #3+ and contraindications.
5. **Security and rate-limit bypass:** Spoofable leftmost `X-Forwarded-For` bypasses rate limits (no per-account `/admin/login` lockout), `SECRET_KEY` fails open if unset, unbounded `file.read()` plus synchronous PDF/Gemini calls freeze or OOM the single-worker event loop, CSV exports lack formula neutralization, and Admin search allows unescaped `$regex`.
6. **Un-gated CI/CD deploys:** `deploy.yml` does not wait for `ci.yml`, runs `docker rm -f` before health checks, removes rollback images via `image prune -f`, `ci.yml` masks `pytest` failures (`|| echo skipping`), and `security.yml` silences scanner failures.

## Findings by Audit Agent

| Agent | Key verified findings |
|---|---|
| `bug-hunter` | `trocr` OOM risk; timeline `date` vs `created_at` mismatch (always 0); WS duplicate writes and `"None"` `session_id`; 10s axios timeout and 3x `/health/summary` retry storm; `symptoms.py` cache poisoning on `excluded_diseases`; `age=0` coerced to `25`; Admin 84-request keystroke storm. |
| `cybersecurity-engineer` | Spoofable `X-Forwarded-For` and missing admin lockout; WS skips revocation, `is_disabled`, `Origin`, and rate limit; unbounded uploads and leaked `fitz` handles; fail-open `SECRET_KEY`; unsalted OTP SHA-256 and non-atomic counter; unescaped `$regex` and CSV formula injection; `*.pem` and `*.key` missing from `.gitignore`. |
| `llmops-engineer` | ~4 GB Docker image bloat (`sentence-transformers`, `langchain*`, `opencv`, `textblob`, `onnxruntime`); sync Gemini calls block the event loop 30 to 60s; Groq has no timeout; `_last_used_model` race; `task="verify"` and `task="bangla"` bypassed; no token, p95, or TTFT logging; unpruned Redis-fallback dicts. |
| `ai-eval-redteam-engineer` | No Banglish emergency triggers and missing Bangla chest-pain phrase; `disease_model_eval.json` `1.0` CV leakage; `client_context` and Vision indirect prompt injection; `_allow_pooling` cross-mode bleed; `bool("false") == True` in `llm_verifier.py`; broken escaped quotes in `vision.py` prescription prompt; dead-code language override and Devanagari `"बangla"` typo. |
| `healthcare-expert` | `Heart attack` and `Stroke` can triage `"green"`; missing `chest pain != gas`, OB/GYN (pregnancy, ectopic, preeclampsia), Pediatrics (neonatal fever, no AI dosing, ORS+zinc), Mental Health crisis card, Dermatology (Fitzpatrick III to V, steroid misuse), and Antibiotic Stewardship guidance; Dengue IgG-only labeled `"low"` / `"Negative"`. |
| `product-engineer` | Dummy Google Maps links; `LanguageSelector` missing globally, `user.language` never synced, and WS-to-REST fallback drops Bangla; missing `Hind Siliguri` Bangla font; fixed `grid-cols-3` / `grid-cols-4` overflow on 360px phones; `"Light mood"` typo; missing disclaimers on Lab, Rx, Dengue, and Chat; only 15 of 64 BD districts; no Voice-to-Chat. |
| `platform-idp-engineer` | `deploy.yml` un-gated and deletes rollback images; `ci.yml` masks `pytest` failures; `security.yml` non-blocking and scans wrong Dockerfile; 25 keys missing from `.env.example` (plus `.gitignore` lacks `!.env.example`); `/health` returns 200 when DB is down; `README.md` and `deploy/` drifted from live EC2 and Workers setup. |

## Approved Execution Phases

### Phase 0: Critical Safety, Bug Fixes, Security, and Safe Deploys (Effort: S-M)

Goal: Stop crashes, close auth and safety holes, fix broken live paths, and gate deployments with minimal diffs.

Phase 0A (critical safety and bug fixes):
- [ ] Remove `microsoft/trocr-base-printed` fallback in `vision.py` (return a clean degraded response).
- [ ] Chunk-read uploads with a hard byte cap and close PyMuPDF with `with fitz.open(...)`.
- [ ] Move synchronous Gemini Vision and SMTP calls off the event loop via `asyncio.to_thread`.
- [ ] Harden `/chat/ws`: add `is_token_blacklisted`, `is_disabled`, `Origin`, rate limit, emergency triage, and input sanitization; remove duplicate `insert_one` and fix `"None"` `session_id`.
- [ ] Replace dummy `goo.gl` emergency hospital links with real district-aware Google Maps search URLs.
- [ ] Fix `health_timeline.py` and `admin.py` `"date"` vs `"created_at"` mismatch.
- [ ] Fix `age=0` coercion bug and `symptoms.py` `excluded_diseases` cache poisoning.
- [ ] Fix `chat.py` dengue, lab, and prescription context key mismatches, `_allow_pooling` bleed, Devanagari `"बangla"` typo, and `[WRONG FORMAT]` label.
- [ ] Fix broken escaped quotes in `vision.py` prescription prompt.
- [ ] Add unified EN/BN/Banglish emergency detector (`999`/`16263`, `chest pain != gas`, crisis note).
- [ ] Remove `"emergency drug suggestions"` from `_llm_fallback` and validate JSON output.
- [ ] Fix `bool("false")` handling in `llm_verifier.py`, fail-close `_revise_node`, stop `[:2]` truncation of red flags, and add a high-risk triage floor (never label `Heart attack`, `Stroke`, or `Pneumonia` `"green"`).

Phase 0B (security and CI/CD hardening):
- [ ] Fix spoofable `X-Forwarded-For` handling and add per-account `/admin/login` lockout.
- [ ] Escape admin `$regex` searches with `re.escape()` and neutralize CSV export formulas.
- [ ] Fail closed if `SECRET_KEY` is missing or default in production.
- [ ] Add `*.pem` and `*.key` to `.gitignore` (and `!.env.example` when syncing `.env.example`).
- [ ] Gate `deploy.yml` behind `ci.yml`, set `cancel-in-progress: false`, and deploy immutable `:${{ github.sha }}` tags while keeping the prior image for rollback.
- [ ] Add `/ready` endpoint returning `503` when MongoDB is disconnected.
- [ ] Stop `ci.yml` from masking `pytest` failures and enable blocking `gitleaks` on PRs.

### Phase 1: Slim Docker, Latency, and Cost Control (Effort: S-M)

- [ ] Split lean `requirements-prod.txt` (remove `sentence-transformers`/PyTorch, `langchain*`, `opencv-python-headless`, `textblob`, unused `onnxruntime`, `libgl1`/`libglib2.0-0`) to cut the Docker image from ~4 GB to ~0.7 to 1.0 GB after verifying `.pkl` models do not require `pandas`.
- [ ] Pass `task="verify"` and `task="bangla"`, compile LangGraph once, add explicit Groq timeout and per-model cooldowns, fix `_last_used_model` race, and pool `httpx.AsyncClient` for Jina and Hugging Face.
- [ ] Parallelize `/symptoms/predict` verifiers, fix the 10s axios timeout on LLM endpoints, and add bounded TTL eviction in `redis_client.py`.
- [ ] Record real token counts, TTFT, p50/p95 latency, cache hit rate, and `request_id` in `llm_logs` and `/admin`.
- [ ] Debounce Admin search, reset file input after upload, and display `embedding_provider` on RAG uploads.

### Phase 2: Bilingual Bangla, Mobile Layout, and Voice-to-Chat (Effort: M)

- [ ] Add `Hind Siliguri` Bangla webfont, place `LanguageSelector` globally in `Layout.jsx` and `LandingPage.jsx`, sync `user.language`, pass `language` inside `fallbackToRest()`, and fix the `"Light mood"` typo.
- [ ] Expand district list from 15 to all 64 Bangladesh districts.
- [ ] Fix Dashboard and Timeline grids for 360px mobile viewports, use `dvh` for chat height, add loading skeletons, and show a consistent one-line EN/BN medical disclaimer across Lab, Rx, Dengue, and Chat.
- [ ] Add Voice-to-Chat MVP in `ChatPage.jsx` backed by `POST /api/chat/transcribe` using Groq `whisper-large-v3-turbo` on the existing key ($0 extra provider cost).
- [ ] Add `symptoms` column to Timeline CSV, print-ready Doctor Summary, WhatsApp EN/BN share text, thumbs-up/down feedback on AI replies (visible in `/admin`), and a basic PWA manifest.

### Phase 3: Clinical Validity, RAG Upgrade, Evals, and Golden Docs (Effort: M-L)

- [ ] Rebuild ML training and evaluation with leak-free `GroupKFold`, probability calibration, and accurate dengue feature wiring (day-of-fever, `None` distinct from negative, secondary IgG warning).
- [ ] Upgrade RAG to MongoDB Atlas Vector Search (`$vectorSearch`, 512-dim), introduce a shared chunker and token-budget cap, and expand bilingual DGHS, WHO, IEDCR, and NTP knowledge chunks after physician sign-off.
- [ ] Add an offline 180 to 220-case Golden Eval Suite gating every prompt or model change.
- [ ] Sync all 25 missing keys in `.env.example` (plus `!.env.example` in `.gitignore`), commit canonical `deploy/Caddyfile` and `deploy/EC2_CADDY.md`, rewrite `README.md` for live `nirovaai.app` and `api.nirovaai.app`, and add Dependabot plus a rollback workflow.

## Clinical Sign-Off Checklist (9 Items Requiring Licensed Bangladesh Physician / Official Review)

Do not finalize clinical wording or hard-coded thresholds for these 9 items until reviewed by a licensed Bangladesh physician and checked against official DGHS, NTP, or BMDC guidance:

- [ ] 1. **41-disease acuity floor and exclusion blocklist:** Confirm which conditions must never triage `"green"` regardless of model probability and which conditions cannot be skipped via `excluded_diseases`.
- [ ] 2. **Bangladesh mental-health crisis helpline:** Verify official active phone number(s), operating hours, and crisis escalation wording.
- [ ] 3. **Latest DGHS Dengue guideline:** Confirm day-of-fever logic, IgG-only secondary infection warning wording, and NSAID contraindication list.
- [ ] 4. **DGHS/WHO EmOC OB/GYN copy:** Review pregnancy danger signs, ectopic pregnancy, and preeclampsia red-flag text.
- [ ] 5. **IMCI neonatal and pediatric guidance:** Review neonatal fever escalation, ORS + Zinc wording, and prohibition on AI medication dosing.
- [ ] 6. **NTP Bangladesh TB cough cutoff:** Confirm whether persistent-cough screening copy should use a 2-week or 3-week threshold per current NTP guidance.
- [ ] 7. **Critical lab panic values:** Approve exact reference thresholds that trigger urgent escalation wording in lab report explanations.
- [ ] 8. **BMDC telemedicine disclaimer compliance:** Confirm bilingual EN/BN disclaimer language meets Bangladesh Medical and Dental Council expectations.
- [ ] 9. **BDS dermatology steroid-misuse wording:** Review topical steroid misuse cautions and Fitzpatrick III to V presentation guidance.
