// src/components/ColdArchiveVault.jsx
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { authFetch } from "../api";

const FALLBACK_MODULES = [
  // Operational & Statistics Tables (29)
  { value: "crime_reports", label: "Crime Registry (Bundled w/ Suspect Lock-up & Statements)", adminOnly: false, prunable: true },
  { value: "case_statements", label: "Case Statements (Bundled in Crime Registry — Snapshot Only)", adminOnly: false, prunable: false },
  { value: "lockup_matrix", label: "Daily Lock-up Matrix (Cell Census)", adminOnly: false, prunable: true },
  { value: "suspect_lockup", label: "Case-Embedded Suspect Lock-up (Bundled in Crime Registry — Snapshot Only)", adminOnly: false, prunable: false },
  { value: "charge_office_handovers", label: "Charge Office Handovers", adminOnly: false, prunable: true },
  { value: "charge_office_shift_handovers", label: "Charge Office Shift Handovers", adminOnly: false, prunable: true },
  { value: "charge_office_shift_states", label: "Charge Office Shift States (Snapshot Only)", adminOnly: false, prunable: false },
  { value: "eru_999_incidents", label: "999 ERU Incidents", adminOnly: false, prunable: true },
  { value: "events_management", label: "Events Management & Clearance", adminOnly: false, prunable: true },
  { value: "canine_operations", label: "Canine Section Operations", adminOnly: false, prunable: true },
  { value: "operational_statistics", label: "Disruptive OPS Statistics", adminOnly: false, prunable: true },
  { value: "agric_crimes_statistics", label: "Agricultural Crimes Statistics", adminOnly: false, prunable: true },
  { value: "agricultural_crime_summary", label: "Agricultural Produce Summary", adminOnly: false, prunable: true },
  { value: "accidents_statistics", label: "Traffic & Accidents Statistics", adminOnly: false, prunable: true },
  { value: "fire_statistics", label: "Fire & Rescue Statistics", adminOnly: false, prunable: true },
  { value: "impounded_exhibits", label: "Impounded Exhibits", adminOnly: false, prunable: true },
  { value: "prisoner_property_app", label: "Prisoner Property", adminOnly: false, prunable: true },
  { value: "success_stories", label: "Success Stories", adminOnly: false, prunable: true },
  { value: "general_documents", label: "Documents & Reports", adminOnly: false, prunable: true },
  { value: "document_archive", label: "Document Archive", adminOnly: false, prunable: true },
  { value: "command_templates", label: "Command Templates", adminOnly: false, prunable: true },
  { value: "admin_communication", label: "Command Dispatches & Alerts", adminOnly: false, prunable: true },
  { value: "communication_reads", label: "Communication Read Receipts", adminOnly: false, prunable: true },
  { value: "daily_compliance_tracker", label: "Daily Compliance Tracker", adminOnly: false, prunable: true },
  { value: "interop_case_links", label: "Interoperability Case Links", adminOnly: false, prunable: true },
  { value: "interop_transaction_logs", label: "Interoperability Transaction Logs", adminOnly: false, prunable: true },
  { value: "nominal_roll", label: "Nominal Roll (Snapshot Only)", adminOnly: false, prunable: false },
  { value: "nominal_roll_archive", label: "Nominal Roll Archive", adminOnly: false, prunable: true },
  { value: "establishments", label: "Establishments (Snapshot Only)", adminOnly: false, prunable: false },

  // Super Admin / Assistant Super Admin Tables (10)
  { value: "activity_logs", label: "Activity Logs (Super Admin)", adminOnly: true, prunable: true },
  { value: "audit_logs", label: "System Audit Logs (Super Admin)", adminOnly: true, prunable: true },
  { value: "ai_command_logs", label: "AI Command Console Logs (Super Admin)", adminOnly: true, prunable: true },
  { value: "charge_office_desk_sessions", label: "Charge Office Desk Sessions (Super Admin)", adminOnly: true, prunable: true },
  { value: "modification_requests", label: "HR Modification Requests (Super Admin)", adminOnly: true, prunable: true },
  { value: "password_resets", label: "Password Resets (Super Admin)", adminOnly: true, prunable: true },
  { value: "password_reset_requests", label: "Password Reset Requests (Super Admin)", adminOnly: true, prunable: true },
  { value: "export_forensic_ledger", label: "Export Forensic Ledger (Snapshot Only — Super Admin)", adminOnly: true, prunable: false },
  { value: "system_config", label: "System Configuration (Snapshot Only — Super Admin)", adminOnly: true, prunable: false },
  { value: "users", label: "User Accounts (Snapshot Only — Super Admin)", adminOnly: true, prunable: false },
];

