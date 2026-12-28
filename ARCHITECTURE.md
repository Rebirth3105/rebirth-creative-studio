# REBIRTH CREATIVE STUDIO 2.0 — Architecture and implementation status

## Release baseline: current main/live application

The production baseline remains the existing FastAPI/browser studio on the main branch. This feature work has not been merged or deployed.

- FastAPI backend: `assets/studio-app/server.py`.
- Static HTML/CSS/JavaScript frontend in `assets/studio-app/`.
- Docker image installs FFmpeg and starts one Uvicorn web process.
- Existing local project workflow uses browser localStorage and JSON import/export.
- Existing recording uses the browser MediaRecorder API and captures the actual microphone.
- Existing Lyrics Studio template generation is deterministic, English-only, and not an AI model.
- Existing video export runs FFmpeg in the HTTP request. It streams uploads in 1 MiB chunks, caps each clip at 250 MiB and aggregate uploads at 500 MiB, and limits each FFmpeg stage to 10 minutes.
- The main/live application does not yet include the cloud/auth/provider features described below.

## Feature branch implementation

The feature branch adds the following backend and UI foundations while retaining the existing app:

- Typed provider capability contracts, adapter registry, health checks, and safe capability reporting.
- Real server-side adapters for OpenAI Responses structured lyrics, ElevenLabs Music instrumental/full-song generation, and Runway PixVerse V7 text-to-video plus Gen-4 Turbo image-to-video.
- Invite-only authentication, revocable sessions, CSRF checks, and a My Projects sign-in panel.
- PostgreSQL models and Alembic migration, versioned project-manifest APIs, local JSON import, optimistic concurrency, and restore.
- Authenticated provider-job estimate, submit, status, and cancellation APIs with explicit cost confirmation, user/global budget limits, active-job quotas, and idempotency.
- Redis/RQ worker and private S3-compatible storage services, including scheduler-backed delayed provider polling.
- Owner-protected generated-asset metadata and short-lived signed-download routes.
- Documentation, provider research, environment placeholders, and automated tests.

These are code implementations, not proof that production services are provisioned or that a provider has generated valid media. No production infrastructure, provider credentials, or paid provider calls were used.

## HTTP API surface on the feature branch

| Route | Purpose | Protection / current limitation |
|---|---|---|
| `GET /api/capabilities` | Safe provider/capability status | Does not expose credentials |
| `GET /api/auth/csrf` | Obtain CSRF token | Same-origin |
| `POST /api/auth/register` | Invite-only account creation | Requires CSRF, invitation code, database |
| `POST /api/auth/login` | Create session | Requires CSRF, database |
| `POST /api/auth/logout` | Revoke session | Requires CSRF, database |
| `GET /api/auth/me` | Current account | Authenticated |
| `GET/POST /api/projects` | List/create project manifests | Authenticated; POST requires CSRF |
| `GET/PUT /api/projects/{id}` | Read/update owned manifest | Owner-filtered; PUT requires expected version and CSRF |
| `POST /api/projects/import-local` | Import browser JSON as a new record | Does not overwrite local data |
| `GET /api/projects/{id}/versions` | List immutable project versions | Owner-filtered |
| `GET /api/projects/{id}/versions/{version}` | Read a historical version | Owner-filtered |
| `POST /api/projects/{id}/restore/{version}` | Restore as a new version | Owner-filtered and CSRF-protected |
| `POST /api/jobs/estimate` | Health-check provider and calculate estimate | Authenticated; no job submitted |
| `POST /api/jobs` | Create paid provider job | Authenticated, CSRF, explicit cost confirmation, budget/quota checks |
| `GET /api/jobs` and `GET /api/jobs/{id}` | List/read owned jobs | Owner-filtered |
| `POST /api/jobs/{id}/cancel` | Cancel queued or supported running jobs | Owner-filtered and CSRF-protected |
| `POST /api/assets/upload-intents` | Create a private S3 upload form | Authenticated, CSRF, project ownership, MIME/size and storage-quota checks |
| `POST /api/assets/{id}/complete` | Verify uploaded object and mark ready | Authenticated, CSRF, streamed hash and media-signature validation |
| `GET /api/assets` and `GET /api/assets/{id}` | List/read owned asset metadata | Owner-filtered |
| `GET /api/assets/{id}/download` | Obtain a five-minute signed download URL | Owner-filtered; requires configured private S3 |
| `POST /api/jobs/renders` | Durable FFmpeg render from owner/project-verified private video assets | Redis/RQ background worker; persistent status via `/api/jobs/{id}`; validated MP4 stored as a private `render` asset |
| `POST /api/render-video` | Legacy multipart FFmpeg concatenation | Synchronous compatibility endpoint; not used by the Video Editor |

