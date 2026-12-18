/*
 * Design Read: B2B financial-ops infrastructure overview for technical engineering and finance leads,
 * with a Blackbox-inspired dark-charcoal technical precision language, leaning toward Tailwind v4 + Geist + Geist Mono + restrained Motion.
 * Dials: DESIGN_VARIANCE: 6, MOTION_INTENSITY: 5, VISUAL_DENSITY: 4.
 */
import Link from "next/link";
import { ArrowRight, Database, FilePdf, GitBranch, Lock, Scales, ShieldCheck } from "@phosphor-icons/react/dist/ssr";
import { LandingHeroCopy, LandingPipelinePreview } from "@/components/LandingHeroMotion";

export default function HomePage() {
  const pillars = [
    {
      title: "Zero LLM Arithmetic",
      body: "All quantity, unit-price drift, tax, FX, and rebate calculations execute inside recon_math_mcp using Python Decimal rounding.",
      icon: Scales,
    },
    {
      title: "Dynamic Multi-Lane Retrieval",
      body: "Routes PO/SKU checks to SQL + pg_search BM25, multi-page MSAs to PageIndex JSONB trees, and policies to Contextual Hybrid RRF.",
      icon: Database,
    },
    {
      title: "Crash-Safe SOX Governance",
      body: "PostgresSaver persists every superstep while variances over $250 or hidden PDF prompt injections pause at interrupt() for Controller sign-off.",
      icon: Lock,
    },
  ];

  const capabilities = [
    { label: "Untrusted PDF Sandbox", detail: "Zero-tool extractor scans hidden white text and metadata directives.", icon: FilePdf },
    { label: "Immutable Hash-Chained Audit", detail: "PostgreSQL trigger blocks UPDATE and DELETE on audit_events.", icon: ShieldCheck },
    { label: "Time-Travel State Inspection", detail: "Replay any LangGraph checkpoint superstep with exact state diffs.", icon: GitBranch },
  ];

  return (
    <div className="min-h-[100dvh] bg-[#0b0d10] text-[#f3f5f8] flex flex-col">
      <header className="h-16 border-b border-[#252a34] bg-[#0b0d10]">
        <div className="mx-auto flex h-full max-w-[1400px] items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5 text-sm font-semibold tracking-tight">
            <span className="flex h-7 w-7 items-center justify-center rounded border border-[#ff5a1f]/50 bg-[#ff5a1f]/15 text-[#ff5a1f]">
              <ShieldCheck size={16} weight="bold" />
            </span>
            <span>ReconLedger AI</span>
          </Link>
          <nav className="flex items-center gap-6 text-xs font-medium text-[#9ba3b0]">
            <Link href="/tower" className="hover:text-[#f3f5f8] transition-colors">
              Control Tower
            </Link>
            <Link href="/tower/observability" className="hover:text-[#f3f5f8] transition-colors">
              Benchmarks
            </Link>
          </nav>
        </div>
      </header>

      <main className="flex-1">
        {/* Asymmetric Split Hero */}
        <section className="mx-auto max-w-[1400px] px-4 sm:px-6 pt-14 pb-16 lg:pt-20 lg:pb-24">
          <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12">
            <div className="lg:col-span-6">
              <LandingHeroCopy />
            </div>
            <div className="lg:col-span-6">
              <LandingPipelinePreview />
            </div>
          </div>
        </section>

        {/* 3-Column Structural Grid */}
        <section className="border-t border-[#252a34] bg-[#12151b]/50">
          <div className="mx-auto max-w-[1400px] px-4 sm:px-6 py-16">
            <h2 className="text-2xl font-semibold tracking-tight text-[#f3f5f8] mb-8">
              Architecture built for audit verification
            </h2>
            <div className="grid grid-cols-1 gap-px bg-[#252a34] border border-[#252a34] md:grid-cols-3">
              {pillars.map((p) => {
                const Icon = p.icon;
                return (
                  <div key={p.title} className="bg-[#0b0d10] p-6">
                    <Icon size={20} className="text-[#ff5a1f] mb-4" />
                    <h3 className="text-base font-medium text-[#f3f5f8] mb-2">{p.title}</h3>
                    <p className="text-sm leading-relaxed text-[#9ba3b0]">{p.body}</p>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Compact Capability Strip */}
        <section className="border-t border-[#252a34]">
          <div className="mx-auto max-w-[1400px] px-4 sm:px-6 py-14">
            <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
              {capabilities.map((c) => {
                const Icon = c.icon;
                return (
                  <div key={c.label} className="flex items-start gap-3.5 rounded border border-[#252a34] bg-[#12151b] p-5">
                    <Icon size={20} className="mt-0.5 shrink-0 text-[#9ba3b0]" />
                    <div>
                      <div className="text-sm font-medium text-[#f3f5f8]">{c.label}</div>
                      <p className="mt-1 text-xs leading-relaxed text-[#9ba3b0]">{c.detail}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Direct Operational Entry */}
        <section className="border-t border-[#252a34] bg-[#12151b]">
          <div className="mx-auto flex max-w-[1400px] flex-col items-start justify-between gap-4 px-4 sm:px-6 py-12 sm:flex-row sm:items-center">
            <div>
              <h2 className="text-xl font-semibold tracking-tight text-[#f3f5f8]">
                Inspect live invoices, PageIndex MSA trees, and HITL approvals
              </h2>
              <p className="mt-1 text-sm text-[#9ba3b0]">
                Seeded with 150 vendor packets, 5 multi-page MSAs, and 10 prompt-injection test cases.
              </p>
            </div>
            <Link
              href="/tower"
              className="inline-flex h-11 shrink-0 items-center gap-2 rounded bg-[#ff5a1f] px-5 text-sm font-medium text-[#0b0d10] transition-colors hover:bg-[#ff713d]"
            >
              <span>Open Control Tower</span>
              <ArrowRight size={16} weight="bold" />
            </Link>
          </div>
        </section>
      </main>
    </div>
  );
}
