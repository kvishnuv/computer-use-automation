# Computer-Use Automation System

## Overview

This project is a local, synthetic demonstration of a computer-use automation
pipeline:

```text
natural-language goal
        ↓
LLM-driven discovery of the live UI
        ↓
typed, parameterized capability artifact
        ↓
deterministic replay with no LLM decisions
        ↓
same-session human escalation when policy requires it
```

The target is a FastAPI/Jinja2 mock banking application containing only fake
members and accounts. Discovery uses the official OpenAI Python SDK behind an
`LLMClient`. Replay loads a validated JSON artifact and executes its declared
steps without constructing an LLM client.

The implementation and automated tests cover this architecture. A successful
genuine OpenAI-backed discovery has **not** yet been recorded: the live attempt
currently in `evidence/` stopped at API authentication before the first model
decision. Consequently, no genuine generated submission artifact or final
replay evidence exists yet.

## Architecture

```text
                           ┌─────────────────────┐
                           │ Official OpenAI SDK │
                           └──────────┬──────────┘
                                      │ discovery only
┌─────┐       ┌────────────────┐      ▼
│ CLI │──────▶│ DiscoveryAgent │──▶ LLMClient
└──┬──┘       └───────┬────────┘
   │                  │ typed decisions
   │                  ▼
   │          ┌──────────────┐       ┌────────────────┐
   │          │ PolicyEngine │──────▶│ SurfaceAdapter │
   │          └──────────────┘       └───────┬────────┘
   │                                         │
   │                                         ▼
   │                               PlaywrightSurfaceAdapter
   │                                         │
   │                                         ▼
   │                                Local Mock Bank UI
   │
   ├────▶ CapabilityCompiler ────▶ CapabilityArtifact (JSON)
   │                                      │
   └────▶ ReplayEngine ◀──────────────────┘  (zero LLM decisions)
              │
              ├────▶ EvidenceLogger ────▶ JSONL / screenshots / results
              │
              └────▶ HandoffManager ◀──▶ Operator Console
                         │
                         └── retains the same browser/context/page
```

Higher-level discovery and replay code use `SurfaceAdapter`; they do not
manipulate Playwright `Page` objects directly. Every attempted browser action
is evaluated by the shared `PolicyEngine` before execution.

## Prerequisites

- Python 3.11 or newer
- Git
- A Chromium-compatible host supported by Playwright
- Network access while installing Python and Playwright dependencies
- Network access to the OpenAI API for genuine discovery only
- A valid OpenAI API key and configured model for genuine discovery

The mock bank, replay, tests, and operator console run locally. No real banking
credentials or PII are required or permitted.

## Setup

From a fresh clone:

```bash
cd computer-use-automation
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m playwright install chromium
cp .env.example .env
```

Edit `.env` locally and set:

```dotenv
OPENAI_API_KEY=replace-with-a-valid-local-key
OPENAI_MODEL=gpt-5.6
```

Never commit `.env` or paste an API key into logs, commands, screenshots, or
evidence. The repository ignores `.env` by default.

Confirm the CLI is installed:

```bash
computer-use-automation --help
```

## Start the Mock Banking Application

Run this in its own terminal:

```bash
source .venv/bin/activate
computer-use-automation serve-app --host 127.0.0.1 --port 8000
```

Verify readiness:

```bash
curl --fail --silent http://127.0.0.1:8000/health
```

Expected response:

```json
{"status":"ok","service":"mock-bank"}
```

The application is available at `http://127.0.0.1:8000/`.

## Run Genuine LLM Discovery

With the mock bank running and valid OpenAI configuration in `.env`:

```bash
source .venv/bin/activate
computer-use-automation discover \
  --target-url http://127.0.0.1:8000/ \
  --goal 'Look up member {{member_id}} and return their current savings balance.' \
  --input member_id=12345 \
  --artifact artifacts/generated/get_member_savings_balance.v1.json \
  --runtime-dir evidence/genuine-discovery \
  --max-steps 20 \
  --timeout 180 \
  --headful
```

This command uses `OpenAILLMClient`, observes the live UI through
`PlaywrightSurfaceAdapter`, checks each proposed action with `PolicyEngine`, and
compiles an artifact only if discovery returns `COMPLETE`. It does not use the
development fixture or `FakeLLMClient`.

The command path and failure handling are verified, but the repository does
not currently contain a successful genuine run. The recorded attempt failed
API authentication, so the generated artifact path above does not yet exist.

## Run Deterministic Replay

After genuine discovery has successfully created the generated artifact:

