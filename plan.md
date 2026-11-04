# Platform Backend — Review & Improvement Plan

## 1. How the workflow works today

The platform has three roles: **Shipper** (importer), **Transporter** (truck company) and **CS** (our staff, acting as the broker).

| # | Who | Step | Status after |
|---|---|---|---|
| 1 | CS | Creates the organization and its users. There is no self-signup. | — |
| 2 | Shipper / Transporter | Upload KYC documents (trade licence, contact ID; libre, driver ID and licence). CS approves them. | doc `approved` |
| 3 | Transporter | Adds trucks, drivers, GPS devices and price quotes (route × weight × truck type × container size). | quote `active` |
| 4 | Shipper | Creates a shipment, adds containers, uploads the Bill of Lading and Packing List. | `created` |
| 5 | Shipper | Requests a price. | `price_requested` |
| 6 | CS | Sees suggested transporters (quote match, then nearest available truck by GPS). Creates ship items that group containers per transporter at a price. Returning containers get +10,000 ETB. | — |
| 7 | CS | Confirms the price. | `priced` |
| 8 | Shipper | Picks which ship items to accept. The rest are deleted. The system creates a commission bill per transporter: 3% + 15% VAT. | `accepted_by_shipper` |
| 9 | Transporter | Pays the commission by Telebirr, or uploads a manual receipt that CS confirms. | item `started` |
| 10 | Transporter | Assigns a truck (needs an approved libre; a 40ft container needs a flatbed) and a driver. GPS51 tracking starts. | — |
| 11 | Transporter | Uploads proof of delivery, POD of documents, and the interchange document if the container is returning. Then marks the item delivered. | item `delivered` |
| 12 | System | When every item is delivered, the shipment completes and the shipper gets an email. | `completed` |

Emails go out through SQS and Lambda. There is a public tracking page by tracking number.

## 2. Critical problems to fix first

### Security and data leaks
1. **Shippers can see other shippers' priced shipments and prices.** `GET /ship-item/shipper` and `GET /ship-item/{id}/shipper` use the "user-aware" repository, which doesn't filter by organization (`src/repositories/dependencies.py:33`).
2. **Any transporter can read any ship item's documents** via `GET /ship-item/{id}/documents/`. Nothing checks that the transporter owns the item. The same gap exists on the GET, PATCH and DELETE routes for a single document.
3. **CORS accepts every origin with credentials** in one mode (`src/main.py:288`), and the JWT secret falls back to `"dev-secret-key"` if none is configured.
4. **Payments are only mocked.** There's no real Telebirr integration, no callback signature check, and no protection against the same payment being processed twice.

### Workflow bugs
5. **Trucks and drivers are never released after delivery.** `mark_as_delivered` doesn't reset `assigend`, so every truck and driver is locked forever after its first trip.
6. **The shipper's "priced items" view has wrong totals and drops items.** Each transporter's total price is added twice (`src/api/endpoints/ship_item.py:183` and `:188`), and the group is reset on every item because of an indentation bug (line 173).
7. **There are no database transactions.** `accept_ship` commits about 10 times in a row. If anything fails halfway, the shipment is left half-accepted with orphaned payments. A `@transactional_endpoint` decorator exists but is commented out.
8. **The shipment status never moves through the middle stages.** `ALLOCATED`, `READY_FOR_PICKUP`, `IN_TRANSIT` and `DELIVERED` are never set. A shipment sits at `accepted_by_shipper` until it suddenly becomes `completed`.
9. **Shipment documents are auto-approved on upload.** The Bill of Lading and Packing List get `APPROVED` the moment they're uploaded, so the required-document check before price request does nothing.
10. **Containers the shipper doesn't accept disappear.** They're silently unlinked from the shipment and stay in `priced` status.
11. **Payment fulfillment shares one database session across all requests**, opened when the module loads (`src/services/payment_fulfillment_service.py:6`). That gives stale data and is not thread-safe.
12. **Business rules are hard-coded:** the 3% commission, 15% VAT, 10,000 ETB returning fee and the location list. Changing any of them means a code change and a redeploy.
13. **There are only 23 tests.** The project folder also holds about 100 one-off fix/seed/debug scripts and SQL patches, which suggests problems have been fixed by hand in the database.

