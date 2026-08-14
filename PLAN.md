# Computer-Use Automation System — Implementation Plan

Checkboxes are completed only after implementation and verification. Core work precedes every stretch goal.

## Phase 0 — Project guidance and constraints

- [x] Record persistent contributor instructions in `AGENTS.md`.
- [x] Record detailed requirements and acceptance criteria in `PROJECT_SPEC.md`.
- [x] Create this phased implementation plan.
- [x] Cross-check the three guidance files for matching terminology, fixtures, boundaries, and deliverables.

## Phase 1 — Minimal project foundation

- [ ] Create the Python package and test layout without unnecessary services.
- [ ] Add dependency and Python 3.11+ configuration.
- [ ] Add safe environment-variable configuration and a secret-free `.env.example`.
- [ ] Define run directories and evidence naming without committing runtime secrets.
- [ ] Add basic lint/type/test commands if they remain lightweight.

## Phase 2 — Typed contracts and artifact schema

- [ ] Implement typed `Observation` and discriminated `Action` models.
- [ ] Implement outcome, error, policy-decision, and evidence-event models.
- [ ] Implement the versioned, parameterized `CapabilityArtifact` schema.
- [ ] Implement typed `ReplayResult` and stable result/error codes.
- [ ] Add JSON serialization, validation, and schema tests.

## Phase 3 — Local fake bank

- [ ] Build the minimal FastAPI/Jinja2 fake bank using accessible semantic HTML.
- [ ] Add deterministic synthetic success fixture `12345`.
- [ ] Add deterministic `MEMBER_NOT_FOUND` fixture `99999`.
- [ ] Add deterministic manual-verification fixture `77777`.
- [ ] Add stable, local-only routes and tests for each UI state.

## Phase 4 — Safety, redaction, and evidence foundations

- [ ] Implement `PolicyEngine` with origin, route, and action-type allowlists.
- [ ] Implement `SAFE`, `REQUIRES_HUMAN`, and `BLOCKED` decisions with reason codes.
- [ ] Implement centralized `Redactor` and prohibited-data tests.
- [ ] Implement append-only JSONL `EvidenceLogger`, screenshots, run IDs, and correlations.
- [ ] Prove blocked actions never execute and failure state is captured safely.

## Phase 5 — Surface abstraction and Playwright control

- [ ] Define the technology-neutral `SurfaceAdapter` contract.
- [ ] Implement `PlaywrightSurfaceAdapter` with explicit browser/context/page ownership.
- [ ] Implement normalized UI observations and typed action execution.
- [ ] Implement `LocatorResolver` with the required priority and ordered fallbacks.
- [ ] Route every adapter action through policy enforcement.
- [ ] Test locator ambiguity, no-match, fallback, timeout, and screenshots.

## Phase 6 — Genuine LLM discovery and compilation

- [ ] Implement narrow `LLMClient` using the official OpenAI SDK and schema-constrained outputs.
- [ ] Implement bounded `DiscoveryAgent` observe/decide/policy/act behavior.
- [ ] Ensure persisted discovery records exclude secrets and hidden reasoning.
- [ ] Implement `CapabilityCompiler` normalization and validation.
- [ ] Reject incomplete, unsafe, unparameterized, or unverified traces.
- [ ] Run one genuine LLM discovery for member `12345` against the live local UI.
- [ ] Review and save the resulting typed JSON capability artifact.

## Phase 7 — Deterministic replay and outcomes

- [ ] Implement artifact loading, typed input binding, and ordered step execution.
- [ ] Enforce zero LLM calls and decisions in `ReplayEngine`.
- [ ] Implement deterministic checkpoints, output extraction, and bounded recovery.
- [ ] Return `SUCCESS` with a typed savings balance for `12345`.
- [ ] Return `BUSINESS_OUTCOME` / `MEMBER_NOT_FOUND` for `99999`.
- [ ] Return structured `FAILURE` for unrecovered technical or policy errors.
- [ ] Verify policy evidence exists for every attempted replay action.

## Phase 8 — Same-session human handoff

- [ ] Implement `HandoffManager` pause/resume/abort state transitions.
- [ ] Keep the exact browser, context, and page alive while paused.
- [ ] Build the minimal FastAPI/Jinja2 Operator Console.
- [ ] Allow the operator to use the live browser and then choose Resume or Abort.
- [ ] Revalidate state before deterministic automation resumes.
- [ ] Test `77777` Resume and Abort paths plus same-session identity and evidence continuity.

## Phase 9 — CLI and complete integration

- [ ] Add CLI commands for services, discovery, artifact inspection/validation, and replay.
- [ ] Add human-readable summaries, structured result paths, and documented exit codes.
- [ ] Exercise the natural-language-goal-to-evidence vertical slice end to end.
- [ ] Keep setup and execution local, safe, and reproducible.

## Phase 10 — Verification and hardening

- [ ] Complete unit, integration, and end-to-end pytest coverage from `PROJECT_SPEC.md`.
- [ ] Test recoverable runtime conditions separately from terminal failures.
- [ ] Test output typing, artifact version validation, and locator determinism.
- [ ] Audit logs, screenshots, artifacts, fixtures, and errors for prohibited data.
- [ ] Run the full test suite with replay LLM access disabled.

## Phase 11 — Real evidence package

- [ ] Save redacted evidence for genuine LLM discovery.
- [ ] Save the reviewed capability artifact produced by discovery.
- [ ] Save deterministic success replay evidence for `12345`.
- [ ] Save deterministic `MEMBER_NOT_FOUND` evidence for `99999`.
- [ ] Save same-session handoff evidence for `77777`.
- [ ] Include JSONL logs, relevant screenshots, run/artifact IDs, and an evidence index.
- [ ] Verify the committed evidence is synthetic, coherent, and secret-free.

## Phase 12 — Final documentation and review

- [ ] Write `README.md` with setup, safety, demo, test, and evidence instructions.
- [ ] Write `REPORT.md` with exactly the seven required headings and no extras.
- [ ] Explain vendor-level artifact reuse and tenant overrides without implementing multi-tenancy.
- [ ] Document determinism, error taxonomy, handoff session continuity, safety, and deliberate cuts.
- [ ] Verify every core acceptance criterion against tests and evidence.
- [ ] Defer and clearly label any stretch-goal ideas; do not implement them before core completion.
