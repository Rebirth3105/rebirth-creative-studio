# Authentication and session configuration

The branch includes invite-only account creation, Argon2id password hashing, signed 12-hour session tokens, database-backed session revocation, HttpOnly session cookies, and double-submit CSRF protection.

## Required server configuration

- `DATABASE_URL`: PostgreSQL connection URL.
- `AUTH_SECRET_KEY`: generate a unique random value with at least 32 characters; never commit it.
- `APP_BASE_URL`: the canonical HTTPS application URL. This controls the Secure cookie attribute.
- `REGISTRATION_INVITE_CODE`: a strong random invite code. If absent, registration is disabled.
- `REDIS_URL`: required for distributed rate limiting in production. Without Redis, a process-local development fallback is used and is not suitable for multi-instance production.

## Endpoints

1. `GET /api/auth/csrf` obtains a CSRF token and sets the readable CSRF cookie.
2. `POST /api/auth/register` creates an account only when a valid invite code is configured and supplied. Passwords must be 12–128 characters.
3. `POST /api/auth/login` authenticates an existing account.
4. `GET /api/auth/me` returns the authenticated account identifier and email.
5. `POST /api/auth/logout` revokes the database session and clears both cookies.

For register, login, and logout, send the CSRF cookie value in the `X-CSRF-Token` request header. The session cookie is HttpOnly and is never returned in JSON. The database stores only a SHA-256 digest of the signed session token, allowing server-side revocation.

## Current limitations

- Registration is invite-only but does not yet verify email ownership.
- The My Projects page includes a basic invite-only sign-in/register UI. There is no email verification, password reset, MFA, administrator role, or account deletion workflow.
- Versioned project-manifest HTTP endpoints are protected by owner filtering and support safe local import, optimistic concurrency, history, and restore. Provider-job estimate, submit, status, and cancellation endpoints are protected by owner filtering and CSRF on mutations. Asset metadata and short-lived signed-download endpoints enforce owner filtering. Upload, deletion, and user-upload consent workflows are not yet exposed. Do not treat the existence of authentication endpoints as proof that all studio operations are protected.
- Provider job submission additionally requires a server-calculated estimate, explicit cost confirmation, AI_USER_DAILY_BUDGET_USD, and active-job limits. OpenAI and ElevenLabs pricing inputs must be configured; Runway uses the documented credit schedule.
- Configure exact `ALLOWED_ORIGINS` for any cross-origin frontend; wildcard origins are rejected. Configure matching S3 bucket CORS for signed POST/GET requests.
- Configure Redis before production use; the in-memory rate limiter is only a single-process fallback. No live database, Redis, S3 bucket, or provider credentials have been provisioned.
