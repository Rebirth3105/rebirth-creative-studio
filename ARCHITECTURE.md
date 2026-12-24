# REBIRTH CREATIVE STUDIO 2.0 — Architecture and project state

## Current deployed architecture

- FastAPI application in `assets/studio-app/server.py`.
- Static HTML, CSS and browser JavaScript in `assets/studio-app/`.
- Docker image installs FFmpeg and starts one Uvicorn web process.
- Browser projects are stored in localStorage; media is held in browser memory/object URLs until downloaded.
- Optional video export streams uploads in 1 MiB chunks, caps each clip at 250 MiB and aggregate uploads at 500 MiB, and bounds each FFmpeg stage to 10 minutes. It still runs in the web request and is not a durable background render job.
- Lyrics generation is a deterministic local English template, not an AI model.
- Microphone capture uses the browser MediaRecorder API and records the user's actual microphone.
- Invite-only authentication and revocable session primitives now exist, but no project/job/media endpoint enforces per-user ownership yet. There is no configured object-storage bucket or configured Redis service. PostgreSQL ORM models/migration, private S3 presigned-storage service, Redis/RQ queue/worker code, real OpenAI Responses, ElevenLabs Music, and Runway PixVerse V7 adapters now exist. No database, bucket, or Redis service is provisioned, no API credentials are configured, and no authenticated endpoint creates provider jobs or asset uploads.

## Cloud project status

The `/api/projects` routes now create, list, read, update, import local JSON manifests, list immutable versions, and restore a prior version as a new revision with strict owner_id filtering and optimistic concurrency. The My Projects UI has invite-only sign-in, cloud manifest save/load, and retains the local JSON backup workflow. Import creates a new cloud record and never overwrites the local project. Only metadata and lyrics are persisted; audio/video bytes and browser object URLs are not uploaded. The project API requires a configured PostgreSQL database and authenticated session.

## Authentication status

Invite-only registration, Argon2 password hashing, signed 12-hour HttpOnly sessions, database-backed revocation, double-submit CSRF, and login/register rate limiting are implemented. Registration is disabled unless `REGISTRATION_INVITE_CODE` is set. Production must set `AUTH_SECRET_KEY`, HTTPS `APP_BASE_URL`, and Redis for distributed rate limiting. Email verification, password reset, MFA, admin roles, sign-in UI, and ownership-protected project/job/media routes are not implemented. See [AUTHENTICATION.md](docs/AUTHENTICATION.md).

## Provider integration boundary

`providers.py` defines typed capability, job, health, and adapter contracts. `ProviderRegistry` reports only safe configuration metadata. A provider is never reported as available solely because an environment variable or API key exists. The OpenAI adapter uses Responses API Structured Outputs for song lyrics and validates the required song sections before saving a LyricsRevision. The ElevenLabs Music adapter supports instrumental generation and complete lyric-led songs with singing direction. The Runway adapter supports asynchronous PixVerse V7 text-to-video tasks. The media adapters perform live API health checks and store completed media in private S3-compatible storage. The ElevenLabs API returns a complete audio mix, not isolated lead-vocal stems. Isolated singing-vocal generation and image-to-video remain unavailable.

Speech synthesis, singing vocals, instrumental generation, full-song generation, and video generation are separate capabilities. Speech synthesis must never be used as a substitute for singing. No provider credentials or storage services are configured in the current environment; real-provider acceptance remains blocked.

## Current capability matrix

