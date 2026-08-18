# Evidence Audit — Incomplete

This directory is **not yet a final submission evidence package**. It contains
real diagnostic output from attempted runs, but the required successful genuine
LLM discovery and its generated capability artifact do not exist. Nothing here
should be represented as proof of a successful end-to-end submission run.

## Required evidence status

| Requirement | Status | Available proof |
| --- | --- | --- |
| Successful genuine LLM discovery | Missing | The genuine API attempt failed authentication before the first model decision. |
| Genuine generated capability artifact | Missing | No artifact was compiled because discovery did not succeed. |
| Successful deterministic replay | Missing | No genuine generated artifact exists to replay. |
| `MEMBER_NOT_FOUND` deterministic replay | Missing | No genuine generated artifact exists to replay. |
| Human escalation/handoff | Incomplete | A real headful handoff reached `HUMAN_CONTROL`, but it has not received Resume and has no terminal result. It used the development fixture and is not genuine-discovery artifact evidence. |
| Structured discovery log | Diagnostic only | The failed genuine API attempt has a sanitized JSONL log. |
| Structured replay logs | Diagnostic only | Failed/incomplete development-fixture handoff attempts have sanitized JSONL logs. |
| Screenshots/state evidence | Diagnostic only | Screenshots show the synthetic bank home, handoff interstitial, and one stale-server failure. |

## Current diagnostic files

- `genuine-discovery/disc-ae19479a5f6c4a558b8de6d4806f7fef/events.jsonl`
  records a real OpenAI-backed discovery attempt that stopped with an
  authentication failure before any model decision.
- `genuine-discovery/disc-ae19479a5f6c4a558b8de6d4806f7fef/screenshots/step-0-failure.png`
  shows the reachable synthetic bank at that failure.
- `handoff-live/replay-e61d1a13fdf24c5c99066a46980cb04f/` records a failed
  handoff attempt against a stale local server process.
- `handoff-live/replay-85d19cedd7814c1db295409fd552ef1e/` records a failed
  handoff attempt that exposed and led to correction of an evidence-summary
  length defect.
- `handoff-live/replay-aa4cc6b30981476592d1871809a61402/` is the current
  real headful handoff attempt. It reached `HUMAN_CONTROL` and remains
  incomplete. This run uses the explicitly labeled development fixture.

The development fixture at
`artifacts/development/get_member_savings_balance.json` is deliberately not
copied or represented here as a genuine generated artifact.

## Secret audit

On 2026-08-18, every JSON/JSONL file and screenshot currently in this
directory was inspected. Pattern checks covered API keys, authorization
values, cookies, tokens, passwords, provider-masked key fragments, and
SSN-looking values. Text and PNG embedded-string scans passed. All displayed
banking data is deterministic synthetic test data. Evidence references were
normalized to repository-relative paths so local account names are not retained.
