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
| Text-to-speech | No registered speech-synthesis adapter or TTS workflow. | Real speech output with selectable voice/model/language, preview, download, project asset save/reopen, cost estimate and clear TTS-vs-singing labels. Validate decoded audio and duration. |
| Text-to-music | ElevenLabs Music adapter for instrumental and lyric-led full-song generation. | Real instrumental and sung-song acceptance runs; verify audio decode, duration, sample rate, vocal presence and lyric intelligibility. Never claim isolated vocal stems from a mixed song. |
| Audio studio | Browser microphone recording, track import/preview, simple WAV conversion/export. | Reliable recording and playback; non-destructive edits; multitrack timeline; gain/pan, fades, trim, split, crossfade, effects, mixdown and WAV/MP3 export. Verify actual decoded outputs, clipping and channel count. |
| Speech-to-text | No registered transcription adapter or UI workflow. | Real transcription with language, timestamps, optional diarization, editable transcript and project persistence. Validate timestamp monotonicity and media duration bounds. |
| Forced alignment | No registered alignment adapter or UI workflow. | Align supplied transcript to owned audio; persist word/character timings; expose alignment confidence/loss and warn that sung lyrics may align less reliably than speech. |
| Text-to-video | Runway text-to-video adapter and job orchestration on feature branch. | Real MP4 generation, provider task lifecycle, cancellation semantics, private asset persistence, decode/ffprobe validation, aspect ratio/duration checks and cost disclosure. |
| Image-to-video | No registered image-to-video adapter/workflow. | Accept an owned image asset, validate format/size, disclose external transfer, submit a compatible provider job, persist output, and verify playable video. |
| Audio-to-video | Local non-AI Web Audio/canvas visualizer; provider consent foundation but no compatible audio-to-video adapter. | Repair and verify audio-bearing visualizer; then implement a separately labelled AI audio-to-video provider only if an actual supported API exists. Verify sync and audio presence. |
| Video studio | Browser timeline/preview and synchronous FFmpeg render endpoint; visualizer creates WebM. | Timeline editing, clip trim/order, transitions, audio mixing, captions/subtitles, aspect ratios, asynchronous durable render jobs, MP4/H.264 + AAC output, retries and decode verification. |
| Projects | Local browser project metadata plus feature-branch authenticated PostgreSQL manifests, revisions and private asset foundations. | Durable project recovery, media asset relinking, version restore, deletion/export, owner isolation, restart recovery and backup/restore drills. |
| Deployment/security | Feature-branch auth, job, storage, consent and migration foundations. Production remains unchanged. | Staging-first infrastructure, secrets validation, migrations, worker health, observability, retention/deletion, rate limits, security scans, rollback and real-device acceptance. |

## Immediate repair: visualizer audio — VERIFIED IN CHROMIUM CI

The recording path connects the source media element directly to the MediaStreamDestination, while the analyser remains responsible for visualization and normal playback. Runtime checks reject missing or non-live audio/video tracks. The timeline uses the actual recorded duration, not the full source duration.

**GitHub Actions run 51623795735, browser-visualizer job 159565902922 — PASS, two consecutive captures after the stop-order correction.** Chromium recorded a WebM from the selected audio source, previewed it, downloaded it, decoded it with FFmpeg, and inspected stream metadata with ffprobe.

| Measurement | Capture 1 | Capture 2 |
|---|---:|---:|
| Source audio duration | 4.00 s | 4.00 s |
| Decoded audio duration | 1.80 s | 1.86 s |
| Decoded video duration | 1.833 s | 1.867 s |
| Audio RMS (16 kHz mono PCM) | 6,954.33 | 6,959.20 |
| Audio peak (16-bit PCM) | 10,091 | 10,091 |
| WebM size | 349,999 bytes | 358,907 bytes |
| Browser playback advance | 0.412 s | 0.411 s |
| Streams | VP9 video + Opus audio | VP9 video + Opus audio |
| Browser runtime errors | 0 | 0 |

