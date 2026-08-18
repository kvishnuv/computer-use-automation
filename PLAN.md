# Computer-Use Automation System — Implementation Plan

Checkboxes are completed only after implementation and verification. Core work precedes every stretch goal.

## Phase 0 — Project guidance and constraints

- [x] Record persistent contributor instructions in `AGENTS.md`.
- [x] Record detailed requirements and acceptance criteria in `PROJECT_SPEC.md`.
- [x] Create this phased implementation plan.
- [x] Cross-check the three guidance files for matching terminology, fixtures, boundaries, and deliverables.

## Phase 1 — Python foundation and local fake bank

- [x] Create the Python package and test layout without unnecessary services.
- [x] Add dependency and Python 3.11+ configuration.
- [x] Add safe environment-variable configuration and a secret-free `.env.example`.
- [x] Build the minimal FastAPI/Jinja2 fake bank using accessible semantic HTML.
- [x] Add deterministic synthetic success fixture `12345`.
- [x] Add deterministic `MEMBER_NOT_FOUND` fixture `99999`.
- [x] Add deterministic manual-verification fixture `77777` without handoff behavior.
- [x] Add stable, local-only routes and tests for each required UI state.
- [x] Configure and run the pytest suite in a project-local `.venv`.
- [x] Start and smoke-test the local server.

## Phase 2 — Typed contracts and artifact schema

- [ ] Implement typed `Observation` and discriminated `Action` models.
- [x] Implement outcome, error, policy-decision, and evidence-event models.
- [x] Implement the versioned, parameterized `CapabilityArtifact` schema.
- [x] Add the explicitly labeled `get_member_savings_balance` development fixture.
- [x] Implement typed `ReplayResult` and stable result/error codes.
- [x] Add JSON serialization, validation, and schema tests.
- [x] Design-review artifact typing, replay determinism, safety, and specialization seams.

## Phase 3 — Safety, redaction, and evidence foundations

- [x] Implement `PolicyEngine` with origin, route, and action-type allowlists.
- [x] Implement `SAFE`, `REQUIRES_HUMAN`, and `BLOCKED` decisions with reason codes.
- [x] Implement centralized `Redactor` and prohibited-data tests.
- [x] Implement append-only JSONL `EvidenceLogger`, screenshots, run IDs, and correlations.
- [x] Prove blocked actions never execute and failure state is captured safely.

## Phase 4 — Surface abstraction and Playwright control

- [x] Install Playwright and its Chromium runtime in the project `.venv`.
- [x] Define the technology-neutral `SurfaceAdapter` contract.
- [x] Implement `PlaywrightSurfaceAdapter` with explicit browser/context/page ownership.
- [x] Implement compact normalized UI observations and typed request/result models.
- [x] Implement `LocatorResolver` with the required priority and ordered fallbacks.
- [x] Route every current higher-level action through policy before invoking the adapter.
- [x] Test locator ambiguity, no-match, fallback, timeout, and screenshots.
- [x] Complete the real-browser `12345` savings-balance smoke flow.

## Phase 5 — Genuine LLM discovery and compilation

- [x] Implement narrow `LLMClient` using the official OpenAI SDK and schema-constrained outputs.
- [x] Implement bounded `DiscoveryAgent` observe/decide/policy/act behavior.
- [x] Cover discovery decisions and stopping states with an injected fake LLM client.
- [x] Ensure persisted discovery records exclude secrets and hidden reasoning.
- [x] Implement `CapabilityCompiler` normalization and validation.
- [x] Implement `ArtifactRecorder` JSON serialization and reload validation.
- [x] Reject incomplete, unsafe, unparameterized, or unverified traces.
- [ ] Run one genuine LLM discovery for member `12345` against the live local UI.
- [ ] Review and save the resulting typed JSON capability artifact.

## Phase 6 — Deterministic replay and outcomes

- [x] Implement artifact loading, typed input binding, and ordered step execution.
- [x] Enforce zero LLM calls and decisions in `ReplayEngine`.
- [x] Implement deterministic checkpoints, output extraction, and bounded recovery.
- [x] Return `SUCCESS` with a typed savings balance for `12345`.
- [x] Return `BUSINESS_OUTCOME` / `MEMBER_NOT_FOUND` for `99999`.
- [x] Return structured `FAILURE` for unrecovered technical or policy errors.
- [x] Verify policy evidence exists for every attempted replay action.

## Phase 7 — Same-session human handoff

- [x] Implement `HandoffManager` pause/resume/abort state transitions.
- [x] Keep the exact browser, context, and page alive while paused.
- [x] Build the minimal FastAPI/Jinja2 Operator Console.
- [x] Allow the operator to use the live browser and then choose Resume or Abort.
- [x] Revalidate state before deterministic automation resumes.
- [x] Test `77777` Resume and Abort paths plus same-session identity and evidence continuity.

## Phase 8 — CLI and complete integration

- [x] Add CLI commands for the mock-bank and operator services, genuine discovery with validated artifact output, and deterministic replay.
- [x] Add concise structured summaries, structured result paths, command help, and documented exit codes.
- [ ] Exercise the natural-language-goal-to-evidence vertical slice end to end.
- [x] Keep CLI setup and execution local, loopback-restricted, safe, and reproducible.

## Phase 9 — Verification and hardening

- [x] Complete unit, integration, and pre-live end-to-end pytest coverage from `PROJECT_SPEC.md`.
- [x] Complete an adversarial senior review of policy bypass, compiler provenance, deterministic replay, handoff continuity, evidence authenticity, and fresh-clone test dependencies.
- [x] Test recoverable runtime conditions separately from terminal failures.
- [x] Test output typing, artifact version validation, and locator determinism.
- [x] Audit development logs, screenshots, artifacts, fixtures, and errors for prohibited data.
- [x] Run the full test suite with a replay smoke test that fails if an OpenAI client is initialized.

## Phase 10 — Real evidence package

- [ ] Save redacted evidence for genuine LLM discovery.
- [ ] Save the reviewed capability artifact produced by discovery.
- [ ] Save deterministic success replay evidence for `12345`.
- [ ] Save deterministic `MEMBER_NOT_FOUND` evidence for `99999`.
- [ ] Save same-session handoff evidence for `77777`.
- [ ] Include JSONL logs, relevant screenshots, run/artifact IDs, and an evidence index.
- [ ] Verify the committed evidence is synthetic, coherent, and secret-free.

## Phase 11 — Final documentation and review

- [x] Write `README.md` with setup, safety, demo, test, and evidence instructions.
- [x] Write `REPORT.md` with exactly the seven required headings and no extras.
- [x] Explain vendor-level artifact reuse and tenant overrides without implementing multi-tenancy.
- [x] Document determinism, error taxonomy, handoff session continuity, safety, and deliberate cuts.
- [ ] Verify every core acceptance criterion against tests and evidence.
- [x] Defer and clearly label any stretch-goal ideas; do not implement them before core completion.