export default function ColdArchiveVault({ currentUser }) {
  const [accessState, setAccessState] = useState({
    checked: false,
    allowed: false,
    scope: "DENIED",
    locked_by_super_admin: false,
    can_archive_audit_logs: false,
    modules: [],
  });

  const [module, setModule] = useState("crime_reports");
  const [dateFrom, setDateFrom] = useState("2021-01-01");
  const [dateTo, setDateTo] = useState("2024-12-31");
  const [station, setStation] = useState("");
  const [search, setSearch] = useState("");
  const [deleteAfterVerify, setDeleteAfterVerify] = useState(false);

  const [manifests, setManifests] = useState([]);
  const [queryResult, setQueryResult] = useState(null);
  const [inspectedRecord, setInspectedRecord] = useState(null);
  const [loading, setLoading] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await authFetch("/api/v1/archive/access");
        const data = await res.json().catch(() => ({}));
        if (!active) return;

        const serverModules = Array.isArray(data.modules)
          ? data.modules.map((m) => ({
              value: m.key || m.value,
              label: m.label || m.key || m.value,
              adminOnly: Boolean(m.admin_only ?? m.adminOnly),
              prunable: m.prunable !== false,
            }))
          : [];

        setAccessState({
          checked: true,
          allowed: Boolean(res.ok && data.allowed),
          scope: data.scope || "DENIED",
          locked_by_super_admin: Boolean(data.locked_by_super_admin),
          can_archive_audit_logs: Boolean(
            data.can_archive_audit_logs || serverModules.some((m) => m.adminOnly)
          ),
          modules: serverModules,
        });
      } catch {
        if (active) {
          setAccessState((prev) => ({ ...prev, checked: true, allowed: false }));
        }
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const visibleModules = useMemo(() => {
    if (accessState.modules.length > 0) return accessState.modules;
    return FALLBACK_MODULES.filter(
      (m) => !m.adminOnly || accessState.can_archive_audit_logs
    );
  }, [accessState.modules, accessState.can_archive_audit_logs]);

  const operationalModules = useMemo(
    () => visibleModules.filter((m) => !m.adminOnly),
    [visibleModules]
  );
  const adminModules = useMemo(
    () => visibleModules.filter((m) => m.adminOnly),
    [visibleModules]
  );

  const activeModuleMeta = useMemo(
    () => visibleModules.find((m) => m.value === module) || visibleModules[0] || null,
    [visibleModules, module]
  );
  const isCurrentPrunable = activeModuleMeta ? activeModuleMeta.prunable !== false : true;

  useEffect(() => {
    if (visibleModules.length > 0 && !visibleModules.some((m) => m.value === module)) {
      setModule(visibleModules[0].value);
    }
  }, [visibleModules, module]);

  useEffect(() => {
    if (!isCurrentPrunable && deleteAfterVerify) {
      setDeleteAfterVerify(false);
    }
  }, [isCurrentPrunable, deleteAfterVerify]);

  const loadManifests = useCallback(
    async (selectedModule = module) => {
      if (!accessState.allowed || !selectedModule) return;
      try {
        const res = await authFetch(
          `/api/v1/archive/manifests?module=${encodeURIComponent(selectedModule)}`
        );
        const data = await res.json().catch(() => ({}));
        if (res.ok) setManifests(Array.isArray(data.manifests) ? data.manifests : []);
      } catch {
        // Keep UI usable even if no manifests exist yet
      }
    },
    [accessState.allowed, module]
  );

  useEffect(() => {
    if (accessState.allowed) {
      loadManifests(module);
    }
  }, [module, accessState.allowed, loadManifests]);

  if (accessState.checked && !accessState.allowed) {
    return (
      <section className="rounded-xl border border-red-500/40 bg-red-950/30 p-5 text-red-100">
        <h2 className="text-base font-semibold">Cold Archive Access Restricted</h2>
        <p className="mt-1 text-xs text-red-200/90">
          {accessState.locked_by_super_admin
            ? "This clearance was revoked by the Super Admin and can only be reinstated by the Super Admin."
            : "Available strictly inside Admin Approvals for Top-Tier Command or Regional-cleared officers."}
        </p>
      </section>
    );
  }

  const handleModuleChange = (nextModule) => {
    setModule(nextModule);
    setQueryResult(null);
    setInspectedRecord(null);
    setError("");
    setStatusMsg("");
    const meta = visibleModules.find((m) => m.value === nextModule);
    if (meta && meta.prunable === false) {
      setDeleteAfterVerify(false);
    }
  };

  const handleRunArchive = async () => {
    const shouldPrune = Boolean(deleteAfterVerify && isCurrentPrunable);
    if (shouldPrune) {
      const ok = window.confirm(
        `Confirm S3 Seal & Neon Prune:\n\nRows in "${activeModuleMeta?.label || module}" between ${dateFrom} and ${dateTo} will be sealed to S3 and then DELETED from NeonDB after SHA-256 verification. Continue?`
      );
      if (!ok) return;
    }

    setError("");
    setStatusMsg("");
    setArchiving(true);
    try {
      const res = await authFetch("/api/v1/archive/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          module,
          period_start: dateFrom,
          period_end: dateTo,
          delete_after_verify: shouldPrune,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Archive failed (HTTP ${res.status})`);

      const bundledSummary = data.bundled_children_counts
        ? Object.entries(data.bundled_children_counts)
            .map(([tbl, cnt]) => `${tbl}: ${cnt}`)
            .join(", ")
        : "";

      setStatusMsg(
        `Sealed ${data.record_count} records${bundledSummary ? ` (+ bundled ${bundledSummary})` : ""} into ${data.archive_id} (SHA-256: ${String(
          data.content_sha256 || ""
        ).slice(0, 16)}..., pruned: ${data.hot_rows_pruned ?? 0}).`
      );
      await loadManifests(module);
    } catch (err) {
      setError(err.message || "Failed to seal archive to S3.");
    } finally {
      setArchiving(false);
    }
  };

  const handleQuery = async () => {
    setError("");
    setStatusMsg("");
    setLoading(true);
    try {
      const params = new URLSearchParams({ module });
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      if (station.trim()) params.set("station", station.trim());
      if (search.trim()) params.set("search", search.trim());

      const res = await authFetch(`/api/v1/archive/query?${params.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Query failed (HTTP ${res.status})`);
      setQueryResult(data);
    } catch (err) {
      setError(err.message || "Failed to query cold archive.");
    } finally {
      setLoading(false);
    }
  };

  const records = Array.isArray(queryResult?.records) ? queryResult.records : [];
  const columns =
    records.length > 0
      ? Object.keys(records[0])
          .filter((k) => !k.startsWith("_embedded_"))
          .slice(0, 8)
      : [];

  return (
    <section className="space-y-4 rounded-xl border border-slate-700/80 bg-slate-900/90 p-5 text-slate-100">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div>
          <h2 className="text-lg font-semibold text-white">Cold Archive &amp; 5-Year Retrieval Vault</h2>
          <p className="text-xs text-slate-400">
            Sealed <code>.jsonl.gz</code> snapshots in AWS S3 with SHA-256 verification, {visibleModules.length} archivable tables, and scope filtering ({accessState.scope}).
          </p>
        </div>
        {currentUser?.fnum && (
          <span className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 font-mono text-xs text-slate-300">
            Inspector: {currentUser.fnum}
          </span>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <select
          value={module}
          onChange={(e) => handleModuleChange(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        >
          {operationalModules.length > 0 && (
            <optgroup label={`Operational & Statistics (${operationalModules.length})`}>
              {operationalModules.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </optgroup>
          )}
          {adminModules.length > 0 && (
            <optgroup label={`Super Admin & Security (${adminModules.length})`}>
              {adminModules.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </optgroup>
          )}
        </select>

        <input
          type="date"
          value={dateFrom}
          onChange={(e) => setDateFrom(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        />
        <input
          type="date"
          value={dateTo}
          onChange={(e) => setDateTo(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        />
        <input
          value={station}
          onChange={(e) => setStation(e.target.value)}
          placeholder="Station filter"
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        />
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search SD Ref / F/No / text"
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={loading}
          onClick={handleQuery}
          className="cursor-pointer rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
        >
          {loading ? "Scanning S3..." : "Search Historical Vault"}
        </button>
        <button
          type="button"
          disabled={archiving}
          onClick={handleRunArchive}
          className="cursor-pointer rounded-lg border border-amber-500/50 bg-amber-950/50 px-4 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900/60 disabled:opacity-50"
        >
          {archiving ? "Sealing to S3..." : "Seal Period to S3"}
        </button>

        <label
          className={`flex items-center gap-2 text-xs ${
            isCurrentPrunable ? "cursor-pointer text-slate-300" : "cursor-not-allowed text-slate-500"
          }`}
          title={
            isCurrentPrunable
              ? "Deletes verified rows from NeonDB after S3 SHA-256 confirmation"
              : "Snapshot-only table: Neon pruning is blocked to protect live reference/auth records"
          }
        >
          <input
            type="checkbox"
            checked={isCurrentPrunable && deleteAfterVerify}
            disabled={!isCurrentPrunable}
            onChange={(e) => setDeleteAfterVerify(e.target.checked)}
          />
          <span>
            {isCurrentPrunable
              ? "Prune Neon rows after S3 verification"
              : "Snapshot-Only (Neon pruning disabled for this table)"}
          </span>
        </label>
      </div>

      {error && (
        <div className="rounded border border-red-500/50 bg-red-950/50 p-3 text-xs text-red-200">
          {error}
        </div>
      )}
      {statusMsg && (
        <div className="rounded border border-emerald-500/50 bg-emerald-950/40 p-3 text-xs text-emerald-200">
          {statusMsg}
        </div>
      )}

      <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
        <div className="text-xs font-semibold uppercase text-slate-400">
          Available S3 Manifests ({manifests.length}) — {activeModuleMeta?.label || module}
        </div>
        <div className="mt-2 overflow-x-auto">
          <table className="min-w-full text-left font-mono text-[11px]">
            <thead className="border-b border-slate-800 text-slate-400">
              <tr>
                <th className="py-1.5 pr-3">Archive ID</th>
                <th className="py-1.5 pr-3">Period</th>
                <th className="py-1.5 pr-3">Rows</th>
                <th className="py-1.5 pr-3">Scope</th>
                <th className="py-1.5 pr-3">SHA-256</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {manifests.map((m) => (
                <tr key={m.archive_id}>
                  <td className="py-1.5 pr-3 text-sky-300">{m.archive_id}</td>
                  <td className="py-1.5 pr-3">
                    {m.period_start} → {m.period_end}
                  </td>
                  <td className="py-1.5 pr-3">{m.record_count}</td>
                  <td className="py-1.5 pr-3">{m.region_scope}</td>
                  <td className="py-1.5 pr-3">
                    {String(m.content_sha256 || "").slice(0, 16)}...
                  </td>
                </tr>
              ))}
              {manifests.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-4 text-center font-sans text-slate-500">
                    No S3 archive manifests sealed for this table yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {queryResult && (
        <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-semibold text-emerald-300">
              Retrieved {queryResult.count} archived record(s) across {queryResult.manifests_scanned} manifest(s)
              {records.length > 0 && " — Click any row to inspect full dossier"}
            </span>
            <span className="font-mono text-[11px] text-slate-400">
              Integrity:{" "}
              {queryResult.manifest_integrity?.every((x) => x.sha256_intact)
                ? "SHA-256 INTACT"
                : "CHECK WARNING"}
            </span>
          </div>
          {records.length > 0 && (
            <div className="mt-2 overflow-x-auto">
              <table className="min-w-full text-left text-[11px]">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    {columns.map((c) => (
                      <th key={c} className="py-1.5 pr-3 font-mono">
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {records.map((r, i) => (
                    <tr
                      key={i}
                      onClick={() => setInspectedRecord(r)}
                      className="cursor-pointer transition-colors hover:bg-slate-800/70"
                    >
                      {columns.map((c) => {
                        const val = r[c];
                        const display =
                          val !== null && typeof val === "object"
                            ? JSON.stringify(val)
                            : String(val ?? "");
                        return (
                          <td
                            key={c}
                            className="max-w-xs truncate py-1.5 pr-3 text-slate-200"
                            title={display}
                          >
                            {display}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {inspectedRecord && (
        <div
          className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/80 p-4"
          onClick={() => setInspectedRecord(null)}
        >
          <div
            className="max-h-[85vh] w-full max-w-4xl space-y-4 overflow-y-auto rounded-2xl border border-slate-700 bg-slate-900 p-5 text-xs text-slate-100 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <h3 className="text-sm font-bold uppercase text-amber-300">
                Archived Record Dossier —{" "}
                {inspectedRecord.sd_ref ||
                  inspectedRecord.event_auth_no ||
                  inspectedRecord.crb_no ||
                  inspectedRecord._archive_id}
              </h3>
              <button
                type="button"
                onClick={() => setInspectedRecord(null)}
                className="cursor-pointer rounded bg-slate-800 px-3 py-1 text-xs font-bold text-slate-300 hover:text-white"
              >
                ✕ Close
              </button>
            </div>

            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {Object.entries(inspectedRecord)
                .filter(([k]) => !k.startsWith("_embedded_"))
                .map(([k, v]) => (
                  <div key={k} className="rounded border border-slate-800 bg-slate-950/70 p-2">
                    <div className="font-mono text-[10px] uppercase text-slate-400">{k}</div>
                    <div className="mt-0.5 break-words font-semibold text-slate-100">
                      {v !== null && typeof v === "object" ? JSON.stringify(v) : String(v ?? "—")}
                    </div>
                  </div>
                ))}
            </div>

            {Array.isArray(inspectedRecord._embedded_suspect_lockup) && (
              <div className="rounded-xl border border-amber-500/30 bg-amber-950/20 p-3">
                <h4 className="font-bold uppercase text-amber-300">
                  Bundled Case Suspect Lock-up ({inspectedRecord._embedded_suspect_lockup.length})
                </h4>
                {inspectedRecord._embedded_suspect_lockup.length === 0 ? (
                  <p className="mt-1 text-slate-400">
                    No linked suspect lock-up rows archived with this case.
                  </p>
                ) : (
                  <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-950 p-2 font-mono text-[11px] text-slate-200">
                    {JSON.stringify(inspectedRecord._embedded_suspect_lockup, null, 2)}
                  </pre>
                )}
              </div>
            )}

            {Array.isArray(inspectedRecord._embedded_case_statements) && (
              <div className="rounded-xl border border-sky-500/30 bg-sky-950/20 p-3">
                <h4 className="font-bold uppercase text-sky-300">
                  Bundled Case Statements ({inspectedRecord._embedded_case_statements.length})
                </h4>
                {inspectedRecord._embedded_case_statements.length === 0 ? (
                  <p className="mt-1 text-slate-400">
                    No linked case statements archived with this case.
                  </p>
                ) : (
                  <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-950 p-2 font-mono text-[11px] text-slate-200">
                    {JSON.stringify(inspectedRecord._embedded_case_statements, null, 2)}
                  </pre>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
