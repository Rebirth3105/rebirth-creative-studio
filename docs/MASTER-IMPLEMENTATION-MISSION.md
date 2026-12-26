# REBIRTH CREATIVE STUDIO 2.0 — Master Implementation Mission

**Status date:** 24 December 2026  
**Working branch:** feat/production-ai-platform-final  
**Tracking PR:** #4 (draft; must remain unmerged until release gates pass)

This document is the single acceptance contract for the platform audit and implementation. Preserve the existing FastAPI/browser application and its local-first workflow; extend it without silently removing existing features.

## Mission rules

1. Audit the existing implementation before replacing or duplicating it.
2. Repair defects in existing capabilities first, then implement feasible missing capabilities in vertical slices (provider, server job, storage, UI, tests, documentation).
3. A UI control, adapter class, mocked API response, queued job, or configured API key is not proof of a working feature.
4. A capability is verified only after a representative real artifact is generated or processed, decoded/inspected, and exercised through the user workflow. Mock-based tests are useful but must be labelled as contract/unit tests.
5. Never describe TTS as singing, a visualizer as AI video, text-to-video as speech generation, source separation as native multitrack stems, or a provider task ID as a finished asset.
6. Never invent provider capabilities, credentials, pricing, retention promises, commercial rights, or successful outputs. Fail closed when a provider, cost estimate, storage service, or consent is unavailable.
7. Keep provider credentials server-side. Require explicit cost confirmation, per-user/global budgets, ownership checks, idempotency, rate limits, and provider-specific disclosure/consent where user media leaves the application.
8. Preserve local project backups and avoid destructive migrations. Do not deploy, apply production migrations, spend provider credits, or merge PR #4 without explicit owner approval.

## Capability audit and acceptance matrix

| Area | Current repository baseline | Required implementation / acceptance evidence |
|---|---|---|
| Lyrics | Local English template generator; OpenAI structured-lyrics adapter and cloud revision path on feature branch. | Generate, edit, autosave, version, reload, export, reuse lyrics in music and captions. Test multiple languages only where the selected model supports them. |
| Text-to-speech | ElevenLabs TTS adapter and UI/job/storage integration implemented; contract-tested. | Real provider artifact, decoded media, persistence/reopen and account-plan pricing acceptance remain pending. |
| Text-to-music | ElevenLabs Music adapter for instrumental and lyric-led full-song generation. | Real instrumental and sung-song acceptance runs; verify audio decode, duration, sample rate, vocal presence and lyric intelligibility. Never claim isolated vocal stems from a mixed song. |
| Audio studio | Browser microphone recording, track import/preview, simple WAV conversion/export. | Reliable recording and playback; non-destructive edits; multitrack timeline; gain/pan, fades, trim, split, crossfade, effects, mixdown and WAV/MP3 export. Verify actual decoded outputs, clipping and channel count. |
| Speech-to-text | ElevenLabs Scribe v3 workflow implemented with authenticated upload, consent, private storage, durable RQ job, editable transcript, diarization and word-level timings. | Contract/worker tests; live provider artifact and staging infrastructure verification remain pending. |
| Forced alignment | ElevenLabs `/v1/forced-alignment` worker workflow implemented; transcript edits invalidate prior timing and require re-alignment. | Contract/worker tests; live provider artifact and staging infrastructure verification remain pending. |
| Text-to-video | Runway text-to-video adapter and job orchestration on feature branch. | Real MP4 generation, provider task lifecycle, cancellation semantics, private asset persistence, decode/ffprobe validation, aspect ratio/duration checks and cost disclosure. |
| Image-to-video | Runway Gen-4 Turbo vertical slice implemented on the feature branch. | Owned JPEG/PNG source, image-specific provider consent, short-lived private HTTPS source proxy with GET/HEAD and revocation checks, server-side estimate, asynchronous job UI, private output persistence. Live provider artifact acceptance remains pending. |
| Audio-to-video | Local non-AI Web Audio/canvas visualizer; provider consent foundation but no compatible audio-to-video adapter. | Repair and verify audio-bearing visualizer; then implement a separately labelled AI audio-to-video provider only if an actual supported API exists. Verify sync and audio presence. |
| Video studio | Browser timeline/preview, private source-video uploads and durable FFmpeg render-job API/worker; visualizer creates WebM. | Live background-worker execution, persistent MP4 output acceptance, retry/recovery and restart validation; transitions, captions/subtitles, aspect ratios and richer timeline editing. |
| Projects | Local browser project metadata plus feature-branch authenticated PostgreSQL manifests, revisions and private asset foundations. | Durable project recovery, media asset relinking, version restore, deletion/export, owner isolation, restart recovery and backup/restore drills. |
| Deployment/security | Feature-branch auth, job, storage, consent and migration foundations. Production remains unchanged. | Staging-first infrastructure, secrets validation, migrations, worker health, observability, retention/deletion, rate limits, security scans, rollback and real-device acceptance. |

