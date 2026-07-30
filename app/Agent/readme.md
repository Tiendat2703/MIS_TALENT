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

When a validator verdict is not `PASS`, the event log records
`validation_challenge` and `stage_rework_requested`. The challenge tickets are
sent back to the agent that produced the rejected pack through
`validation_feedback`; that agent reruns and the validator checks only the latest
attempt. Each stage has three attempts by default. The next stage never starts
until the current one passes; after the budget is exhausted, the run ends in
`run_review` at the blocked stage.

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
