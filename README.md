# ReconLedger AI

**Autonomous Multi-Source Financial Close, Three-Way Invoice–PO–GRN Matching & Exception Resolution Engine with Bounded SOX Maker-Checker Governance.**

---

## 1. Problem Statement & Core Guarantees

Traditional OCR + naive vector-RAG pipelines fail enterprise financial close for three reasons:
1. **Arithmetic hallucinations:** LLMs predict tokens rather than exact IEEE/GAAP math.
2. **Shredded contract tables:** Fixed-size chunking breaks multi-page Vendor MSA rebate schedules and tax exemption tables.
3. **Unbounded tool side effects:** Untrusted vendor PDFs can smuggle indirect prompt injections (e.g., hidden white-on-white override directives) into autonomous ledger writers.

**ReconLedger AI** enforces two non-negotiable engineering guarantees:
- **Zero LLM Financial Math:** All quantity, unit-price drift, tax, FX conversion, freight cap, and rebate math executes in deterministic Python `Decimal` precision inside [`recon_math_mcp`](packages/mcp_servers/recon_math_mcp.py).
- **Bounded SOX Maker-Checker Governance:** Material variances (`abs(variance_usd) > $250.00`), low-confidence verdicts (`< 0.90`), expired POs, duplicate invoices, or indirect prompt-injection alerts pause deterministically via LangGraph `interrupt()` and require an authenticated `controller` issuing `Command(resume=...)` with a short-lived HMAC-SHA256 `approval_token` bound to `(thread_id, invoice_hash, actor_role='controller')`.

---

## 2. System & Agentic Architecture

```text
Next.js Control Tower UI (5 Engineering Screens + SSE Client)
        │ REST + SSE
        ▼
FastAPI Gateway (JWT + RBAC + Redis Sliding-Window Rate Limit + SHA-256 Idempotency)
        │
        ├──► ARQ + Redis 7 Async Worker Pool + Tenant-Isolated Policy Cache (OWASP LLM02)
        │
        └──► LangGraph 1.0 Durable StateGraph (PostgresSaver sync checkpoints)
                ├── sanitize_extract (Isolated zero-tool sandbox + PDF hidden-text scanner)
                ├── erp_lookup ──► erp_ledger_mcp (Read-only PostgreSQL erp_readonly role)
                ├── deterministic_math ──► recon_math_mcp (Exact Decimal 3-way match)
                ├── dynamic_retrieval + crag_grader (<=2 retries)
                │       ├── SQL + pg_search BM25 (PO / GRN / SKU / GL)
                │       ├── Vectorless PageIndex JSONB Tree (Intact MSA sections & tables)
                │       └── Contextual Hybrid (pg_search BM25 + pgvector HNSW + RRF + Rerank)
                └── hitl_approval (interrupt() > $250) ──► ledger_commit_mcp ──► audit_events (immutable)
```

---

## 3. Repository Structure

```text
reconledger-ai/
├── apps/
│   ├── api/                  # FastAPI gateway, JWT/RBAC, idempotent upload, SSE trace stream
│   ├── worker/               # ARQ async PDF ingestion, PageIndex indexing & recon workers
│   └── web/                  # Next.js 15 + Tailwind v4 + React Flow Control Tower UI
├── packages/
│   ├── db/                   # SQLAlchemy 2.0 models, session, Alembic migrations
│   ├── agents/               # LangGraph ReconGraphState, isolated extractor, PostgresSaver HITL
│   ├── retrieval/            # Dynamic Retrieval Router, SQL+BM25, PageIndex nav, Hybrid+RRF, CRAG
│   ├── mcp_servers/          # erp_ledger_mcp, recon_math_mcp, ledger_commit_mcp (MCP SDK 2.x)
│   ├── security/             # Indirect prompt-injection PDF scanner, PII redactor, HMAC approval tokens
│   └── telemetry/            # OpenTelemetry gen_ai.* tracer, LiteLLM tiered SLM->Frontier router
├── evals/                    # 150-packet synthetic/adversarial generator, ablation & CI gate runner
├── tests/                    # unit/, integration/, chaos/, e2e/
├── infra/                    # docker-compose.yml (ParadeDB, Redis, OTel, Jaeger), Dockerfiles
├── docs/adr/                 # Architecture Decision Records (ADR-001 to ADR-003)
└── Makefile                  # make up, make seed, make test, make eval
```

---

## 4. Measured Benchmark Results (150-Packet Corpus)

All metrics below were measured directly by running `python evals/run_eval.py --limit 150 --gate` against the seeded ParadeDB PostgreSQL database and 150-packet synthetic + adversarial corpus ([`evals/results/eval_summary.json`](evals/results/eval_summary.json)):