## Immediate repair: visualizer audio — VERIFIED IN CHROMIUM CI

The recording path connects the source media element directly to the MediaStreamDestination, while the analyser remains responsible for visualization and normal playback. Runtime checks reject missing or non-live audio/video tracks. The timeline uses the actual recorded duration, not the full source duration.

**GitHub Actions run 51623611432, browser-visualizer job 159565278087 — PASS, two consecutive captures.** Chromium recorded a WebM from the selected audio source, previewed it, downloaded it, decoded it with FFmpeg, and inspected stream metadata with ffprobe.

| Measurement | Capture 1 | Capture 2 |
|---|---:|---:|
| Source audio duration | 4.00 s | 4.00 s |
| Decoded audio duration | 1.86 s | 1.86 s |
| Decoded video duration | 1.833 s | 1.833 s |
| Audio RMS (16 kHz mono PCM) | 6,919.66 | 6,943.13 |
| Audio peak (16-bit PCM) | 10,091 | 10,053 |
| WebM size | 352,555 bytes | 351,634 bytes |
| Browser playback advance | 0.412 s | 0.410 s |
| Streams | VP9 video + Opus audio | VP9 video + Opus audio |
| Browser runtime errors | 0 | 0 |

Both recordings passed non-silence (RMS > 100), clipping guard (peak < 32,760), decodability, timeline insertion, and A/V duration drift (≤ 0.75 s). Audio/video duration difference was about 0.027 s. FFmpeg emitted Opus packet-header warnings but decoded PCM successfully; both attempts passed all assertions.

**Scope:** automated Chromium/FFmpeg evidence establishes audible-level decoded PCM and Chromium playback. It does not establish playback on iOS Safari, every third-party player, microphone devices, or production object storage. Those remain acceptance checks. The visualizer is VERIFIED in Chromium CI, not universally production-certified.

## Text-to-speech — IMPLEMENTED; CONTRACT-TESTED; REAL-PROVIDER OUTPUT BLOCKED

- Added ElevenLabs TTS through the provider text-to-speech endpoint, producing MP3 44.1 kHz/128 kbps.
- Added bounded text/voice/model/language validation, private speech_audio S3 persistence, authenticated durable job flow, configured per-1,000-character cost estimate, budget/quota enforcement, and explicit cost approval.
- Added browser controls, job polling, signed asset retrieval, MP3 decode/metadata preview, download, and insertion into the Audio Editor track list.
- Added contract tests for request construction, invalid input rejection, language/model selection, fail-closed pricing, private asset MIME validation, and adapter registration.
- GitHub Actions Python tests, compilation, offline migration validation, and JS syntax checks passed in run 51623611432.
- **Not verified with a real ElevenLabs artifact:** no API credential was supplied or used, no paid generation request was made, and no account-plan pricing was confirmed. Configure AI_SPEECH_PROVIDER=elevenlabs, AI_SPEECH_API_KEY (or ELEVENLABS_API_KEY), ELEVENLABS_TTS_COST_PER_1000_CHARS_USD, PostgreSQL, Redis worker and private S3 before live acceptance.