| Capability | State | Evidence / limitation |
|---|---|---|
| Human microphone recording | WORKING (browser) | MediaRecorder capture; tab-local until downloaded |
| Local template lyrics | WORKING (limited) | English-only deterministic template |
| AI lyrics provider | PARTIAL | OpenAI Responses adapter and authenticated cost-confirmed job API implemented; requires API key, model pricing config, database, Redis, and real acceptance test |
| Instrumental generation | PARTIAL | ElevenLabs Music v2.5 adapter implemented; requires paid API key, cost approval, private S3 and real-output acceptance test |
| Melodic singing vocals | PARTIAL | ElevenLabs full-song adapter requests lyric-led sung composition; no isolated vocal track; no genuine output verified |
| Full-song generation | PARTIAL | ElevenLabs Music v2.5 composition-plan adapter implemented; API credentials and cost-approved execution unavailable |
| Audio import and preview | PARTIAL | Browser-local tracks; basic single-track preview |
| WAV export | PARTIAL | Browser decoded-buffer export; first track only |
| MP3 export / mastering | NOT IMPLEMENTED | No encoder/mastering chain |
| Video import and preview | PARTIAL | Browser-local clips and simple ordering |
| FFmpeg MP4 concatenation | PARTIAL | Synchronous request; requires server FFmpeg |
| Text-to-video | PARTIAL | Runway PixVerse V7 adapter, cost estimate, authenticated job submission/status/cancel API implemented; requires API credits, database, Redis, private S3 and real output test |
| Image-to-video | NOT IMPLEMENTED | No image-to-video adapter or authorized image input flow |
| Audio-to-video / lip sync | NOT IMPLEMENTED | No provider, consent workflow, or synchronization pipeline |
| Durable queue/worker | PARTIAL | Redis/RQ worker supports provider health checks, durable task IDs, cancellation polling and terminal states; no Redis provisioned |
| Private S3 storage service | PARTIAL | Presigned upload/download and key validation implemented; no bucket provisioned or authenticated endpoint |
| Relational schema | PARTIAL | SQLAlchemy models and Alembic migration committed; no live DB provisioned or API integration |
| Persistent project manifests | PARTIAL | Authenticated PostgreSQL CRUD and local JSON import implemented; database not provisioned |
| Persistent audio/video media | PARTIAL | Generated provider outputs are recorded as owned assets and have short-lived signed downloads; no authenticated upload endpoints or configured bucket |
| Authentication and sessions | PARTIAL | Invite-only Argon2/JWT sessions, DB revocation and CSRF routes; no sign-in UI, email verification or password reset |
| Project ownership enforcement | PARTIAL | Project manifest API filters by authenticated owner; no asset/job API yet |
| Asset ownership enforcement | PARTIAL | Asset metadata and signed-download routes enforce owner_id; upload/delete routes are not implemented |
| FFmpeg render backgrounding | NOT IMPLEMENTED | Existing render endpoint remains synchronous; provider jobs have a separate RQ worker foundation |
| Production deployment verification | UNVERIFIED | Must be checked in the hosting dashboard and with live media tests |

## Provider environment variables

See `assets/studio-app/.env.example` for placeholders. Secrets belong only in server-side environment configuration. Never place API keys in browser JavaScript or commit actual credentials. Do not configure a paid provider until its official API, permitted use, output format, duration, licensing, pricing, and retention terms have been reviewed.

## Deployment constraints

The current Dockerfile provides one web process and FFmpeg. It does not provision PostgreSQL, Redis, object storage, GPU inference, or a worker service. Render's local filesystem must not be treated as durable project storage. Database, bucket, queue, worker, and provider resources require separate provisioning and explicit cost approval.

## Background job status

`queueing.py` enqueues already-persisted provider job IDs into the durable Redis/RQ queue `rebirth-provider-jobs`. `worker.py` validates provider/capability configuration, performs a live adapter health check, records the provider task ID before polling, updates only provider-reported progress, and persists terminal states. RQ job timeout is two hours. No provider adapter is registered in this branch, so real generation jobs are intentionally rejected as unavailable. Configure `REDIS_URL` and deploy a separate Render background worker with `rq worker --url "$REDIS_URL" rebirth-provider-jobs` only after database and provider adapters are ready.

## Object storage status

`storage.py` provides S3-compatible private upload POSTs, short-lived download URLs, metadata inspection, and deletion. Object keys are generated under owner/project UUID prefixes; content type, media kind, and a 500 MiB maximum are validated before signing; uploads require server-side AES256 encryption. The module is not exposed through HTTP routes until authentication and owner checks exist. Provision a private bucket, enforce a deny-public-access bucket policy, lifecycle/retention rules, and least-privilege credentials before enabling it.

## Database schema status

SQLAlchemy models and an initial Alembic migration now define users, projects, assets, lyrics revisions, provider jobs, consent records, usage records, and exports. The schema includes owner foreign keys, project/revision uniqueness, owner-scoped idempotency, original-asset delete protection, provider/purpose-specific consent history, and estimated versus actual cost fields. The database connection is lazy and requires `DATABASE_URL`. No cloud endpoints use this schema yet because authentication and per-user authorization are not implemented. Run `alembic upgrade head` from `assets/studio-app/` only after provisioning a PostgreSQL database and reviewing the migration against a staging instance.

## Migration principles

- Preserve the existing browser project JSON import/export flow.
- Add any future migration as an opt-in import that creates new database records.
- Never overwrite existing browser manifests or source media.
- Keep originals immutable; derived edits and exports receive new asset/version identifiers.
- Require authentication and ownership checks before enabling cloud project/media endpoints.

## Implementation sequence

1. Provider contracts, safe status reporting, and configuration documentation.
2. Provider research and independently testable adapters.
3. Authentication, PostgreSQL schema/migrations, private object storage, and legacy manifest import.
4. Durable queue/workers, job lifecycle, cancellation, retries, and idempotency.
5. Real lyrics/music/singing integrations and validated media assembly.
6. Audio production/export pipeline.
7. Real text-to-video and authorized audio-to-video workflows.
8. Security, deployment, observability, backups, and end-to-end acceptance.

Items marked NOT IMPLEMENTED or UNVERIFIED must not be presented in the UI as working features.