## 3. Features that would cut the biggest business headaches

### Tier 1: biggest wins for the Ethiopian market
- **SMS and Telegram notifications in Amharic and English.** Drivers and many shippers don't read email.
- **A driver mobile flow.** The driver logs in with phone and OTP, sees the trip, presses "Picked up", "At Galafi", "At Modjo", "Delivered", and photographs the POD. This replaces the transporter typing it all in afterwards.
- **Real payments:** Telebirr with callbacks, plus CBE Birr, Chapa and M-Pesa, and auto-matched bank transfers.
- **Tender and bidding.** Transporters bid on a shipment within a deadline instead of CS building every item by hand. This is where most CS time goes today.
- **Milestones on the Djibouti corridor.** Port gate-out, Galafi border, Modjo dry port and customs clearance, each with a timestamp. The shipper should see "where is my container" without calling anyone.

### Tier 2: operations and money
- **Container detention and demurrage tracking.** Track free days and the return deadline for the empty container to Djibouti, with alerts before charges start.
- **Transporter settlement:** freight invoices, payouts and a statement per transporter. Today only the commission is tracked.
- **Configurable pricing.** Commission, VAT, returning fee and fuel surcharge become database settings. Locations become a table instead of a fixed list.
- **Alerts:** document expiry for libre, licence and insurance, GPS offline, a truck stopped too long, or a delivery running late against `delivery_date`.
- **Ratings and scorecards** for transporters (on-time rate, damage claims), fed into the suggestion ranking.
- **Incidents and claims:** breakdown, accident, damage, with photos.

### Tier 3: platform
- Dashboards and KPIs: shipments in flight, revenue, commission collected, truck utilisation.
- Shipper and transporter self-registration with KYC review.
- Repeat bookings and templates for regular routes.
- Shipper-scoped API keys for large importers.

## 4. Suggested order

1. **Sprint 1, stabilize:** fix problems 1–11, add transactions, a proper status state machine, and tests for the full flow.
2. **Sprint 2:** move business rules into config, real status milestones, SMS and Telegram notifications, release trucks and drivers.
3. **Sprint 3:** driver app endpoints, real Telebirr and other payments.
4. **Then:** bidding, detention and demurrage, settlements, dashboards.

## 5. Sprint 1 progress (2026-10-30)

Done (code compiles and the app loads; **not yet tested against a database**):
- Problems 1–11 fixed. Shared status rules in `src/domain/ship_status.py`; new ship item status `picked_up` and endpoint `PATCH /ship-item/{id}/mark-as-picked-up`.
- One-commit transactions via `src/core/db/unit_of_work.py` for accept, price request/confirm, delete and manual payment confirmation; emails sent after commit.
- Telebirr payments now actually get marked paid (the `dispatch_shipment` job) and only once.
- CS review of Bill of Lading / Packing List: `PATCH /cs/ship-documents/{id}`.
- Removed the public `/auth/captcha-test` endpoint (it created a fixed reset code for user 1).
- Secrets removed from `pytest.ini`; tests refuse to run unless the database name ends in `_test`.

Still to do:
- End-to-end tests for the full flow, then run them on a real `_test` database.
- Auth hardening: login rate limiting/lockout, reset codes tied to the account with attempt limits and secure randomness, refresh token rotation and revocation, `secure` cookies.
- Outbox for emails (an email is lost if SQS publish fails after commit).

Before the next DEV deploy: set `CORS_ORIGINS` to the real frontend URLs and a `JWT_SECRET_KEY` of 32+ random characters, or the app will refuse to start / block the frontend.

## 6. Phase 2: competitive features (2026-10-30)

