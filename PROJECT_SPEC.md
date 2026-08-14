# Computer-Use Automation System — Project Specification

## 1. Objective

Build a take-home demonstration of this complete vertical slice:

```text
natural-language goal
→ genuine LLM-driven UI discovery
→ successful live UI interaction
→ typed reusable capability artifact
→ deterministic replay without an LLM
→ structured outputs and error handling
→ policy/safety enforcement
→ human escalation using the same live browser session
→ evidence
```

The system automates only a local fake banking application. It must not automate a real financial application, use real credentials, or process real personally identifiable information (PII).

## 2. Required technology

- Python 3.11+
- FastAPI
- Jinja2
- Playwright for Python
- Pydantic
- Official OpenAI Python SDK
- pytest
- JSON capability artifacts
- JSONL structured logs

## 3. Scope

### 3.1 Primary capability

The parameterized goal template is:

```text
Look up member {{member_id}} and return their current savings balance.
```

Required deterministic fixtures:

| Member ID | Expected result |
| --- | --- |
| `12345` | `SUCCESS` with a typed current savings balance |
| `99999` | `BUSINESS_OUTCOME` with code `MEMBER_NOT_FOUND` |

The exact synthetic member name, balance, and other fake data must be documented in test fixtures. The balance must be represented as a typed value with an explicit currency, without relying on binary floating-point arithmetic.

### 3.2 Human escalation scenario

Provide a deterministic fake-bank fixture for member `77777`. The UI presents a synthetic manual-verification checkpoint during lookup. Automation must pause and hand the same live browser/context/page to an operator. The operator can complete the fake verification in that page and select Resume, or select Abort. On Resume, deterministic automation continues and returns a structured result. Both paths preserve evidence.

The scenario is a local demonstration of handoff mechanics, not a real identity or banking verification flow.

### 3.3 Out of scope

- Real financial sites, credentials, accounts, or PII
- Production authentication or authorization
- Full multi-tenant infrastructure
- Kubernetes, Kafka, Redis, Celery, PostgreSQL, React, or distributed microservices
- Optional stretch goals before all core requirements pass

## 4. System boundaries and responsibilities

### `DiscoveryAgent`

- Accepts the natural-language goal, typed example inputs, and observations from a `SurfaceAdapter`.
- Uses `LLMClient` to choose discovery actions.
- Submits every proposed browser action to `PolicyEngine` before execution.
- Records structured action/observation evidence without hidden model reasoning.
- Stops on success, a known business outcome, policy refusal, escalation, limits, or failure.

### `LLMClient`

- Wraps the official OpenAI Python SDK behind a narrow interface.
- Requests schema-constrained action decisions suitable for validation as typed `Action` models.
- Keeps provider-specific code out of discovery, compilation, and replay.
- Never logs or persists API keys, authorization headers, hidden reasoning, or unredacted sensitive content.
- Is not imported or called on the deterministic replay decision path.

### `SurfaceAdapter`

- Defines technology-neutral operations for observing a UI, executing typed actions, capturing evidence, and reporting current surface identity.
- Keeps the core compatible with future legacy-web, accessibility-tree, screenshot/coordinate, and native-desktop implementations.

### `PlaywrightSurfaceAdapter`

- Implements `SurfaceAdapter` for the local fake bank with Playwright.
- Owns or references the live browser, browser context, and page.
- Produces normalized `Observation` objects rather than exposing arbitrary Playwright state to core logic.
- Supports handoff without closing or recreating the session.

### `Observation` and `Action` models

- `Observation` is a typed, redacted snapshot of actionable UI state, URL/route, page identity, visible semantic elements, and relevant status.
- `Action` is a discriminated typed model for supported operations such as navigation, fill, click, select, wait/assert, and extract.
- Actions carry a target locator specification, parameters, timeout/expectation metadata, and a unique correlation ID.
- Arbitrary script evaluation is not an allowed default action type.

### `PolicyEngine`

- Evaluates every browser action before execution.
- Returns `SAFE`, `REQUIRES_HUMAN`, or `BLOCKED`, with a stable reason code.
- Enforces allowlists for local domains/origins, routes, and action types.
- Rejects unexpected external navigation and dangerous or undeclared actions.
- Causes `REQUIRES_HUMAN` actions to enter handoff; `BLOCKED` actions are never executed.

### `Redactor`

