# ADR-002: Deterministic `Decimal` Math Isolation & Read/Write MCP Separation

## Status
Accepted

## Context
LLMs perform approximate token prediction rather than exact IEEE/GAAP financial arithmetic. Even rare floating-point or token rounding errors in 3-way matching (quantity shortages, unit price drift, tax rates, FX locks, and volume rebates) are unacceptable under SOX 404 controls.

## Decision
Enforce strict tool isolation via three independent **Model Context Protocol (`mcp` SDK)** servers:
1. `recon_math_mcp`: Executes all financial arithmetic using Python `decimal.Decimal` (`ROUND_HALF_UP`). Non-finite inputs (`NaN`, `Inf`, booleans) are rejected. The LLM receives pre-computed `math_proof` strings and never calculates numbers in its weights.
2. `erp_ledger_mcp`: Connects exclusively using the restricted `erp_readonly` PostgreSQL role (`GRANT SELECT` only) with parameterized SQL queries. Database-level privileges block mutations even if a prompt injection attempts SQL tampering.
3. `ledger_commit_mcp`: Restricted write surface. Every material commit requires a short-lived HMAC-SHA256 `approval_token` bound to `(thread_id, invoice_hash, actor_role='controller')`, generated only after authenticated Controller approval. Auto-staging is hard-capped at `abs(variance_usd) <= $25.00` with zero security flags.

## Consequences
- **Positive:** Zero hallucinated math in ledger postings and verifiable separation of duties between untrusted ingestion, investigation, and commit.
- **Trade-Off:** Slight serialization overhead across MCP tool boundaries compared to inline Python calls, offset by clean auditability and least-privilege enforcement.
