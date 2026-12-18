"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, BookOpenText, CheckCircle, GitBranch, LockKey, ShieldWarning } from "@phosphor-icons/react";
import { TowerNav } from "@/components/TowerNav";
import { HitlApprovalDrawer } from "@/components/HitlApprovalDrawer";
import { apiFetch, ensureSession, fetchInvoicePdfBlobUrl, loginAsRole, type Role } from "@/lib/api";

interface InvoiceDetailResponse {
  invoice: {
    id: string;
    invoice_number: string;
    vendor_code: string | null;
    po_number: string | null;
    currency: string;
    subtotal_amount: string;
    tax_amount: string;
    freight_amount: string;
    total_amount: string;
    fx_rate: string;
    variance_usd: string;
    status: string;
    thread_id: string | null;
    confidence_score: number | null;
    injection_flags: string[];
    line_items_json: Array<{
      line_number: number;
      sku: string;
      description: string;
      quantity: string;
      unit_price: string;
      line_total: string;
    }>;
  };
  run: {
    thread_id: string;
    status: string;
    retrieval_plan: string[];
    math_verdict_json: {
      expected_total_usd?: string;
      invoiced_total_usd?: string;
      principal_variance_usd?: string;
      tax_variance_usd?: string;
      freight_variance_usd?: string;
      rebate_credit_usd?: string;
      total_variance_usd?: string;
      exception_codes?: string[];
      math_proof?: string;
      line_diffs?: Array<Record<string, string>>;
    };
    evidence_items: Array<{
      lane: string;
      doc_id: string;
      section_id: string;
      title: string;
      page_start?: number;
      page_end?: number;
      score: number;
      content: string;
      citation: string;
    }>;
    proposed_action: Record<string, unknown>;
  } | null;
  purchase_order: {
    po_number: string;
    status: string;
    currency: string;
    total_amount: string;
    lines: Array<{
      sku: string;
      description: string;
      quantity: string;
      unit_price: string;
      gl_account_code: string;
      tax_rate: string;
    }>;
  } | null;
  goods_receipts: Array<{
    grn_number: string;
    sku: string;
    received_qty: string;
    damaged_qty: string;
    warehouse_code: string;
  }>;
  audit_events: Array<{
    id: string;
    event_type: string;
    actor_id: string;
    actor_role: string;
    event_hash: string;
    created_at: string;
  }>;
  staged_entries: Array<{
    id: string;
    entry_type: string;
    gl_account_code: string;
    amount_usd: string;
    approved_by: string;
  }>;
}

