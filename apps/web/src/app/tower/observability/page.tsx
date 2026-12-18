"use client";

import { useCallback, useEffect, useState } from "react";
import { ChartBar, ShieldWarning } from "@phosphor-icons/react";
import { TowerNav } from "@/components/TowerNav";
import { apiFetch, ensureSession, loginAsRole, type Role } from "@/lib/api";

interface StrategyMetric {
  recall_at_5: number;
  precision_at_5: number;
  mrr: number;
  ndcg_at_10: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
}

interface ObservabilityData {
  status_breakdown: Array<{ status: string; cnt: number; abs_var_sum: string }>;
  run_stats: { total_runs: number; avg_cost_usd: string; avg_tokens: string };
  security_stats: { blocked_injections: number };
  retrieval_ablation: {
    query_count: number;
    strategies: Record<string, StrategyMetric>;
  } | null;
  eval_summary: Record<string, unknown> | null;
}

export default function ObservabilityPage() {
  const [role, setRole] = useState<Role>("controller");
  const [data, setData] = useState<ObservabilityData | null>(null);

  const loadMetrics = useCallback(async (tok: string) => {
    const res = await apiFetch<ObservabilityData>("/api/v1/observability/metrics", {}, tok);
    setData(res);
  }, []);

  useEffect(() => {
    ensureSession("controller").then((sess) => {
      setRole(sess.user.role);
      loadMetrics(sess.access_token);
    });
  }, [loadMetrics]);

  async function handleRoleChange(nextRole: Role) {
    const sess = await loginAsRole(nextRole);
    setRole(sess.user.role);
    loadMetrics(sess.access_token);
  }

  const strategies = data?.retrieval_ablation?.strategies || {};

  return (
    <div className="min-h-[100dvh] bg-[#0b0d10] text-[#f3f5f8]">
      <TowerNav role={role} onRoleChange={handleRoleChange} />

      <main className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6 space-y-6">
        <div>
          <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2">
            <ChartBar size={20} className="text-[#ff5a1f]" />
            <span>Observability & Evaluation Dashboard</span>
          </h1>
          <p className="mt-1 text-xs text-[#9ba3b0]">
            Measured ParadeDB retrieval ablations, latency percentiles, tiered model cost, and OWASP security blocks.
          </p>
        </div>

        {/* Live Telemetry Cards */}
        <div className="grid grid-cols-2 gap-px bg-[#252a34] border border-[#252a34] md:grid-cols-4">
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">TOTAL LANGGRAPH RUNS</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold">{data?.run_stats?.total_runs ?? 0}</div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">AVG COST / INVOICE</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold text-[#10b981]">
              ${Number(data?.run_stats?.avg_cost_usd ?? 0).toFixed(5)}
            </div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">AVG TOKENS / RUN</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold">
              {Math.round(Number(data?.run_stats?.avg_tokens ?? 0))}
            </div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080] flex items-center gap-1">
              <ShieldWarning size={13} className="text-[#ef4444]" />
              <span>BLOCKED INJECTIONS</span>
            </div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold text-[#ef4444]">
              {data?.security_stats?.blocked_injections ?? 0}
            </div>
          </div>
        </div>

        {/* Retrieval Ablation Chart & Table */}
        <div className="rounded border border-[#252a34] bg-[#12151b] p-5 space-y-4">
          <div className="flex items-center justify-between border-b border-[#252a34] pb-3">
            <h2 className="text-sm font-semibold">
              Retrieval Ablation Study ({data?.retrieval_ablation?.query_count ?? 0} Labeled Queries)
            </h2>
            <span className="text-xs font-mono-tabular text-[#9ba3b0]">Dense-Only vs. BM25 vs. Hybrid vs. Dynamic Router</span>
          </div>

          {Object.keys(strategies).length === 0 ? (
            <div className="py-8 text-center text-xs text-[#677080]">
              Run `python evals/retrieval_benchmark.py` or `make eval` to populate measured ablation metrics.
            </div>
          ) : (
            <div className="space-y-4">
              {Object.entries(strategies).map(([name, m]) => (
                <div key={name} className="rounded border border-[#252a34] bg-[#0b0d10] p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono-tabular">
                    <span className="font-semibold text-[#f3f5f8]">{name}</span>
                    <span className="text-[#9ba3b0]">
                      Recall@5: <strong className="text-[#ff5a1f]">{(m.recall_at_5 * 100).toFixed(1)}%</strong> | MRR:{" "}
                      {(m.mrr * 100).toFixed(1)}% | NDCG@10: {(m.ndcg_at_10 * 100).toFixed(1)}% | p50/p95:{" "}
                      {m.p50_latency_ms}ms / {m.p95_latency_ms}ms
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <div className="text-[10px] font-mono-tabular text-[#677080] mb-1">Recall@5</div>
                      <div className="h-2 rounded bg-[#252a34]">
                        <div className="h-2 rounded bg-[#ff5a1f]" style={{ width: `${m.recall_at_5 * 100}%` }} />
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] font-mono-tabular text-[#677080] mb-1">NDCG@10</div>
                      <div className="h-2 rounded bg-[#252a34]">
                        <div className="h-2 rounded bg-[#10b981]" style={{ width: `${m.ndcg_at_10 * 100}%` }} />
                      </div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
