"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Background, Controls, type Edge, type Node, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { ArrowLeft, ClockCounterClockwise, GitBranch } from "@phosphor-icons/react";
import { TowerNav } from "@/components/TowerNav";
import { apiFetch, ensureSession, getApiBaseUrl, loginAsRole, type Role } from "@/lib/api";

interface TimelineStep {
  step: number;
  checkpoint_id: string;
  next_nodes: string[];
  status: string;
  retrieval_plan: string[];
  evidence_grade: string | null;
  hitl_required: boolean;
  injection_flags: string[];
  trace_events: Array<{ node: string; ts: number; [key: string]: unknown }>;
}

interface TraceResponse {
  thread_id: string;
  run: { status: string; invoice_id: string; token_budget_used: number; cost_usd: string };
  checkpoint_count: number;
  timeline: TimelineStep[];
}

const DAG_NODES: Array<{ id: string; label: string; x: number; y: number }> = [
  { id: "sanitize_extract", label: "sanitize_extract (Zero Tools)", x: 220, y: 20 },
  { id: "quarantine_escalate", label: "quarantine_escalate", x: 10, y: 120 },
  { id: "erp_lookup", label: "erp_lookup (MCP)", x: 320, y: 120 },
  { id: "deterministic_math", label: "deterministic_math (Decimal)", x: 320, y: 220 },
  { id: "auto_stage_clean", label: "auto_stage_clean", x: 560, y: 320 },
  { id: "dynamic_retrieval", label: "dynamic_retrieval", x: 220, y: 320 },
  { id: "crag_grader", label: "crag_grader", x: 220, y: 420 },
  { id: "query_rewrite", label: "query_rewrite (<=2)", x: 10, y: 420 },
  { id: "propose_resolution", label: "propose_resolution", x: 220, y: 520 },
  { id: "stage_within_policy", label: "stage_within_policy", x: 480, y: 620 },
  { id: "hitl_approval", label: "hitl_approval (interrupt)", x: 180, y: 620 },
  { id: "commit_ledger", label: "commit_ledger (Token)", x: 60, y: 730 },
  { id: "dispute_reject", label: "dispute_reject", x: 310, y: 730 },
];

const DAG_EDGES: Edge[] = [
  { id: "e1", source: "sanitize_extract", target: "quarantine_escalate" },
  { id: "e2", source: "sanitize_extract", target: "erp_lookup" },
  { id: "e3", source: "erp_lookup", target: "deterministic_math" },
  { id: "e4", source: "deterministic_math", target: "auto_stage_clean" },
  { id: "e5", source: "deterministic_math", target: "dynamic_retrieval" },
  { id: "e6", source: "dynamic_retrieval", target: "crag_grader" },
  { id: "e7", source: "crag_grader", target: "query_rewrite" },
  { id: "e8", source: "query_rewrite", target: "dynamic_retrieval" },
  { id: "e9", source: "crag_grader", target: "propose_resolution" },
  { id: "e10", source: "propose_resolution", target: "stage_within_policy" },
  { id: "e11", source: "propose_resolution", target: "hitl_approval" },
  { id: "e12", source: "hitl_approval", target: "commit_ledger" },
  { id: "e13", source: "hitl_approval", target: "dispute_reject" },
  { id: "e14", source: "quarantine_escalate", target: "dispute_reject" },
];

