# Document verification (no-AI version) — shared contract

Goal: CS stops reading every document. The uploader types a few key fields, the backend runs automatic
checks, rules decide whether a document can be auto-approved, and CS works one review queue that shows
the checks next to the document. AI/OCR extraction is a later, pluggable step (`extraction_provider`,
default `"none"`).

All four codebases (backend, shipper, transporter, back-office) build against this file. Field names
and paths here are the contract — don't rename them.

## 1. What gets verified

`subject_type` values and the documents they cover:

| subject_type | Underlying record | doc_type values | Uploaded by | Decided by |
|---|---|---|---|---|
| `org_document` | `document` (organization / truck / driver docs) | `trade_licence`, `authorised_contact_person_company_id`, `libre`, `driver_id`, `driver_license` (`other` = no checks, always review) | shipper / transporter | CS (or rule) |
| `ship_document` | `ship_document` | `bill_of_lading`, `packing_list` (`other` = review) | shipper | CS (or rule) |
| `manual_payment` | `payment` (manual confirmation request) | `commission_receipt` | transporter | CS (or rule) |

Proof of payment is NOT in the CS queue (the transporter reviews it).

## 2. Declared fields (typed by the uploader)

Sent on the existing upload endpoints as ONE optional multipart form field `declared_fields` = a JSON
string (object). Optional so old clients keep working (no declared fields ⇒ checks that need them are
`skipped` and the document goes to review). Dates are `YYYY-MM-DD`.

| doc_type | declared_fields keys |
|---|---|
| `trade_licence` | `licence_number` (str), `tin` (10 digits), `registered_name` (str), `expiry_date` |
| `authorised_contact_person_company_id` | `id_number`, `full_name`, `expiry_date` (optional) |
| `driver_id` | `id_number`, `full_name`, `expiry_date` (optional) |
| `driver_license` | `licence_number`, `licence_class` (str), `expiry_date` |
| `libre` | `plate_number`, `vin`, `owner_name` |
| `bill_of_lading` | `bl_number`, `container_numbers` (list of str), `consignee_name`, `vessel_name` (optional), `port_of_loading` (optional) |
| `packing_list` | `container_numbers` (list of str), `total_gross_weight_kg` (number) |
| `commission_receipt` | `reference_id`, `amount` (number, ETB), `bank` (`cbe` \| `telebirr` \| `cbe_birr` \| `awash` \| `dashen` \| `abyssinia` \| `other`), `account_suffix` (optional, last 8 digits — CBE needs it for lookup), `paid_on` (date) |

Existing endpoints that gain `declared_fields`:
- `POST /organization/documents` (org docs), `POST /truck/{id}/documents`, `POST /driver/{id}/documents`
  and their PATCH (re-upload) variants
- `POST /ship/{ship_id}/documents/` (BL / packing list) and its re-upload path
- `PATCH /transporter/manual-confirmation-request` (commission receipt) — also accepts `amount`, `bank`,
  `account_suffix` as plain form fields (in addition to the existing `reference_id`, `date`, file)

