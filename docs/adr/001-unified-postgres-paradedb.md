# ADR-001: Unified PostgreSQL Data Plane (ParadeDB `pg_search` + `pgvector` + PageIndex JSONB)

## Status
Accepted

## Context
Three-way financial reconciliation requires combining four distinct data access patterns:
1. Exact relational joins across `vendors`, `purchase_orders`, `po_lines`, `goods_receipts`, and `invoices`.
2. Exact/fuzzy lexical matching on SKUs, GL codes, and invoice identifiers (`SKU-101A`, `6100-FREIGHT`).
3. Hierarchical long-document navigation across multi-page Vendor MSAs containing rebate tiers and tax tables.
4. Semantic retrieval over corporate accounting policies and historical exception memos.

Splitting these across separate systems (PostgreSQL + Elasticsearch + Pinecone) introduces dual-write drift, stale deletes, and broken ACID guarantees during SOX audit logging.

## Decision
Consolidate all four storage and retrieval modes inside a single **ParadeDB PostgreSQL** instance:
- **Relational + Audit:** Standard SQL tables plus an append-only `audit_events` table protected by a `BEFORE UPDATE OR DELETE` PostgreSQL trigger.
- **BM25 Lexical Search:** ParadeDB `pg_search` (Tantivy) indexes (`ix_knowledge_chunks_bm25`, `ix_po_lines_bm25`).
- **Dense Semantic Search:** `pgvector` HNSW cosine indexes (`ix_knowledge_chunks_embedding_hnsw`), fused with BM25 via Reciprocal Rank Fusion (`k=60`) and reranked.
- **Vectorless Contract Trees:** PageIndex-style hierarchical JSONB trees (`msa_trees` + `msa_sections`) that retrieve intact full contract sections with exact page citations instead of shredding tables into fixed token chunks.
- **Durable Agent Checkpoints:** LangGraph `PostgresSaver` checkpoint tables inside the same ACID database.

## Consequences & Trade-Offs
- **Positive:** Single backup/ACID boundary, zero cross-store sync lag, measurable Recall@5 and NDCG@10 gains over dense-only RAG.
- **Cloud Trade-Off:** Managed cloud Postgres offerings such as AWS RDS do not natively ship ParadeDB's Rust `pg_search` extension. Production cloud deployments run ParadeDB's container on ECS/EC2 with persistent EBS storage, or isolate Tantivy behind the same retrieval repository interface.