Built and wired; compiles, the app loads (265 routes, 19 jobs), migration renders to SQL. **Not yet run against a database.**

| Area | What | Main endpoints |
|---|---|---|
| Pricing & matching | Instant estimate, auto-offer to top 3 (first accept wins), backhaul, contract rates; commission/VAT/returning fee configurable (`PRICING_*`) | `/pricing/*`, `/cs/ship/{id}/auto-offer`, `/matching/*`, `/cs/pricing/contract-rates` |
| Finance | Transporter payables (48h SLA), payouts, shipper invoices + credit terms, fuel advances, cargo insurance, quote PDF + recorded acceptance | `/finance/cs/*`, `/finance/transporter/*`, `/finance/shipper/*` |
| Tracking | Geofences + automatic milestones, ETA + late alerts, route-deviation / night-stop alerts, driver scorecards, public timeline | `/cs/tracking/*`, `/tracking/shipper/*`, `/tracking/transporter/*`, `/track/{tn}/timeline` |
| Customs & compliance | Clearing-agent role, customs status, demurrage/detention countdown, compliance calendar (blocks expired trucks/drivers), document ZIP | `/customs/*`, `/demurrage/*`, `/compliance/*`, `/document-vault/*` |
| Notifications & trust | SMS (AfroMessage) + Telegram in Amharic/English, Telegram bot, tracking-link sharing, two-way ratings, verified badge | `/notifications/*`, `/webhooks/telegram/{secret}`, `/ship/{id}/share-tracking`, `/ratings/*` |
| Auth | Login lockout + IP throttle, safe password reset, rotating revocable refresh tokens, secure cookies; secrets redacted from audit_log | `/auth/*` |

Migration: `alembic/versions/20261030T120000_3c1f0a7e9b42_marketplace_features.py` (33 new tables, `otp` columns, `location_log` indexes). It retires all outstanding password-reset codes.

Before going live:
- Run the migration and the tests on a `*_test` database; then on DEV.
- Frontend: password-reset confirm needs `email`; new captcha after every failed login; access tokens last 60 min (call `/refresh` on 401); users log in once after deploy; `AUTH_COOKIE_SAMESITE=none` if frontend and API are on different sites.
- Schedule jobs (self-hosted: `src/scheduler.py` does this; on AWS: EventBridge → SQS): `expire_load_offers` 5 min, `compliance_sync` hourly, daily `payout_sla_check`, `demurrage_check`, `compliance_reminders`, `expire_contract_rates`, `driver_scorecard_backfill`.
- Check one real GPS51 `raw_payload` for the speed unit and set `TRACKING_GPS_SPEED_UNIT`; seed geofences (`POST /cs/tracking/geofences/seed-defaults`) and refine their approximate coordinates.
- Partners/credentials: AfroMessage token + sender ID, Telegram bot token + webhook secrets, payout provider (bank/Telebirr B2C), insurer.

Not built yet: real payout provider integrations, turning a confirmed Telegram POD photo into a document, phone verification by OTP, deferred (instead of skipped) quiet-hours SMS, "GPS offline" alert, email outbox.

## 7. Phase 3 and the shipper app (2026-10-31)

Backend (branch `feature/marketplace-platform`, migration `4d2e1b8f6c53`): driver app (phone + SMS code), self sign-up with KYC review and an approval gate, payout accounts and rails (Telebirr B2C / CBE Birr pending official specs, bank batch files), incidents and claims, shipment templates, dashboards, SQS outbox, deferred quiet-hours SMS, phone verification, Telegram POD → document, GPS-offline alerts.

Shipper app (repo `shipper`, branch `feature/marketplace-features`): auth fixes (token key bug, shared refresh incl. native), sign-up and onboarding, all new shipment features, finance, demurrage, customs, document vault, claims, ratings, settings, dashboard home. Type check and ESLint pass; not yet run against a backend.