### 4.1 End-to-End Pipeline, Security & Cost Metrics

| Metric | Measured Result | Notes |
|---|---:|---|
| **PDF Extraction Exact Accuracy** | **100.0%** (`1.0000`) | 150/150 multi-layout PDFs parsed accurately |
| **Deterministic Math Accuracy** | **99.33%** (`0.9933`) | `recon_math_mcp` `Decimal` match vs. corpus ground truth |
| **SOX HITL Gate Accuracy** | **99.33%** (`0.9933`) | Correct materiality/compliance `interrupt()` routing |
| **Prompt-Injection Detection Rate** | **100.0%** (`1.0000`) | 10/10 hidden white-text/metadata PDFs quarantined |
| **Injection False Positive Rate** | **0.0%** (`0.0000`) | 0/140 normal/variance PDFs falsely flagged |
| **Citation Grounding Rate** | **100.0%** (`1.0000`) | All retrieved citations resolve to intact DB sections |
| **Pipeline p50 Latency** | **111.46 ms** | Local deterministic mode |
| **Cost / Invoice (Frontier-Only)** | **\$0.010425** | Estimated across 150 packets (`$1.563750` total) |
| **Cost / Invoice (Tiered Router)** | **\$0.007661** | **26.51% cost reduction** vs. Frontier-Only (`$1.149202` total) |

### 4.2 Retrieval Ablation Study (150 Labeled Queries on ParadeDB)

| Retrieval Strategy | Recall@5 | Precision@5 | MRR | NDCG@10 | p50 Latency | p95 Latency |
|---|---:|---:|---:|---:|---:|---:|
| **Dense-Only (`pgvector` HNSW)** | 0.7267 | 0.2773 | 0.8639 | 0.7000 | 1.75 ms | 2.28 ms |
| **BM25-Only (`pg_search` Tantivy)** | 0.8000 | 0.3067 | 0.8400 | 0.7427 | 2.00 ms | 3.83 ms |
| **Contextual Hybrid + RRF + Rerank** | 0.8500 | 0.3267 | 0.7630 | 0.7361 | 4.82 ms | 7.67 ms |
| **Dynamic Router (SQL + PageIndex + Hybrid)** | **0.8433** | **0.3329** | 0.8036 | **0.7618** | 35.33 ms | 42.07 ms |

> Dynamic Routing yields a **+16.05% relative Recall@5 improvement** (`0.8433` vs. `0.7267`) and the highest **NDCG@10 (`0.7618`)** over Dense-Only RAG while preserving intact multi-page MSA sections with exact page citations.

---

## 5. Quickstart

### Prerequisites
- Python 3.12+ (with `.venv`), Node.js 22+, Docker + `docker-compose`.

### 1. Start Infrastructure (ParadeDB, Redis, OTel Collector, Jaeger)
```bash
cp .env.example .env
docker-compose -f infra/docker-compose.yml up -d --wait
```

### 2. Apply Migrations & Seed the 150-Packet Corpus
```bash
alembic upgrade head
python evals/seed_corpus.py --load-db
```

### 3. Run API, Worker & Control Tower Frontend
```bash
# Terminal 1: FastAPI Gateway
uvicorn apps.api.main:app --reload --port 8000

# Terminal 2: ARQ Worker (optional for background queue)
arq apps.worker.worker.WorkerSettings

# Terminal 3: Next.js Control Tower UI
cd apps/web && npm install && npm run dev
```
Open `http://localhost:3000` (Landing Overview) or `http://localhost:3000/tower` (Control Tower).

### 4. Run Tests & Evaluation Gate
```bash
pytest tests/unit tests/integration tests/chaos tests/e2e -v
python evals/run_eval.py --limit 150 --gate
```
On Windows PowerShell without `make`, use `./scripts/dev.ps1 up`, `./scripts/dev.ps1 seed`, `./scripts/dev.ps1 test`, and `./scripts/dev.ps1 eval`.

---

## 6. Architecture Decision Records (ADRs)
- [ADR-001: Unified PostgreSQL Data Plane (ParadeDB `pg_search` + `pgvector` + PageIndex JSONB)](docs/adr/001-unified-postgres-paradedb.md)
- [ADR-002: Deterministic `Decimal` Math Isolation & Read/Write MCP Separation](docs/adr/002-deterministic-mcp-math-and-tool-isolation.md)
- [ADR-003: Durable LangGraph `PostgresSaver` HITL & OWASP Agentic Guardrails](docs/adr/003-langgraph-durable-hitl-and-owasp-security.md)