## Speech-to-text and forced alignment — IMPLEMENTED; LIVE PROVIDER ACCEPTANCE PENDING

The feature branch now contains a dedicated authenticated transcription subsystem, Scribe v3 word-level timestamp processing, a separate forced-alignment API workflow, durable PostgreSQL/RQ jobs, consent and cost gates, transcript editing, timeline seeking, and VTT/SRT export. This is implementation and contract/worker-test coverage, not proof of a successful live provider artifact. Do not describe it as production-verified until the real-provider and infrastructure acceptance steps below pass.
## Durable asynchronous provider polling — IMPLEMENTED; CI-VERIFIED

Provider generation now submits the external task once, persists its provider task ID and poll origin, and schedules delayed, attempt-scoped RQ status jobs. Each poll checks provider state once and schedules the next bounded-backoff check; it does not keep a worker occupied in a long sleep/poll loop. The RQ worker must run with `--with-scheduler`. A regression test verifies submission returns without sleeping and that the durable poll is scheduled.

Latest completed Python suite for the durable-polling change passed compilation, unit tests, offline PostgreSQL migration validation, and browser JavaScript syntax checks. CodeQL and Chromium visualizer checks are tracked separately until their latest runs complete.

**Boundary:** Durable FFmpeg rendering is now implemented on the feature branch using existing persistent job records, private source assets and Redis/RQ. CI and real background-worker artifact acceptance are pending. The legacy `POST /api/render-video` endpoint remains synchronous for compatibility. Scheduler outage reconciliation, stalled-job recovery and dead-letter operations remain outstanding.

## Implementation sequence

### Phase 0 — Stabilize and prove the baseline
- Fix visualizer audio and browser test harness.
- Add browser tests that verify both video and non-silent audio, not just container stream presence.
- Run the complete Python, JavaScript, migration, secret-scan and CodeQL suites.
- Capture current UI/API behavior and record known limitations.

### Phase 1 — Speech and transcript workflows
- Implement provider-backed TTS, transcription and forced alignment as distinct capabilities.
- Extend server-side pricing, provider registry, worker result handling and safe project asset persistence.
- Add UI flows for voice selection, preview/download, transcription editing, timestamped captions and alignment review.
- Add tests for provider error handling, cost approval, file size/type limits, timestamps, user ownership and decoded media.

### Phase 2 — Image and audio driven video
- Implement image-to-video using a provider endpoint that is currently documented and enabled for the selected account.
- Keep image/audio source consent scoped to owner, exact asset, provider, purpose and disclosure revision.
- Do not enable AI audio-to-video until a compatible provider adapter exists and is tested.
- Verify generated MP4 streams and source-to-output timing.

### Phase 3 — Audio and video post-production
- Build non-destructive multitrack audio operations and real mixdown.
- Verify durable FFmpeg rendering end-to-end with a real worker, private object storage, persisted MP4 decode/playback, cancellation and restart recovery; then add retry/reconciliation and dead-letter operations.
- Add captions, subtitle timing, audio ducking, transitions and export profiles.
- Verify every output with FFprobe/FFmpeg and playback tests.

### Phase 4 — Project durability and production readiness
- Complete media deletion, provider-side deletion where supported, retention controls and user export.
- Test restart recovery, worker crash recovery, backups, restore, isolation and quota enforcement.
- Provision staging only after credentials, PostgreSQL, Redis, private object storage, worker and monitoring are approved.
- Run real-provider acceptance tests with explicit spend limits.
- Release only after owner approval and documented rollback.

## Required release evidence

For each capability, maintain a table in the PR with:
- source commit and changed files;
- exact provider/model/API capability and plan restrictions;
- unit/contract tests versus real-provider tests;
- real artifact type, codec, duration, size and ffprobe output;
- browser/device and playback verification;
- persistence/reopen verification;
- cost estimate versus actual charge where available;
- security/ownership/consent checks;
- known limitations and blocked dependencies.

A failed or unrun test must remain visibly failed or pending. Do not convert missing evidence into a green status by weakening assertions.

## Current external dependencies