Lyrics Studio now exposes cost-confirmed AI lyrics, instrumental, and full-song job controls; Video Editor exposes cost-confirmed Runway text-to-video and consent-gated image-to-video controls, plus durable FFmpeg rendering from private source assets. These actions require configured providers and infrastructure. Authenticated private-S3 upload endpoints and provider-specific external-media consent flows are implemented; an owner-facing asset deletion workflow remains outstanding.

## Provider integration boundary

`providers.py` defines typed capability, job, health, and adapter contracts. `ProviderRegistry` reports safe configuration metadata; a configured key alone does not mean the provider is available. Job estimation/submission performs a live provider health check.

### Implemented adapters

- **OpenAI Responses:** structured lyrics output with validation of required song sections. Model ID and per-million-token rates are server configuration. It is not a music or singing model.
- **ElevenLabs Music:** instrumental generation and complete lyric-led song generation with singing direction. The API output is a complete mixed song, not isolated lead-vocal/backing-vocal stems. Real singing quality and intelligibility have not been tested here.
- **Runway Dev PixVerse V7:** asynchronous text-to-video task submission, polling, cancellation, cost estimation, and S3 persistence. Runway Gen-4 Turbo image-to-video also has a consent-gated adapter, private source-image proxy, cost estimate, job UI, and output persistence; live provider acceptance is pending.

Speech synthesis is a separate capability and is not used as a substitute for melodic singing. No speech-synthesis adapter is enabled. No real-provider request has been executed.

### Cost approval

- Runway cost is estimated from the documented credit schedule.
- OpenAI requires current model-specific input/output rates in `OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS` and `OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS`.
- ElevenLabs requires an operator-configured effective plan rate in `ELEVENLABS_MUSIC_COST_PER_MINUTE_USD`; this is an estimate, not an ElevenLabs quote.
- `AI_COST_ESTIMATE_MARGIN` applies a configurable margin.
- Paid job submission fails closed if required pricing inputs are absent or the user does not confirm the exact server estimate.
- `AI_USER_DAILY_BUDGET_USD` is required. `AI_GLOBAL_DAILY_BUDGET_USD` is optional. `MAX_ACTIVE_PROVIDER_JOBS_PER_USER` limits concurrency.
- Budget accounting reserves estimates; actual provider charges may differ and are not yet reconciled for every provider.

## Cloud projects and authentication

Project manifests are stored in PostgreSQL when configured. The API filters by authenticated owner and supports immutable version history, optimistic concurrency, and restore-as-new-version. Import creates a new record and never overwrites the browser project. The My Projects UI supports invite-only sign-in, cloud manifest save/load, immutable version history/restore, recent provider job history, cancellation where supported, and short-lived generated-asset downloads, while preserving a local backup before switching workspaces.

Cloud project manifests currently persist metadata and lyrics only. Original audio/video binaries remain local; browser object URLs and data URLs are rejected from cloud manifests.

Authentication uses Argon2 password hashing, signed 12-hour HttpOnly sessions, database-backed token revocation, double-submit CSRF, and invite-only registration. Configure:
- `AUTH_SECRET_KEY` with a unique random value of at least 32 characters.
- `REGISTRATION_INVITE_CODE` to enable registration.
- HTTPS `APP_BASE_URL` so cookies receive the Secure attribute.
- Redis for distributed rate limiting; without Redis, only a single-process in-memory fallback is available.

Email verification, password reset, MFA, administrator roles, account deletion, and production identity recovery are not implemented.

## Database and media storage

