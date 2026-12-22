import React, { useEffect, useState } from "react";
import { authFetch } from "../api";

const MODULES = [
  { value: "crime_reports", label: "Crime Registry", adminOnly: false },
  { value: "charge_office_handovers", label: "Charge Office Handovers", adminOnly: false },
  { value: "lockups", label: "Lock-up Matrix", adminOnly: false },
  { value: "activity_logs", label: "Audit Logs (Super Admin)", adminOnly: true },
];

export default function ColdArchiveVault({ currentUser }) {
  const [accessState, setAccessState] = useState({
    checked: false,
    allowed: false,
    scope: "DENIED",
    locked_by_super_admin: false,
    can_archive_audit_logs: false,
  });

  const [module, setModule] = useState("crime_reports");
  const [dateFrom, setDateFrom] = useState("2021-01-01");
  const [dateTo, setDateTo] = useState("2024-12-31");
  const [station, setStation] = useState("");
  const [search, setSearch] = useState("");
  const [deleteAfterVerify, setDeleteAfterVerify] = useState(false);

  const [manifests, setManifests] = useState([]);
  const [queryResult, setQueryResult] = useState(null);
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
        setAccessState({
          checked: true,
          allowed: Boolean(res.ok && data.allowed),
          scope: data.scope || "DENIED",
          locked_by_super_admin: Boolean(data.locked_by_super_admin),
          can_archive_audit_logs: Boolean(data.can_archive_audit_logs),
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

  const loadManifests = async (selectedModule = module) => {
    if (!accessState.allowed) return;
    try {
      const res = await authFetch(`/api/v1/archive/manifests?module=${encodeURIComponent(selectedModule)}`);
      const data = await res.json().catch(() => ({}));
      if (res.ok) setManifests(Array.isArray(data.manifests) ? data.manifests : []);
    } catch {
      // Keep UI usable even if no manifests exist yet
    }
  };

  useEffect(() => {
    if (accessState.allowed) {
      loadManifests(module);
    }
  }, [module, accessState.allowed]);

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

  const handleRunArchive = async () => {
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
          delete_after_verify: deleteAfterVerify,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Archive failed (HTTP ${res.status})`);
      setStatusMsg(
        `Sealed ${data.record_count} records into ${data.archive_id} (SHA-256: ${data.content_sha256.slice(0, 16)}..., pruned: ${data.hot_rows_pruned}).`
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
  const columns = records.length > 0 ? Object.keys(records[0]).slice(0, 8) : [];
  const visibleModules = MODULES.filter((m) => !m.adminOnly || accessState.can_archive_audit_logs);

  return (
    <section className="space-y-4 rounded-xl border border-slate-700/80 bg-slate-900/90 p-5 text-slate-100">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div>
          <h2 className="text-lg font-semibold text-white">Cold Archive &amp; 5-Year Retrieval Vault</h2>
          <p className="text-xs text-slate-400">
            Sealed <code>.jsonl.gz</code> snapshots in AWS S3 with SHA-256 verification and scope filtering ({accessState.scope}).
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
          onChange={(e) => setModule(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
        >
          {visibleModules.map((m) => (
            <option key={m.value} value={m.value}>{m.label}</option>
          ))}
        </select>
        <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white" />
        <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white" />
        <input value={station} onChange={(e) => setStation(e.target.value)} placeholder="Station filter" className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white" />
        <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search SD Ref / F/No / text" className="rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white" />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={loading}
          onClick={handleQuery}
          className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
        >
          {loading ? "Scanning S3..." : "Search Historical Vault"}
        </button>
        <button
          type="button"
          disabled={archiving}
          onClick={handleRunArchive}
          className="rounded-lg border border-amber-500/50 bg-amber-950/50 px-4 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900/60 disabled:opacity-50"
        >
          {archiving ? "Sealing to S3..." : "Seal Period to S3"}
        </button>
        <label className="flex items-center gap-2 text-xs text-slate-300">
          <input
            type="checkbox"
            checked={deleteAfterVerify}
            onChange={(e) => setDeleteAfterVerify(e.target.checked)}
          />
          Prune Neon rows after S3 verification
        </label>
      </div>

      {error && <div className="rounded border border-red-500/50 bg-red-950/50 p-3 text-xs text-red-200">{error}</div>}
      {statusMsg && <div className="rounded border border-emerald-500/50 bg-emerald-950/40 p-3 text-xs text-emerald-200">{statusMsg}</div>}

      <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
        <div className="text-xs font-semibold uppercase text-slate-400">
          Available S3 Manifests ({manifests.length})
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
                  <td className="py-1.5 pr-3">{m.period_start} → {m.period_end}</td>
                  <td className="py-1.5 pr-3">{m.record_count}</td>
                  <td className="py-1.5 pr-3">{m.region_scope}</td>
                  <td className="py-1.5 pr-3">{String(m.content_sha256 || "").slice(0, 16)}...</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {queryResult && (
        <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-semibold text-emerald-300">
              Retrieved {queryResult.count} archived record(s) across {queryResult.manifests_scanned} manifest(s)
            </span>
            <span className="font-mono text-[11px] text-slate-400">
              Integrity: {queryResult.manifest_integrity?.every((x) => x.sha256_intact) ? "SHA-256 INTACT" : "CHECK WARNING"}
            </span>
          </div>
          {records.length > 0 && (
            <div className="mt-2 overflow-x-auto">
              <table className="min-w-full text-left text-[11px]">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    {columns.map((c) => (
                      <th key={c} className="py-1.5 pr-3 font-mono">{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {records.map((r, i) => (
                    <tr key={i}>
                      {columns.map((c) => (
                        <td key={c} className="py-1.5 pr-3 text-slate-200">{String(r[c] ?? "")}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