```bash
source .venv/bin/activate
computer-use-automation replay \
  --artifact artifacts/generated/get_member_savings_balance.v1.json \
  --input member_id=12345 \
  --runtime-dir runtime/replay-success
```

Replay validates the artifact and typed input, applies parameter substitution,
enforces policy, resolves declared locators and fallbacks, extracts the typed
balance, and evaluates the final checkpoint. The replay package does not import
the discovery or OpenAI SDK boundary; regression tests verify that an OpenAI
client is neither initialized nor called.

For local development before a genuine artifact exists, the explicitly
labeled fixture can exercise replay without being treated as submission
evidence:

```bash
computer-use-automation replay \
  --artifact artifacts/development/get_member_savings_balance.json \
  --input member_id=12345 \
  --runtime-dir runtime/development-replay
```

## Member Not Found Example

After genuine discovery has produced the generated artifact:

```bash
source .venv/bin/activate
computer-use-automation replay \
  --artifact artifacts/generated/get_member_savings_balance.v1.json \
  --input member_id=99999 \
  --runtime-dir runtime/replay-member-not-found
```

The fake bank deliberately renders a normal **Member Not Found** page for
`99999`. The artifact declares this state as the known business outcome
`MEMBER_NOT_FOUND`, so replay returns `BUSINESS_OUTCOME` rather than a target
error, unhandled exception, or system `FAILURE`. The CLI uses exit code `10` for
this expected outcome.

The current development fixture and automated browser tests verify this
mapping. Final evidence using a genuine generated artifact is still missing.

## Human Handoff Demo

The currently available handoff demonstration uses the development fixture;
it proves the live control-transfer mechanism but is not evidence that a
genuine-discovery artifact was used.

Start the mock bank as described above. In a second terminal, start the
operator console:

```bash
source .venv/bin/activate
computer-use-automation serve-operator \
  --host 127.0.0.1 \
  --port 8001 \
  --state-dir runtime/operator
```

In a third terminal, start a visible replay for the deterministic handoff
member:

```bash
source .venv/bin/activate
computer-use-automation replay \
  --artifact artifacts/development/get_member_savings_balance.json \
  --input member_id=77777 \
  --runtime-dir runtime/handoff \
  --operator-state-dir runtime/operator \
  --headful
```

When the visible Chromium window shows **Manual Verification Required**:

1. Confirm the operator console at `http://127.0.0.1:8001/operator` shows
   `HUMAN_CONTROL` for the active run.
2. In the existing Chromium window, click **Complete Synthetic Verification**.
3. Return to the operator console and click **Resume Automation**.
4. Do not close or replace the Chromium window; replay revalidates that same
   browser, context, and page before continuing.

The automated suite verifies Resume, Abort, session-identity retention, and
human event recording. A live headful run has reached `HUMAN_CONTROL`; its
manual Resume request was not received, so final live handoff evidence is not
yet complete.

## Run Tests

Run the complete suite:

```bash
source .venv/bin/activate
python -m pytest
```

Run the real-browser integration tests only:

```bash
python -m pytest tests/test_playwright_surface.py
```

Run the replay and handoff tests only:

```bash
python -m pytest tests/test_replay_engine.py tests/test_handoff.py
```

The tests use injected fake model clients except for an explicitly manual
genuine discovery run. Automated tests never require an OpenAI API call.

## Capability Artifact

`CapabilityArtifact` is a versioned Pydantic model serialized as JSON. It
declares:

- required typed inputs, including the five-digit synthetic `member_id` string;
- typed outputs, including `savings_balance` as decimal-normalized USD money;
- ordered deterministic steps and purposes;
- primary semantic locators and ordered optional fallbacks;
- explicit parameter binding such as `{{member_id}}`;
- timeouts, waits, and bounded retry metadata;
- an explicit final UI/output checkpoint; and
- known business outcomes such as `MEMBER_NOT_FOUND`.

Sanitized excerpt:

```json
{
  "schema_version": "1.0",
  "inputs": [
    {"name": "member_id", "type": "string", "required": true}
  ],
  "outputs": [
    {"name": "savings_balance", "type": "money", "currency": "USD"}
  ],
  "steps": [
    {
      "id": "fill_member_id",
      "action": "FILL",
      "value_template": "{{member_id}}",
      "target": {
        "primary": {"strategy": "LABEL", "label": "Member ID"}
      }
    }
  ],
  "checkpoint": {
    "all_of": [
      {"condition": "URL_EQUALS"},
      {"condition": "OUTPUT_PRESENT", "output_name": "savings_balance"}
    ]
  },
  "known_business_outcomes": [
    {"code": "MEMBER_NOT_FOUND", "status": "BUSINESS_OUTCOME"}
  ]
}
```

