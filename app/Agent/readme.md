# Integrated agent pipeline

Process every contract from the configured database source. The runtime has no
mock-data fallback; a database error stops the run:

```bash
python3 -m app.Agent.pipeline
```

Evaluate one externally uploaded contract while still loading the normal source
as portfolio context:

```bash
python3 -m app.Agent.pipeline \
  --input decision_agent_sample/sample_data/new_contract_upload.json \
  --reference-date 2026-07-18
```

The upload JSON is the contract object itself; it has no package wrapper. The
application merges it into an in-memory copy for this run and does not insert it
into the normal contract table.

HTTP uploads use a Finance preflight gate before a session is allocated:

```text
POST /finance/preflight
  -> Finance_Agent_Preflight(load_and_validate, missing_data)
  -> AWAITING_INPUT: return missing_fields/data_issues, no session
  -> RUNNING: allocate session and start Finance -> Risk -> Decision
```

The preflight agent has its own prompt and three read-only tools. Structured
validation checks the six required contract fields. When `gross_margin` is
missing, the agent may load only the OPC service catalog and select a service
identifier from the description. Application code validates that identifier and
resolves `target_margin` from the database; the LLM never supplies the number.
`POST /runs` with a contract body uses the same gate, while `POST /runs` without
a body keeps automatic batch mode.

The upload schema remains optional so preflight can report all missing values in
one response. The six initial required fields are:

```text
customer_id, start_date, end_date, description, contract_value, payment_terms
```

`gross_margin` must be user-provided or explicitly confirmed from the catalog
recommendation before the run starts. The backend then generates `contract_id`,
persists the row with `Pending approval`, and starts the pipeline.

`requested_amount` may remain null at submission. For an explicit financing term
in `payment_terms`, Finance uses its stated percentage/amount or 100% of
`contract_value` when none is stated. Finance leaves `funding_need_type` null;
Decision reads the bank catalog and owns the product/type selection.

Precomputed risk fields are intentionally rejected. Risk evidence must come from
the authoritative portfolio/risk sources or be reported as insufficient.

The orchestrator allocates one PostgreSQL `bigint` session id before execution,
then calls `Runner.run()` once. SDK handoffs are wired as:

```text
Finance_Agent --{session_id}--> Risk_Agent --{session_id}--> Decision_Agent
```

Public HTTP runs use the gated orchestrator instead of the uninterrupted SDK
handoff chain:

```text
Finance -> Validate(finance) -> Risk -> Validate(risk)
        -> Decision -> Validate(decision) -> Dashboard
```

Each stage gets one attempt by default (`DEFAULT_STAGE_MAX_ATTEMPTS = 1`). When a
validator verdict is not `PASS`, the event log records `validation_challenge` and
the run ends in `run_review` at that stage with the challenge tickets attached for
a human to read. The next stage never starts.

A verdict blocks; a broken validator does not. If the validator returns a report
the schema rejects, it is shown the error and asked once more. If it raises at all —
model, network, evidence tool — or if the second report is also malformed, the gate
is left unverified: the event log records `validation_skipped` with the reason and
error, and the pipeline runs the remaining agents through to the dashboard. Losing
one QC gate beats losing a finished run, and no stage is ever assumed to have
passed. Look for `qc_verdict_missing` in the log to see which gate was empty.

The rework loop is kept but switched off by default. Pass
`stage_max_attempts > 1` to `run_validated_pipeline` and a rejected pack is sent
back to the agent that produced it through `validation_feedback`, together with
`stage_rework_requested`; that agent reruns and the validator checks only the
latest attempt. After the budget is exhausted the run blocks exactly as above.

Business packs do not travel in handoff tool arguments. Finance inserts one
`FinanceBatchPack` into `context.finance_pack`; Risk reads it by id and updates
one `RiskBatchPack`; Decision reads both and updates `decision_pack`. `LogsAgent`
stores operational logs only.

Approval continuation remains separate:

```bash
python3 -m app.service.approval <session_id> <approval_id> accept
python3 -m app.service.approval <session_id> <approval_id> reject
```

The continuation reloads the saved Decision conversation and may update only the
approved contract card. It never reruns Finance or Risk.