- Applies centralized field- and pattern-based redaction before persistence.
- Protects API keys, authorization headers, authentication tokens, cookies, passwords, full PII, and other configured sensitive fields.
- Redacts observations, model-visible audit records, errors, logs, screenshots where needed, and evidence metadata.
- Does not persist raw hidden model reasoning.

### `CapabilityArtifact` and `CapabilityCompiler`

- The compiler converts a successful, validated discovery trace into a normalized reusable artifact; the trace itself is not the artifact.
- The artifact is validated with Pydantic, saved as JSON, and is typed, serializable, versioned, parameterized, and human reviewable.
- Compilation rejects incomplete, unsafe, unparameterized, or unverified discoveries.

### `LocatorResolver`

- Resolves a declared primary locator and then optional fallbacks in order.
- Records which locator matched without changing the declared step behavior.
- Follows this robustness preference:
  1. accessibility role and accessible name
  2. associated label
  3. stable semantic attribute
  4. visible text
  5. relative locator
  6. brittle CSS or XPath only as the final fallback
- Treats ambiguity, no match, and changed-page conditions as explicit runtime conditions.

### `ReplayEngine` and `ReplayResult`

- Loads and validates a `CapabilityArtifact`, binds typed inputs, and executes ordered steps exactly as declared.
- Makes zero LLM calls and zero LLM-selected decisions.
- Sends every action through `PolicyEngine`, including fallback and resumed actions.
- Evaluates declared checkpoints, output extraction, success conditions, and known business outcomes.
- Produces a typed `ReplayResult` with status, stable code, typed outputs, timing, step/evidence references, retry details, and a sanitized error where applicable.

### `EvidenceLogger`

- Writes append-only JSONL events with timestamps, run and correlation IDs, phase, event type, redacted inputs, policy decision, action summary, locator result, outcome, duration, and evidence references.
- Writes relevant screenshots and artifact snapshots with deterministic, collision-resistant names.
- Captures a screenshot and useful redacted state on failure.
- Makes discovery and replay evidence distinguishable and traceable to the resulting artifact.

### `HandoffManager` and Operator Console

- `HandoffManager` changes the run to a paused state while retaining the same live Playwright browser, context, and page.
- The FastAPI/Jinja2 Operator Console shows the pause reason and sanitized state, and offers Resume and Abort.
- The human interacts with the already-live browser window, not a copied screenshot or newly created session.
- Resume revalidates current state and returns control to automation; Abort returns a structured terminal result.
- Pause, operator activity markers, resume/abort, state revalidation, and subsequent actions are recorded as evidence.

### CLI

- Provides documented commands to start the mock bank/operator service, run discovery, validate/inspect an artifact, and replay it.
- Emits concise human-readable output plus a structured result location.
- Returns meaningful process exit codes while preserving the distinction between expected business outcomes and failures.

### Mock Bank Application

- Is a local FastAPI/Jinja2 application with deterministic synthetic fixtures and accessible markup.
- Supports member lookup, savings-balance display, the not-found state, and the manual-verification handoff fixture.
- Uses stable semantic attributes where appropriate while still permitting genuine UI discovery.
- Exposes only explicitly allowlisted local routes.

## 5. Capability artifact contract

At minimum, each JSON artifact declares:

- `schema_version`
- stable capability identifier, name, and description
- creation metadata that contains no secrets
- parameterized goal template
- typed input definitions, including required/optional status and validation constraints
- typed output definitions, including currency/amount semantics for the savings balance
- ordered typed steps
- each step's action type and parameter bindings
- target primary locator and optional ordered fallback locators
- preconditions or expectations where needed
- checkpoint and overall success condition
- known business outcomes, including `MEMBER_NOT_FOUND`
- policy requirements or permitted action/route declarations
- safe execution defaults such as per-step timeout and bounded retry behavior

Artifacts must not contain raw LLM transcripts, hidden reasoning, API keys, credentials, tokens, cookies, passwords, full PII, or environment-specific browser profile state.

## 6. Outcomes and error handling

The system must explicitly distinguish:

- `SUCCESS`: the declared success condition passed and typed outputs were produced.
- `BUSINESS_OUTCOME`: the UI behaved as expected but the domain result differs from success. `MEMBER_NOT_FOUND` is the required example and is not a system failure.
- `RECOVERABLE_RUNTIME`: a bounded, declared condition such as a transient wait, stale observation, or primary-locator miss where a declared retry/fallback/revalidation is available. Each occurrence and recovery is logged.
- `FAILURE`: an unrecovered technical, validation, policy, timeout, or unexpected-state problem.

