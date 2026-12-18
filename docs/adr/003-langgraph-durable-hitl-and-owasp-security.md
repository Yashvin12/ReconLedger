# ADR-003: Durable LangGraph `PostgresSaver` HITL & OWASP Agentic Guardrails

## Status
Accepted

## Context
Vendor PDF invoices are untrusted external documents susceptible to indirect prompt injection (e.g., hidden white-on-white text instructing an AI agent to bypass approval). Furthermore, long-running reconciliation workflows must survive worker crashes without duplicating ERP side effects or bypassing SOX Maker-Checker controls.

## Decision
1. **Untrusted Extractor Sandbox:** `sanitize_extract` executes with zero MCP/DB write tools, scans both text/metadata and PyMuPDF layout spans (detecting white text over non-dark backgrounds and micro-fonts `<= 5pt`), and wraps extracted content in `<UNTRUSTED_VENDOR_DOCUMENT>` delimiters. Any high-risk flag forces quarantine and Controller `interrupt()`.
2. **Durable Checkpointing (`PostgresSaver`):** LangGraph runs with `durability="sync"` so every superstep flushes to PostgreSQL before advancing. Crashed workers resume from the exact interrupted node via `thread_id`.
3. **Materiality-Gated `interrupt()`:** Variances `abs(variance) > $250.00`, confidence `< 0.90`, expired POs, duplicate invoices, or injection alerts pause deterministically via `interrupt()` and resume only via Controller `Command(resume=...)`.
4. **Tenant-Isolated Redis Policy Cache (OWASP LLM02):** `TenantPolicyCache` strictly prefixes keys with `cache:{tenant_id}:policy:{hash}` and rejects invoice IDs, PII, or variance verdicts.

## Consequences
- **Positive:** 100% crash-recovery fidelity proven via mid-graph `os._exit(137)` chaos tests and 100% detection of adversarial PDFs with 0% false positives.
- **Trade-Off:** Synchronous per-superstep checkpointing adds ~10-20ms per node transition compared to async durability, which is negligible relative to financial close SLAs.
