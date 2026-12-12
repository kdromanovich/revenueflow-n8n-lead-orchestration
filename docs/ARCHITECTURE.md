# Architecture

## System boundary

RevenueFlow is one n8n workflow with two entry points and a shared processing pipeline. The manual trigger runs the included demo. The webhook accepts live intake, and external actions are isolated behind the live-mode branch.

```mermaid
flowchart TD
    A["Run Demo"] --> C["Common intake"]
    B["Lead Intake Webhook"] --> C
    C --> D["Validation + idempotency"]
    D --> E{"REVENUEFLOW_DEMO_MODE"}
    E -->|true| F["Deterministic demo"]
    E -->|false| G["Website + AI"]
    F --> H["Score + CRM"]
    G --> H
    H --> I["Approval + tier routing"]
    I --> J["Result + metrics"]
```

## Processing stages

| Stage | Main nodes | Responsibility | Output invariant |
| --- | --- | --- | --- |
| Intake | `Load Demo Lead`, `Lead Intake Webhook`, `Normalize Intake Envelope` | Unify manual and webhook payloads and add request metadata | `lead_raw`, `request_meta` |
| Validation | `Runtime Configuration`, `Validate and Normalize Lead`, `Is Lead Valid?` | Sanitize aliases, bound strings, parse numbers, require consent | Valid normalized `lead` or explicit error result |
| Idempotency | `Create Idempotency Key`, `Is Duplicate Lead?` | Fingerprint email, company, and need; suppress recent replays | `identity.fingerprint`, duplicate decision |
| Intelligence | demo node or website/AI branch | Produce a bounded assessment with deterministic fallback | Valid `ai_assessment` and provider metadata |
| Scoring | `Calculate Deterministic Score` | Apply explicit commercial rules | Score `0..100`, tier and breakdown |
| CRM | simulated branch or HubSpot search/upsert | Create/update the contact once per processed lead | Normalized `crm` result |
| Outreach | `Prepare Personalized Outreach` | Build subject, body, booking CTA, and approval summary | Plain-text message fields |
| Decision | Gmail approval and tier IF nodes | Gate HOT delivery; route WARM and COLD outcomes | Explicit `approval` and `delivery` state |
| Completion | `Record Metrics and Return Result` | Mark fingerprint complete, increment counters, return compact result | Stable result contract |

## Live intelligence branch

```mermaid
flowchart TD
    A["Submitted website"] --> B["URL pre-check"]
    B -->|Allowed| C["HTTP fetch"]
    B -->|Blocked or missing| D["Submitted company description"]
    C --> E["Bounded text extraction"]
    D --> F["Prompt as untrusted data"]
    E --> F
    F --> G["OpenRouter JSON request"]
    G --> H["Parse · clamp · allowlist"]
    H -->|Invalid or failed| I["Deterministic fallback"]
```

The URL check is an application-level pre-filter. A live deployment should also use DNS/IP validation and a network egress policy.

## Tier routing

| Tier | Default threshold | CRM | Human approval | Email | Sales alert |
| --- | ---: | --- | --- | --- | --- |
| HOT | `75–100` | Upsert | Required in live mode | After approval | Telegram |
| WARM | `50–74` | Upsert | Not required | Automatic | Not required |
| COLD | `0–49` | Upsert | Not required | Not sent | Day-seven handoff pending |

## Failure behavior

| Failure | Behavior | Rationale |
| --- | --- | --- |
| Invalid or missing lead data | Stops before external calls with `rejected_invalid_input` | Fail early and cheaply |
| Duplicate fingerprint | Returns `ignored_duplicate` | Avoid repeated CRM/email actions |
| Website fetch error | Continues with empty/submitted context | Enrichment is optional |
| OpenRouter error or invalid JSON | Uses deterministic fallback | Model availability must not own business continuity |
| HubSpot search/upsert error | Execution fails | CRM success is returned only after a confirmed response |
| Approval rejection, timeout, or unknown response | Email is not sent | Fail closed on high-value communication |
| Gmail send error | Execution fails | Never record an unsent message as sent |
| Telegram alert error after HOT email | Records `sales_alert_status: failed` and completes | Preserve delivery truth while avoiding duplicate email retries |

## State model

n8n global workflow static data stores:

- fingerprints with `processing` or `completed` state;
- request ID and last update timestamp;
- final tier and score;
- daily totals for processed HOT, WARM, COLD, and duplicate events.

This model is intentionally small and should be replaced by an atomic external store in horizontally scaled deployments.


## Day-seven sandbox

`Queue COLD Nurture` returns a deadline seven days after intake and marks the action `pending_handoff`. A successful workflow response alone does not imply durable scheduling. Pipe the result into the SQLite companion to persist a job. Only successful COLD demo results with consent, simulated mode and a synthetic `.example` contact are accepted.

| Event | Committed effect |
| --- | --- |
| enqueue | First deadline wins for that normalized address in the single campaign. Replays return the existing status. |
| reply or unsubscribe | Store a stop even if intake arrives later. Cancel a queued job. An unsubscribe takes precedence over a reply. |
| tick | Up to 100 due jobs per call. Insert each test receipt and set its job to `simulated` in the same transaction. |
| interrupted tick | Roll back the batch. Another tick can process it. |

A dedicated SQLite file stores SHA-256 contact keys, timestamps, states and simulated receipts addressed to `sandbox@revenueflow.invalid`. The keys are pseudonymous. Use synthetic data only. A write lock serializes workers, so cancellation must commit before delivery to prevent the receipt. Later events do not undo an existing receipt. The CLI clock affects due selection and recorded times. It does not reorder incoming events.

The example is driven by explicit commands. It has no scheduler, mailbox listener or network sender. Live integration would require a durable consumer, a trusted event source for replies and opt-outs, and delivery reconciliation with the chosen provider. SQLite atomicity covers only the local receipt.