- Provider API credentials and plan eligibility for each selected capability.
- Operator-approved current pricing inputs and per-user/global spend limits.
- PostgreSQL, Redis/RQ worker, private S3-compatible storage and lifecycle/backup policy.
- HTTPS deployment configuration and production secrets.
- Real-browser/device access for Safari/WebKit and mobile-specific media capture/playback checks.
- Provider terms, privacy/retention, commercial-use and user-rights review.

## Current official API references

- ElevenLabs TTS: https://elevenlabs.io/docs/api-reference/text-to-speech/convert
- ElevenLabs Speech-to-Text: https://elevenlabs.io/docs/api-reference/speech-to-text/convert
- ElevenLabs Forced Alignment: https://elevenlabs.io/docs/api-reference/forced-alignment/create
- Runway Image-to-Video: https://docs.dev.runwayml.com/guides/using-the-api/
- Runway API endpoint reference: https://dev.runway.com/endpoints/image_to_video


## Speech-to-text and forced alignment hardening (2026-12-24)

The existing dedicated transcription subsystem is retained as the single source of truth: `transcription.py`, `transcription_worker.py`, `Transcript`/`TranscriptionJob` database records, and the Audio Editor UI. No parallel generic transcription job implementation is kept.

- Upgraded transcription requests to ElevenLabs **Scribe v3** with native word-level timestamps and speaker diarization.
- Preserved the dedicated durable RQ worker and transcript persistence workflow.
- Added server-side audio-duration probing through `ffprobe`; browser-supplied duration is not used for billing.
- Added fail-closed per-minute pricing and explicit approval for each metered operation:
  - `ELEVENLABS_STT_COST_PER_MINUTE_USD`
  - `ELEVENLABS_ALIGNMENT_COST_PER_MINUTE_USD`
  - `AI_COST_ESTIMATE_MARGIN`
- Added a two-step UI confirmation flow. The first request returns the server-calculated duration and estimate without storing the source or contacting ElevenLabs. A second request is required after explicit approval.
- Forced alignment re-reads the private source asset, probes its duration server-side, and requires a separate cost approval before queueing.
- Preserved owner/project scoping, provider consent records, consent locking before transfer, idempotency, durable job status, and failure recovery. Added an in-editor control to revoke the exact source asset's future transcription/alignment consent; the worker independently refuses jobs without persisted cost approval.
- Transcript edits invalidate prior timings; the editor now re-runs the actual ElevenLabs forced-alignment endpoint to refresh word and character timings. VTT/SRT export uses the returned word timings.

**Status:** IMPLEMENTED in code. Contract and worker tests cover timestamp validation, durable persistence, consent revocation, and cost-estimator behavior. On 2026-12-24, timestamp validation was further hardened to reject NaN/infinite word and character timings, enforce a server-probed source-duration bound (with a small provider tolerance), and reject non-finite alignment-loss values. Regression tests cover non-finite timestamps, out-of-duration word timings, and character timing validation. CI verification for these latest commits is pending. No live provider request or paid call was made. Production acceptance still requires a configured ElevenLabs key with Speech-to-Text, Forced Alignment and Models permissions; configured effective rates; PostgreSQL, Redis/RQ, private S3 storage, and `ffprobe`; plus a real transcript and alignment artifact inspection. Provider cost estimates use operator-supplied rates and a margin; actual billing may differ.


## Multitrack audio editor — synchronized playback and local WAV mixdown

The Audio Editor now exposes one shared project clock, per-track start offsets, gain, pan, mute and solo. Word-timed transcript tokens seek the same timeline and highlight during playback. The WAV export action now performs an actual browser-side `OfflineAudioContext` render of the audible project mix (rather than exporting only the first selected source): it applies track offsets, gain, pan, mute and solo, and emits stereo 44.1 kHz, 16-bit PCM WAV. Current guardrails: up to 16 tracks and a 3-minute project timeline per export, with a 256 MiB render-buffer ceiling. Chromium CI now checks the exported WAV's codec, channels, sample rate, duration and non-silent decoded PCM. This is a local mixdown, not yet a persistent server-side render job or a cloud-saved master artifact.


