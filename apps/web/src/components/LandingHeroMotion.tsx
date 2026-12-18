"use client";

import { motion, useReducedMotion } from "motion/react";
import { ArrowRight, CheckCircle, LockKey, WarningOctagon } from "@phosphor-icons/react";
import Link from "next/link";

export function LandingHeroCopy() {
  const reduce = useReducedMotion();

  return (
    <motion.div
      initial={reduce ? false : { opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: "easeOut" }}
      className="flex flex-col items-start gap-6"
    >
      <span className="inline-flex items-center gap-2 rounded border border-[#252a34] bg-[#12151b] px-3 py-1 text-[11px] font-mono-tabular uppercase tracking-[0.16em] text-[#9ba3b0]">
        <span className="h-1.5 w-1.5 rounded-full bg-[#ff5a1f]" />
        SOX 404 Bounded Autonomy
      </span>

      <h1 className="text-4xl font-semibold tracking-tight leading-[1.08] text-[#f3f5f8] md:text-5xl lg:text-6xl">
        Three-way financial close without LLM math.
      </h1>

      <p className="max-w-[56ch] text-base leading-relaxed text-[#9ba3b0]">
        Match vendor PDFs against ERP purchase orders, goods receipts, and multi-page MSAs using deterministic Decimal MCP tools and controller approval gates.
      </p>

      <div className="flex flex-wrap items-center gap-3 pt-1">
        <Link
          href="/tower"
          className="inline-flex h-11 items-center gap-2 rounded bg-[#ff5a1f] px-5 text-sm font-medium text-[#0b0d10] transition-colors hover:bg-[#ff713d] active:scale-[0.98]"
        >
          <span>Open Control Tower</span>
          <ArrowRight size={16} weight="bold" />
        </Link>
        <Link
          href="/tower/observability"
          className="inline-flex h-11 items-center gap-2 rounded border border-[#252a34] bg-[#12151b] px-5 text-sm font-medium text-[#f3f5f8] transition-colors hover:border-[#3a4252] hover:bg-[#181c24]"
        >
          <span>View Telemetry</span>
        </Link>
      </div>
    </motion.div>
  );
}

export function LandingPipelinePreview() {
  const reduce = useReducedMotion();

  const steps = [
    {
      node: "sanitize_extract",
      detail: "Zero-tool PDF sandbox + hidden-text injection scan",
      status: "QUARANTINE READY",
      tone: "text-[#ef4444] border-[#ef4444]/30 bg-[#ef4444]/10",
      icon: WarningOctagon,
    },
    {
      node: "recon_math_mcp",
      detail: "Exact Decimal 3-way qty, unit drift, tax & FX proof",
      status: "0.00 DRIFT",
      tone: "text-[#10b981] border-[#10b981]/30 bg-[#10b981]/10",
      icon: CheckCircle,
    },
    {
      node: "pageindex_tree_nav",
      detail: "Vectorless JSONB MSA traversal citing pp. 3-4 §3.2",
      status: "INTACT CLAUSE",
      tone: "text-[#ff5a1f] border-[#ff5a1f]/30 bg-[#ff5a1f]/10",
      icon: CheckCircle,
    },
    {
      node: "hitl_interrupt",
      detail: "PostgresSaver pause > $250 until Controller resume",
      status: "TOKEN GATED",
      tone: "text-[#f59e0b] border-[#f59e0b]/30 bg-[#f59e0b]/10",
      icon: LockKey,
    },
  ];

  return (
    <motion.div
      initial={reduce ? false : { opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, delay: 0.08, ease: "easeOut" }}
      className="w-full rounded border border-[#252a34] bg-[#12151b] p-5"
    >
      <div className="flex items-center justify-between border-b border-[#252a34] pb-3 mb-4">
        <span className="text-xs font-mono-tabular text-[#9ba3b0]">RECON_GRAPH_EXECUTION // LIVE SPEC</span>
        <span className="text-[11px] font-mono-tabular text-[#ff5a1f]">PostgresSaver Sync</span>
      </div>

      <div className="space-y-2.5">
        {steps.map((s) => {
          const Icon = s.icon;
          return (
            <div
              key={s.node}
              className="flex items-center justify-between gap-3 rounded border border-[#252a34] bg-[#0b0d10] px-3.5 py-3"
            >
              <div className="flex items-start gap-3 min-w-0">
                <Icon size={18} className="mt-0.5 shrink-0 text-[#9ba3b0]" />
                <div className="min-w-0">
                  <div className="text-xs font-mono-tabular font-medium text-[#f3f5f8]">{s.node}</div>
                  <div className="text-xs text-[#677080] truncate">{s.detail}</div>
                </div>
              </div>
              <span className={`shrink-0 rounded border px-2 py-0.5 text-[10px] font-mono-tabular ${s.tone}`}>
                {s.status}
              </span>
            </div>
          );
        })}
      </div>
    </motion.div>
  );
}
