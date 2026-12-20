// src/AICommandConsole.jsx
import React, { useState, useRef, useEffect } from 'react';
import {
  Send,
  Bot,
  User,
  Database,
  Terminal,
  Shield,
  Sparkles,
  Loader2,
  RefreshCw,
  Maximize2,
  Minimize2,
  X,
  Power,
  Wrench,
  CheckCircle2,
  Paperclip,
  BookOpen
} from 'lucide-react';
import { authFetch } from './api';

// ====================================================================
// EMBEDDED KNOWN ERROR DICTIONARY (KMP-CSDMS SIGNATURE DATABASE)
// ====================================================================
const KNOWN_SYSTEM_ERRORS = [
  {
    pattern: "models/gemini.*is not found|404 NOT FOUND.*generateContent|Configured AI model is unavailable",
    category: "Gemini Model Deprecation / API Version Mismatch",
    module: "routers/ai_router.py",
    source: "Google API model rotation or outdated GEMINI_MODEL / GEMINI_FALLBACK_MODELS environment variables on Render.",
    fix: "Update GEMINI_MODEL and GEMINI_FALLBACK_MODELS on Render (and defaults in ai_router.py) to active models ('gemini-helium', 'gemini-4-hydrogen', 'gemini-3.5-flash-lite', 'gemini-3.8-flash', 'gemini-3.6-flash')."
  },
  {
    pattern: "Render waking up|503 Service Unavailable|503 UNAVAILABLE|gateway timeout|upstream request timeout|temporarily busy",
    category: "Render Cold Start or Gemini API High Demand (503)",
    module: "Infrastructure / Render Hosting & Gemini API",
    source: "Render server instance waking from idle or temporary Google Gemini API traffic spike.",
    fix: "Wait 15–30 seconds and retry. Multi-model fallback and direct SQL/Manual fallback in ai_router.py handle transient 503 spikes automatically."
  },
  {
    pattern: "NeonDB|psycopg2\\.OperationalError|connection closed|server closed the connection unexpectedly|pool exhausted",
    category: "NeonDB Database Disconnection / Pool Drop",
    module: "app/database.py",
    source: "NeonDB serverless instance dropping idle socket connections or connection pool exhaustion under concurrent load.",
    fix: "Ensure SQLAlchemy engine is configured with pool_pre_ping=True and verify connection string parameters."
  },
  {
    pattern: "AWS_ACCESS_KEY_ID|botocore\\.exceptions|NoSuchBucket|S3 Upload failed|AccessDenied.*S3",
    category: "AWS S3 Cloud Storage Failure",
    module: "routers/auth.py / upload endpoints",
    source: "Missing, expired, or misconfigured AWS credentials/bucket policies preventing profile photo or document uploads to S3.",
    fix: "Verify AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, and AWS_BUCKET_NAME environment variables on Render, and check local fallback path logic."
  },
  {
    pattern: "HTTP_402|Payment Required|Quota exceeded|Resource exhausted|429",
    category: "API Quota / Rate Limit Exceeded",
    module: "routers/ai_router.py / External APIs",
    source: "Google AI Studio request rate limit or Render/NeonDB 429 congestion triggered protective 60-second backoff.",
    fix: "Wait 60 seconds for protective backoff or quota window reset; verify model fallback chain in ai_router.py."
  },
  {
    pattern: "Network connectivity interrupted|Failed to fetch|ERR_CONNECTION_REFUSED|ERR_CONNECTION_CLOSED|NET_DROP|DNS_PROBE_FINISHED",
    category: "Client-Server Network Connection Drop / Mobile ISP DNS",
    module: "src/api.js / Mobile ISP Routing",
    source: "Intermittent local network drop, worker reset, or Ugandan mobile ISP DNS blockage affecting .vercel.app domains.",
    fix: "On mobile devices in Uganda, set Private DNS to dns.google. Offline records queue locally and auto-flush every 30s once Live Sync Active returns."
  },
  {
    pattern: "SMTP|Resend|email.*failed|mail.*timeout|gmail.*failover",
    category: "Dual-Channel Email Delivery Failover",
    module: "services/hybrid_mailer.py",
    source: "Option 1 (primary institutional onboarding email) failed or throttled and fell back to Option 2 (Gmail SMTP relay).",
    fix: "Have the recipient check both Inbox and Spam/Junk folders for the Gmail failover email, and verify Render SMTP/Resend credentials."
  },
  {
    pattern: "ErrorBoundary|Component crashed|Isolated Module Error|Minified React error",
    category: "Glitched Page Fault Isolation (ErrorBoundary)",
    module: "src/App.jsx (Per-Module ErrorBoundary)",
    source: "A runtime rendering exception occurred inside a single module; per-module ErrorBoundary contained the fault so other pages remain operational.",
    fix: "Reload the affected module; all other sidebar pages remain usable. Inspect the console trace in Command Communications → Technical Glitches."
  },
  {
    pattern: "500 Internal Server Error",
    category: "Unhandled Backend Exception",
    module: "FastAPI Routers / SQLAlchemy",
    source: "An unhandled Python exception, missing database migration column, or null-pointer reference occurred during a request lifecycle.",
    fix: "Inspect the Render logs or check Command Communications where the automated crash report dispatched the AI Root-Cause Analysis."
  },
  {
    pattern: "Cannot read properties of undefined.*fnum|TypeError.*reading",
    category: "Frontend State Hydration Fault",
    module: "src/Login.jsx / Dashboard Components",
    source: "React component attempting to render user attributes before session state or props have fully resolved.",
    fix: "Apply strict optional chaining (?.) and default null-state checks across component prop bindings."
  },
  {
    pattern: "Signature verification failed|JWTError|Could not validate credentials|Ghost Session",
    category: "Expired or Corrupted Session Token",
    module: "app/core/security.py / auth.py",
    source: "Token expiration due to inactivity, missing region metadata (Ghost Session), or server secret key rotation.",
    fix: "Click 'Force Clear & Restart App' (or clearAuthSession()) and sign in again to issue a fresh JWT."
  },
  {
    pattern: "already toggled and locked|Desk Verification Required|12-hour shift|Verification code expired",
    category: "Charge Office Desk Lock / OTP Gate Enforcement",
    module: "routers/charge_office_handover.py / DeskConfirmationGate.jsx",
    source: "Charge Office terminal attempted to access an occupied desk, expired OTP, or completed 12-hour shift window.",
    fix: "Click Refresh Desks, select an AVAILABLE desk (DESK 1–5), enter a fresh 6-digit personal phone SMS OTP, or complete formal handover."
  },
  {
    pattern: "readonly-observer-mode|Global Observer|inputs.*disabled|greyed out",
    category: "Global Observer Read-Only Mode Active",
    module: "src/App.jsx / Clearance Matrix",
    source: "Account is flagged with global_observer=true without write override, locking all form inputs and editors.",
    fix: "Search, filters, and AI Console remain active. Super Admin must grant write clearance in Access Approvals → CLEARANCE MATRIX if edits are required."
  },
  {
    pattern: "Incorrect password.*zip|AES-256|cannot extract.*zip",
    category: "AES-256 Encrypted Export Decryption",
    module: "Export Engine (PyZipper)",
    source: "All Master Database, Registry, Suspect, Exhibit, HR, and Command Master Ledger ZIP exports are AES-256 encrypted.",
    fix: "Enter the downloading officer's exact case-sensitive Force Number (e.g., A/XXXX or XXXXX) as the ZIP extraction password."
  }
];