## Audio mix peak normalization — implemented; Chromium artifact acceptance added

The local multitrack WAV export now includes an explicit sample-peak normalization option (enabled by default) with −1, −3, and −6 dBFS targets. The export scans the rendered stereo mix, computes a single linked gain from the highest absolute sample across both channels, applies that gain during PCM16 encoding, and retains headroom at the selected sample-peak target. This is **not** LUFS loudness normalization, oversampled true-peak limiting, compression, EQ, or a full mastering chain; inter-sample peaks and perceived loudness are not guaranteed. The browser acceptance test checks that the default export reaches the expected −1 dBFS sample-peak range while preserving stereo 44.1 kHz PCM and non-silent decoded output.


## Forced-alignment character timestamp validation hardening

The alignment worker now validates character-level timestamps against the same server-probed source duration used for cost approval. It rejects non-finite or negative timestamps, end-before-start ranges, non-monotonic starts, implausibly long character spans, and timestamps beyond the source duration plus the existing two-second provider tolerance. Regression coverage now includes valid bounded characters, out-of-duration characters, non-monotonic ordering, and non-finite values. This prevents malformed provider character timing data from being persisted or used by downstream subtitle/editor features. This is contract/worker-level verification; live ElevenLabs acceptance remains pending.


## Visualizer browser-test scheduling hardening (2026-12-24)

The browser acceptance test no longer stops visualizer capture after a fixed 1.8-second wall-clock sleep. It waits until the actual source audio element has advanced to at least 1.5 seconds, then allows an additional 250 ms for MediaRecorder to flush video frames before stopping. This addresses CI scheduling variance where a fixed sleep could elapse before playback had meaningfully advanced, producing a valid but too-short WebM. The test retains its decoded PCM non-silence, clipping, minimum-duration, decoded-frame, A/V drift, browser-preview, and timeline assertions; no acceptance thresholds were weakened. Change committed as `ecce53d8dbd507e7fc750a2653e42405daf44168`. GitHub Actions run `51678907029` completed successfully: Python tests and Chromium visualizer acceptance both passed.


## Runway Gen-4 Turbo image-to-video — implemented; live provider acceptance pending

A separate image-to-video path is now implemented on the feature branch. It uses Runway's real `POST /v1/image_to_video` endpoint with `gen4_turbo`; it is not a text-to-video fallback and does not claim audio-to-video support. Users can upload a JPEG/PNG source image into private project storage, select it, review a purpose-specific disclosure, confirm rights and explicitly authorize Runway for that exact asset, then request a server-calculated estimate and separately confirm the cost before submission. The worker rechecks owner, project, media type, consent scope and revocation while holding the consent row lock across initial provider submission; only then does it create a 15-minute HMAC-signed HTTPS source-image URL served by a narrowly scoped REBIRTH media proxy. The proxy supports both HEAD and GET, checks the stored MIME type and byte count, and streams only the consented source image. Its HMAC token includes the exact consent-record ID, and every HEAD/GET rechecks that record is still active, so revocation blocks subsequent provider fetches. This avoids relying on S3 GET signatures to satisfy Runway's mandatory HEAD probe. Source images are limited to 16 MiB and signed URLs to 2,048 characters. Results are downloaded from the provider allowlist and persisted as private generated-video assets.

The request contract supports Gen-4 Turbo durations of 2–10 seconds and the documented pixel-ratio options. Pricing uses the published 5-credit/second rate at USD $0.01 per credit; the estimate is shown before the user can submit. The UI includes consent revocation. Automated tests cover request construction, duration/ratio validation, published-rate arithmetic and image-consent isolation from audio consent. The implementation is **not yet production-accepted**: CI for the latest commits must pass, and a real provider artifact must be generated and inspected with explicitly authorized credentials and credits. Runway account credits are required; no provider request or paid call has been made by this implementation work. The deployed REBIRTH `APP_BASE_URL` must be publicly reachable over HTTPS so Runway can fetch the short-lived proxy URL.
