"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowSquareOut,
  CheckCircle,
  Clock,
  FileArrowUp,
  GitBranch,
  Lightning,
  ShieldWarning,
  Warning,
} from "@phosphor-icons/react";
import { TowerNav } from "@/components/TowerNav";
import { HitlApprovalDrawer } from "@/components/HitlApprovalDrawer";
import { apiFetch, ensureSession, getApiBaseUrl, type InvoiceQueueItem, loginAsRole, type Role } from "@/lib/api";

interface DrawerTarget {
  invoiceId: string;
  threadId: string;
  invoiceNumber: string;
  varianceUsd: string;
  confidenceScore: number | null;
  injectionFlags: string[];
  mathProof: string;
  proposedAction: Record<string, unknown>;
}

const PRESET_PACKETS = [
  { id: "PKT-001", label: "Run Clean Match (PKT-001)" },
  { id: "PKT-121", label: "Run Freight Variance (PKT-121)" },
  { id: "PKT-141", label: "Run Prompt Injection (PKT-141)" },
  { id: "PKT-106", label: "Run EUR FX Drift (PKT-106)" },
];

export default function ControlTowerQueuePage() {
  const [role, setRole] = useState<Role>("controller");
  const [token, setToken] = useState<string>("");
  const [items, setItems] = useState<InvoiceQueueItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [loading, setLoading] = useState<boolean>(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drawerTarget, setDrawerTarget] = useState<DrawerTarget | null>(null);

  const loadQueue = useCallback(async (activeToken?: string, filterVal?: string) => {
    setLoading(true);
    setError(null);
    try {
      const f = filterVal ?? statusFilter;
      const query = f !== "all" ? `?status=${encodeURIComponent(f)}` : "";
      const res = await apiFetch<{ items: InvoiceQueueItem[] }>(`/api/v1/invoices${query}`, {}, activeToken);
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load queue");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    ensureSession("controller").then((sess) => {
      setRole(sess.user.role);
      setToken(sess.access_token);
      loadQueue(sess.access_token);
    });
  }, [loadQueue]);

  async function handleRoleChange(nextRole: Role) {
    const sess = await loginAsRole(nextRole);
    setRole(sess.user.role);
    setToken(sess.access_token);
    loadQueue(sess.access_token);
  }

  async function handleUploadFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !token) return;
    setBusyAction("upload");
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${getApiBaseUrl()}/api/v1/invoices/upload?run_inline=true`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      if (!res.ok) throw new Error(await res.text());
      await loadQueue(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setBusyAction(null);
      e.target.value = "";
    }
  }

  async function handleRunPreset(packetId: string) {
    if (!token) return;
    setBusyAction(packetId);
    setError(null);
    try {
      await apiFetch(`/api/v1/invoices/seed-run/${packetId}?run_inline=true`, { method: "POST" }, token);
      await loadQueue(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run preset packet");
    } finally {
      setBusyAction(null);
    }
  }

  async function openHitlForRow(row: InvoiceQueueItem) {
    if (!row.thread_id) return;
    try {
      const detail = await apiFetch<{
        run: { math_verdict_json: { math_proof?: string }; proposed_action: Record<string, unknown> } | null;
      }>(`/api/v1/invoices/${row.id}`, {}, token);
      setDrawerTarget({
        invoiceId: row.id,
        threadId: row.thread_id,
        invoiceNumber: row.invoice_number,
        varianceUsd: row.variance_usd,
        confidenceScore: row.confidence_score,
        injectionFlags: row.injection_flags || [],
        mathProof: detail.run?.math_verdict_json?.math_proof || "",
        proposedAction: detail.run?.proposed_action || {},
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load HITL context");
    }
  }

  function renderStatusBadge(row: InvoiceQueueItem) {
    if (row.status === "quarantined") {
      return (
        <span className="inline-flex items-center gap-1 rounded border border-[#ef4444]/40 bg-[#ef4444]/10 px-2 py-0.5 text-[11px] font-mono-tabular text-[#ef4444]">
          <ShieldWarning size={13} weight="bold" />
          Quarantined
        </span>
      );
    }
    if (row.status === "variance_hitl") {
      return (
        <span className="inline-flex items-center gap-1 rounded border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-2 py-0.5 text-[11px] font-mono-tabular text-[#f59e0b]">
          <Warning size={13} weight="bold" />
          Variance HITL
        </span>
      );
    }
    if (row.status === "matched" || row.status === "approved_staged") {
      return (
        <span className="inline-flex items-center gap-1 rounded border border-[#10b981]/40 bg-[#10b981]/10 px-2 py-0.5 text-[11px] font-mono-tabular text-[#10b981]">
          <CheckCircle size={13} weight="bold" />
          {row.status === "approved_staged" ? "Approved Staged" : "Matched"}
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 rounded border border-[#252a34] bg-[#181c24] px-2 py-0.5 text-[11px] font-mono-tabular text-[#9ba3b0]">
        {row.status}
      </span>
    );
  }

  const hitlCount = items.filter((i) => i.status === "variance_hitl" || i.status === "quarantined").length;
  const matchedCount = items.filter((i) => i.status === "matched" || i.status === "approved_staged").length;
  const totalExposure = items.reduce((acc, i) => acc + Math.abs(Number(i.variance_usd || 0)), 0);

  return (
    <div className="min-h-[100dvh] bg-[#0b0d10] text-[#f3f5f8]">
      <TowerNav role={role} onRoleChange={handleRoleChange} />

      <main className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6 space-y-6">
        {/* Top Metrics & Actions */}
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">Reconciliation Queue & SLA Control Tower</h1>
            <p className="mt-1 text-xs text-[#9ba3b0]">
              Monitor 3-way Invoice-PO-GRN matches, SOX materiality gates (&gt;$250), and prompt-injection quarantines.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex h-10 items-center gap-2 rounded bg-[#ff5a1f] px-4 text-xs font-semibold text-[#0b0d10] hover:bg-[#ff713d] cursor-pointer">
              <FileArrowUp size={16} weight="bold" />
              <span>{busyAction === "upload" ? "Ingesting PDF..." : "Upload Invoice PDF"}</span>
              <input
                type="file"
                accept="application/pdf"
                disabled={role === "auditor" || busyAction !== null}
                onChange={handleUploadFile}
                className="sr-only"
              />
            </label>

            {PRESET_PACKETS.map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={role === "auditor" || busyAction !== null}
                onClick={() => handleRunPreset(p.id)}
                className="inline-flex h-10 items-center gap-1.5 rounded border border-[#252a34] bg-[#12151b] px-3 text-xs font-mono-tabular text-[#f3f5f8] hover:border-[#3b4252] hover:bg-[#181c24] disabled:opacity-40 cursor-pointer"
              >
                <Lightning size={13} className="text-[#ff5a1f]" />
                <span>{busyAction === p.id ? "Running..." : p.label}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Summary Strip */}
        <div className="grid grid-cols-2 gap-px bg-[#252a34] border border-[#252a34] md:grid-cols-4">
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">TOTAL QUEUE</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold">{items.length}</div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">AWAITING CONTROLLER</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold text-[#f59e0b]">{hitlCount}</div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">STAGED / MATCHED</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold text-[#10b981]">{matchedCount}</div>
          </div>
          <div className="bg-[#12151b] p-4">
            <div className="text-[11px] font-mono-tabular text-[#677080]">GROSS VARIANCE EXPOSURE</div>
            <div className="mt-1 text-2xl font-mono-tabular font-semibold">${totalExposure.toFixed(2)}</div>
          </div>
        </div>

        {/* Status Filter Tabs */}
        <div className="flex flex-wrap items-center gap-1.5 border-b border-[#252a34] pb-3">
          {[
            { key: "all", label: "All Invoices" },
            { key: "variance_hitl", label: "Variance HITL" },
            { key: "quarantined", label: "Quarantined" },
            { key: "matched", label: "Auto-Matched" },
            { key: "approved_staged", label: "Approved Staged" },
            { key: "disputed", label: "Disputed" },
          ].map((tab) => (
            <button
              key={tab.key}
              type="button"
              onClick={() => {
                setStatusFilter(tab.key);
                loadQueue(token, tab.key);
              }}
              className={`h-8 rounded px-3 text-xs font-medium transition-colors cursor-pointer ${
                statusFilter === tab.key
                  ? "bg-[#181c24] text-[#f3f5f8] border border-[#ff5a1f]/60"
                  : "text-[#9ba3b0] hover:text-[#f3f5f8] hover:bg-[#12151b]"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="rounded border border-[#ef4444]/40 bg-[#ef4444]/10 p-3 text-xs text-[#fca5a5]">
            {error}
          </div>
        )}

        {/* Queue Table */}
        <div className="overflow-x-auto rounded border border-[#252a34] bg-[#12151b]">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#252a34] bg-[#0b0d10] text-[11px] font-mono-tabular uppercase text-[#677080]">
                <th className="py-3 px-4">Invoice</th>
                <th className="py-3 px-4">Vendor / PO</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4 text-right">Total</th>
                <th className="py-3 px-4 text-right">Variance (USD)</th>
                <th className="py-3 px-4">SLA</th>
                <th className="py-3 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#252a34] text-xs">
              {loading ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-[#677080] font-mono-tabular">
                    Loading reconciliation queue...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-[#677080]">
                    No invoices in queue yet. Upload a vendor PDF or trigger a benchmark packet above.
                  </td>
                </tr>
              ) : (
                items.map((row) => {
                  const needsHitl = row.status === "variance_hitl" || row.status === "quarantined";
                  return (
                    <tr key={row.id} className="hover:bg-[#181c24]/70 transition-colors">
                      <td className="py-3 px-4 font-mono-tabular font-medium text-[#f3f5f8]">
                        <div>{row.invoice_number}</div>
                        <div className="text-[10px] text-[#677080]">{row.thread_id || "pending"}</div>
                      </td>
                      <td className="py-3 px-4 font-mono-tabular text-[#9ba3b0]">
                        <div>{row.vendor_code || "UNRESOLVED"}</div>
                        <div className="text-[11px] text-[#677080]">{row.po_number || "No PO"}</div>
                      </td>
                      <td className="py-3 px-4">{renderStatusBadge(row)}</td>
                      <td className="py-3 px-4 text-right font-mono-tabular text-[#f3f5f8]">
                        {row.currency} {Number(row.total_amount || 0).toFixed(2)}
                      </td>
                      <td
                        className={`py-3 px-4 text-right font-mono-tabular font-medium ${
                          Math.abs(Number(row.variance_usd || 0)) > 250 ? "text-[#f59e0b]" : "text-[#10b981]"
                        }`}
                      >
                        ${Number(row.variance_usd || 0).toFixed(2)}
                      </td>
                      <td className="py-3 px-4 font-mono-tabular text-[#9ba3b0]">
                        <span className="inline-flex items-center gap-1 text-[11px]">
                          <Clock size={12} />
                          24h SLA
                        </span>
                      </td>
                      <td className="py-3 px-4 text-right">
                        <div className="inline-flex items-center gap-2">
                          <Link
                            href={`/tower/invoices/${row.id}`}
                            className="inline-flex h-8 items-center gap-1 rounded border border-[#252a34] bg-[#0b0d10] px-2.5 text-[11px] text-[#f3f5f8] hover:border-[#3b4252]"
                          >
                            <ArrowSquareOut size={13} />
                            <span>Inspect</span>
                          </Link>
                          {row.thread_id && (
                            <Link
                              href={`/tower/trace/${row.thread_id}`}
                              className="inline-flex h-8 items-center gap-1 rounded border border-[#252a34] bg-[#0b0d10] px-2.5 text-[11px] text-[#9ba3b0] hover:text-[#f3f5f8]"
                            >
                              <GitBranch size={13} />
                              <span>DAG</span>
                            </Link>
                          )}
                          {needsHitl && row.thread_id && (
                            <button
                              type="button"
                              onClick={() => openHitlForRow(row)}
                              className="inline-flex h-8 items-center gap-1 rounded bg-[#ff5a1f] px-3 text-[11px] font-semibold text-[#0b0d10] hover:bg-[#ff713d] cursor-pointer"
                            >
                              Review HITL
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </main>

      {drawerTarget && (
        <HitlApprovalDrawer
          open={true}
          onClose={() => setDrawerTarget(null)}
          role={role}
          token={token}
          {...drawerTarget}
          onResolved={() => loadQueue(token)}
        />
      )}
    </div>
  );
}