export default function LiveTracePage() {
  const params = useParams<{ threadId: string }>();
  const threadId = params.threadId;

  const [role, setRole] = useState<Role>("controller");
  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [selectedStepIdx, setSelectedStepIdx] = useState<number>(0);
  const [sseLive, setSseLive] = useState<boolean>(false);

  const loadTrace = useCallback(async (tok: string) => {
    const data = await apiFetch<TraceResponse>(`/api/v1/runs/${threadId}/trace`, {}, tok);
    setTrace(data);
    if (data.timeline.length > 0) {
      setSelectedStepIdx(data.timeline.length - 1);
    }
  }, [threadId]);

  useEffect(() => {
    let abortCtrl: AbortController | null = null;
    ensureSession("controller").then(async (sess) => {
      setRole(sess.user.role);
      await loadTrace(sess.access_token);

      // Connect SSE stream for live checkpoint updates
      abortCtrl = new AbortController();
      setSseLive(true);
      try {
        const resp = await fetch(`${getApiBaseUrl()}/api/v1/runs/${threadId}/stream`, {
          headers: { Authorization: `Bearer ${sess.access_token}` },
          signal: abortCtrl.signal,
        });
        const reader = resp.body?.getReader();
        if (reader) {
          const dec = new TextDecoder();
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            const chunk = dec.decode(value);
            if (chunk.includes("checkpoint") || chunk.includes("terminal")) {
              await loadTrace(sess.access_token);
            }
          }
        }
      } catch {
        // Closed or aborted
      } finally {
        setSseLive(false);
      }
    });
    return () => abortCtrl?.abort();
  }, [loadTrace, threadId]);

  async function handleRoleChange(nextRole: Role) {
    const sess = await loginAsRole(nextRole);
    setRole(sess.user.role);
    loadTrace(sess.access_token);
  }

  const activeStep = trace?.timeline[selectedStepIdx];
  const executedNodeSet = useMemo(() => {
    const s = new Set<string>();
    (activeStep?.trace_events || []).forEach((ev) => s.add(ev.node));
    return s;
  }, [activeStep]);
  const nextNodeSet = useMemo(() => new Set(activeStep?.next_nodes || []), [activeStep]);

  const flowNodes: Node[] = useMemo(
    () =>
      DAG_NODES.map((n) => {
        const isNext = nextNodeSet.has(n.id);
        const isDone = executedNodeSet.has(n.id);
        return {
          id: n.id,
          position: { x: n.x, y: n.y },
          data: { label: n.label },
          style: {
            background: isNext ? "#2a160e" : isDone ? "#0f2920" : "#12151b",
            color: "#f3f5f8",
            border: isNext ? "1.5px solid #ff5a1f" : isDone ? "1px solid #10b981" : "1px solid #252a34",
            borderRadius: "6px",
            fontSize: "11px",
            padding: "8px 12px",
            width: 210,
          },
        };
      }),
    [executedNodeSet, nextNodeSet]
  );

  return (
    <div className="min-h-[100dvh] bg-[#0b0d10] text-[#f3f5f8]">
      <TowerNav role={role} onRoleChange={handleRoleChange} />

      <main className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Link
              href="/tower"
              className="inline-flex h-9 items-center gap-1.5 rounded border border-[#252a34] bg-[#12151b] px-3 text-xs text-[#9ba3b0] hover:text-white"
            >
              <ArrowLeft size={14} />
              <span>Queue</span>
            </Link>
            <div>
              <h1 className="text-lg font-semibold font-mono-tabular flex items-center gap-2">
                <GitBranch size={18} className="text-[#ff5a1f]" />
                <span>LangGraph Execution & Checkpoint Trace // {threadId}</span>
              </h1>
              <div className="text-xs text-[#9ba3b0]">
                SSE: {sseLive ? "Connected" : "Synced"} | Checkpoints: {trace?.checkpoint_count ?? 0} | Tokens:{" "}
                {trace?.run?.token_budget_used ?? 0} | Cost: ${trace?.run?.cost_usd ?? "0.00"}
              </div>
            </div>
          </div>

          {trace?.run?.invoice_id && (
            <Link
              href={`/tower/invoices/${trace.run.invoice_id}`}
              className="inline-flex h-9 items-center gap-1.5 rounded border border-[#252a34] bg-[#12151b] px-3 text-xs text-[#f3f5f8] hover:border-[#3b4252]"
            >
              Open Split-Pane Inspector
            </Link>
          )}
        </div>

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* React Flow Live DAG */}
          <div className="lg:col-span-7 h-[640px] rounded border border-[#252a34] bg-[#12151b] overflow-hidden">
            <ReactFlow nodes={flowNodes} edges={DAG_EDGES} fitView>
              <Background color="#252a34" gap={20} />
              <Controls />
            </ReactFlow>
          </div>

          {/* Time-Travel Checkpoint Inspector */}
          <div className="lg:col-span-5 rounded border border-[#252a34] bg-[#12151b] p-4 flex flex-col gap-4 h-[640px]">
            <div className="flex items-center justify-between border-b border-[#252a34] pb-3">
              <span className="flex items-center gap-2 text-xs font-mono-tabular text-[#9ba3b0]">
                <ClockCounterClockwise size={15} className="text-[#ff5a1f]" />
                <span>POSTGRESSAVER TIME-TRAVEL INSPECTOR</span>
              </span>
              <span className="text-[11px] font-mono-tabular text-[#677080]">
                Step {activeStep?.step ?? 0} / {trace?.checkpoint_count ?? 0}
              </span>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {(trace?.timeline || []).map((st, idx) => (
                <button
                  key={st.checkpoint_id || idx}
                  type="button"
                  onClick={() => setSelectedStepIdx(idx)}
                  className={`h-8 rounded px-2.5 text-xs font-mono-tabular cursor-pointer ${
                    idx === selectedStepIdx
                      ? "bg-[#ff5a1f] text-[#0b0d10] font-semibold"
                      : "border border-[#252a34] bg-[#0b0d10] text-[#9ba3b0] hover:text-white"
                  }`}
                >
                  #{st.step}
                </button>
              ))}
            </div>

            {activeStep && (
              <div className="flex-1 overflow-y-auto space-y-3">
                <div className="rounded border border-[#252a34] bg-[#0b0d10] p-3 text-xs font-mono-tabular space-y-1">
                  <div className="text-[#677080]">CHECKPOINT ID: {activeStep.checkpoint_id}</div>
                  <div>NEXT NODES: {activeStep.next_nodes.join(", ") || "END"}</div>
                  <div>RETRIEVAL PLAN: {activeStep.retrieval_plan.join(", ") || "none"}</div>
                  <div>EVIDENCE GRADE: {activeStep.evidence_grade || "n/a"}</div>
                  <div>HITL REQUIRED: {String(activeStep.hitl_required)}</div>
                </div>

                <div className="rounded border border-[#252a34] bg-[#0b0d10] p-3">
                  <div className="text-[11px] font-mono-tabular text-[#9ba3b0] mb-2">SUPERSTEP STATE TRACE</div>
                  <pre className="whitespace-pre-wrap text-[11px] font-mono-tabular text-[#f3f5f8]">
                    {JSON.stringify(activeStep.trace_events, null, 2)}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
