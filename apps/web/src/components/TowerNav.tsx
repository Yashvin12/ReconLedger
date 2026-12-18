"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChartBar, GitBranch, ListChecks, ShieldCheck, UserCircle } from "@phosphor-icons/react";
import { type Role } from "@/lib/api";

interface TowerNavProps {
  role: Role;
  onRoleChange: (role: Role) => void;
}

export function TowerNav({ role, onRoleChange }: TowerNavProps) {
  const pathname = usePathname();

  const links = [
    { href: "/tower", label: "Queue & SLA", icon: ListChecks, active: pathname === "/tower" },
    { href: "/tower/observability", label: "Evals & Telemetry", icon: ChartBar, active: pathname.startsWith("/tower/observability") },
  ];

  return (
    <header className="sticky top-0 z-30 h-16 border-b border-[#252a34] bg-[#0b0d10]/95 backdrop-blur">
      <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between px-4 sm:px-6">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2.5 text-sm font-semibold tracking-tight text-[#f3f5f8]">
            <span className="flex h-7 w-7 items-center justify-center rounded border border-[#ff5a1f]/50 bg-[#ff5a1f]/15 text-[#ff5a1f]">
              <ShieldCheck size={16} weight="bold" />
            </span>
            <span>ReconLedger AI</span>
          </Link>

          <nav className="flex items-center gap-1" aria-label="Control Tower Navigation">
            {links.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`flex items-center gap-2 rounded px-3 py-1.5 text-xs font-medium transition-colors ${
                    item.active
                      ? "bg-[#181c24] text-[#f3f5f8] border border-[#252a34]"
                      : "text-[#9ba3b0] hover:text-[#f3f5f8] hover:bg-[#12151b]"
                  }`}
                >
                  <Icon size={15} weight={item.active ? "bold" : "regular"} className={item.active ? "text-[#ff5a1f]" : ""} />
                  <span>{item.label}</span>
                </Link>
              );
            })}
            <span className="hidden md:flex items-center gap-1.5 rounded px-2.5 py-1 text-[11px] font-mono-tabular text-[#677080]">
              <GitBranch size={13} />
              <span>LangGraph 1.0 + ParadeDB</span>
            </span>
          </nav>
        </div>

        <div className="flex items-center gap-3">
          <label htmlFor="rbac-role-select" className="hidden sm:flex items-center gap-1.5 text-xs text-[#9ba3b0]">
            <UserCircle size={16} />
            <span>RBAC Role</span>
          </label>
          <select
            id="rbac-role-select"
            value={role}
            onChange={(e) => onRoleChange(e.target.value as Role)}
            className="h-9 rounded border border-[#252a34] bg-[#12151b] px-2.5 text-xs font-mono-tabular text-[#f3f5f8] focus:border-[#ff5a1f] focus:outline-none cursor-pointer"
          >
            <option value="controller">controller (Maker-Checker)</option>
            <option value="analyst">analyst (Upload & Triage)</option>
            <option value="auditor">auditor (Read-Only)</option>
          </select>
        </div>
      </div>
    </header>
  );
}
