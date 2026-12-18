export type Role = "analyst" | "controller" | "auditor";

export interface AuthSession {
  access_token: string;
  user: {
    user_id: string;
    email: string;
    tenant_id: string;
    role: Role;
  };
}

export interface InvoiceQueueItem {
  id: string;
  tenant_id: string;
  invoice_number: string;
  vendor_code: string | null;
  po_number: string | null;
  currency: string;
  total_amount: string;
  variance_usd: string;
  status: string;
  thread_id: string | null;
  confidence_score: number | null;
  injection_flags: string[];
  sla_due_at: string | null;
  token_budget_used: number | null;
  cost_usd: string | null;
  retrieval_plan: string[] | null;
  created_at: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const SESSION_KEY = "reconledger_session_v1";

export function getStoredSession(): AuthSession | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem(SESSION_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthSession;
  } catch {
    return null;
  }
}

export function storeSession(session: AuthSession): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  }
}

export async function loginAsRole(role: Role): Promise<AuthSession> {
  const email = `${role}@acme.com`;
  const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, role, tenant_id: "tenant-acme-corp" }),
  });
  if (!res.ok) throw new Error(`Login failed: ${res.status}`);
  const data = (await res.json()) as AuthSession;
  storeSession(data);
  return data;
}

export async function ensureSession(preferredRole: Role = "controller"): Promise<AuthSession> {
  const existing = getStoredSession();
  if (existing?.access_token) return existing;
  return loginAsRole(preferredRole);
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const session = token ? null : await ensureSession();
  const authHeader = token || session?.access_token || "";
  const headers = new Headers(init.headers || {});
  if (authHeader) headers.set("Authorization", `Bearer ${authHeader}`);
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`API ${res.status}: ${detail}`);
  }
  return (await res.json()) as T;
}

export async function fetchInvoicePdfBlobUrl(invoiceId: string, token: string): Promise<string> {
  const res = await fetch(`${API_BASE}/api/v1/invoices/${invoiceId}/pdf`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error(`Failed to fetch PDF: ${res.status}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export function getApiBaseUrl(): string {
  return API_BASE;
}