const matchKnownError = (logText) => {
  for (const errorDef of KNOWN_SYSTEM_ERRORS) {
    const regex = new RegExp(errorDef.pattern, "i");
    if (regex.test(logText)) {
      return { matched: true, dictionary_match: errorDef };
    }
  }
  return { matched: false };
};

const OPEN_ROUTE_LABELS = {
  eru_999: 'Open 999 ERU',
  charge_office_handover: 'Open Charge Office Handover',
  'lockup-matrix': 'Open Daily Lock-up Matrix',
  reports: 'Open Crime Registry',
  'nominal-roll': 'Open Nominal Roll',
  Admin_Communication: 'Open Command Comms',
  exhibits: 'Open Impounded Exhibits',
  statistics: 'Open OPS Statistics',
  approvals: 'Open Access Approvals',
  consolidated: 'Open Command Master Ledger',
  hr_establishments: 'Open HR & Establishments',
  analytics: 'Open Analytics Dashboard',
  documents: 'Open Documents Hub',
  reports_hub: 'Open Documents & Reports',
  interop: 'Open Interoperability Gateway',
};

const renderCleanAiMessage = (rawText, onNavigate) => {
  if (!rawText) return null;

  return String(rawText)
    .split('\n')
    .map((line, lineIdx) => {
      // Hide raw FOLLOWUPS: metadata line while SSE is still streaming
      if (/^\s*FOLLOWUPS\s*:/i.test(line)) return null;

      const cleanLine = line.replace(/^\s*[\*\-]\s+/, '• ');
      const tokens = cleanLine.split(/(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[OPEN:[A-Za-z0-9_-]+\])/g);

      return (
        <div key={lineIdx} className={cleanLine.trim() === '' ? 'h-2' : 'leading-relaxed'}>
          {tokens.map((tok, tokIdx) => {
            if (tok.startsWith('[OPEN:') && tok.endsWith(']')) {
              const targetPage = tok.slice(6, -1).trim();
              const label = OPEN_ROUTE_LABELS[targetPage] || `Open ${targetPage}`;
              return (
                <button
                  key={tokIdx}
                  type="button"
                  onClick={() => onNavigate?.(targetPage)}
                  className="inline-flex items-center gap-1 mx-1 px-2.5 py-0.5 rounded-full bg-sky-600 hover:bg-sky-500 text-white text-[11px] font-bold transition-colors cursor-pointer align-middle"
                >
                  {label} →
                </button>
              );
            }
            if (tok.startsWith('**') && tok.endsWith('**')) {
              return (
                <strong key={tokIdx} className="font-bold text-white">
                  {tok.slice(2, -2)}
                </strong>
              );
            }
            if (tok.startsWith('*') && tok.endsWith('*')) {
              return (
                <em key={tokIdx} className="italic text-slate-200">
                  {tok.slice(1, -1)}
                </em>
              );
            }
            if (tok.startsWith('`') && tok.endsWith('`')) {
              return (
                <span key={tokIdx} className="font-mono text-amber-300 bg-slate-800/80 px-1 rounded">
                  {tok.slice(1, -1)}
                </span>
              );
            }
            return <React.Fragment key={tokIdx}>{tok.replace(/\*/g, '')}</React.Fragment>;
          })}
        </div>
      );
    });
};

const STREAM_TIMEOUT_MS = 45000;