SQLAlchemy models and the initial Alembic migration define users, revocable sessions, projects, immutable project revisions, assets, lyrics revisions, provider jobs, consent records, usage records, and exports. The migration has passed offline SQL validation; it has not been applied to a live PostgreSQL database.

`storage.py` provides S3-compatible private upload/download signing, metadata inspection, generated owner/project-scoped object keys, content validation, and server-side AES256 encryption. The worker stores generated media and creates owned Asset records. The asset API exposes metadata and short-lived signed downloads. Authenticated user upload intents and completion verification now exist, with per-user storage quota, server-enforced rights confirmation recorded in ConsentRecord, MIME/size checks, streamed SHA-256 verification and media magic-byte validation. External-provider consent, asset deletion, lifecycle policies, and backups are not yet implemented. A private bucket and least-privilege credentials must be provisioned before use.

## Background jobs

`jobs.py` persists owner-scoped jobs, checks adapter capability and live health, verifies project ownership, enforces cost confirmation, rate limits, rolling user/global budgets, active-job limits, and idempotency, then enqueues the durable job ID.

`queueing.py` uses Redis/RQ queue `rebirth-provider-jobs`. `worker.py` validates and submits provider jobs once, persists the provider task ID and polling origin, then schedules one-shot status checks as delayed RQ jobs with attempt-scoped IDs. `poll_provider_job` checks provider status once and schedules the next bounded-backoff poll; a worker is not held in a two-hour sleep loop. Start the combined provider/transcription worker with `python worker_main.py` from `assets/studio-app/`; it enables the RQ scheduler and runs render recovery before consuming work. PostgreSQL submission uses a transaction-scoped advisory lock plus an owner-row lock while reserving budgets/quotas and checking idempotency, preventing concurrent submissions from overspending or duplicating a user's job key. Render jobs receive two bounded RQ retries (30s and 120s). `render_recovery.py` reconciles old queued/running render rows at web and worker startup, skips active RQ jobs, and requeues missing/failed jobs with a distinct recovery ID; queued records older than 15 minutes and running/validating records older than 2 hours 15 minutes are eligible. Recovery is best-effort and is not a substitute for live PostgreSQL/Redis restart acceptance or dead-letter operations. The Video Editor submits durable local render jobs through `POST /api/jobs/renders`. The worker downloads only verified owner/project-scoped private assets, accepts up to 12 MP4/MOV/WebM source clips (250 MiB each, 500 MiB combined), caps each clip at 10 minutes and the combined sequence at 30 minutes, and rejects inputs above 4K. It normalizes clips to H.264/AAC 720p30, concatenates them, validates the MP4 with ffprobe, and stores the result as a private asset. Job state and progress persist in the existing provider_jobs table; cancellation is checked during FFmpeg execution and encoder/filter threads are bounded. The legacy `/api/render-video` endpoint remains synchronous for compatibility. Live-storage restart acceptance remains outstanding. Running OpenAI/ElevenLabs synchronous calls cannot be interrupted after submission; the API rejects such cancellation rather than claiming success.

## Current capability matrix (feature branch code, not deployed proof)