Both recordings passed non-silence (RMS > 100), clipping guard (peak < 32,760), decodability, timeline insertion, and A/V duration drift (≤ 0.75 s). Audio/video duration difference was about 0.033 s and 0.007 s. FFmpeg emitted an Opus packet-header warning at end-of-stream but decoded PCM successfully and exited successfully; this matches a documented spurious EOF parser warning fixed upstream in FFmpeg commit 618fc15e (https://mail-archive.com/ffmpeg-cvslog%40ffmpeg.org/msg68767.html). Both attempts passed all assertions.

**Scope:** automated Chromium/FFmpeg evidence establishes audible-level decoded PCM and Chromium playback. It does not establish playback on iOS Safari, every third-party player, microphone devices, or production object storage. Those remain acceptance checks. The visualizer is VERIFIED in Chromium CI, not universally production-certified.

## Text-to-speech — IMPLEMENTED; CONTRACT-TESTED; REAL-PROVIDER OUTPUT BLOCKED

- Added ElevenLabs TTS through the provider text-to-speech endpoint, producing MP3 44.1 kHz/128 kbps.
- Added bounded text/voice/model/language validation, private speech_audio S3 persistence, authenticated durable job flow, configured per-1,000-character cost estimate, budget/quota enforcement, and explicit cost approval.
- Added browser controls, job polling, signed asset retrieval, MP3 decode/metadata preview, download, and insertion into the Audio Editor track list.
- Added contract tests for request construction, invalid input rejection, language/model selection, fail-closed pricing, private asset MIME validation, and adapter registration.
- GitHub Actions Python tests, compilation, offline migration validation, and JS syntax checks passed in run 51623611432.
- **Not verified with a real ElevenLabs artifact:** no API credential was supplied or used, no paid generation request was made, and no account-plan pricing was confirmed. Configure AI_SPEECH_PROVIDER=elevenlabs, AI_SPEECH_API_KEY (or ELEVENLABS_API_KEY), ELEVENLABS_TTS_COST_PER_1000_CHARS_USD, PostgreSQL, Redis worker and private S3 before live acceptance.

## Speech-to-text and forced alignment — NOT IMPLEMENTED

Provider capability enums exist, but no complete transcription or alignment adapter, source-asset transfer flow, timestamp validation, durable transcript model, editor controls, or cost estimator has been delivered. Do not enable these capabilities until the vertical slice and tests exist.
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
- Move FFmpeg rendering to durable background jobs with progress, cancellation, retry/recovery and bounded resource use.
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


## Speech-to-text implementation update (2026-12-24)

- Implemented an ElevenLabs Scribe v3 adapter using the official `POST /v1/speech-to-text` multipart endpoint with `timestamps_granularity=word`, optional language selection and speaker diarization.
- Added strict response validation for transcript text, token types, monotonic start times, non-negative intervals, and audio-duration bounds. Spacing and audio-event tokens are preserved; native word timestamps are not relabelled as forced alignment.
- Added a durable job flow using the existing authenticated job queue, source-asset ownership/project checks, private S3 object reads, and private JSON transcript artifacts.
- Added provider-, asset-, and purpose-specific consent for `speech_to_text`. Consent is recorded server-side, checked during estimate/submission, and rechecked under a row lock immediately before transfer. Revocation is supported by the existing consent endpoint.
- Added fail-closed pricing using `ELEVENLABS_STT_COST_PER_MINUTE_USD`; no provider submission is allowed without configured pricing and explicit cost confirmation.
- Connected the Audio Editor transcription panel to private upload, estimate/approval, durable job polling, transcript retrieval, word timing display, VTT/SRT export, and versioned private transcript edit uploads.
- Added contract tests for valid word/spacing/event tokens, malformed response data, out-of-order and out-of-bounds timestamps, and private JSON artifact storage.

**Status:** IMPLEMENTED in code; contract tests added. Not yet CI-verified or live-provider verified. No ElevenLabs API key was used and no paid transcription request was made. Corrected-text forced alignment remains NOT IMPLEMENTED; Scribe's native word timestamps are the only timing source currently available. The user-provided browser duration is currently used for the cost estimate; server-side media-duration probing must be completed before treating metered-cost protection as production-grade. Live S3, worker, consent-revocation race, browser editor, and real transcript artifact verification remain outstanding.
