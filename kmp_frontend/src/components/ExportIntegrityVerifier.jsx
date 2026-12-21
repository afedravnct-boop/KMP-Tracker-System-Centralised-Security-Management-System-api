import React, { useRef, useState } from "react";
import { verifyExportIntegrity } from "../api/exportForensicsApi";

const MAX_FILE_BYTES = 75 * 1024 * 1024; // 75 MB (matches backend limit)

const VERDICT_META = {
  // Authentic / Clean verdicts
  AUTHENTIC_AUTOMATIC_SYSTEM_EXPORT: {
    label: "AUTHENTIC AUTOMATIC EXPORT",
    tone: "emerald",
    summary: "File Info metadata and worksheet contents match the original KMP-CSDMS cryptographic seal.",
  },
  ARCHIVE_AUTHENTIC_KMP_EXPORT: {
    label: "AUTHENTIC KMP ZIP EXPORT",
    tone: "emerald",
    summary: "All inspected KMP-CSDMS workbooks inside this ZIP archive passed cryptographic HMAC verification with zero spoofing.",
  },
  ARCHIVE_ALL_VERIFIED: {
    label: "ZIP ARCHIVE VERIFIED (CLEAN)",
    tone: "emerald",
    summary: "All inspected files inside this ZIP archive match their declared formats with no spoofing or threats detected.",
  },
  GENUINE_FORMAT_MATCH: {
    label: "GENUINE DOCUMENT FORMAT",
    tone: "sky",
    summary: "File bytes and internal container structure match the declared file extension (non-KMP-sealed document).",
  },

  // Password / Encryption / Warnings
  ENCRYPTED_DOCUMENT: {
    label: "ENCRYPTED DOCUMENT",
    tone: "amber",
    summary: "Document is password-protected or encrypted; internal contents cannot be fully verified without decryption.",
  },
  ENCRYPTED_ARCHIVE_PASSWORD_REQUIRED: {
    label: "ZIP PASSWORD REQUIRED",
    tone: "amber",
    summary: "This ZIP archive is encrypted. Enter the case-sensitive password (Force Number for KMP AES-256 exports) and verify again.",
  },
  ARCHIVE_INVALID_PASSWORD: {
    label: "INCORRECT ZIP PASSWORD",
    tone: "amber",
    summary: "The supplied password failed to unlock the encrypted entries in this ZIP archive.",
  },
  ARCHIVE_CONTAINS_MACROS: {
    label: "ARCHIVE CONTAINS MACROS",
    tone: "amber",
    summary: "One or more Office documents inside this archive contain embedded VBA macros.",
  },
  MISSING_EXTENSION: {
    label: "MISSING FILE EXTENSION",
    tone: "amber",
    summary: "Filename has no extension; review the true detected format below.",
  },
  UNRECOGNIZED_FORMAT: {
    label: "UNRECOGNIZED BINARY FORMAT",
    tone: "amber",
    summary: "File signature does not match known Office, PDF, ODF, text, image, or archive formats.",
  },
  TAMPERED_WORKSHEET_DATA_EDITED: {
    label: "WORKSHEET DATA MODIFIED",
    tone: "amber",
    summary: "File Info seal is intact, but worksheet XML/data hash changed after generation.",
  },

  // High / Critical Spoofing & Tampering verdicts
  AUTHENTIC_EXPORT_EXTENSION_SPOOFED: {
    label: "AUTHENTIC EXPORT — EXTENSION SPOOFED",
    tone: "red",
    summary: "KMP-CSDMS seal is intact, but the file was deliberately renamed to a mismatched extension.",
  },
  EXTENSION_MISMATCH_SPOOFED: {
    label: "EXTENSION MISMATCH (SPOOFED)",
    tone: "red",
    summary: "File extension does not match the true internal document structure (e.g., PDF/PPTX/XLSX/ZIP disguised as another format).",
  },
  MACRO_DISGUISED: {
    label: "MACRO-ENABLED FILE DISGUISED",
    tone: "red",
    summary: "Contains embedded VBA macros while masquerading under a non-macro file extension.",
  },
  EXECUTABLE_MASQUERADE: {
    label: "CRITICAL: EXECUTABLE MASQUERADE",
    tone: "red",
    summary: "Disguised executable or script binary masquerading as a document. Do NOT open directly.",
  },
  EXECUTABLE_DETECTED: {
    label: "CRITICAL: EXECUTABLE DETECTED",
    tone: "red",
    summary: "Uploaded file is an executable binary or script rather than a standard document.",
  },
  ARCHIVE_CONTAINS_EXECUTABLES: {
    label: "CRITICAL: EXECUTABLES IN ZIP",
    tone: "red",
    summary: "This ZIP archive contains one or more executable binaries or scripts.",
  },
  ARCHIVE_CONTAINS_SPOOFED_FILES: {
    label: "SPOOFED FILES INSIDE ZIP",
    tone: "red",
    summary: "One or more files inside this ZIP archive carry mismatched or disguised extensions.",
  },
  ARCHIVE_CONTAINS_TAMPERED_EXPORTS: {
    label: "TAMPERED EXPORTS INSIDE ZIP",
    tone: "red",
    summary: "One or more Excel workbooks inside this ZIP failed KMP-CSDMS seal or integrity verification.",
  },
  TAMPERED_METADATA_EDITED: {
    label: "METADATA EDITED / UNSEALED",
    tone: "red",
    summary: "Visible File Info metadata was modified after export or lacks a valid KMP-CSDMS cryptographic seal.",
  },
  TAMPERED_METADATA_AND_DATA_EDITED: {
    label: "METADATA & DATA TAMPERED",
    tone: "red",
    summary: "Both File Info properties and worksheet contents were altered outside the system.",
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
  EMPTY_FILE: {
    label: "EMPTY FILE (0 BYTES)",
    tone: "slate",
    summary: "Uploaded file contains no data.",
  },
  INVALID_FILE: {
    label: "INVALID / CORRUPTED FILE",
    tone: "red",
    summary: "File container is corrupted or unreadable.",
  },
};

const TONE_CLASSES = {
  emerald: "border-emerald-500/40 bg-emerald-950/40 text-emerald-200",
  sky: "border-sky-500/40 bg-sky-950/40 text-sky-200",
  amber: "border-amber-500/40 bg-amber-950/40 text-amber-200",
  red: "border-red-500/50 bg-red-950/50 text-red-200",
  slate: "border-slate-600 bg-slate-900/60 text-slate-200",
};

const SEVERITY_BADGE = {
  LOW: "bg-emerald-900/70 text-emerald-200 border-emerald-500/40",
  MEDIUM: "bg-amber-900/70 text-amber-200 border-amber-500/40",
  HIGH: "bg-orange-900/80 text-orange-100 border-orange-500/50",
  CRITICAL: "bg-red-900 text-red-100 border-red-400",
};

const formatFileSize = (bytes) => {
  if (typeof bytes !== "number" || Number.isNaN(bytes)) return "N/A";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

export default function ExportIntegrityVerifier({ currentUser, setCurrentPage }) {
  const inputRef = useRef(null);
  const abortRef = useRef(null);

  const [selectedFile, setSelectedFile] = useState(null);
  const [zipPassword, setZipPassword] = useState("");
  const [showPasswordField, setShowPasswordField] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState(null);

  const handleFilePick = (file) => {
    setError("");
    setReport(null);
    if (!file) return;

    if (file.size > MAX_FILE_BYTES) {
      setSelectedFile(null);
      setError(`File is too large (${formatFileSize(file.size)}). Maximum forensic inspection size is 75 MB.`);
      return;
    }

    setSelectedFile(file);
    const isZipName = file.name.toLowerCase().endsWith(".zip");
    setShowPasswordField(isZipName);
    if (!isZipName) setZipPassword("");
  };

  const handleVerify = async () => {
    if (!selectedFile) {
      setError("Choose any document or ZIP archive before running forensic verification.");
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setError("");
    try {
      const data = await verifyExportIntegrity(selectedFile, {
        zipPassword,
        signal: controller.signal,
      });
      setReport(data);

      // Automatically reveal password box if an encrypted ZIP was disguised under another extension
      if (
        data?.verdict === "ENCRYPTED_ARCHIVE_PASSWORD_REQUIRED" ||
        data?.verdict === "ARCHIVE_INVALID_PASSWORD" ||
        (data?.is_archive && data?.is_encrypted)
      ) {
        setShowPasswordField(true);
      }
    } catch (err) {
      if (err?.name === "AbortError") {
        setError("Forensic scan cancelled by inspector.");
      } else {
        setError(err?.message || "Unable to verify document integrity.");
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setLoading(false);
    }
  };

  const handleClear = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setSelectedFile(null);
    setZipPassword("");
    setShowPasswordField(false);
    setReport(null);
    setError("");
    if (inputRef.current) inputRef.current.value = "";
  };

  const verdictKey = report?.verdict || "";
  const verdictInfo = VERDICT_META[verdictKey] || {
    label: verdictKey ? verdictKey.replace(/_/g, " ") : "UNVERIFIED",
    tone: report?.is_authentic_system_export
      ? "emerald"
      : report?.spoofing_detected || report?.severity === "CRITICAL" || report?.severity === "HIGH"
      ? "red"
      : "amber",
    summary: report?.detail || "Forensic check completed.",
  };

  const downloader = report?.original_downloader || {};
  const tamperedFields = Array.isArray(report?.tampered_metadata_fields)
    ? report.tampered_metadata_fields
    : [];
  const findings = Array.isArray(report?.findings) ? report.findings : [];
  const archiveEntries = Array.isArray(report?.archive_entries) ? report.archive_entries : [];
  const archiveSummary = report?.archive_summary || null;

  const hasKmpSealData = Boolean(
    report?.kmp_seal_report || report?.export_id || downloader?.fnum || tamperedFields.length > 0
  );

  // Filter out the large raw JSON seal envelope when displaying general document metadata
  const displayMetadata = Object.entries(report?.metadata || {}).filter(([key, val]) => {
    if (val === null || val === undefined || String(val).trim() === "") return false;
    if (key === "description" && String(val).includes("KMP-CSDMS FORENSIC METADATA SEAL")) return false;
    return true;
  });

  const needsZipPassword =
    showPasswordField ||
    selectedFile?.name?.toLowerCase().endsWith(".zip") ||
    report?.verdict === "ENCRYPTED_ARCHIVE_PASSWORD_REQUIRED" ||
    report?.verdict === "ARCHIVE_INVALID_PASSWORD";

  return (
    <section className="rounded-xl border border-slate-700/80 bg-slate-900/90 p-5 text-slate-100 shadow-lg">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4">
        <div>
          <h2 className="text-lg font-semibold tracking-wide text-white">
            Universal Document &amp; Export Forensic Verifier
          </h2>
          <p className="mt-1 text-sm text-slate-400">
            Inspects raw bytes of <span className="text-slate-200">any document version</span> (Excel,
            Word, PowerPoint, PDF, ODF, RTF, text, images) and{" "}
            <code className="text-sky-300">.zip</code> folders (including AES-256 KMP exports) to
            detect spoofed extensions, hidden macros, executables, and KMP-CSDMS seal tampering.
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

      {/* Dropzone (Accepts ALL file extensions so disguised/renamed files can be inspected) */}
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
          className="hidden"
          onChange={(e) => handleFilePick(e.target.files?.[0])}
        />
        <p className="text-sm font-medium text-slate-200">
          {selectedFile
            ? `${selectedFile.name} (${formatFileSize(selectedFile.size)})`
            : "Drop any document or ZIP archive here, or click to browse"}
        </p>
        <p className="mt-1 text-xs text-slate-400">
          Supports .xlsx, .xls, .docx, .doc, .pptx, .ppt, .pdf, .odt/.ods/.odp, .rtf, .csv, images,
          and plain or AES-256 encrypted .zip folders (max 75 MB).
        </p>
      </div>

      {/* Optional ZIP / AES-256 Password Input */}
      {selectedFile && (
        <div className="mt-3">
          {needsZipPassword ? (
            <div className="rounded-lg border border-amber-500/40 bg-amber-950/20 p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="text-xs font-semibold uppercase tracking-wide text-amber-300">
                  Archive Password (Optional — Force Number for KMP AES-256 ZIP Exports)
                </label>
                {currentUser?.fnum && (
                  <button
                    type="button"
                    onClick={() => setZipPassword(currentUser.fnum)}
                    className="rounded border border-amber-500/40 bg-amber-900/40 px-2 py-0.5 text-[11px] font-mono text-amber-200 hover:bg-amber-900/70 cursor-pointer"
                  >
                    Use My F/No ({currentUser.fnum})
                  </button>
                )}
              </div>
              <input
                type="password"
                value={zipPassword}
                onChange={(e) => setZipPassword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !loading) handleVerify();
                }}
                placeholder="Enter case-sensitive ZIP password (e.g., A/2408 or officer Force Number)"
                className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono text-white placeholder-slate-500 outline-none focus:border-amber-400"
              />
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setShowPasswordField(true)}
              className="text-xs text-slate-400 underline hover:text-sky-300 cursor-pointer"
            >
              Encrypted or disguised ZIP? Enter archive password
            </button>
          )}
        </div>
      )}

      {/* Action Buttons */}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={!selectedFile || loading}
          onClick={handleVerify}
          className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
        >
          {loading ? "Inspecting Bytes & Seal..." : "Run Forensic Verification"}
        </button>

        {loading && (
          <button
            type="button"
            onClick={() => abortRef.current?.abort()}
            className="rounded-lg border border-red-600/60 bg-red-950/60 px-3 py-2 text-sm text-red-200 hover:bg-red-900/70 cursor-pointer"
          >
            Stop
          </button>
        )}

        {(selectedFile || report || error) && !loading && (
          <button
            type="button"
            onClick={handleClear}
            className="rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-300 hover:bg-slate-800 cursor-pointer"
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

      {/* Forensic Report */}
      {report && (
        <div className="mt-5 space-y-4">
          {/* Primary Verdict Banner */}
          <div className={`rounded-lg border p-4 ${TONE_CLASSES[verdictInfo.tone] || TONE_CLASSES.slate}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-bold tracking-wide">{verdictInfo.label}</span>
                {report.severity && (
                  <span
                    className={`rounded border px-2 py-0.5 font-mono text-[11px] font-bold ${
                      SEVERITY_BADGE[report.severity] || SEVERITY_BADGE.MEDIUM
                    }`}
                  >
                    SEVERITY: {report.severity}
                  </span>
                )}
              </div>
              <span className="rounded bg-black/30 px-2 py-0.5 font-mono text-xs">
                Status: {report.metadata_status || "UNKNOWN"}
              </span>
            </div>

            <p className="mt-1.5 text-sm opacity-95">{report.detail || verdictInfo.summary}</p>

            {/* Security Flag Pills */}
            {(report.spoofing_detected ||
              report.has_macros ||
              report.is_encrypted ||
              report.double_extension_warning ||
              report.is_archive) && (
              <div className="mt-3 flex flex-wrap gap-2 text-[11px] font-bold">
                {report.spoofing_detected && (
                  <span className="rounded bg-red-700 px-2 py-0.5 text-white">
                    EXTENSION SPOOFING DETECTED
                  </span>
                )}
                {report.has_macros && (
                  <span className="rounded bg-orange-700 px-2 py-0.5 text-white">
                    EMBEDDED MACROS
                  </span>
                )}
                {report.is_encrypted && (
                  <span className="rounded bg-sky-800 px-2 py-0.5 text-sky-100">
                    ENCRYPTED / PASSWORD-PROTECTED
                  </span>
                )}
                {report.double_extension_warning && (
                  <span className="rounded bg-amber-700 px-2 py-0.5 text-white">
                    DOUBLE EXTENSION
                  </span>
                )}
                {report.is_archive && (
                  <span className="rounded bg-purple-800 px-2 py-0.5 text-purple-100">
                    ZIPPED FOLDER ARCHIVE
                  </span>
                )}
              </div>
            )}
          </div>

          {/* True Format & Hash Summary */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">Declared Extension</div>
              <div className="mt-1 font-mono text-sm text-white">
                {report.declared_extension || "(none)"}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">True Detected Format</div>
              <div
                className={`mt-1 text-sm font-semibold ${
                  report.spoofing_detected ? "text-red-300" : "text-emerald-300"
                }`}
              >
                {report.detected_label || report.detected_format || "Unknown"}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">File Size</div>
              <div className="mt-1 font-mono text-sm text-slate-200">
                {formatFileSize(report.size_bytes)}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-xs uppercase text-slate-400">SHA-256 Fingerprint</div>
              <div
                className="mt-1 truncate font-mono text-xs text-sky-300"
                title={report.sha256 || ""}
              >
                {report.sha256 || "N/A"}
              </div>
            </div>
          </div>

          {/* Forensic Findings */}
          {findings.length > 0 && (
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
              <div className="text-xs font-bold uppercase tracking-wide text-amber-300">
                Forensic Findings ({findings.length})
              </div>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-200">
                {findings.map((finding, idx) => (
                  <li key={idx}>{finding}</li>
                ))}
              </ul>
            </div>
          )}

          {/* KMP Cryptographic Seal Details (Shown for Excel / KMP Exports) */}
          {hasKmpSealData && (
            <div className="space-y-3">
              <div className="text-xs font-bold uppercase tracking-wide text-sky-300">
                KMP-CSDMS Cryptographic Seal Provenance
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                  <div className="text-xs uppercase text-slate-400">Export ID</div>
                  <div className="mt-1 font-mono text-sm text-white">
                    {report.export_id || report.claimed_export_id || "N/A"}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                  <div className="text-xs uppercase text-slate-400">Original Downloader</div>
                  <div className="mt-1 text-sm font-medium text-white">
                    {[downloader.fnum, downloader.rank, downloader.name].filter(Boolean).join(" ") ||
                      "Unverified"}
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
            </div>
          )}

          {/* Tampered Metadata Diff Table */}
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

          {/* ZIP Folder Contents Breakdown */}
          {report.is_archive && archiveSummary && (
            <div className="space-y-3 rounded-lg border border-slate-700/80 bg-slate-950/80 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-bold uppercase tracking-wide text-purple-300">
                  Zipped Folder Inspection ({archiveSummary.inspected_files} / {archiveSummary.total_files} Files Inspected)
                </div>
                <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
                  {archiveSummary.authentic_kmp_exports > 0 && (
                    <span className="rounded bg-emerald-900/70 px-2 py-0.5 text-emerald-200">
                      Authentic KMP: {archiveSummary.authentic_kmp_exports}
                    </span>
                  )}
                  {archiveSummary.tampered_kmp_exports > 0 && (
                    <span className="rounded bg-red-900/80 px-2 py-0.5 text-red-100">
                      Tampered KMP: {archiveSummary.tampered_kmp_exports}
                    </span>
                  )}
                  <span
                    className={`rounded px-2 py-0.5 ${
                      archiveSummary.spoofed_count > 0
                        ? "bg-red-900/80 text-red-100"
                        : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    Spoofed: {archiveSummary.spoofed_count}
                  </span>
                  {archiveSummary.executable_count > 0 && (
                    <span className="rounded bg-red-800 px-2 py-0.5 text-white font-bold">
                      Executables: {archiveSummary.executable_count}
                    </span>
                  )}
                  {archiveSummary.macro_count > 0 && (
                    <span className="rounded bg-orange-900/80 px-2 py-0.5 text-orange-100">
                      Macros: {archiveSummary.macro_count}
                    </span>
                  )}
                </div>
              </div>

              {archiveEntries.length > 0 && (
                <div className="overflow-x-auto rounded-lg border border-slate-800">
                  <table className="min-w-full text-left text-xs">
                    <thead className="border-b border-slate-800 bg-slate-900 text-slate-300">
                      <tr>
                        <th className="px-3 py-2">Archive File Path</th>
                        <th className="px-3 py-2">Declared</th>
                        <th className="px-3 py-2">True Format</th>
                        <th className="px-3 py-2">Verdict &amp; Provenance</th>
                        <th className="px-3 py-2">Flags</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/80 font-mono text-[11px]">
                      {archiveEntries.map((entry, idx) => {
                        const entryFlags = [
                          entry.spoofing_detected && "SPOOFED",
                          entry.has_macros && "MACROS",
                          entry.is_encrypted && "ENCRYPTED",
                          entry.double_extension_warning && "DOUBLE-EXT",
                        ].filter(Boolean);

                        const rowTone =
                          entry.severity === "CRITICAL"
                            ? "bg-red-950/60 text-red-100"
                            : entry.spoofing_detected ||
                              String(entry.verdict || "").startsWith("TAMPERED_")
                            ? "bg-amber-950/40 text-amber-100"
                            : entry.is_authentic_system_export
                            ? "bg-emerald-950/25 text-emerald-100"
                            : "text-slate-200";

                        return (
                          <tr key={`${entry.archive_path || entry.filename}-${idx}`} className={rowTone}>
                            <td className="px-3 py-2 break-all">
                              <div>{entry.archive_path || entry.filename}</div>
                              <div className="text-[10px] text-slate-400">
                                {formatFileSize(entry.size_bytes)}
                              </div>
                            </td>
                            <td className="px-3 py-2 whitespace-nowrap">
                              {entry.declared_extension || "(none)"}
                            </td>
                            <td className="px-3 py-2 font-sans">
                              {entry.detected_label || entry.detected_format}
                            </td>
                            <td className="px-3 py-2">
                              <div className="font-bold">
                                {String(entry.verdict || "UNKNOWN").replace(/_/g, " ")}
                              </div>
                              {entry.export_id && (
                                <div className="text-[10px] text-emerald-300">
                                  {entry.export_id}
                                  {entry.original_downloader?.fnum
                                    ? ` • ${entry.original_downloader.fnum}`
                                    : ""}
                                </div>
                              )}
                              {entry.findings?.[0] && (
                                <div className="mt-0.5 font-sans text-[10px] text-slate-300">
                                  {entry.findings[0]}
                                </div>
                              )}
                            </td>
                            <td className="px-3 py-2 whitespace-nowrap">
                              {entryFlags.length > 0 ? entryFlags.join(" • ") : "—"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* Extracted Document Metadata (PDF, Word, PowerPoint, Legacy Office, etc.) */}
          {displayMetadata.length > 0 && (
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
              <div className="text-xs font-bold uppercase tracking-wide text-slate-300">
                Extracted Document Properties
              </div>
              <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-xs">
                {displayMetadata.map(([key, val]) => (
                  <div key={key} className="rounded border border-slate-800/80 bg-slate-900/70 p-2">
                    <div className="font-mono text-[10px] uppercase text-slate-400">{key}</div>
                    <div className="mt-0.5 break-words text-slate-200">{String(val)}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