| Capability | State | Evidence / limitation |
|---|---|---|
| Human microphone recording | WORKING (browser) | MediaRecorder captures actual microphone; recording remains browser-local |
| Existing local template lyrics | WORKING (limited) | Deterministic English-only template; not AI |
| AI lyrics | PARTIAL | OpenAI adapter, cost-confirmed job API, and Lyrics Studio button; no configured key/model rates or real acceptance |
| Instrumental generation | PARTIAL | ElevenLabs Music adapter, cost-confirmed job API, and Lyrics Studio control; effective plan pricing and real output not verified |
| Melodic singing vocals | PARTIAL | Lyric-led full-song adapter only; no isolated vocals and no real output verified |
| Full-song generation | PARTIAL | ElevenLabs Music composition-plan adapter and Lyrics Studio control; provider response not tested, output is a mixed song |
| Audio import/playback | PARTIAL | Browser-local tracks and basic preview |
| Multitrack editing/mixing | NOT IMPLEMENTED | No full DSP timeline, automation, bus routing, or effect chain |
| WAV export | PARTIAL | Browser decoded-buffer export; limited to first track |
| MP3 export/mastering | NOT IMPLEMENTED | No verified MP3 encoder or mastering chain |
| Video import/preview | PARTIAL | Browser-local clips and simple ordering |
| FFmpeg MP4 concatenation | IMPLEMENTED; CI PENDING | Durable RQ worker, verified private source assets, progress, cancellation, MP4 validation and private result asset; live end-to-end artifact acceptance pending |
| Text-to-video | PARTIAL | Runway adapter, cost-confirmed job API and Video Editor control; no provider credentials, S3, Redis or real output test |
| Image-to-video | PARTIAL | Runway Gen-4 Turbo adapter, source-image consent, private source proxy, job UI and storage path are implemented; live provider acceptance is pending. |
| Audio-to-video/lip sync | NOT IMPLEMENTED | No provider workflow, consent capture, or synchronization validation |
| Project manifest persistence | PARTIAL | Authenticated versioned PostgreSQL API and UI; no live database |
| Generated media persistence | PARTIAL | S3 service, worker persistence and owner-signed download API; no live bucket |
| User media upload | PARTIAL | Authenticated S3 upload intent/completion, per-user quota, MIME/size checks and streamed content signature verification; external-provider consent remains unimplemented |
| Authentication/sessions | PARTIAL | Invite-only Argon2/JWT sessions and CSRF; no email verification, MFA, or password reset |
| Project ownership | WORKING (API layer) | Project CRUD/history routes enforce owner_id; database not provisioned |
| Job ownership | WORKING (API layer) | Job routes filter by owner_id; queue not provisioned |
| Asset ownership | PARTIAL | Metadata, upload intents/completion, and downloads are owner-scoped; no asset deletion API or external-provider consent flow |
| Durable provider queue | PARTIAL | Redis/RQ code and job API; Redis/worker not provisioned, retry/recovery incomplete |
| Production deployment | UNVERIFIED | No deployment from this branch; live Render health and media acceptance not checked |

## Deployment constraints and required services

The existing Dockerfile supplies one web process and FFmpeg. The repository has no Render infrastructure manifest. A production deployment requires separate PostgreSQL, private S3-compatible storage, Redis, and a Render Background Worker running:

```bash
python worker_main.py
```

The Render web service must receive server-side environment variables from `assets/studio-app/.env.example`. Configure `ALLOWED_ORIGINS` as exact HTTPS origins only (never `*` with credentialed requests). Configure the S3 bucket CORS policy separately to allow the deployed app origin for POST uploads and GET/HEAD downloads. GPU inference is not expected to run inside the current web container; external providers or a separate GPU worker are required. Render deployment, database migration, bucket creation, and paid provider configuration have not been performed.

## Migration and safety principles

- Preserve the existing browser JSON import/export workflow.
- Import local manifests as new cloud records; never silently overwrite local data.
- Keep original source media immutable; derived assets receive new identifiers.
- Keep secrets server-side; never return provider keys, storage keys, or permanent public URLs.
- Do not expose any provider capability as working until a genuine provider response and playable artifact have been verified.
- Do not enable production services, paid workloads, or destructive data operations without explicit approval.

## Remaining implementation and acceptance work

1. Add explicit, provider-and-purpose-specific consent before transferring user media to an external provider; add consent withdrawal, asset deletion, retention, and abandoned-upload cleanup.
2. Verify provider job controls and cost-confirmation UX against real provider accounts, including quota races, failure recovery, and cancellation behavior.
3. Add media asset history, secure upload/download, quotas, deletion, retention and backups.
4. Complete audio editor DSP, verified MP3/WAV export, loudness/clipping analysis, and mastering.
5. Implement source separation, transcription/alignment, image-to-video, authorized audio-to-video, and synchronization.
6. Move existing FFmpeg rendering into durable background jobs.
7. Complete retries, stalled-job recovery, observability, email verification, password reset, MFA, and admin authorization.
8. Provision staging services and credentials, run real-provider tests, validate playable media and restart recovery, then verify Render deployment.

Items marked PARTIAL, NOT IMPLEMENTED, or UNVERIFIED must not be represented as completed production features.