Document responses from those endpoints (and their list endpoints) gain an optional `verification`
summary object (see §5) so the uploader sees problems immediately (e.g. "container MSKU1234565 has an
invalid check digit") and can fix them before CS ever looks.

## 3. Automatic checks

Each check result: `{"code": str, "status": "pass"|"warn"|"fail"|"skipped", "message": str, "details": {}}`.
`message` is English; frontends translate by `code` + `status` and fall back to `message`.

| code | Applies to | Rule |
|---|---|---|
| `required_fields` | all | declared fields present for the type (missing ⇒ `fail`, none sent ⇒ `skipped`) |
| `expiry_valid` | types with `expiry_date` | past ⇒ `fail`; within 30 days ⇒ `warn` |
| `tin_format` | trade_licence | exactly 10 digits |
| `tin_matches_org` | trade_licence | equals the TIN stored at onboarding (if any) |
| `name_matches_org` | trade_licence, bill_of_lading (consignee), libre (owner) | fuzzy ratio ≥ 0.80 vs organization name ⇒ pass; 0.6–0.8 warn; else fail |
| `name_matches_person` | driver_id, driver_license, contact ID | fuzzy match vs driver / user name |
| `licence_unique` | trade_licence, driver_license | number not used by another organization / driver |
| `container_check_digit` | bill_of_lading, packing_list | ISO 6346 check digit valid for every container |
| `containers_match_ship` | bill_of_lading, packing_list | declared set == containers on the ship (missing/extra listed in details) |
| `bl_unique` | bill_of_lading | BL number not on another ship |
| `weights_match_ship` | packing_list | total within 5% of the sum of container gross weights |
| `plate_vin_match_truck` | libre | plate and VIN match the truck record; VIN is 17 chars without I/O/Q |
| `amount_matches_payment` | commission_receipt | amount == payment.total (± 1 ETB) |
| `reference_unique` | commission_receipt | reference not used on another payment |
| `payment_date_plausible` | commission_receipt | not in the future, not before the payment was created − 1 day |
| `file_duplicate` | all | same file SHA-256 already used by a different organization ⇒ `fail`; same org other record ⇒ `warn` |
| `external_bank_lookup` | commission_receipt | provider-based lookup (§4); `skipped` when disabled |
| `external_carrier_lookup` | bill_of_lading | provider-based lookup (§4); `skipped` when disabled |

`risk_level`: `high` if any `fail`, `medium` if any `warn` or a required check `skipped`, else `low`.

## 4. External lookups (providers, OFF by default)

Settings (env, prefix `VERIFICATION_`): `BANK_LOOKUP_PROVIDER` = `none` | `http_proxy`
(`BANK_LOOKUP_PROXY_URL` — a small service inside Ethiopia, because Telebirr receipt pages are reachable
only from Ethiopian networks); `CARRIER_LOOKUP_PROVIDER` = `none` | `http` (`CARRIER_LOOKUP_URL`,
`CARRIER_LOOKUP_API_KEY`). `none` ⇒ check `skipped`. Lookups never block an upload: run in the
background job, timeout 10 s, failures ⇒ `warn` with the error.

## 5. Verification record

Table `document_verification` (one active record per subject; re-upload supersedes the old one):

```
id, subject_type, subject_id, doc_type, organization_id,
status: pending_review | auto_approved | approved | rejected | superseded,
declared_fields JSONB, confirmed_fields JSONB (what CS confirmed/corrected), extracted_fields JSONB (future),
extraction_provider VARCHAR default 'none',
checks JSONB (list), risk_level low|medium|high, file_sha256,
proposed_decision auto_approve | review (what the rules said), rule_mode_at_decision shadow|auto|off,
spot_check BOOL, assigned_to_user_id, due_at, decided_by_user_id, decided_at,
decision_source rule|human, rejection_reason_code, decision_note, checks_ran_at
```

Summary object embedded in document responses (`verification`):
`{"id", "status", "risk_level", "checks": [...], "failed_checks": [codes], "due_at"}`.

Approving/rejecting a verification applies the decision to the underlying record using the existing
logic (org document status `approved` / `in_active` + `rejection_reason`; ship document approve/reject;
manual payment confirm or reject). One code path — the old CS endpoints keep working and also update
the verification record.

## 6. Rules (auto-approval)

Settings per doc_type, stored in table `verification_setting` (doc_type unique), editable by CS/admin:
`mode` = `shadow` (DEFAULT: rules propose, everything still goes to review) | `auto` (auto-approve when
proposed) | `off` (no proposal, plain review); `spot_check_rate` (default 0.10); `min_completed_shipments`
(trust, default 3); `sla_hours` (defaults: bill_of_lading 4, packing_list 4, commission_receipt 2,
everything else 24).

`proposed_decision = auto_approve` only when ALL: every non-skipped check is `pass`; no required check
skipped; organization approved and trusted (≥ `min_completed_shipments` completed ships, no rejected
document in the last 90 days); doc_type is not `other`. **Rules never reject** — anything else ⇒ review.
In `auto` mode an auto-approved document is randomly marked `spot_check=true` at `spot_check_rate`
and appears in the queue's "spot checks" tab for after-the-fact review (CS can reverse it).

Shadow-mode agreement metric: when a human decides a document whose `proposed_decision` was
`auto_approve`, agreement = human approved. Stats expose agreement per doc_type so you can see when a
type is safe to switch to `auto`.

## 7. CS API (back-office) — all `cs_only` (admin allowed where noted)

| Method | Path | Notes |
|---|---|---|
| GET | `/cs/verifications` | filters: `status` (default pending_review), `tab` = `queue`\|`spot_checks`\|`decided`, `doc_type`, `subject_type`, `risk_level`, `assigned` = `me`\|`unassigned`\|`any`, `organization_id`, `overdue` (bool), `search` (org name / BL / reference), `page`, `per_page`. Sort: overdue first, then risk high→low, then due_at. Items include `document_url` (presigned), `organization_name`, `subject_link` (e.g. `{"kind":"ship","id":12}`), declared/confirmed fields, checks, risk, due_at, assignee name. |
| GET | `/cs/verifications/{id}` | full record + document presigned URL + history (who did what) + related records (e.g. the ship's containers, the payment total) for side-by-side comparison |
| POST | `/cs/verifications/{id}/claim` / `/unclaim` | assign to me / release |
| POST | `/cs/verifications/{id}/approve` | body `{"confirmed_fields": {...}?, "note": str?}` — confirmed_fields lets CS correct a typo before approving (checks re-run on the corrected values first; still-failing hard checks ⇒ 409 `CHECKS_FAILING` unless `"override": true` with a note) |
| POST | `/cs/verifications/{id}/reject` | body `{"reason_code": str, "note": str?}` — reason codes from the list below |
| POST | `/cs/verifications/{id}/recheck` | re-run checks (e.g. after the ship's containers changed) |
| POST | `/cs/verifications/{id}/reverse` | for spot checks / auto-approved: body `{"reason_code","note"}` → rejected |
| GET | `/cs/verifications/stats` | counts by status/tab, overdue, avg time-to-decision, auto-approval rate, shadow agreement per doc_type (last 30 days) |
| GET | `/cs/verification-reasons` | `[{"code","label_en"}]`: `unreadable`, `wrong_document`, `expired`, `name_mismatch`, `number_mismatch`, `containers_mismatch`, `amount_mismatch`, `suspected_fraud`, `duplicate`, `other` |
| GET/PUT | `/cs/verification-settings` | list / update per doc_type (`mode`, `spot_check_rate`, `min_completed_shipments`, `sla_hours`) — admin or cs |

Uploader-facing: `GET /verifications/subject/{subject_type}/{subject_id}` (owner org only) returns the
summary (§5) — for polling after upload until checks have run.

## 8. Processing

On upload/re-upload: create/supersede the verification synchronously with declared fields + file hash,
run the fast local checks inline (they are DB lookups — keep the upload fast), enqueue SQS job
`run_document_checks` for external lookups + rules, which updates checks/risk/proposed decision and
auto-approves when mode is `auto`. Job `verification_backfill` (one-off) creates records for existing
pending documents (status pending_review, checks with `skipped` for missing declared fields).
Notifications: uploader gets `verification_failed_checks` (when a hard check fails, so they fix it
immediately) and the existing approved/rejected notifications.