const AICommandConsole = ({ currentUser, currentPage = 'ai_console', onBack, onNavigate }) => {
  const officerFnum = currentUser?.fnum || 'N/A';
  const officerRank = currentUser?.rank || 'OFFICER';
  const officerName = currentUser?.name || 'OPERATIVE';

  // High-Command Check for Technical Glitch Verification Clearance
  const hasDiagnosticClearance =
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes((currentUser?.role || '').toUpperCase()) ||
    (currentUser?.position || '').toUpperCase().includes('KMP COMMANDER') ||
    (currentUser?.position || '').toUpperCase().includes('DEPUTY KMP COMMANDER');

  const [messages, setMessages] = useState([
    {
      id: 'init-1',
      sender: 'ai',
      text: `**KMP Centralised Security Data Management System (CSDMS) - Intelligence Assistant (Gemini Multimodal RAG + Master Manual SSE)**

Standing by for commander queries, operational guidance, and system diagnostics across all modules:

- **Charge Office Handover & Desk Sessions:** Shared station terminals (\`CO-<STATION>\`) supporting up to **5 concurrent desks (\`DESK 1\`–\`DESK 5\`)** with personal-phone **6-digit SMS OTP verification**, **12-hour shift locks**, **Auto SD Ref** sync, **For-Record Item Tags**, and strict 6-module station sandboxing.
- **999 ERU (Emergency Response Unit):** Emergency call intake, patrol vehicle dispatches, **Auto-Calculated Time to Scene** minutes, 5 live KPI cards, **9 tactical category filter pills**, and **EXPORT .XLSX**.
- **Crime / Incident Registry & Existing-Case Statements:** Core investigative ledger with **AUTO/MANUAL SD sync**, tactical filters (Agri-Crimes, Accidents, Fires), **View Statements** repository, Case Reference Escalation, and **Update button** support for adding Complainant/Witness/Accused statements to existing cases without duplicates, plus SMS/Email receipts.
- **Daily Lock-Up Matrix & 11:00 Hrs EAT Sweep:** Independent 3-tab custody census (**Log Census**, **Matrix Ledger**, **Suspect Register**) with automated 11:00 AM EAT defaulting-station compliance alerts.
- **Disruptive OPS, Impounded Exhibits & Success Stories:** Weekly enforcement aggregates with Accountability Logic, Agricultural Produce & Recoveries ledger, 8-status Exhibits chain-of-custody register, and photographic Achievement Dossiers.
- **Master Nominal Roll & HR/Establishments Ledger:** 29-attribute personnel ledger with Archive Returnee checks, automated +256 SMS/Email notices, plus the executive **HR & Establishments Ledger** (Manpower Summary matrix & Hierarchical Police Establishments).
- **Command Master Ledger (Consolidated Entries) & 7-Tab Access Approvals:** Date-filtered Regional Crime/Agricultural Summaries, General Crime & Agricultural Produce rollup, AES-256 Force-Number-keyed ZIP exports, **Dual-Channel Email Failover** (Onboarding Email + Gmail), and per-module **ErrorBoundary** fault isolation.

*Clearance Scope:* \`${officerFnum}\` | \`${officerRank}\` | \`${officerName}\`
Region: \`${currentUser?.region || 'ALL'}\` | Station: \`${currentUser?.station || 'ALL'}\``,
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      sources: [],
      metadata: null
    }
  ]);

  const [inputQuery, setInputQuery] = useState('');
  const [selectedFile, setSelectedFile] = useState(null);
  const [filePreview, setFilePreview] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [streamStatus, setStreamStatus] = useState('');
  const [isFullScreen, setIsFullScreen] = useState(false);

  const roleUpper = String(currentUser?.role || '').trim().toUpperCase();
  const posUpper = String(currentUser?.position || '').trim().toUpperCase();
  const fnumUpper = String(currentUser?.fnum || '').trim().toUpperCase();
  const permsObj = currentUser?.permissions || {};

  const initIsSA = roleUpper === 'SUPER_ADMIN' || fnumUpper.includes('A/2408');
  const initIsHC =
    initIsSA ||
    roleUpper === 'ASSISTANT_SUPER_ADMIN' ||
    posUpper.includes('KMP COMMANDER') ||
    posUpper.includes('DEPUTY KMP COMMANDER') ||
    posUpper.includes('KMP ADMIN');
  const initHasClearance =
    initIsHC ||
    roleUpper === 'ADMIN' ||
    permsObj.can_approve === true ||
    permsObj.system_admin === true ||
    permsObj.ai_hr_access === true;

  const [dbQueryStatus, setDbQueryStatus] = useState({
    is_super_admin: initIsSA,
    can_toggle_universal: initIsSA,
    can_toggle_global: initIsHC,
    can_toggle_personal: false,
    global_db_query_enabled: true,
    universal_kill_active: false,
    personal_db_query_enabled: false,
    effective_db_query_enabled: initHasClearance,
  });
  const canTogglePersonalRef = useRef(false);

  // Technical Glitch Verification States
  const [showVerificationModal, setShowVerificationModal] = useState(false);
  const [verifyCategory, setVerifyCategory] = useState('');
  const [verifyPage, setVerifyPage] = useState('');
  const [verifyElement, setVerifyElement] = useState('');
  const [verifyLogs, setVerifyLogs] = useState('Initializing live console telemetry...');
  const [isVerifying, setIsVerifying] = useState(false);
  const [verificationResult, setVerificationResult] = useState(null);
  const [capturedCrashes, setCapturedCrashes] = useState([]);

  // Live Telemetry & Active Request Refs
  const capturedLogsRef = useRef({ console: [], network: [] });
  const abortControllerRef = useRef(null);
  const chatEndRef = useRef(null);
  const fileInputRef = useRef(null);

  // Capture Real-Time Browser Console & Network Errors
  useEffect(() => {
    const originalConsoleError = console.error;
    console.error = (...args) => {
      const safeLog = args.map(arg => (typeof arg === 'object' ? JSON.stringify(arg) : String(arg))).join(' ');
      capturedLogsRef.current.console.push(`[CONSOLE_ERR] ${safeLog}`);
      if (capturedLogsRef.current.console.length > 25) capturedLogsRef.current.console.shift();
      originalConsoleError.apply(console, args);
    };

    const handleWindowError = (e) => {
      capturedLogsRef.current.console.push(`[SYS_CRASH] ${e.message} at ${e.filename}:${e.lineno}`);
    };
    window.addEventListener('error', handleWindowError);

    const globalBuffer = window.__kmp_global_telemetry || { console: [], network: [] };
    if (globalBuffer.network.length > 0) {
      capturedLogsRef.current.network = [...globalBuffer.network];
    }

    return () => {
      console.error = originalConsoleError;
      window.removeEventListener('error', handleWindowError);
      abortControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  const fetchDbQueryStatus = async () => {
    try {
      const res = await authFetch('/api/v1/ai/db-query-status');
      if (res && res.ok) {
        const data = await res.json();
        const globalEnabled =
          data.global_db_query_enabled ??
          data.ai_database_query_enabled ??
          true;
        const universalKill =
          data.universal_kill_active ?? !globalEnabled;
        const canToggleGlobal =
          data.can_toggle_global ?? initIsHC;
        const canTogglePersonal = Boolean(data.can_toggle_personal);

        setDbQueryStatus((prev) => ({
          ...prev,
          ...data,
          global_db_query_enabled: Boolean(globalEnabled),
          universal_kill_active: Boolean(universalKill),
          can_toggle_global: Boolean(canToggleGlobal),
          can_toggle_personal: canTogglePersonal,
          effective_db_query_enabled:
            data.effective_db_query_enabled ??
            data.can_run_db_query ??
            Boolean(globalEnabled),
        }));
        canTogglePersonalRef.current = canTogglePersonal;
      }
    } catch {
      // keep default state
    }
  };

  useEffect(() => {
    fetchDbQueryStatus();

    return () => {
      if (canTogglePersonalRef.current) {
        authFetch('/api/v1/ai/personal-db-query/reset', { method: 'POST' }).catch(() => {});
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleFileChange = (e) => {
    const file = e.target.files[0];
    if (file) {
      setSelectedFile(file);
      setFilePreview(URL.createObjectURL(file));
    }
  };

  const clearAttachment = () => {
    setSelectedFile(null);
    setFilePreview(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const handleKillSwitchToggle = async (scope = 'AUTO') => {
    try {
      const res = await authFetch('/api/v1/ai/admin/toggle-db-query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        alert(`❌ ${data.detail || 'Failed to toggle AI database query switch.'}`);
        return;
      }
      await fetchDbQueryStatus();
      alert(data.message);
    } catch {
      alert("Failed to toggle AI database kill switch.");
    }
  };

  const handleCancelStream = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  };

  const handleCloseConsole = async () => {
    abortControllerRef.current?.abort();
    if (canTogglePersonalRef.current) {
      await authFetch('/api/v1/ai/personal-db-query/reset', { method: 'POST' }).catch(() => {});
    }
    if (onBack) onBack();
  };

  // Open Modal, Fetch Live Backend Logs, and Auto-Categorize Errors
  const openVerificationModal = async () => {
    setShowVerificationModal(true);
    setVerificationResult(null);
    setVerifyPage(window.location.pathname === '/' ? 'Home Dashboard' : window.location.pathname);
    setVerifyLogs("Fetching captured errors from NeonDB backend & live buffer...");

    try {
      const res = await authFetch('/api/v1/ai/crashes');
      let logText = "";

      if (res.ok) {
        const data = await res.json();
        setCapturedCrashes(data);
        if (data.length > 0) {
          logText = data.map(c => `[${c.created_at}] FNum: ${c.fnum}\n${c.prompt}`).join('\n\n');
        }
      }

      const globalBuffer = window.__kmp_global_telemetry || { console: [], network: [] };
      const networkLogs = (globalBuffer.network || []).join('\n');

      const combinedLogs = [logText, networkLogs].filter(Boolean).join('\n') || "No recent system errors captured.";
      setVerifyLogs(combinedLogs);

      if (combinedLogs.includes("Failed to fetch") || combinedLogs.includes("NET_DROP")) {
        setVerifyCategory("Client-Server Network Connection Drop");
        setVerifyElement("API Fetch / Heartbeat Polling");
      } else if (combinedLogs.includes("404")) {
        setVerifyCategory("Endpoint Not Found / 404 Error");
        setVerifyElement("API Router / Frontend Route");
      } else if (combinedLogs.includes("500")) {
        setVerifyCategory("Unhandled Backend Exception");
        setVerifyElement("FastAPI Server / NeonDB");
      } else {
        setVerifyCategory("General Runtime / Network Exception");
        setVerifyElement("Component Tree / API Controller");
      }
    } catch (err) {
      setVerifyLogs(`Error fetching logs: ${err.message}`);
      setVerifyCategory("Telemetry Sync Error");
      setVerifyElement("Auditor Fetch Routine");
    }
  };

  // Instant Client-Side Dictionary Check with Backend AI Fallback
  const handleVerifyGlitchDiagnosis = async (e) => {
    e.preventDefault();
    setIsVerifying(true);
    setVerificationResult(null);

    const combinedLogText = `${verifyLogs} ${verifyCategory} ${verifyPage} ${verifyElement}`;

    // Step 1: Instant Client-Side Dictionary Match
    const localMatch = matchKnownError(combinedLogText);
    if (localMatch.matched) {
      const matchData = localMatch.dictionary_match;
      const report = (
        `🔍 **DIAGNOSTIC AUDIT REPORT (Local Known Error Match)**\n\n` +
        `• **Category:** ${matchData.category}\n` +
        `• **Affected Module:** ${matchData.module}\n` +
        `• **Root Cause:** ${matchData.source}\n` +
        `• **Required Implementation Fix:** ${matchData.fix}\n`
      );
      setVerificationResult(report);
      setIsVerifying(false);
      return;
    }

    // Step 2: Fallback to Backend AI if unknown
    try {
      const response = await authFetch('/api/v1/ai/verify-diagnosis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          glitch_category: verifyCategory,
          page_name: verifyPage,
          element_point: verifyElement,
          description: "Audited telemetry analysis requested via High Command console with live buffer feed.",
          console_logs: [verifyLogs],
          network_errors: window.__kmp_global_telemetry?.network || ["500 Internal Server Error"]
        })
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || "Diagnosis verification failed.");
      }

      const data = await response.json();
      setVerificationResult(data.verification_report);
    } catch (err) {
      setVerificationResult(`⚠️ **Verification Error**: ${err.message}`);
    } finally {
      setIsVerifying(false);
    }
  };

  const handleSendQuery = async (e, overridePrompt = null) => {
    e?.preventDefault?.();
    const cleanPrompt = (overridePrompt !== null ? overridePrompt : inputQuery).trim();
    if ((!cleanPrompt && !selectedFile) || isLoading) return;

    const userMessage = {
      id: `usr-${Date.now()}`,
      sender: 'user',
      text: cleanPrompt || '[Attached Screenshot/Photo]',
      image: overridePrompt ? null : filePreview,
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      sources: [],
      metadata: null
    };

    const historyPayload = messages
      .filter((m) => m.id !== 'init-1' && !m.isError && m.text)
      .slice(-10)
      .map((m) => ({
        role: m.sender === 'user' ? 'user' : 'assistant',
        content: m.text,
      }));

    const aiMsgId = `ai-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      userMessage,
      {
        id: aiMsgId,
        sender: 'ai',
        text: '',
        retryPrompt: cleanPrompt,
        suggested_followups: [],
        sources: [],
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        metadata: null,
      },
    ]);

    if (overridePrompt === null) setInputQuery('');
    const currentFile = overridePrompt ? null : selectedFile;
    if (overridePrompt === null) clearAttachment();
    setIsLoading(true);
    setStreamStatus('Connecting to Tactical AI...');

    const controller = new AbortController();
    abortControllerRef.current = controller;
    let timedOut = false;
    const timeoutId = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, STREAM_TIMEOUT_MS);

    let receivedTokens = false;
    let receivedDone = false;

    const processRawEvent = (rawEvent) => {
      const dataLine = rawEvent
        .split('\n')
        .find((l) => l.startsWith('data: '));
      if (!dataLine) return;

      let evt;
      try {
        evt = JSON.parse(dataLine.slice(6));
      } catch {
        return;
      }

      if (evt.type === 'status') {
        setStreamStatus(evt.text || evt.step || 'Processing...');
      } else if (evt.type === 'sources' && Array.isArray(evt.sources)) {
        setMessages((prev) =>
          prev.map((m) => (m.id === aiMsgId ? { ...m, sources: evt.sources } : m))
        );
      } else if (evt.type === 'token') {
        receivedTokens = true;
        setStreamStatus('');
        setMessages((prev) =>
          prev.map((m) =>
            m.id === aiMsgId ? { ...m, text: (m.text || '') + evt.text } : m
          )
        );
      } else if (evt.type === 'done') {
        receivedDone = true;
        if (evt.response) receivedTokens = true;
        setMessages((prev) =>
          prev.map((m) =>
            m.id === aiMsgId
              ? {
                  ...m,
                  text: evt.response ?? m.text,
                  suggested_followups: evt.suggested_followups || [],
                  sources: evt.sources || m.sources || [],
                  metadata: {
                    database_query_status:
                      (evt.tools_used || []).length > 0
                        ? `Active (${evt.tools_used.join(', ')})`
                        : 'Conversational (0 DB Queries)',
                    structured_records_count: evt.records_scanned || 0,
                    ai_model_used: evt.ai_model_used || null,
                  },
                }
              : m
          )
        );
      } else if (evt.type === 'error') {
        throw new Error(evt.text || evt.detail || 'Streaming error');
      }
    };

    try {
      const formData = new FormData();
      formData.append('prompt', cleanPrompt || 'Analyze this attached image/screenshot.');
      formData.append('target_region', currentUser?.region || 'ALL REGIONS');
      formData.append('target_station', currentUser?.station || 'ALL STATIONS');
      if (currentPage) {
        formData.append('current_page', currentPage);
      }
      if (historyPayload.length > 0) {
        formData.append('history', JSON.stringify(historyPayload));
      }
      if (currentFile) {
        formData.append('file', currentFile);
      }

      const response = await authFetch('/api/v1/ai/query/stream', {
        method: 'POST',
        body: formData,
        signal: controller.signal,
      });

      if (!response.ok || !response.body) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Server responded with ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const events = buffer.split('\n\n');
        buffer = events.pop() || '';

        for (const rawEvent of events) {
          processRawEvent(rawEvent);
        }
      }

      // Flush any trailing SSE event left in buffer when stream closes
      buffer += decoder.decode();
      if (buffer.trim()) {
        processRawEvent(buffer);
      }

      if (!receivedTokens && !receivedDone) {
        throw new Error('Connection closed before the AI returned a response. Please retry.');
      }
    } catch (err) {
      const friendlyErr =
        err?.name === 'AbortError'
          ? (timedOut
              ? 'AI request timed out after 45 seconds. The backend or Gemini API may be waking up—please retry.'
              : 'Request cancelled by operator.')
          : err.message;

      setMessages((prev) =>
        prev.map((m) =>
          m.id === aiMsgId
            ? {
                ...m,
                isError: true,
                text: `⚠️ **Tactical Processing Error**: ${friendlyErr}`,
              }
            : m
        )
      );
    } finally {
      clearTimeout(timeoutId);
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setIsLoading(false);
      setStreamStatus('');
    }
  };

  const quickPrompts = [
    "Summarize today's 999 ERU dispatches and average response time",
    "Show active Charge Office desks, OC Stations, and Duty Officers",
    "How do I add a statement to an existing case without duplicating it?",
    "Summarize recent Charge Office shift handovers",
    "Provide a full rank census breakdown across KMP",
    "Which officers are overdue for rotation (5+ years at current station)?"
  ];

  const isGlobalKillOn = !dbQueryStatus.global_db_query_enabled || dbQueryStatus.universal_kill_active;

  return (
    <div className={`flex flex-col bg-[#020617] text-slate-100 rounded-2xl border-2 border-slate-700 shadow-2xl overflow-hidden transition-all duration-300 ${
      isFullScreen ? 'fixed inset-4 z-[9999] h-[calc(100vh-2rem)] max-w-none m-0' : 'h-[calc(100vh-6rem)] max-w-7xl mx-auto my-0 px-2 sm:px-6'
    }`}>

      {/* Technical Glitch Verification Modal (Restricted to High Command) */}
      {showVerificationModal && hasDiagnosticClearance && (
        <div className="fixed inset-0 z-[200] bg-slate-900/80 backdrop-blur-sm flex justify-center items-center p-4">
          <div className="bg-[#0f172a] rounded-2xl shadow-2xl max-w-2xl w-full overflow-hidden border-2 border-amber-500/50">
            <div className="bg-[#020617] text-white px-6 py-4 flex justify-between items-center border-b border-slate-700">
              <h3 className="font-extrabold flex items-center text-sm text-amber-400">
                <Wrench size={18} className="mr-2" /> AI Technical Glitch Diagnosis Auditor (Live Feed &amp; Dictionary Match)
              </h3>
              <button onClick={() => setShowVerificationModal(false)} className="hover:bg-slate-800 p-1.5 rounded-lg text-slate-400 hover:text-white cursor-pointer">
                <X size={18} />
              </button>
            </div>

            <form onSubmit={handleVerifyGlitchDiagnosis} className="p-6 space-y-4">
              {capturedCrashes.length > 0 && (
                <div>
                  <label className="block text-xs font-bold text-amber-400 uppercase mb-1">Select Recent Backend-Captured Error</label>
                  <select
                    onChange={(e) => {
                      const selected = capturedCrashes.find(c => c.id.toString() === e.target.value);
                      if (selected) {
                        setVerifyCategory("Backend Captured Fault");
                        setVerifyLogs(`Prompt/Error: ${selected.prompt}\n\nAI Diagnosis:\n${selected.response}`);
                      }
                    }}
                    className="w-full p-2.5 bg-[#020617] border border-amber-500/50 rounded-lg text-xs font-bold text-amber-200 outline-none mb-3"
                  >
                    <option value="">-- Choose a captured system error --</option>
                    {capturedCrashes.map(c => (
                      <option key={c.id} value={c.id}>
                        [{c.created_at}] {c.fnum} - {c.prompt.slice(0, 60)}...
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-bold text-slate-300 uppercase mb-1">Glitch Category</label>
                  <input
                    type="text"
                    value={verifyCategory}
                    onChange={(e) => setVerifyCategory(e.target.value)}
                    placeholder="E.g., Missing Data, 500 Error, etc."
                    className="w-full p-2.5 bg-[#020617] border border-slate-700 rounded-lg text-xs font-bold text-white outline-none focus:border-amber-500"
                    required
                  />
                </div>
                <div>
                  <label className="block text-xs font-bold text-slate-300 uppercase mb-1">Target Page</label>
                  <input
                    type="text"
                    value={verifyPage}
                    onChange={(e) => setVerifyPage(e.target.value)}
                    className="w-full p-2.5 bg-[#020617] border border-slate-700 rounded-lg text-xs font-bold text-white outline-none focus:border-amber-500"
                    required
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-300 uppercase mb-1">Element / Component Coordinate</label>
                <input
                  type="text"
                  value={verifyElement}
                  onChange={(e) => setVerifyElement(e.target.value)}
                  placeholder="E.g., Save Button, Dashboard Table, etc."
                  className="w-full p-2.5 bg-[#020617] border border-slate-700 rounded-lg text-xs font-bold text-white outline-none focus:border-amber-500"
                  required
                />
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-300 uppercase mb-1">Auto-Fed Live Console &amp; Network Error Log</label>
                <textarea
                  value={verifyLogs}
                  onChange={(e) => setVerifyLogs(e.target.value)}
                  rows={4}
                  className="w-full p-2.5 bg-[#020617] border border-slate-700 rounded-lg font-mono text-xs text-amber-300 outline-none focus:border-amber-500"
                  required
                />
              </div>

              {verificationResult && (
                <div className="bg-[#020617] border border-amber-500/40 p-4 rounded-xl text-xs text-slate-200 whitespace-pre-wrap max-h-48 overflow-y-auto custom-scrollbar font-mono">
                  <div className="text-amber-400 font-bold mb-1 flex items-center gap-1.5">
                    <CheckCircle2 size={14} /> Audit Verification Output:
                  </div>
                  <div className="space-y-0.5">{renderCleanAiMessage(verificationResult)}</div>
                </div>
              )}

              <div className="flex justify-end gap-3 pt-2 border-t border-slate-700">
                <button
                  type="button"
                  onClick={() => setShowVerificationModal(false)}
                  className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-xl text-xs font-bold transition-colors cursor-pointer"
                >
                  Close
                </button>
                <button
                  type="submit"
                  disabled={isVerifying}
                  className="px-6 py-2 bg-amber-600 hover:bg-amber-500 text-white rounded-xl text-xs font-extrabold flex items-center gap-2 transition-colors cursor-pointer disabled:opacity-50 shadow-lg"
                >
                  {isVerifying ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
                  Run Audit / Match
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Header Bar */}
      <div className="bg-[#0f172a] border-b-2 border-slate-700 px-6 py-4 flex items-center justify-between shrink-0">
        <div className="flex items-center space-x-3">
          <div className="p-2 bg-[#020617] border border-sky-500/50 rounded-xl text-sky-400">
            <Sparkles className="w-5 h-5 animate-pulse" />
          </div>
          <div>
            <h3 className="font-black text-sm uppercase tracking-wider text-white flex items-center gap-2">
              KMP Tactical AI Command Console
              <span className="bg-sky-950 text-sky-300 text-[10px] px-2 py-0.5 rounded-full border border-sky-700 font-bold">
                Gemini Multimodal RAG
              </span>
            </h3>
            <p className="text-xs text-slate-300">
              Clearance: <span className="text-amber-300 font-bold">{officerFnum} | {officerRank} | {officerName}</span>
            </p>
          </div>
        </div>

        <div className="flex items-center space-x-2">
          {hasDiagnosticClearance && (
            <button
              onClick={openVerificationModal}
              className="px-3 py-1.5 bg-amber-950 hover:bg-amber-900 border border-amber-600 text-amber-200 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer shadow-sm"
              title="Audit Technical Glitch Diagnosis with Live Console Feed"
            >
              <Wrench className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Verify Glitch</span>
            </button>
          )}

          {dbQueryStatus.can_toggle_global && (
            <button
              onClick={() => handleKillSwitchToggle('GLOBAL')}
              className={`px-3 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer border ${
                isGlobalKillOn
                  ? 'bg-emerald-950 border-emerald-600 text-emerald-200 hover:bg-emerald-900'
                  : 'bg-red-950 border-red-600 text-red-200 hover:bg-red-900'
              }`}
              title="Toggle System-Wide AI DB Query (Super Admin remains exempt)"
            >
              <Power className="w-3.5 h-3.5" />
              <span>{isGlobalKillOn ? 'Restore AI DB' : 'Kill AI DB'}</span>
            </button>
          )}

          {dbQueryStatus.can_toggle_personal && (
            <button
              onClick={() => handleKillSwitchToggle('PERSONAL')}
              disabled={isGlobalKillOn}
              className={`px-3 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer border disabled:opacity-40 disabled:cursor-not-allowed ${
                dbQueryStatus.personal_db_query_enabled
                  ? 'bg-emerald-950 border-emerald-500 text-emerald-200 hover:bg-emerald-900'
                  : 'bg-slate-900 border-slate-600 text-slate-200 hover:bg-slate-800'
              }`}
              title="Affects only your current AI Console session; resets automatically when closed"
            >
              <Database className="w-3.5 h-3.5" />
              <span>{dbQueryStatus.personal_db_query_enabled ? 'My AI DB: ON' : 'My AI DB: OFF'}</span>
            </button>
          )}

          <button onClick={() => setMessages([messages[0]])} className="p-2 bg-[#020617] hover:bg-slate-800 border border-slate-700 rounded-lg text-slate-300 hover:text-white transition-colors cursor-pointer" title="Reset Stream">
            <RefreshCw className="w-4 h-4" />
          </button>

          <button onClick={() => setIsFullScreen(!isFullScreen)} className="p-2 bg-[#020617] hover:bg-slate-800 border border-slate-700 rounded-lg text-slate-300 hover:text-white transition-colors cursor-pointer">
            {isFullScreen ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
          </button>

          {onBack && (
            <button onClick={handleCloseConsole} className="p-2 bg-red-950 hover:bg-red-900 border border-red-700 rounded-lg text-red-200 hover:text-white transition-colors cursor-pointer flex items-center gap-1.5 text-xs font-bold">
              <X className="w-4 h-4" />
              <span className="hidden sm:inline">Close</span>
            </button>
          )}
        </div>
      </div>

      {/* Message Stream */}
      <div className="flex-1 overflow-y-auto p-6 sm:px-12 space-y-6 bg-[#020617] custom-scrollbar">
        {messages.map((msg) => (
          <div key={msg.id} className={`flex items-start gap-3.5 ${msg.sender === 'user' ? 'flex-row-reverse' : 'flex-row'}`}>
            <div className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 border-2 ${
              msg.sender === 'user' ? 'bg-[#0f172a] border-amber-500 text-amber-400' : msg.isError ? 'bg-[#0f172a] border-red-500 text-red-400' : 'bg-[#0f172a] border-sky-500 text-sky-400'
            }`}>
              {msg.sender === 'user' ? <User className="w-4 h-4" /> : msg.isError ? <Shield className="w-4 h-4" /> : <Bot className="w-4 h-4" />}
            </div>

            <div className={`flex flex-col max-w-4xl ${msg.sender === 'user' ? 'items-end' : 'items-start'}`}>
              <div className={`p-4 sm:p-5 rounded-2xl text-xs sm:text-sm leading-relaxed border-2 whitespace-pre-wrap font-medium space-y-3 ${
                msg.sender === 'user' ? 'bg-amber-700 text-white border-amber-500 rounded-tr-none shadow-md' : msg.isError ? 'bg-red-950 text-red-100 border-red-700 rounded-tl-none shadow-md' : 'bg-[#0f172a] text-slate-100 border-slate-700 rounded-tl-none shadow-lg'
              }`}>
                {msg.image && (
                  <div className="rounded-xl overflow-hidden border border-amber-400/40 max-w-xs">
                    <img src={msg.image} alt="User Upload" className="w-full h-auto object-cover" />
                  </div>
                )}
                <div className="space-y-0.5">
                  {msg.sender === 'ai'
                    ? (msg.text ? renderCleanAiMessage(msg.text, onNavigate) : isLoading ? (
                        <span className="text-slate-400 italic flex items-center gap-2">
                          <Loader2 className="w-3.5 h-3.5 animate-spin text-sky-400" />
                          {streamStatus || 'Thinking...'}
                        </span>
                      ) : (
                        <span className="text-red-300 italic">No response received. Please retry.</span>
                      ))
                    : msg.text}
                </div>

                {msg.isError && msg.retryPrompt && !isLoading && (
                  <button
                    type="button"
                    onClick={() => handleSendQuery(null, msg.retryPrompt)}
                    className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-red-800 hover:bg-red-700 border border-red-500 text-white text-[11px] font-bold transition-colors cursor-pointer"
                  >
                    <RefreshCw className="w-3 h-3" /> Retry Query
                  </button>
                )}
              </div>

              {/* Manual Source Citations (from SSE RAG) */}
              {msg.sender === 'ai' && Array.isArray(msg.sources) && msg.sources.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mt-2">
                  {msg.sources.slice(0, 4).map((src, sIdx) => (
                    <span
                      key={sIdx}
                      className="inline-flex items-center gap-1 text-[10px] font-bold bg-amber-950/70 text-amber-300 border border-amber-700/70 px-2.5 py-0.5 rounded-full"
                    >
                      <BookOpen className="w-3 h-3" />
                      {src.section || 'Manual'}{src.page ? ` (p.${src.page})` : ''}
                    </span>
                  ))}
                </div>
              )}

              {msg.sender === 'ai' && Array.isArray(msg.suggested_followups) && msg.suggested_followups.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mt-2">
                  {msg.suggested_followups.map((chip, idx) => (
                    <button
                      key={idx}
                      type="button"
                      disabled={isLoading}
                      onClick={() => handleSendQuery(null, chip)}
                      className="text-[11px] bg-sky-950/70 hover:bg-sky-800 border border-sky-600/60 text-sky-200 font-bold px-3 py-1 rounded-full transition-colors cursor-pointer disabled:opacity-40"
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              )}

              {msg.metadata && (
                <div className="flex flex-wrap gap-2 mt-2">
                  <span className="inline-flex items-center gap-1 text-[10px] font-mono bg-[#0f172a] text-sky-200 border border-slate-600 px-2 py-0.5 rounded-md font-bold">
                    <Database className="w-3 h-3 text-sky-400" /> Status: {msg.metadata.database_query_status}
                  </span>
                  {msg.metadata.structured_records_count > 0 && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-mono bg-[#0f172a] text-emerald-200 border border-slate-600 px-2 py-0.5 rounded-md font-bold">
                      <Terminal className="w-3 h-3 text-emerald-400" /> {msg.metadata.structured_records_count} DB Rows Scanned
                    </span>
                  )}
                  {msg.metadata.ai_model_used && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-mono bg-[#0f172a] text-purple-200 border border-slate-600 px-2 py-0.5 rounded-md font-bold">
                      <Sparkles className="w-3 h-3 text-purple-400" /> Model: {msg.metadata.ai_model_used}
                    </span>
                  )}
                </div>
              )}
              <span className="text-[10px] text-slate-400 mt-1 px-1 font-bold">{msg.timestamp}</span>
            </div>
          </div>
        ))}

        <div ref={chatEndRef} />
      </div>

      {/* Suggestion Chips */}
      <div className="px-6 sm:px-12 py-3 bg-[#0f172a] border-t-2 border-slate-700 flex items-center gap-2 overflow-x-auto no-scrollbar shrink-0">
        <span className="text-[11px] text-slate-300 font-extrabold uppercase tracking-wider shrink-0">Suggestions:</span>
        {quickPrompts.map((prompt, i) => (
          <button key={i} onClick={() => setInputQuery(prompt)} className="text-xs bg-[#020617] hover:bg-slate-800 border border-slate-600 text-slate-200 font-bold px-3 py-1.5 rounded-full whitespace-nowrap transition-colors cursor-pointer shadow-sm">
            {prompt}
          </button>
        ))}
      </div>

      {/* File Preview Banner */}
      {filePreview && (
        <div className="px-6 sm:px-12 py-2 bg-[#0b1329] border-t border-slate-700 flex items-center justify-between shrink-0">
          <div className="flex items-center space-x-3">
            <div className="w-10 h-10 rounded-lg overflow-hidden border border-sky-500">
              <img src={filePreview} alt="Preview" className="w-full h-full object-cover" />
            </div>
            <div className="text-xs text-slate-200 font-bold truncate max-w-xs">
              Attached: <span className="text-sky-400">{selectedFile?.name}</span>
            </div>
          </div>
          <button onClick={clearAttachment} className="text-red-400 hover:text-red-300 text-xs font-bold flex items-center gap-1 cursor-pointer">
            <X size={14} /> Remove
          </button>
        </div>
      )}

      {/* Input Bar */}
      <form onSubmit={handleSendQuery} className="p-4 sm:px-12 bg-[#0f172a] border-t-2 border-slate-700 flex items-center gap-3 shrink-0">
        <input
          type="file"
          ref={fileInputRef}
          onChange={handleFileChange}
          accept="image/*"
          className="hidden"
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          className="p-3 bg-[#020617] hover:bg-slate-800 border-2 border-slate-700 rounded-xl text-slate-300 hover:text-white transition-colors cursor-pointer shrink-0"
          title="Attach Screenshot or Photo"
        >
          <Paperclip className="w-5 h-5" />
        </button>

        <input
          type="text"
          value={inputQuery}
          onChange={(e) => setInputQuery(e.target.value)}
          placeholder="Issue operational query or attach screenshot..."
          className="flex-1 bg-[#020617] border-2 border-slate-700 rounded-xl px-4 py-3 text-xs sm:text-sm text-white placeholder-slate-400 font-medium focus:outline-none focus:border-sky-500 transition-colors shadow-inner"
        />

        {isLoading ? (
          <button
            type="button"
            onClick={handleCancelStream}
            className="px-5 py-3 bg-red-700 hover:bg-red-600 text-white font-extrabold text-xs uppercase tracking-wider rounded-xl transition-colors flex items-center gap-2 shrink-0 shadow-lg cursor-pointer border border-red-400"
          >
            <X className="w-4 h-4" />
            Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={!inputQuery.trim() && !selectedFile}
            className="px-6 py-3 bg-sky-600 hover:bg-sky-500 active:bg-sky-700 disabled:opacity-50 disabled:cursor-not-allowed text-white font-extrabold text-xs uppercase tracking-wider rounded-xl transition-colors flex items-center gap-2 shrink-0 shadow-lg cursor-pointer border border-sky-400"
          >
            <Send className="w-4 h-4" />
            Execute
          </button>
        )}
      </form>
    </div>
  );
};

export default AICommandConsole;
