import React, { useRef, useState } from "react";
import { verifyExportIntegrity } from "../api/exportForensicsApi";

const VERDICT_META = {
  AUTHENTIC_AUTOMATIC_SYSTEM_EXPORT: {
    label: "AUTHENTIC AUTOMATIC EXPORT",
    tone: "emerald",
    summary: "File Info metadata and worksheet contents match the original KMP-CSDMS cryptographic seal.",
  },
  TAMPERED_METADATA_EDITED: {
    label: "METADATA EDITED (TAMPERED)",
    tone: "red",
    summary: "Visible File Info metadata was modified after export; the HMAC seal no longer matches.",
  },
  TAMPERED_METADATA_AND_DATA_EDITED: {
    label: "METADATA & DATA TAMPERED",
    tone: "red",
    summary: "Both File Info properties and worksheet contents were altered outside the system.",
  },
  TAMPERED_WORKSHEET_DATA_EDITED: {
    label: "WORKSHEET DATA MODIFIED",
    tone: "amber",
    summary: "File Info seal is intact, but worksheet XML/data hash changed after generation.",
  },
  TAMPERED_SEAL_BROKEN: {
    label: "FORENSIC SEAL BROKEN",
    tone: "red",
    summary: "Cryptographic HMAC verification failed or metadata comments were forged.",
  },
  TAMPERED_METADATA_MISSING: {
    label: "METADATA STRIPPED",
    tone: "red",
    summary: "docProps/core.xml is missing from this workbook.",
  },
};

const TONE_CLASSES = {
  emerald: "border-emerald-500/40 bg-emerald-950/40 text-emerald-200",
  amber: "border-amber-500/40 bg-amber-950/40 text-amber-200",
  red: "border-red-500/40 bg-red-950/40 text-red-200",
  slate: "border-slate-600 bg-slate-900/60 text-slate-200",
};

export default function ExportIntegrityVerifier({ currentUser, setCurrentPage }) {
  const inputRef = useRef(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState(null);

  const handleFilePick = (file) => {
    setError("");
    setReport(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".xlsx")) {
      setSelectedFile(null);
      setError("Select an extracted .xlsx workbook (AES-256 .zip archives must be unlocked first).");
      return;
    }
    setSelectedFile(file);
  };

  const handleVerify = async () => {
    if (!selectedFile) {
      setError("Choose a .xlsx file before running forensic verification.");
      return;
    }
    setLoading(true);
    setError("");
    try {
      const data = await verifyExportIntegrity(selectedFile);
      setReport(data);
    } catch (err) {
      setError(err?.message || "Unable to verify workbook integrity.");
    } finally {
      setLoading(false);
    }
  };

  const verdictKey = report?.verdict || "";
  const verdictInfo = VERDICT_META[verdictKey] || {
    label: verdictKey || "UNVERIFIED",
    tone: report?.is_authentic_system_export ? "emerald" : "red",
    summary: report?.detail || "Forensic check completed.",
  };

  const downloader = report?.original_downloader || {};
  const tamperedFields = Array.isArray(report?.tampered_metadata_fields)
    ? report.tampered_metadata_fields
    : [];

  return (
    <section className="rounded-xl border border-slate-700/80 bg-slate-900/90 p-5 text-slate-100 shadow-lg">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4">
        <div>
          <h2 className="text-lg font-semibold tracking-wide text-white">
            Export Forensic Integrity Verifier
          </h2>
          <p className="mt-1 text-sm text-slate-400">
            Verify whether an extracted <code className="text-sky-300">.xlsx</code> export carries
            untouched <span className="text-slate-200">AUTOMATIC_SYSTEM_EXPORT</span> metadata or
            shows offline File Info / data tampering.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {currentUser?.fnum && (
            <span className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-mono text-slate-300">
              Inspector: {currentUser.fnum}
            </span>
          )}
          {typeof setCurrentPage === "function" && (
            <button
              type="button"
              onClick={() => setCurrentPage("approvals")}
              className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-semibold text-slate-200 hover:bg-slate-700 cursor-pointer"
            >
              Back to Approvals
            </button>
          )}
        </div>
      </div>

      {/* Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          const dropped = e.dataTransfer?.files?.[0];
          handleFilePick(dropped);
        }}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
        }}
        className={`mt-4 cursor-pointer rounded-lg border-2 border-dashed p-6 text-center transition ${
          isDragging
            ? "border-sky-400 bg-sky-950/30"
            : "border-slate-700 bg-slate-950/50 hover:border-slate-500"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          className="hidden"
          onChange={(e) => handleFilePick(e.target.files?.[0])}
        />
        <p className="text-sm font-medium text-slate-200">
          {selectedFile
            ? `${selectedFile.name} (${(selectedFile.size / 1024).toFixed(1)} KB)`
            : "Drop an extracted .xlsx workbook here, or click to browse"}
        </p>
        <p className="mt-1 text-xs text-slate-400">
          Checks docProps/core.xml HMAC-SHA256 seal, downloader identity, and sheet hash.
        </p>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={!selectedFile || loading}
          onClick={handleVerify}
          className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {loading ? "Verifying Seal..." : "Verify Workbook Integrity"}
        </button>
        {(selectedFile || report || error) && (
          <button
            type="button"
            disabled={loading}
            onClick={() => {
              setSelectedFile(null);
              setReport(null);
              setError("");
              if (inputRef.current) inputRef.current.value = "";
            }}
            className="rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-300 hover:bg-slate-800"
          >
            Clear
          </button>
        )}
      </div>

      {error && (
        <div className="mt-4 rounded-lg border border-red-500/50 bg-red-950/50 px-4 py-3 text-sm text-red-200">
          {error}
        </div>
      )}

      {report && (
        <div className="mt-5 space-y-4">
          <div className={`rounded-lg border p-4 ${TONE_CLASSES[verdictInfo.tone]}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-bold tracking-wide">{verdictInfo.label}</span>
              <span className="rounded bg-black/30 px-2 py-0.5 font-mono text-xs">
                Metadata: {report.metadata_status || "UNKNOWN"}
              </span>
            </div>
            <p className="mt-1.5 text-sm opacity-90">{report.detail || verdictInfo.summary}</p>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">Export ID</div>
              <div className="mt-1 font-mono text-sm text-white">{report.export_id || "N/A"}</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">Original Downloader</div>
              <div className="mt-1 text-sm font-medium text-white">
                {[downloader.fnum, downloader.rank, downloader.name].filter(Boolean).join(" ") || "Unverified"}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">Unit / Region</div>
              <div className="mt-1 text-sm text-slate-200">
                {[downloader.station, downloader.region].filter(Boolean).join(" • ") || "N/A"}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">Exported (EAT)</div>
              <div className="mt-1 font-mono text-xs text-slate-200">
                {report.exported_at_eat || "N/A"}
              </div>
            </div>
          </div>

          {tamperedFields.length > 0 && (
            <div className="overflow-x-auto rounded-lg border border-red-500/30 bg-slate-950/80">
              <table className="min-w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-900 text-slate-300">
                  <tr>
                    <th className="px-3 py-2">Property</th>
                    <th className="px-3 py-2">Expected System Value</th>
                    <th className="px-3 py-2">Current Value</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {tamperedFields.map((item, idx) => (
                    <tr key={`${item.field}-${idx}`}>
                      <td className="px-3 py-2 font-mono text-amber-300">{item.field}</td>
                      <td className="px-3 py-2 text-emerald-300">{item.expected_system_value}</td>
                      <td className="px-3 py-2 text-red-300">{item.current_tampered_value}</td>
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
