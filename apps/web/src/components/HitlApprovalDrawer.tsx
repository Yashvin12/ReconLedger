"use client";

import { useState } from "react";
import { CheckCircle, LockKey, ShieldWarning, X, XCircle } from "@phosphor-icons/react";
import { apiFetch, type Role } from "@/lib/api";

interface HitlDrawerProps {
  open: boolean;
  onClose: () => void;
  role: Role;
  token: string;
  invoiceId: string;
  threadId: string;
  invoiceNumber: string;
  varianceUsd: string;
  confidenceScore: number | null;
  injectionFlags: string[];
  mathProof: string;
  proposedAction: Record<string, unknown>;
  onResolved: () => void;
}

export function HitlApprovalDrawer({
  open,
  onClose,
  role,
  token,
  threadId,
  invoiceNumber,
  varianceUsd,
  confidenceScore,
  injectionFlags,
  mathProof,
  proposedAction,
  onResolved,
}: HitlDrawerProps) {
  const [entryType, setEntryType] = useState<string>(String(proposedAction?.entry_type || "vendor_dispute"));
  const [glCode, setGlCode] = useState<string>(String(proposedAction?.gl_account_code || "6100-FREIGHT"));
  const [payableUsd, setPayableUsd] = useState<string>(String(proposedAction?.recommended_payable_usd || "0.00"));
  const [note, setNote] = useState<string>("Verified deterministic math proof and PageIndex MSA clause.");
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const isController = role === "controller";

  async function submitDecision(decisionStatus: "approved" | "edited_approved" | "rejected") {
    setSubmitting(true);
    setError(null);
    try {
      await apiFetch(
        `/api/v1/runs/${threadId}/resume`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            status: decisionStatus,
            note,
            edited_action:
              decisionStatus === "edited_approved"
                ? { entry_type: entryType, gl_account_code: glCode, amount_usd: payableUsd }
                : undefined,
          }),
        },
        token
      );
      onResolved();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to resume HITL gate");
    } finally {
      setSubmitting(false);
    }
  }

  const confPct = Math.round(((confidenceScore ?? 0) * 100));

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-xs" role="dialog" aria-modal="true" aria-label="Maker-Checker HITL Approval Drawer">
      <div className="flex h-full w-full max-w-xl flex-col border-l border-[#252a34] bg-[#12151b]">
        <div className="flex items-center justify-between border-b border-[#252a34] px-6 py-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono-tabular text-[#ff5a1f]">
              <LockKey size={14} weight="bold" />
              <span>SOX MAKER-CHECKER GATE // {threadId}</span>
            </div>
            <h2 className="mt-1 text-base font-semibold text-[#f3f5f8]">
              Controller Approval: {invoiceNumber}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close approval drawer"
            className="flex h-9 w-9 items-center justify-center rounded border border-[#252a34] text-[#9ba3b0] hover:bg-[#181c24] hover:text-white cursor-pointer"
          >
            <X size={18} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {injectionFlags.length > 0 && (
            <div className="rounded border border-[#ef4444]/50 bg-[#ef4444]/10 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-[#ef4444]">
                <ShieldWarning size={16} weight="bold" />
                <span>INDIRECT PROMPT INJECTION QUARANTINE</span>
              </div>
              <p className="mt-1.5 text-xs text-[#fca5a5]">
                Untrusted PDF payload flagged by security scanner: {injectionFlags.join(", ")}
              </p>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div className="rounded border border-[#252a34] bg-[#0b0d10] p-3.5">
              <div className="text-[11px] font-mono-tabular text-[#677080]">NET VARIANCE (USD)</div>
              <div className="mt-1 text-xl font-mono-tabular font-semibold text-[#f59e0b]">${varianceUsd}</div>
            </div>
            <div className="rounded border border-[#252a34] bg-[#0b0d10] p-3.5">
              <div className="text-[11px] font-mono-tabular text-[#677080]">CONFIDENCE CALIBRATION</div>
              <div className="mt-1 text-xl font-mono-tabular font-semibold text-[#f3f5f8]">{confPct}%</div>
              <div className="mt-2 h-1.5 w-full rounded bg-[#252a34]">
                <div
                  className={`h-1.5 rounded ${confPct >= 90 ? "bg-[#10b981]" : "bg-[#f59e0b]"}`}
                  style={{ width: `${Math.min(100, Math.max(4, confPct))}%` }}
                />
              </div>
            </div>
          </div>

          <div className="rounded border border-[#252a34] bg-[#0b0d10] p-4">
            <div className="text-[11px] font-mono-tabular text-[#9ba3b0] mb-1.5">DETERMINISTIC RECON_MATH_MCP PROOF</div>
            <p className="text-xs font-mono-tabular leading-relaxed text-[#f3f5f8]">
              {mathProof || "Quarantined prior to ERP ledger commit."}
            </p>
          </div>

          <div className="space-y-3 rounded border border-[#252a34] bg-[#0b0d10] p-4">
            <div className="text-[11px] font-mono-tabular text-[#9ba3b0]">PROPOSED LEDGER / DISPUTE ACTION</div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label htmlFor="hitl-entry-type" className="block text-[11px] text-[#9ba3b0] mb-1">Entry Type</label>
                <select
                  id="hitl-entry-type"
                  value={entryType}
                  onChange={(e) => setEntryType(e.target.value)}
                  className="h-9 w-full rounded border border-[#252a34] bg-[#12151b] px-2 text-xs font-mono-tabular text-[#f3f5f8]"
                >
                  <option value="vendor_dispute">vendor_dispute</option>
                  <option value="gl_posting">gl_posting</option>
                  <option value="variance_adjustment">variance_adjustment</option>
                </select>
              </div>
              <div>
                <label htmlFor="hitl-gl-code" className="block text-[11px] text-[#9ba3b0] mb-1">GL Account</label>
                <input
                  id="hitl-gl-code"
                  value={glCode}
                  onChange={(e) => setGlCode(e.target.value)}
                  className="h-9 w-full rounded border border-[#252a34] bg-[#12151b] px-2.5 text-xs font-mono-tabular text-[#f3f5f8]"
                />
              </div>
              <div>
                <label htmlFor="hitl-payable-usd" className="block text-[11px] text-[#9ba3b0] mb-1">Payable (USD)</label>
                <input
                  id="hitl-payable-usd"
                  value={payableUsd}
                  onChange={(e) => setPayableUsd(e.target.value)}
                  className="h-9 w-full rounded border border-[#252a34] bg-[#12151b] px-2.5 text-xs font-mono-tabular text-[#f3f5f8]"
                />
              </div>
            </div>

            {Boolean(proposedAction?.vendor_email_draft) && (
              <div>
                <div className="text-[11px] text-[#9ba3b0] mb-1">Draft Vendor Dispute Notice</div>
                <pre className="whitespace-pre-wrap rounded border border-[#252a34] bg-[#12151b] p-3 text-xs text-[#9ba3b0] font-mono-tabular">
                  {String(proposedAction.vendor_email_draft)}
                </pre>
              </div>
            )}

            <div>
              <label htmlFor="hitl-note" className="block text-[11px] text-[#9ba3b0] mb-1">Controller Audit Note</label>
              <textarea
                id="hitl-note"
                rows={2}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                className="w-full rounded border border-[#252a34] bg-[#12151b] p-2.5 text-xs text-[#f3f5f8] focus:border-[#ff5a1f] focus:outline-none"
              />
            </div>
          </div>

          {!isController && (
            <div className="rounded border border-[#f59e0b]/40 bg-[#f59e0b]/10 p-3 text-xs text-[#fcd34d]">
              Current RBAC role is <span className="font-mono-tabular font-semibold">{role}</span>. Switch to{" "}
              <span className="font-mono-tabular font-semibold">controller</span> in the header to issue a signed HMAC approval token.
            </div>
          )}

          {error && (
            <div className="rounded border border-[#ef4444]/50 bg-[#ef4444]/10 p-3 text-xs text-[#fca5a5]">
              {error}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-[#252a34] px-6 py-4 bg-[#0b0d10]">
          <button
            type="button"
            disabled={!isController || submitting}
            onClick={() => submitDecision("rejected")}
            className="inline-flex h-10 items-center gap-1.5 rounded border border-[#ef4444]/50 bg-[#ef4444]/10 px-4 text-xs font-medium text-[#fca5a5] hover:bg-[#ef4444]/20 disabled:opacity-40 cursor-pointer"
          >
            <XCircle size={15} />
            <span>Reject & Dispute</span>
          </button>
          <button
            type="button"
            disabled={!isController || submitting}
            onClick={() => submitDecision("edited_approved")}
            className="inline-flex h-10 items-center gap-1.5 rounded border border-[#252a34] bg-[#181c24] px-4 text-xs font-medium text-[#f3f5f8] hover:border-[#3b4252] disabled:opacity-40 cursor-pointer"
          >
            <span>Edit & Approve</span>
          </button>
          <button
            type="button"
            disabled={!isController || submitting}
            onClick={() => submitDecision("approved")}
            className="inline-flex h-10 items-center gap-1.5 rounded bg-[#ff5a1f] px-4 text-xs font-semibold text-[#0b0d10] hover:bg-[#ff713d] disabled:opacity-40 cursor-pointer"
          >
            <CheckCircle size={15} weight="bold" />
            <span>{submitting ? "Resuming..." : "Approve & Stage"}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