Errors and outcomes use stable machine-readable codes plus safe human-readable messages. Retries are bounded and deterministic. Replay must not improvise a new action, locator, or recovery via an LLM.

## 7. Safety and privacy requirements

- Every browser action, in discovery and replay, passes through `PolicyEngine`.
- Safety classifications are exactly `SAFE`, `REQUIRES_HUMAN`, and `BLOCKED`.
- Allowlist the local fake-bank origins, routes, and supported action types; default-deny anything else.
- A blocked action is recorded but never executed.
- A human-required action pauses before execution and enters handoff.
- Use only synthetic data and local endpoints.
- Never persist API keys, authorization headers, auth tokens, cookies, passwords, full PII, or raw hidden model reasoning.
- Do not include secrets in URLs, CLI arguments, screenshots, fixtures, logs, artifacts, or exception text.
- Apply redaction before data crosses a persistence boundary.

## 8. Evidence requirements

The final `evidence/` directory must contain real, redacted evidence from:

1. one genuine LLM-driven discovery against the live local mock bank;
2. the compiled capability artifact produced from that discovery;
3. deterministic successful replay for member `12345`;
4. deterministic `MEMBER_NOT_FOUND` replay for member `99999`;
5. the deterministic human escalation/handoff scenario, including same-session proof;
6. JSONL logs for those runs; and
7. relevant screenshots, including failure screenshots where a failure is demonstrated.

Evidence must identify run IDs and artifact versions and make it possible to verify that replay did not call the LLM. Evidence committed to the repository must remain synthetic and secret-free.

## 9. Testing requirements

Use pytest for, at minimum:

- Pydantic model and artifact-schema validation
- input binding and typed output extraction
- locator priority, fallback order, ambiguity, and no-match behavior
- policy allow/require-human/block decisions and proof that blocked actions do not execute
- redaction of all prohibited persisted data classes
- compiler rejection of invalid or unsafe traces
- replay success for `12345` with no LLM access
- replay `MEMBER_NOT_FOUND` for `99999` as `BUSINESS_OUTCOME`
- bounded recoverable-runtime behavior and terminal failure behavior
- screenshot/state capture on failure
- handoff pause, same-session identity, Resume, Abort, and evidence continuity
- CLI exit-code and structured-result behavior
- an end-to-end local vertical-slice test

Tests must be deterministic except for the explicitly marked genuine live-LLM discovery evidence run. Generated code must remain understandable and reviewed.

## 10. Required repository deliverables

- `README.md` with prerequisites, safe setup, configuration, commands, demo walkthrough, testing, and evidence map
- `REPORT.md` using exactly these seven top-level headings, in this order:
  1. Architecture
  2. Artifact schema
  3. Determinism & error handling
  4. Heterogeneity & multi-tenant
  5. Escalation & handoff
  6. Safety
  7. Cuts
- `REPORT.md` must explain vendor-level artifact reuse and tenant overrides conceptually without building full multi-tenant infrastructure.
- `evidence/` with the real evidence listed in Section 8
- source code, templates, typed JSON artifact(s), tests, and minimal configuration needed to run the project locally

## 11. Core acceptance criteria

The core project is complete only when all of the following are demonstrated:

- The local fake bank runs and contains only deterministic synthetic data.
- A real OpenAI-backed discovery run interprets the goal and successfully uses the live UI.
- The discovery produces a valid, reviewed `CapabilityArtifact`, not a transcript.
- The artifact is parameterized and contains typed inputs/outputs, ordered steps, locator fallbacks, checkpoints, success, and business outcomes.
- Replay of that artifact for `12345` succeeds with the expected typed balance while LLM access is disabled or impossible.
- Replay for `99999` returns `BUSINESS_OUTCOME` / `MEMBER_NOT_FOUND`, not `FAILURE`.
- Every attempted browser action has a recorded policy decision.
- Disallowed actions are proven not to execute; human-required actions pause before execution.
- A deterministic handoff retains the same browser/context/page, supports Resume and Abort, and preserves evidence.
- Failures produce structured errors, useful redacted state, and screenshots.
- JSONL logs and screenshots provide a coherent, secret-free evidence trail.
- Required pytest tests pass.
- `README.md`, the seven-section `REPORT.md`, and the evidence map accurately match the implementation.