This is an illustrative excerpt, not a complete valid artifact. The full
development fixture is
`artifacts/development/get_member_savings_balance.json`; its provenance is
`DEVELOPMENT_FIXTURE` and it must not be represented as genuine discovery.

## Result Contract

- `SUCCESS` means every deterministic step completed, declared outputs were
  normalized to their typed forms, and the final checkpoint passed.
- `BUSINESS_OUTCOME` means the UI behaved normally but returned a declared
  domain result such as `MEMBER_NOT_FOUND`. It is not a system failure.
- `FAILURE` contains a stable error code, failed step, expected state, safe
  observed-state summary, recoverability, and evidence paths where available.

Internally, replay can record `RECOVERABLE_RUNTIME` behavior such as a declared
locator fallback or bounded retry. Recovery is finite and artifact-driven; it
never asks an LLM to improvise another action.

CLI exit codes are `0` for success, `10` for a business outcome, `20` for
incomplete discovery, `21` for configuration errors, `22` for execution
failure, and `130` for interruption.

## Safety

- Policy configuration allowlists the local fake-bank origin, routes, and
  supported action types.
- Decisions are classified as `SAFE`, `REQUIRES_HUMAN`, or `BLOCKED` with
  stable reason codes.
- Discovery, replay, observation, screenshots, and handoff instrumentation are
  policy-checked before browser operations.
- Click targets are inspected without acting so the resolved link or form
  destination is policy-checked even when the locator is role/name or text.
- External navigation and undeclared destructive behavior are blocked.
- The centralized `Redactor` removes API keys, authorization values, cookies,
  tokens, passwords, SSN-looking values, and configured sensitive fields before
  structured persistence.
- API credentials, browser cookies, raw model transcripts, and hidden reasoning
  are not part of capability artifacts.
- Screenshots are limited to the local synthetic application and must be
  inspected before inclusion in final evidence.
- Member IDs `12345`, `99999`, and `77777`, names, accounts, and balances are
  deterministic fake data.

## Evidence

`evidence/` is reserved for sanitized submission evidence. Its current
[evidence audit](evidence/README.md) explicitly marks the directory incomplete.

Currently present:

- a sanitized log and screenshot from a genuine discovery attempt that failed
  authentication before the first model decision;
- diagnostic evidence from failed development-fixture handoff attempts; and
- evidence from a live development-fixture handoff paused at `HUMAN_CONTROL`.

Currently missing:

- successful genuine LLM discovery evidence;
- the capability artifact compiled from that successful run;
- successful `12345` replay evidence from that artifact;
- `99999` / `MEMBER_NOT_FOUND` replay evidence from that artifact; and
- a completed live same-session handoff timeline.

Do not rename, copy, or present the development fixture or failed diagnostics
as genuine success evidence.

## Repository Structure

```text
.
├── AGENTS.md
├── PROJECT_SPEC.md
├── PLAN.md
├── README.md
├── pyproject.toml
├── .env.example
├── artifacts/
│   └── development/
│       └── get_member_savings_balance.json
├── evidence/
│   ├── README.md
│   ├── genuine-discovery/
│   └── handoff-live/
├── src/computer_use_automation/
│   ├── capabilities/
│   ├── discovery/
│   ├── handoff/
│   ├── mock_bank/
│   ├── observability/
│   ├── replay/
│   ├── safety/
│   ├── surface/
│   └── cli.py
└── tests/
```

Generated development output belongs under ignored `runtime/`. A future
successful discovery artifact should be written under `artifacts/generated/`
and copied into final evidence only after validation and secret inspection.

## Limitations

- The configured live OpenAI credential has not authenticated successfully, so
  genuine discovery has not completed.
- There is no genuine generated capability artifact in the repository.
- Deterministic success and `MEMBER_NOT_FOUND` are verified with the development
  fixture and automated tests, not final genuine-artifact evidence.
- The live headful handoff reached `HUMAN_CONTROL`, but the operator Resume
  request was not received and the run remains incomplete.
- The operator console is a local single-run demonstration without production
  authentication or multi-user coordination.
- The policy and artifact compiler intentionally target this narrow local fake
  bank workflow.
- The project does not implement production authentication, real financial
  integration, full multi-tenancy, or distributed infrastructure.

## Future Work

1. Configure a valid local OpenAI API credential and complete one genuine
   discovery run.
2. Review, validate, and preserve the artifact produced by that exact run.
3. Replay the genuine artifact for `12345` and `99999` with LLM access disabled.
4. Complete and verify the existing same-session handoff Resume/Abort flow.
5. Replace diagnostic evidence with a coherent, sanitized final evidence
   package and update its index.
