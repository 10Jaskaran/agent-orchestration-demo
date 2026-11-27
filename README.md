# Agent orchestration — standalone demonstration

**Original demonstration code, not production code.** This sample illustrates a planner–executor approach to an intelligence workflow, inspired only by a high-level description of M Booth Intel-style orchestration. It is not affiliated with, endorsed by, or a reconstruction of M Booth's implementation. It contains no proprietary source, client data, credentials, internal architecture, or verified business metrics. This code sample is not evidence of past production authorship or deployment.

## Run

Requires Python 3.11 or newer; standard library only. No installation, API keys, cloud account, network access, or paid services are needed.

```sh
python3 demo.py
python3 -m unittest discover -s tests -v
```

Run from this directory. The demo prints `completed`, a report containing **20 fictional mentions across 2 synthetic sources**, and conservative budget accounting. These are fixture values, not production measurements.

## What to review

- `executor.py`: strict JSON plan parsing, full-plan preflight validation, tool authorization, sequential execution, failure handling, and per-run budgets.
- `demo.py`: fictional acquisition → deterministic aggregation → report workflow with a fixed planner and typed tool data checks.
- `tests/test_executor.py`: adversarial plans, denied tools, invalid output, low confidence, bounded retries, budget exhaustion, deadlines, cancellation, and concurrent run isolation.

The planner proposes a JSON object containing `steps`, each with exactly `id`, `tool`, and `args`. The application supplies the registry and allowlist; the planner cannot expand them. Every step is validated before any tool executes. Each tool receives a copy of previously accepted outputs. The demo's analysis and report tools expect `research` and `insights` respectively; missing or reordered prerequisites fail closed. This is a sequential sample, not a general DAG scheduler.

Tool envelopes contain `data` and `confidence`. Data validation and confidence checks happen before downstream access. Bad plans, invalid outputs, and low confidence produce `review_required`; they do not silently fabricate replacements. This status is a handoff signal only: no human-review service is implemented. Confidence is an adapter-provided signal, not a calibrated probability or proof of accuracy.

## Failure and budget policy

| Condition | Behavior |
| --- | --- |
| Malformed plan or denied tool | Reject before tool execution |
| Invalid data or low confidence | Stop; return only previously accepted outputs |
| Explicit transient failure or tool timeout | Retry only an explicitly idempotent tool |
| Permanent/unknown exception | Stop without retry; redact exception text |
| Retry limit reached | Stop after initial attempt plus configured retries |
| Attempt, token, or cost budget exceeded | Refuse the next call before dispatch |
| Run deadline | Cancel cooperative execution and return `timed_out` |
| Caller cancellation | Propagate cancellation |

Every planning/tool attempt consumes the global attempt allowance. Planning reserves its token and cost caps up front; each tool attempt reserves its configured cost, including failed attempts. Reservations are never refunded. Cost units are illustrative integers, **not dollar prices**. The offline planner consumes no real tokens or money.

A real planner adapter must enforce the supplied token cap across input and output and configure a conservative cost bound. This executor cannot verify provider usage or prevent an adapter from underreporting costs. Tools must not make unaccounted model calls: route such calls through additional budget reservations in a real integration. Tools, validators, registry, and limits are trusted application code; model JSON and tool results are untrusted data. Do not let the model set cost estimates or retry safety.

## Deliberate scope and limitations

No real LLM is used. The `Planner` protocol is the extension point; the fixture planner makes runs reproducible. Authorization, arithmetic, schema checks, accounting, and retry decisions are deterministic Python. There is no dynamic import, arbitrary shell execution, or model-generated code execution.

Python asynchronous deadlines require cooperative adapters. They do not forcibly interrupt blocking code, kill subprocesses, or guarantee that a remote side effect stopped after cancellation. Only mark tools idempotent when repeats are safe; real writes need provider-supported idempotency keys and reconciliation. The allowlist is not an operating-system sandbox.

Events contain step IDs and attempt numbers, not arguments or error text. IDs still originate in the plan, and returned outputs may contain sensitive data in a real integration; use controlled identifiers, access restrictions, and redaction before exporting telemetry. This demo's data is entirely fictional.

Production work would require tenant-aware authorization, credential management, durable execution state, dependency validation, distributed budgets, provider usage reconciliation, calibrated evaluations, rate limiting, secure observability, and human-review integration. No production readiness, latency, revenue, scale, or cost claims are made.

## Sharing

Suggested repository name: `agent-orchestration-demo`. Publish only this standalone sample, labeled as a demonstration. Do not add employer source code, client material, internal endpoints, credentials, or invented project metrics.
