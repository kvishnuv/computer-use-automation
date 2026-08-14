# Codex Project Instructions

Read `PROJECT_SPEC.md` and `PLAN.md` before changing this repository. Treat `PROJECT_SPEC.md` as the requirements source of truth and keep `PLAN.md` current as verified work is completed.

## Non-negotiable architecture

- Use Python 3.11+, FastAPI, Jinja2, Playwright Python, Pydantic, the official OpenAI Python SDK, pytest, JSON capability artifacts, and JSONL structured logs.
- Automate only the local fake bank. Never target a real financial application or use real credentials or PII.
- Discovery may use an LLM. Replay must make zero LLM decisions.
- Keep `DiscoveryAgent`, `LLMClient`, `SurfaceAdapter`, and `PlaywrightSurfaceAdapter` behind explicit interfaces.
- Compile discovery into a typed, versioned, parameterized, serializable, human-reviewable `CapabilityArtifact`; never save a raw model transcript as the capability.
- Send every browser action through `PolicyEngine` before execution.
- Use the safety classes `SAFE`, `REQUIRES_HUMAN`, and `BLOCKED`.
- Distinguish `SUCCESS`, `BUSINESS_OUTCOME`, recoverable runtime conditions, and `FAILURE`. `MEMBER_NOT_FOUND` is a business outcome.
- A handoff must retain the same live Playwright browser, context, and page through Pause, Resume, or Abort.
- Redact evidence and logs. Never persist secrets, auth material, cookies, passwords, full PII, or hidden model reasoning.

## Engineering approach

- Prefer the simplest architecture that proves the complete vertical slice.
- Do not add distributed infrastructure or a frontend framework unless a core requirement makes it unavoidable.
- Prefer locators in this order: role/name, label, stable semantic attribute, visible text, relative locator, then CSS/XPath as a last resort.
- Keep core logic typed, small, understandable, and covered by pytest.
- Use synthetic deterministic fixtures: member `12345` for success, `99999` for `MEMBER_NOT_FOUND`, and the documented fake handoff fixture for escalation.
- Capture structured, redacted evidence for real discovery and deterministic replay. Capture a screenshot and useful state on failures.
- Do not implement stretch goals until every core acceptance criterion in `PROJECT_SPEC.md` passes.
- Do not mark a `PLAN.md` checkbox complete until the behavior is implemented and verified.

## Required final documentation

- Maintain `README.md` with setup and demo instructions.
- Maintain `REPORT.md` with exactly the seven required top-level headings specified in `PROJECT_SPEC.md`.
- Keep real, redacted demo artifacts under `evidence/`.
