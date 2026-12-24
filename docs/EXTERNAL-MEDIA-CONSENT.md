# External media consent and local audio visualizer

## Local audio-reactive visualizer

The Video Editor includes a conventional, browser-local audio visualizer. It uses the Web Audio API analyser to inspect the selected track's live frequency/time-domain samples, draws animated frames to a canvas, and records the canvas plus the actual audio output with `MediaRecorder`.

- Output: browser-supported WebM video with an Opus audio track.
- The visualizer does not call an AI provider and does not transfer audio to an external service.
- The resulting WebM is added to the Video Editor's clip list and can be downloaded.
- The entry point is available from the Dashboard, Audio Editor, and Video Editor. A saved project audio asset can be reopened from private cloud storage into the local visualizer.
- When signed in with a cloud project and private S3 storage configured, the user can separately upload the finished visualizer video to their private project storage.
- This is a visualizer, not generated footage, text-to-video, lip-sync, or beat-accurate scene editing.
- Browser support for canvas capture and MediaRecorder varies. Unsupported browsers receive an explicit error instead of a fake export.

## Provider-specific external-media consent

Private project storage permission and external AI processing authorization are different actions.

### API

- `GET /api/assets/consent-policies?purpose=audio_to_video`
  - Requires an authenticated session.
  - Returns the currently configured `AI_AUDIO_TO_VIDEO_PROVIDER` disclosure only when a reviewed disclosure is available for that provider.
  - Returns no providers when no audio-to-video provider is configured.
  - Disclosure includes the provider name, data categories, processing purpose, privacy-policy URL, retention caveat, immutable consent version, and server-calculated SHA-256 hash.
- `POST /api/assets/consents`
  - Requires authentication and CSRF.
  - Requires a verified, owner-controlled audio asset.
  - Requires both explicit external-processing authorization and rights confirmation.
  - Only accepts the currently configured audio-to-video provider and the `audio_to_video` purpose.
  - Stores the provider, exact asset, purpose, disclosure version/hash, rights confirmation, and grant timestamp.
  - A new grant supersedes an earlier active grant for the same scope while retaining its audit history.
- `GET /api/assets/consents?asset_id=<uuid>`
  - Lists only the authenticated user's consent records.
- `POST /api/assets/consents/{consent_id}/revoke`
  - Requires authentication and CSRF.
  - Revokes future use of that exact consent record. It cannot recall a file already transferred to a provider.

### Server-side enforcement

The API checks consent for `audio_to_video` jobs during estimate and submission. The worker checks again immediately before the provider transfer. The worker locks the job and consent rows while the provider's initial submission request is in flight; a concurrent revocation waits for that short transaction. If revocation commits first, the transfer is denied. If provider submission commits first, revocation applies to future submissions and cannot recall data already transferred. The check requires an active record matching the authenticated owner, same project, exact asset ID, provider ID, purpose, current disclosure version/hash, and rights confirmation. A UI checkbox alone is not authorization. Consent for another provider, asset, or purpose does not satisfy the check.

There is currently no registered real audio-to-video provider adapter. Consequently, a consent record is only an auditable authorization foundation; it does not enable a generation job. The adapter registry will continue to return an unavailable response until a compatible real provider adapter is implemented and configured.

### Provider retention and privacy

The disclosure links to each provider's privacy policy and explicitly states that provider-side retention is governed by the provider's current policy and account terms. REBIRTH does not promise a provider retention period or provider-side deletion that it cannot enforce. Before enabling a provider, operators must review its current API terms, data processing terms, training controls, retention controls, regional processing, and commercial-use rights for the exact account plan.

Current reviewed disclosure identifiers:

- Runway: `runway` — https://runwayml.com/privacy-policy
- OpenAI: `openai` — https://openai.com/policies/privacy-policy/
- ElevenLabs: `elevenlabs` — https://elevenlabs.io/privacy

The configured provider must be one of these reviewed identifiers to receive a disclosure. If the provider is unknown, the policy endpoint fails closed.

## Configuration

Set the provider selection only after the provider and its API terms have been reviewed:

```env
AI_AUDIO_TO_VIDEO_PROVIDER=runway
AI_AUDIO_TO_VIDEO_API_KEY=replace-with-server-side-secret
```

The example is not evidence that Runway currently supports the exact audio-to-video capability required by REBIRTH. The provider adapter must independently implement and pass capability/health validation. Keep all keys server-side.

## Tests

The consent tests cover:
- policy discovery and unconfigured-provider behavior;
- explicit authorization and rights confirmation;
- asset/provider/purpose scoping;
- server-side job estimate denial without consent;
- worker-side revalidation and refusal after consent revocation;
- revocation preventing future use.

They use SQLite and test-only database fixtures. They do not send real media to any external provider. Real audio-to-video generation, provider-side retention behavior, and end-to-end transfer cancellation remain unverified.