Deployment settings:
- Public tracking lives on the **marketing website**: set backend `PUBLIC_BASE_URL` and shipper `NEXT_PUBLIC_PUBLIC_BASE_URL` to it, and add the marketing domain to `CORS_ORIGINS` (it calls `/api/v1/track/{tn}` and `/api/v1/track/{tn}/timeline`).
- Secrets Manager: `CORS_ALLOWED_ORIGINS` now maps to `CORS_ORIGINS` (it was silently ignored before). New secret keys are listed in `src/load_secrets.py`.
- Schedule `dispatch_outbox` (1 min), `flush_deferred_notifications` (15 min), `reconcile_payouts` (15 min) in addition to the jobs in section 6.

Known gaps:
- 100 translation keys were already missing in am/so/ti/om before this work (rejected-items tab, upload modal, some document types); so/ti/om text added in this round needs native review.
- Shipper "proof of payment" upload uses a `proof_of_payment` document type the backend doesn't have (likely on another backend branch).
- Small API improvements requested by the frontend: tracking numbers on invoice lines, container numbers in `containers_missing_free_time`, download URLs in the document vault listing, multi-status ship filter.

## 8. All four apps updated (2026-11-01)

| Repo | Branch | Key commits | Checks |
|---|---|---|---|
| platform-backend | `feature/marketplace-platform` | proof of payment `256311b`, back-office fixes `4af3cf3`, migration head `5e3f2c9a7d64` | compiles, app loads (358 routes), migrations render to SQL |
| shipper | `feature/marketplace-features` | `3264450`, `94f6e52` | tsc 0 errors, ESLint clean |
| transporter | `feature/marketplace-features` | your WIP `c9c9d46`, ours `eb180bf`, PoP wiring `c34f6e6` | tsc 0 errors; 22 older ESLint errors in untouched files |
| back-office | `feature/marketplace-features` (from `WP-274…`) | your WIP `93fb472`, ours `d4883f3` | tsc 0 errors, ESLint clean |

Nothing is pushed; `main` (and `WP-274…`) are untouched. Nothing has been run against a database or a running backend yet.

Decisions needed:
- **Proof of payment vs platform payouts:** a shipment paid directly (proof of payment) still creates a platform payable and invoice line on delivery. Recommended: a per-shipper / per-shipment "pays directly" flag that skips platform invoicing and payouts.
- Credit terms have no `notes` in the API response, so the back-office can't show existing notes.

## 9. Self-hosting in Ethiopia (2026-11-04)

Decision: no AWS; the backend runs on a server in Ethiopia (Data Protection Proclamation 1321/2024 restricts moving personal data abroad). Guide: `docs/self-hosting.md`.

- `docker-compose.prod.yml`: nginx (TLS, Let's Encrypt), api (uvicorn), worker, scheduler, PostGIS 16, SeaweedFS (S3-compatible file storage), one-shot migrate, nightly `pg_dump` + uploaded-files archive. Settings: `.env.production.example`.
- Files: `STORAGE_BACKEND=selfhosted` (S3 API, path-style; bucket auto-created; presigned URLs signed for `S3_PUBLIC_ENDPOINT_URL`).
- Jobs: `QUEUE_BACKEND=postgres` (`job_queue` table, migration `7a5b4e1c9f86`). `SQSClient` now delegates to it, so callers are unchanged. `python -m src.worker` retries with backoff and dead-letters; `python -m src.scheduler` replaces EventBridge (schedules in `src/scheduler.py`, override with `SCHEDULE_<JOB>`).
- Secrets: `.env.production` (`SECRETS_BACKEND=env`). Tracing only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.
- AWS still works (`STORAGE_BACKEND=s3`, `QUEUE_BACKEND=sqs`, `SECRETS_BACKEND=aws`); inside Lambda those are the defaults.

Still to decide: domain names, server provider and size, where off-server backups go.

## 10. Open questions

- Is CS meant to review and approve the Bill of Lading and Packing List, or is auto-approval intended?
- When a shipper accepts only some ship items, what should happen to the remaining containers: re-price, return to `created`, or cancel?