export default function InvoiceInspectorPage() {
  const params = useParams<{ id: string }>();
  const invoiceId = params.id;

  const [role, setRole] = useState<Role>("controller");
  const [token, setToken] = useState<string>("");
  const [detail, setDetail] = useState<InvoiceDetailResponse | null>(null);
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [selectedEvidenceIdx, setSelectedEvidenceIdx] = useState<number>(0);
  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadDetail = useCallback(async (activeToken: string) => {
    try {
      const res = await apiFetch<InvoiceDetailResponse>(`/api/v1/invoices/${invoiceId}`, {}, activeToken);
      setDetail(res);
      const blob = await fetchInvoicePdfBlobUrl(invoiceId, activeToken);
      setPdfUrl(blob);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load invoice details");
    }
  }, [invoiceId]);

  useEffect(() => {
    ensureSession("controller").then((sess) => {
      setRole(sess.user.role);
      setToken(sess.access_token);
      loadDetail(sess.access_token);
    });
  }, [loadDetail]);

  async function handleRoleChange(nextRole: Role) {
    const sess = await loginAsRole(nextRole);
    setRole(sess.user.role);
    setToken(sess.access_token);
    loadDetail(sess.access_token);
  }

  const inv = detail?.invoice;
  const run = detail?.run;
  const evidence = run?.evidence_items || [];
  const activeEv = evidence[selectedEvidenceIdx] || evidence[0];
  const needsHitl = inv?.status === "variance_hitl" || inv?.status === "quarantined";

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
              <h1 className="text-lg font-semibold font-mono-tabular">
                {inv ? `${inv.invoice_number} // ${inv.vendor_code || "UNRESOLVED"}` : "Loading Inspector..."}
              </h1>
              <div className="text-xs text-[#9ba3b0]">
                Split-Pane 3-Way Invoice-PO-GRN Diff & PageIndex MSA Evidence Inspector
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {inv?.thread_id && (
              <Link
                href={`/tower/trace/${inv.thread_id}`}
                className="inline-flex h-9 items-center gap-1.5 rounded border border-[#252a34] bg-[#12151b] px-3 text-xs text-[#f3f5f8] hover:border-[#3b4252]"
              >
                <GitBranch size={14} className="text-[#ff5a1f]" />
                <span>Live LangGraph Trace</span>
              </Link>
            )}
            {needsHitl && inv?.thread_id && (
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                className="inline-flex h-9 items-center gap-1.5 rounded bg-[#ff5a1f] px-4 text-xs font-semibold text-[#0b0d10] hover:bg-[#ff713d] cursor-pointer"
              >
                <LockKey size={14} weight="bold" />
                <span>Open HITL Approval Drawer</span>
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="rounded border border-[#ef4444]/40 bg-[#ef4444]/10 p-3 text-xs text-[#fca5a5]">{error}</div>
        )}

        {inv && (inv.injection_flags?.length ?? 0) > 0 && (
          <div className="rounded border border-[#ef4444]/50 bg-[#ef4444]/10 p-4 flex items-center gap-3">
            <ShieldWarning size={20} weight="bold" className="text-[#ef4444] shrink-0" />
            <div className="text-xs">
              <span className="font-semibold text-[#ef4444]">QUARANTINED BY OWASP LLM01 SCANNER: </span>
              <span className="font-mono-tabular text-[#fca5a5]">{inv.injection_flags.join(", ")}</span>
            </div>
          </div>
        )}

        {/* Split-Pane Layout */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Left Pane: PDF + 3-Way Diff Table */}
          <div className="lg:col-span-7 space-y-5">
            <div className="rounded border border-[#252a34] bg-[#12151b] overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#252a34] px-4 py-2.5 bg-[#0b0d10]">
                <span className="text-xs font-mono-tabular text-[#9ba3b0]">VENDOR INVOICE PDF // ISOLATED SANDBOX</span>
                <span className="text-xs font-mono-tabular text-[#f3f5f8]">
                  Total: {inv?.currency} {inv?.total_amount}
                </span>
              </div>
              {pdfUrl ? (
                <iframe src={pdfUrl} title="Vendor Invoice PDF" className="h-[380px] w-full bg-[#181c24]" />
              ) : (
                <div className="h-[380px] flex items-center justify-center text-xs text-[#677080]">
                  Loading PDF document...
                </div>
              )}
            </div>

            {/* 3-Way Diff Table */}
            <div className="rounded border border-[#252a34] bg-[#12151b] overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#252a34] px-4 py-3 bg-[#0b0d10]">
                <span className="text-xs font-mono-tabular text-[#9ba3b0]">3-WAY MATCH DIFF (PO vs GRN vs INVOICE)</span>
                <span className="text-xs font-mono-tabular text-[#ff5a1f]">
                  Net Variance: ${inv?.variance_usd || "0.00"} USD
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[#252a34] text-[11px] font-mono-tabular text-[#677080]">
                      <th className="py-2.5 px-3">SKU</th>
                      <th className="py-2.5 px-3 text-right">PO Qty</th>
                      <th className="py-2.5 px-3 text-right">GRN Net</th>
                      <th className="py-2.5 px-3 text-right">Inv Qty</th>
                      <th className="py-2.5 px-3 text-right">PO Price</th>
                      <th className="py-2.5 px-3 text-right">Inv Price</th>
                      <th className="py-2.5 px-3 text-right">Variance USD</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#252a34] font-mono-tabular">
                    {(run?.math_verdict_json?.line_diffs || []).map((ld, idx) => (
                      <tr key={idx}>
                        <td className="py-2.5 px-3 text-[#f3f5f8]">{ld.sku}</td>
                        <td className="py-2.5 px-3 text-right text-[#9ba3b0]">{ld.po_qty || "-"}</td>
                        <td className="py-2.5 px-3 text-right text-[#9ba3b0]">{ld.net_accepted_qty || "-"}</td>
                        <td className="py-2.5 px-3 text-right text-[#f3f5f8]">{ld.inv_qty || "-"}</td>
                        <td className="py-2.5 px-3 text-right text-[#9ba3b0]">{ld.po_unit_price || "-"}</td>
                        <td className="py-2.5 px-3 text-right text-[#f3f5f8]">{ld.inv_unit_price || "-"}</td>
                        <td
                          className={`py-2.5 px-3 text-right font-semibold ${
                            Number(ld.subtotal_variance_usd || 0) !== 0 ? "text-[#f59e0b]" : "text-[#10b981]"
                          }`}
                        >
                          ${ld.subtotal_variance_usd || "0.00"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {run?.math_verdict_json?.math_proof && (
                <div className="border-t border-[#252a34] bg-[#0b0d10] px-4 py-3 text-[11px] font-mono-tabular text-[#9ba3b0]">
                  {run.math_verdict_json.math_proof}
                </div>
              )}
            </div>
          </div>

          {/* Right Pane: PageIndex MSA Tree Citations + Audit Events */}
          <div className="lg:col-span-5 space-y-5">
            <div className="rounded border border-[#252a34] bg-[#12151b] p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-mono-tabular text-[#9ba3b0]">
                  <BookOpenText size={15} className="text-[#ff5a1f]" />
                  <span>RETRIEVED EVIDENCE & PAGEINDEX MSA CITATIONS</span>
                </div>
                <span className="text-[11px] font-mono-tabular text-[#677080]">
                  Lanes: {(run?.retrieval_plan || []).join(", ") || "auto-clean"}
                </span>
              </div>

              {evidence.length === 0 ? (
                <div className="rounded border border-[#252a34] bg-[#0b0d10] p-4 text-xs text-[#677080]">
                  Clean auto-match within tolerance; zero exception retrieval required.
                </div>
              ) : (
                <div className="space-y-2">
                  {evidence.map((ev, idx) => (
                    <button
                      key={`${ev.doc_id}-${ev.section_id}-${idx}`}
                      type="button"
                      onClick={() => setSelectedEvidenceIdx(idx)}
                      className={`w-full text-left rounded border p-3 transition-colors cursor-pointer ${
                        idx === selectedEvidenceIdx
                          ? "border-[#ff5a1f] bg-[#181c24]"
                          : "border-[#252a34] bg-[#0b0d10] hover:border-[#3b4252]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="rounded bg-[#ff5a1f]/15 px-1.5 py-0.5 text-[10px] font-mono-tabular uppercase text-[#ff5a1f]">
                          {ev.lane}
                        </span>
                        <span className="text-[11px] font-mono-tabular text-[#9ba3b0]">
                          Score {Number(ev.score).toFixed(2)}
                        </span>
                      </div>
                      <div className="mt-1.5 text-xs font-medium text-[#f3f5f8]">{ev.title}</div>
                      <div className="mt-0.5 text-[11px] font-mono-tabular text-[#677080]">{ev.citation}</div>
                    </button>
                  ))}

                  {activeEv && (
                    <div className="mt-3 rounded border border-[#252a34] bg-[#0b0d10] p-4">
                      <div className="text-[11px] font-mono-tabular text-[#ff5a1f] mb-1.5">
                        INTACT SECTION TEXT // {activeEv.citation}
                      </div>
                      <p className="text-xs leading-relaxed text-[#f3f5f8] whitespace-pre-wrap">{activeEv.content}</p>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Staged Ledger & Immutable Audit Log */}
            <div className="rounded border border-[#252a34] bg-[#12151b] p-4 space-y-3">
              <div className="text-xs font-mono-tabular text-[#9ba3b0]">STAGED LEDGER & IMMUTABLE AUDIT LOG</div>
              {(detail?.staged_entries || []).map((st) => (
                <div key={st.id} className="flex items-center justify-between rounded border border-[#10b981]/30 bg-[#10b981]/10 px-3 py-2 text-xs font-mono-tabular">
                  <span className="flex items-center gap-1.5 text-[#10b981]">
                    <CheckCircle size={14} weight="bold" />
                    {st.entry_type} ({st.gl_account_code})
                  </span>
                  <span className="text-[#f3f5f8]">${st.amount_usd} by {st.approved_by}</span>
                </div>
              ))}
              <div className="space-y-1.5 max-h-56 overflow-y-auto">
                {(detail?.audit_events || []).map((ae) => (
                  <div key={ae.id} className="rounded border border-[#252a34] bg-[#0b0d10] px-3 py-2 text-[11px] font-mono-tabular">
                    <div className="flex items-center justify-between text-[#f3f5f8]">
                      <span>{ae.event_type}</span>
                      <span className="text-[#677080]">{ae.actor_role}</span>
                    </div>
                    <div className="text-[10px] text-[#677080] truncate">sha256: {ae.event_hash}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </main>

      {drawerOpen && inv?.thread_id && (
        <HitlApprovalDrawer
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          role={role}
          token={token}
          invoiceId={inv.id}
          threadId={inv.thread_id}
          invoiceNumber={inv.invoice_number}
          varianceUsd={inv.variance_usd}
          confidenceScore={inv.confidence_score}
          injectionFlags={inv.injection_flags || []}
          mathProof={run?.math_verdict_json?.math_proof || ""}
          proposedAction={run?.proposed_action || {}}
          onResolved={() => loadDetail(token)}
        />
      )}
    </div>
  );
}
