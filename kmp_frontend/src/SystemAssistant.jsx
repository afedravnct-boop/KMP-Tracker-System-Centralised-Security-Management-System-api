// src/components/SystemAssistant.jsx
import React, { useState, useRef, useEffect } from 'react';
import {
  Sparkles,
  Send,
  Bot,
  User,
  Loader2,
  Minimize2,
  Maximize2,
  ChevronDown,
  Wrench,
  X,
  Database,
  BookOpen,
  RefreshCw,
} from 'lucide-react';
import { authFetch } from './api';

const STREAM_TIMEOUT_MS = 45000;

const OPEN_ROUTE_LABELS = {
  eru_999: 'Open 999 ERU',
  charge_office_handover: 'Open Charge Office Handover',
  'lockup-matrix': 'Open Daily Lock-up Matrix',
  reports: 'Open Crime Registry',
  'nominal-roll': 'Open Nominal Roll',
  Admin_Communication: 'Open Command Comms',
  exhibits: 'Open Impounded Exhibits',
  statistics: 'Open Disruptive OPS Stats',
  analytics: 'Open Analytics Dashboard',
  documents: 'Open Documents Hub',
  reports_hub: 'Open Documents & Reports',
  approvals: 'Open Access Approvals',
  consolidated: 'Open Command Master Ledger',
  hr_establishments: 'Open HR & Establishments',
  interop: 'Open Interoperability Gateway',
};

const renderInlineStyles = (text, onNavigate) => {
  const parts = String(text || '').split(/(\*\*.*?\*\*|`.*?`|\[OPEN:[A-Za-z0-9_-]+\])/g);
  return parts.map((part, index) => {
    if (part.startsWith('[OPEN:') && part.endsWith(']')) {
      const targetPage = part.slice(6, -1).trim();
      const label = OPEN_ROUTE_LABELS[targetPage] || `Open ${targetPage}`;
      return (
        <button
          key={index}
          type="button"
          onClick={() => onNavigate?.(targetPage)}
          className="inline-flex items-center gap-1 mx-1 px-2 py-0.5 rounded-full bg-sky-600 hover:bg-sky-500 text-white text-[10px] font-bold transition-colors cursor-pointer align-middle"
        >
          {label} →
        </button>
      );
    }
    if (part.startsWith('**') && part.endsWith('**')) {
      return (
        <strong key={index} className="font-bold text-slate-900 dark:text-slate-100">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <code
          key={index}
          className="bg-slate-200/80 dark:bg-slate-800 text-amber-800 dark:text-amber-300 px-1 py-0.5 rounded text-[10px] font-mono"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return part;
  });
};

const FormattedMessage = ({ content, onNavigate }) => {
  const lines = String(content || '').split('\n');
  return (
    <div className="space-y-1.5 leading-relaxed break-words font-sans">
      {lines.map((line, idx) => {
        // Hide raw FOLLOWUPS: metadata line while SSE is still streaming
        if (/^\s*FOLLOWUPS\s*:/i.test(line)) return null;

        if (line.startsWith('### ') || (line.startsWith('**') && line.endsWith('**'))) {
          const text = line.replace(/^###\s*/, '').replace(/\*\*/g, '');
          return (
            <div
              key={idx}
              className="font-bold text-slate-900 dark:text-slate-100 mt-2 text-[11.5px] tracking-wide border-b border-slate-200 dark:border-slate-800 pb-0.5"
            >
              {text}
            </div>
          );
        }
        if (line.trim().startsWith('•') || line.trim().startsWith('-') || line.trim().startsWith('*')) {
          const text = line.replace(/^[\s•\-\*]+/, '');
          return (
            <div key={idx} className="flex items-start space-x-1.5 pl-1.5">
              <span className="text-amber-600 dark:text-amber-400 font-black shrink-0">•</span>
              <span>{renderInlineStyles(text, onNavigate)}</span>
            </div>
          );
        }
        if (!line.trim()) return <div key={idx} className="h-1" />;
        return <div key={idx}>{renderInlineStyles(line, onNavigate)}</div>;
      })}
    </div>
  );
};

const SystemAssistant = ({ currentUser, currentPage = '', limitedMode = false, embedded = false, onNavigate }) => {
  const [isOpen, setIsOpen] = useState(embedded || false);
  const [isExpanded, setIsExpanded] = useState(false);
  const [isHovered, setIsHovered] = useState(false);

  // High-Command Clearance Check for Technical Glitch Diagnostics
  const hasDiagnosticClearance =
    (currentUser?.fnum || '').toUpperCase().includes('A/2408') ||
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes((currentUser?.role || '').toUpperCase()) ||
    (currentUser?.position || '').toUpperCase().includes('KMP COMMANDER') ||
    (currentUser?.position || '').toUpperCase().includes('DEPUTY KMP COMMANDER');

  // 3-Tier AI DB Query Status
  const [dbQueryStatus, setDbQueryStatus] = useState({
    can_toggle_personal: false,
    global_db_query_enabled: true,
    universal_kill_active: false,
    personal_db_query_enabled: false,
  });
  const canTogglePersonalRef = useRef(false);

  // Technical Glitch Verification States
  const [showVerificationModal, setShowVerificationModal] = useState(false);
  const [verifyCategory, setVerifyCategory] = useState('System showing zeros where data should exist');
  const [verifyPage, setVerifyPage] = useState('Command Comms');
  const [verifyElement, setVerifyElement] = useState('Dispatch Button');
  const [verifyLogs, setVerifyLogs] = useState("TypeError: Cannot read properties of undefined (reading 'fnum')");
  const [isVerifying, setIsVerifying] = useState(false);
  const [verificationResult, setVerificationResult] = useState(null);

  const [messages, setMessages] = useState([
    {
      id: 'init-1',
      sender: 'ai',
      text: limitedMode
        ? 'Greetings, Officer. I am your KMP Access Assistant. Tap a quick query below or type your question regarding individual credentials, Charge Office desk logins (OTP), 999 ERU clearance, email failover, or portal access.'
        : `**KMP Centralised Security Data Management System (CSDMS) - Intelligence Assistant**\n\nWelcome, ${currentUser?.rank || 'Officer'} ${currentUser?.name || ''}. How may I assist your command jurisdiction today?`,
      suggested_followups: [],
      sources: [],
      metadata: null,
    },
  ]);
  const [inputPrompt, setInputPrompt] = useState('');
  const [loading, setLoading] = useState(false);
  const [streamStatus, setStreamStatus] = useState('');

  const chatScrollRef = useRef(null);
  const abortControllerRef = useRef(null);

  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [messages, loading]);

  const fetchDbQueryStatus = async () => {
    if (limitedMode) return;
    try {
      const res = await authFetch('/api/v1/ai/db-query-status');
      if (res && res.ok) {
        const data = await res.json();
        const globalEnabled = data.global_db_query_enabled ?? data.ai_database_query_enabled ?? true;
        const canTogglePersonal = Boolean(data.can_toggle_personal);
        setDbQueryStatus((prev) => ({
          ...prev,
          ...data,
          global_db_query_enabled: Boolean(globalEnabled),
          universal_kill_active: data.universal_kill_active ?? !globalEnabled,
          can_toggle_personal: canTogglePersonal,
        }));
        canTogglePersonalRef.current = canTogglePersonal;
      }
    } catch {
      // keep default state
    }
  };

  useEffect(() => {
    if (limitedMode) return;
    if (isOpen) {
      fetchDbQueryStatus();
    } else if (canTogglePersonalRef.current) {
      authFetch('/api/v1/ai/personal-db-query/reset', { method: 'POST' }).catch(() => {});
      setDbQueryStatus((prev) => ({ ...prev, personal_db_query_enabled: false }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, limitedMode]);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
      if (!limitedMode && canTogglePersonalRef.current) {
        authFetch('/api/v1/ai/personal-db-query/reset', { method: 'POST' }).catch(() => {});
      }
    };
  }, [limitedMode]);

  const handleTogglePersonalDbQuery = async () => {
    try {
      const res = await authFetch('/api/v1/ai/admin/toggle-db-query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'PERSONAL' }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        alert(`❌ ${data.detail || 'Failed to toggle personal AI DB query.'}`);
        return;
      }
      await fetchDbQueryStatus();
    } catch {
      alert('Failed to toggle personal AI DB query.');
    }
  };

  const handleCancelStream = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  };

  const quickPrompts = limitedMode
    ? [
        'How do Charge Office desk logins work?',
        'Who can access 999 ERU?',
        'Missing onboarding or reset email?',
        'How do I request access?',
        'What format is my Force Number?',
        'Password requirements',
        'Mobile site not loading (DNS)?',
      ]
    : [
        "Today's 999 ERU dispatches & avg response",
        'Active Charge Office desks & Duty Officers',
        'Recent Charge Office handovers',
        'How to add a statement to an existing case',
        'Full rank census breakdown',
        'Officers overdue for rotation (5+ yrs)',
      ];

  // Local rule-based engine for unauthenticated visitors on the login screen
  const getLocalLoginAnswer = (query) => {
    const lower = query.toLowerCase();

    if (lower.includes('999') || lower.includes('eru') || lower.includes('emergency response')) {
      return (
        '### 999 ERU (Emergency Response Unit)\n' +
        '• **Express Default Access:** ERU Regional Personnel, Commander ERU 999, KMP Commander, Deputy KMP Commander, KMP Admin, KMP Operations, RPCs, Deputy RPCs, Super Admins, and Assistant Super Admins.\n' +
        '• **Other Officers:** Subject to clearance (`acc_eru_999`) granted under **Access Approvals → Clearance Matrix**.\n' +
        '• **Capabilities:** Logs emergency calls, patrol vehicle dispatches, auto-calculated Time to Scene minutes (from 24-hour Reporting & Actual Arrival times), 9 tactical filter pills, and **EXPORT .XLSX**.'
      );
    }
    if (
      lower.includes('charge office') ||
      lower.includes('desk') ||
      lower.includes('otp') ||
      lower.includes('co-') ||
      lower.includes('handover') ||
      lower.includes('duty officer') ||
      lower.includes('oc station')
    ) {
      return (
        '### Charge Office Accounts & Desk Login (OTP)\n' +
        '• **Shared Station Terminals:** Charge Office accounts use the `CO-[STATION]` login ID and support up to **5 concurrent desks (`DESK 1`–`DESK 5`)** on a **12-hour shift lock**.\n' +
        '• **Two-Gateway Verification (OTP):** Under Gateway 1, pick an **AVAILABLE** desk; under Gateway 2, enter the **6-digit SMS OTP** sent to your personal phone to lock the desk.\n' +
        '• **Route Sandboxing:** Charge Office terminals are restricted to **6 station modules** (Charge Office Handover, Command Comms, Crime Registry, Daily Lock-up Matrix, OPS Statistics, Impounded Exhibits). Use your personal Force Number account for HR, Analytics, or 999 ERU.'
      );
    }
    if (lower.includes('statement') || lower.includes('existing case') || lower.includes('update button')) {
      return (
        '### Entering Statements for Existing Cases\n' +
        '• **No Duplicate Cases Needed:** Locate the case in the **Crime/Incident Registry Ledger** and click **Update** on that row (or open the **Official Crime Dossier** and click **RECORD STATEMENT** / **MODIFY LEDGER**).\n' +
        '• **Modes Supported:** Record Complainant, Witness, Accused, Suspect, or Charge & Caution statements via **Write**, **Upload .docx**, or **Scan Handwritten**.\n' +
        '• **Client Receipts:** With **Auto-Send Ref** checked, complainants receive SMS and Email reference confirmations (plus AES-256 encrypted statement PDFs).'
      );
    }
    if (lower.includes('email') || lower.includes('gmail') || lower.includes('onboarding') || lower.includes('not received')) {
      return (
        '### Two-Option Email Failover (Onboarding Email + Gmail)\n' +
        '• All outbound emails (onboarding, approvals, password resets, complainant receipts, and compliance alerts) try **Option 1** (primary institutional onboarding email) first.\n' +
        '• If Option 1 stalls or throttles, the backend automatically fails over to **Option 2 (Gmail SMTP relay)**.\n' +
        '• **Quick Fix:** Check both **Inbox** and **Spam/Junk** folders and verify your email address has no typos.'
      );
    }
    if (lower.includes('glitch') || lower.includes('crash') || lower.includes('white screen') || lower.includes('error')) {
      return (
        '### Glitched Page Fault Isolation (ErrorBoundary)\n' +
        '• Every operational page is wrapped in an isolated **ErrorBoundary**—if one page glitches, the fault stays contained while the left sidebar, session, and all other pages continue working.\n' +
        '• Refresh the affected page or report the module name via **Command Communications → Technical Glitches** (or submit a manual fault ticket below).'
      );
    }
    if (lower.includes('dns') || lower.includes('mobile') || lower.includes('not loading') || lower.includes('isp')) {
      return (
        '### Mobile ISP / DNS Access Fix (Uganda)\n' +
        '• If `kmp-tracker-system-csdms.vercel.app` fails to load on mobile data:\n' +
        '• Open phone **Settings → Network & Internet → Private DNS**.\n' +
        '• Set Private DNS provider hostname to `dns.google`, save, and reload the app.'
      );
    }
    if (lower.includes('zip') || lower.includes('export') || lower.includes('decrypt')) {
      return (
        '### AES-256 Encrypted ZIP Exports\n' +
        '• Master Database, Crime Ledger, Suspect Register, Exhibits, HR, and Command Master Ledger exports are AES-256 encrypted.\n' +
        '• Enter the downloading officer\'s exact case-sensitive **Force Number** (e.g., `A/XXXX` or `XXXXX`) as the ZIP password.'
      );
    }
    if (lower.includes('read-only') || lower.includes('observer') || lower.includes('greyed out')) {
      return (
        '### Global Observer Read-Only Mode\n' +
        '• Accounts flagged as **Global Observer** lock all form inputs and editors to prevent accidental changes while keeping search, filters, and the AI Console active.\n' +
        '• Super Admin can grant write clearance in **Access Approvals → Clearance Matrix** if needed.'
      );
    }
    if (lower.includes('timeout') || lower.includes('session') || lower.includes('globe') || lower.includes('curtain')) {
      return (
        '### Session Security & Idle Curtain\n' +
        '• **Active Workspace Curtain:** Engages after 60 seconds of inactivity with a 3D KMP globe and national-color bands. Move your mouse or click **Continue Session** to resume.\n' +
        '• **Charge Office Desks:** Locked to a **12-hour shift window** tied to the verified desk officer\'s OTP.'
      );
    }
    if (lower.includes('access') || lower.includes('request') || lower.includes('signup') || lower.includes('account')) {
      return "### Access Request Workflow\nTo request access as a new officer:\n• Click **'Sign Up (Request Access)'** on the main login card.\n• Fill out your official **Force Number**, **IPPS**, and 14-character **NIN** (`CM`/`CF`).\n• Upload your mandatory service identification photograph.\n• Accept the **Terms & Policy** before submitting your application for Command review.";
    }
    if (lower.includes('force number') || lower.includes('fnum') || lower.includes('format')) {
      return '### Force Number Formatting\n• Individual Force Numbers must be entered in official uppercase format (e.g., `A/XXXX` or numeric service IDs like `XXXXX`).\n• Dedicated Charge Office terminals use the station desk format (e.g., `CO-[STATION]`).\n• Ensure it matches your active deployment records in the HR Nominal Roll.';
    }
    if (lower.includes('password') || lower.includes('key') || lower.includes('requirement')) {
      return '### Security Key & Password Policy\n• Passwords require a minimum of **8 characters** combining uppercase letters, lowercase letters, digits, and symbols.\n• Accounts trigger a temporary **30-second security lockout** after 3 consecutive failed login attempts.';
    }
    if (lower.includes('reset') || lower.includes('forgot')) {
      return "### Password Recovery\n• Click **'Forgot Security Key?'** on the login form.\n• Enter your registered Force Number (or `CO-[STATION]` ID) and submit a reset request directly to Command review logs.";
    }
    if (lower.includes('status') || lower.includes('approval')) {
      return '### Account Approval Status\n• New account requests are vetted by Super Administrators or Regional Commanders under **Access Approvals → Authorizations**.\n• Once approved, your credentials will authorize successfully against the central database.';
    }

    return `### KMP Access Guide\nI received your query regarding "${query}". Because you are accessing the public portal prior to authorization, live database queries are restricted. Please consult the login screen navigation guide above or submit a manual fault ticket.`;
  };

  const executeQuery = async (queryText) => {
    if (!queryText.trim() || loading) return;

    const currentPrompt = queryText.trim();
    setInputPrompt('');
    setLoading(true);

    if (limitedMode) {
      setMessages((prev) => [
        ...prev,
        { id: `usr-${Date.now()}`, sender: 'user', text: currentPrompt, sources: [], metadata: null },
      ]);
      await new Promise((resolve) => setTimeout(resolve, 250));
      const localAnswer = getLocalLoginAnswer(currentPrompt);
      setMessages((prev) => [
        ...prev,
        {
          id: `ai-${Date.now()}`,
          sender: 'ai',
          text: localAnswer,
          suggested_followups: [],
          sources: [],
          metadata: { ai_model_used: 'Local Rule Engine' },
        },
      ]);
      setLoading(false);
      return;
    }

    // Build last 10 non-error turns of conversation memory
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
      { id: `usr-${Date.now()}`, sender: 'user', text: currentPrompt, sources: [], metadata: null },
      {
        id: aiMsgId,
        sender: 'ai',
        text: '',
        retryPrompt: currentPrompt,
        suggested_followups: [],
        sources: [],
        metadata: null,
      },
    ]);
    setStreamStatus('Querying scoped KMP ledgers...');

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
      const dataLine = rawEvent.split('\n').find((l) => l.startsWith('data: '));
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
                    tools_used: evt.tools_used || [],
                    records_scanned: evt.records_scanned || 0,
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
      formData.append('prompt', currentPrompt);
      formData.append('target_region', currentUser?.region || 'ALL REGIONS');
      formData.append('target_station', currentUser?.station || 'ALL STATIONS');
      if (currentPage) {
        formData.append('current_page', currentPage);
      }
      if (historyPayload.length > 0) {
        formData.append('history', JSON.stringify(historyPayload));
      }

      const res = await authFetch('/api/v1/ai/query/stream', {
        method: 'POST',
        body: formData,
        signal: controller.signal,
      });

      if (!res.ok || !res.body) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Server returned status ${res.status}`);
      }

      const reader = res.body.getReader();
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
          ? timedOut
            ? 'Request timed out after 45 seconds. Please retry.'
            : 'Request cancelled.'
          : err.message;

      setMessages((prev) =>
        prev.map((m) =>
          m.id === aiMsgId
            ? {
                ...m,
                isError: true,
                text: `⚠️ **System Intelligence Notice:** ${friendlyErr}`,
              }
            : m
        )
      );
    } finally {
      clearTimeout(timeoutId);
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setLoading(false);
      setStreamStatus('');
    }
  };

  const handleVerifyGlitchDiagnosis = async (e) => {
    e.preventDefault();
    setIsVerifying(true);
    setVerificationResult(null);

    try {
      const liveNetErrors = window.__kmp_global_telemetry?.network || [];
      const response = await authFetch('/api/v1/ai/verify-diagnosis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          glitch_category: verifyCategory,
          page_name: verifyPage,
          element_point: verifyElement,
          description: 'Audited telemetry analysis requested via assistant console.',
          console_logs: [verifyLogs],
          network_errors: liveNetErrors.length > 0 ? liveNetErrors : ['No captured network errors'],
        }),
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || 'Diagnosis verification failed.');
      }

      const data = await response.json();
      setVerificationResult(data.verification_report);
    } catch (err) {
      setVerificationResult(`⚠️ **Verification Error**: ${err.message}`);
    } finally {
      setIsVerifying(false);
    }
  };

  const handleSendMessage = (e) => {
    e.preventDefault();
    executeQuery(inputPrompt);
  };

  const renderMessageBubble = (m, idx, isCompact = false) => (
    <div key={m.id || idx} className={`flex flex-col ${m.sender === 'user' ? 'items-end' : 'items-start'}`}>
      <div
        className={`flex items-start space-x-2 ${isCompact ? 'max-w-[92%]' : 'max-w-[90%]'} ${
          m.sender === 'user' ? 'flex-row-reverse space-x-reverse' : ''
        }`}
      >
        <div
          className={`w-5 h-5 rounded-full flex items-center justify-center shrink-0 mt-0.5 ${
            m.sender === 'user'
              ? 'bg-[#3a3225] text-white'
              : m.isError
              ? 'bg-red-900 text-red-200'
              : 'bg-slate-900 text-amber-400'
          }`}
        >
          {m.sender === 'user' ? <User size={isCompact ? 10 : 11} /> : <Bot size={isCompact ? 10 : 11} />}
        </div>
        <div
          className={`${isCompact ? 'p-2.5 rounded-xl' : 'p-3 rounded-2xl relative group space-y-2'} ${
            m.sender === 'user'
              ? 'bg-[#596E47] text-white rounded-tr-none'
              : m.isError
              ? 'bg-red-50 dark:bg-red-950/60 text-red-900 dark:text-red-100 border border-red-300 dark:border-red-800 rounded-tl-none'
              : 'bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-100 border border-slate-200 dark:border-slate-800 rounded-tl-none'
          }`}
        >
          {m.text ? (
            <FormattedMessage content={m.text} onNavigate={onNavigate} />
          ) : loading ? (
            <span className="text-slate-400 italic flex items-center gap-1.5 text-[10px]">
              <Loader2 size={11} className="animate-spin text-amber-500" />
              {streamStatus || 'Thinking...'}
            </span>
          ) : (
            <span className="text-red-500 italic text-[10px]">No response received. Please retry.</span>
          )}

          {m.isError && m.retryPrompt && !loading && (
            <button
              type="button"
              onClick={() => executeQuery(m.retryPrompt)}
              className="mt-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-red-700 hover:bg-red-600 text-white text-[9.5px] font-bold transition cursor-pointer"
            >
              <RefreshCw size={9} /> Retry
            </button>
          )}
        </div>
      </div>

      {/* Compact Telemetry Footer */}
      {m.sender === 'ai' && m.metadata && (m.metadata.records_scanned > 0 || m.metadata.ai_model_used) && (
        <div className="flex flex-wrap gap-1.5 mt-1 pl-7 text-[9px] font-mono text-slate-500 dark:text-slate-400">
          {m.metadata.records_scanned > 0 && <span>{m.metadata.records_scanned} rows</span>}
          {m.metadata.ai_model_used && <span>• {m.metadata.ai_model_used}</span>}
        </div>
      )}

      {/* Manual Source Citations (from SSE RAG) */}
      {m.sender === 'ai' && Array.isArray(m.sources) && m.sources.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-1 pl-7">
          {m.sources.slice(0, 4).map((src, sIdx) => (
            <span
              key={sIdx}
              className="inline-flex items-center gap-1 text-[9px] font-semibold bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 px-2 py-0.5 rounded-full border border-amber-200 dark:border-amber-800"
            >
              <BookOpen size={9} />
              {src.section || 'Manual'}
              {src.page ? ` (p.${src.page})` : ''}
            </span>
          ))}
        </div>
      )}

      {m.sender === 'ai' && Array.isArray(m.suggested_followups) && m.suggested_followups.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-1.5 pl-7">
          {m.suggested_followups.map((chip, cIdx) => (
            <button
              key={cIdx}
              type="button"
              disabled={loading}
              onClick={() => executeQuery(chip)}
              className="text-[9.5px] font-bold bg-sky-50 dark:bg-sky-950/60 hover:bg-sky-100 dark:hover:bg-sky-900 text-sky-700 dark:text-sky-300 px-2.5 py-0.5 rounded-full border border-sky-300 dark:border-sky-700 transition cursor-pointer disabled:opacity-40"
            >
              {chip}
            </button>
          ))}
        </div>
      )}
    </div>
  );

  if (embedded) {
    return (
      <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-300 dark:border-slate-700 overflow-hidden flex flex-col h-full shadow-inner font-sans">
        <div className="bg-slate-950 text-white px-3 py-2 flex justify-between items-center shrink-0 border-b border-slate-800">
          <span className="font-extrabold text-[10px] uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
            <Sparkles size={12} className="text-amber-400 animate-pulse" /> KMP Intelligence Core
          </span>
          <span className="text-[9px] text-emerald-400 font-mono">● Secure Link</span>
        </div>

        <div className="bg-slate-100 dark:bg-slate-800 px-3 py-1.5 flex items-center gap-1.5 overflow-x-auto shrink-0 border-b border-slate-200 dark:border-slate-700">
          <span className="text-[9px] font-bold text-slate-500 uppercase shrink-0">Quick:</span>
          {quickPrompts.map((q, i) => (
            <button
              key={i}
              type="button"
              onClick={() => executeQuery(q)}
              disabled={loading}
              className="text-[9.5px] font-medium bg-white dark:bg-slate-900 hover:bg-slate-200 text-slate-700 dark:text-slate-200 px-2.5 py-0.5 rounded-full border border-slate-300 dark:border-slate-700 transition shrink-0 cursor-pointer disabled:opacity-50"
            >
              {q}
            </button>
          ))}
        </div>

        <div ref={chatScrollRef} className="flex-1 overflow-y-auto p-3 space-y-2.5 bg-slate-50 dark:bg-slate-950 text-[11px] max-h-48">
          {messages.map((m, idx) => renderMessageBubble(m, idx, true))}
        </div>

        <form onSubmit={handleSendMessage} className="p-2 bg-white dark:bg-slate-900 border-t border-slate-200 dark:border-slate-800 flex items-center space-x-1 shrink-0">
          <input
            type="text"
            value={inputPrompt}
            onChange={(e) => setInputPrompt(e.target.value)}
            placeholder="Ask questions or type query..."
            className="flex-1 text-[11px] border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 outline-none focus:border-[#596E47] bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
          />
          {loading ? (
            <button
              type="button"
              onClick={handleCancelStream}
              className="bg-red-700 hover:bg-red-600 text-white p-2 rounded-lg transition cursor-pointer"
              title="Stop Request"
            >
              <X size={11} />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!inputPrompt.trim()}
              className="bg-[#3a3225] hover:bg-black text-white p-2 rounded-lg transition cursor-pointer disabled:opacity-40"
            >
              <Send size={11} />
            </button>
          )}
        </form>
      </div>
    );
  }

  return (
    <div className="fixed bottom-2 right-4 sm:right-18 z-[99990] flex flex-col items-end font-sans select-none">
      {isOpen && (
        <div
          className={`mb-2 bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-300 dark:border-slate-800 overflow-hidden flex flex-col transition-all duration-300 ease-in-out animate-in slide-in-from-bottom-3 ${
            isExpanded ? 'w-[560px] h-[640px] max-w-[95vw] max-h-[85vh]' : 'w-96 h-[490px] max-w-[90vw] max-h-[80vh]'
          }`}
        >
          <div className="bg-slate-950 text-white px-3.5 py-2.5 flex justify-between items-center shrink-0 border-b border-slate-800">
            <div className="flex items-center space-x-2">
              <span className="relative flex h-2 w-2">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-amber-400 opacity-75"></span>
                <span className="relative inline-flex rounded-full h-2 w-2 bg-amber-500"></span>
              </span>
              <div>
                <h3 className="font-extrabold text-[11px] uppercase tracking-wider text-amber-400">
                  KMP Tracker System Intelligence Assistant
                </h3>
                <p className="text-[9px] text-slate-400 font-mono">
                  {currentUser?.fnum || 'AUTH'} • {currentUser?.station || 'HQ'}
                </p>
              </div>
            </div>

            <div className="flex items-center space-x-1">
              {!limitedMode && dbQueryStatus.can_toggle_personal && (
                <button
                  type="button"
                  onClick={handleTogglePersonalDbQuery}
                  disabled={dbQueryStatus.universal_kill_active || !dbQueryStatus.global_db_query_enabled}
                  className={`px-2 py-1 rounded-md text-[10px] font-bold flex items-center gap-1 transition cursor-pointer border disabled:opacity-40 disabled:cursor-not-allowed ${
                    dbQueryStatus.personal_db_query_enabled
                      ? 'bg-emerald-950 hover:bg-emerald-900 border-emerald-500 text-emerald-200'
                      : 'bg-slate-900 hover:bg-slate-800 border-slate-600 text-slate-300'
                  }`}
                  title="Affects only your current session; resets automatically when closed"
                >
                  <Database size={11} />
                  <span>{dbQueryStatus.personal_db_query_enabled ? 'My DB: ON' : 'My DB: OFF'}</span>
                </button>
              )}
              {hasDiagnosticClearance && (
                <button
                  type="button"
                  onClick={() => setShowVerificationModal(true)}
                  className="bg-amber-950 hover:bg-amber-900 border border-amber-600 text-amber-200 px-2 py-1 rounded-md text-[10px] font-bold flex items-center gap-1 transition cursor-pointer"
                  title="Audit Technical Glitch Diagnosis"
                >
                  <Wrench size={11} />
                  <span>Verify Glitch</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => setIsExpanded(!isExpanded)}
                className="text-slate-400 hover:text-white p-1 rounded transition cursor-pointer"
              >
                {isExpanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
              </button>
              <button
                type="button"
                onClick={() => {
                  handleCancelStream();
                  setIsOpen(false);
                }}
                className="text-slate-400 hover:text-white p-1 rounded transition cursor-pointer"
              >
                <ChevronDown size={15} />
              </button>
            </div>
          </div>

          {/* Quick Prompts Bar */}
          <div className="bg-slate-100 dark:bg-slate-800 px-3 py-1.5 flex items-center gap-1.5 overflow-x-auto shrink-0 border-b border-slate-200 dark:border-slate-700">
            <span className="text-[9px] font-bold text-slate-500 uppercase shrink-0">Quick:</span>
            {quickPrompts.map((q, i) => (
              <button
                key={i}
                type="button"
                onClick={() => executeQuery(q)}
                disabled={loading}
                className="text-[9.5px] font-medium bg-white dark:bg-slate-900 hover:bg-slate-200 text-slate-700 dark:text-slate-200 px-2.5 py-0.5 rounded-full border border-slate-300 dark:border-slate-700 transition shrink-0 cursor-pointer disabled:opacity-50"
              >
                {q}
              </button>
            ))}
          </div>

          <div ref={chatScrollRef} className="flex-1 overflow-y-auto p-3.5 space-y-3 bg-slate-50 dark:bg-slate-950 text-[11px]">
            {messages.map((m, idx) => renderMessageBubble(m, idx, false))}
          </div>

          <form onSubmit={handleSendMessage} className="p-2.5 bg-white dark:bg-slate-900 border-t border-slate-200 dark:border-slate-800 flex items-center space-x-1.5 shrink-0">
            <input
              type="text"
              value={inputPrompt}
              onChange={(e) => setInputPrompt(e.target.value)}
              placeholder="Ask questions..."
              className="flex-1 text-[11px] border border-slate-300 dark:border-slate-700 rounded-xl px-3 py-2 outline-none focus:border-[#596E47] bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
            />
            {loading ? (
              <button
                type="button"
                onClick={handleCancelStream}
                className="bg-red-700 hover:bg-red-600 text-white p-2.5 rounded-xl transition cursor-pointer"
                title="Stop Request"
              >
                <X size={12} />
              </button>
            ) : (
              <button
                type="submit"
                disabled={!inputPrompt.trim()}
                className="bg-[#3a3225] hover:bg-black text-white p-2.5 rounded-xl transition cursor-pointer disabled:opacity-40"
              >
                <Send size={12} />
              </button>
            )}
          </form>
        </div>
      )}

      {/* High-Command Technical Glitch Verification Modal */}
      {showVerificationModal && (
        <div className="fixed inset-0 z-[100000] bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-300 dark:border-slate-700 w-full max-w-lg overflow-hidden">
            <div className="bg-slate-950 text-white px-4 py-2.5 flex justify-between items-center">
              <span className="font-extrabold text-xs uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                <Wrench size={13} /> Audit Technical Glitch Diagnosis
              </span>
              <button
                type="button"
                onClick={() => setShowVerificationModal(false)}
                className="text-slate-400 hover:text-white cursor-pointer"
              >
                <X size={15} />
              </button>
            </div>
            <form onSubmit={handleVerifyGlitchDiagnosis} className="p-4 space-y-2.5 text-xs">
              <input
                value={verifyCategory}
                onChange={(e) => setVerifyCategory(e.target.value)}
                placeholder="Glitch Category"
                className="w-full border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
              />
              <div className="grid grid-cols-2 gap-2">
                <input
                  value={verifyPage}
                  onChange={(e) => setVerifyPage(e.target.value)}
                  placeholder="Page Name"
                  className="border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
                />
                <input
                  value={verifyElement}
                  onChange={(e) => setVerifyElement(e.target.value)}
                  placeholder="Element Point"
                  className="border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
                />
              </div>
              <textarea
                rows={3}
                value={verifyLogs}
                onChange={(e) => setVerifyLogs(e.target.value)}
                placeholder="Console / Error Logs"
                className="w-full border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 font-mono text-[10px] bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100"
              />
              <button
                type="submit"
                disabled={isVerifying}
                className="w-full bg-amber-600 hover:bg-amber-700 text-white font-bold py-2 rounded-lg transition cursor-pointer disabled:opacity-50"
              >
                {isVerifying ? 'Auditing Telemetry...' : 'Run AI Verification Audit'}
              </button>
              {verificationResult && (
                <div className="mt-2 p-3 bg-slate-100 dark:bg-slate-800 rounded-lg max-h-48 overflow-y-auto text-[11px]">
                  <FormattedMessage content={verificationResult} onNavigate={onNavigate} />
                </div>
              )}
            </form>
          </div>
        </div>
      )}

      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        onMouseEnter={() => setIsHovered(true)}
        onMouseLeave={() => setIsHovered(false)}
        className={`flex items-center justify-center transition-all duration-300 ease-in-out cursor-pointer shadow-xl rounded-full border ${
          isOpen
            ? 'h-8 px-3 bg-amber-500 text-slate-950 border-amber-300'
            : isHovered
            ? 'h-8 px-3 bg-slate-900 text-white border-slate-700'
            : 'w-8 h-8 p-0 bg-slate-900/90 text-amber-400 border-slate-700 hover:bg-slate-800'
        }`}
      >
        <Sparkles size={14} className={isOpen ? 'text-slate-950' : 'text-amber-400 animate-pulse shrink-0'} />
        {(isOpen || isHovered) && (
          <span className="font-extrabold text-[10px] uppercase tracking-wider ml-1.5 whitespace-nowrap">
            {isOpen ? 'Close AI' : 'AI Assistant'}
          </span>
        )}
      </button>
    </div>
  );
};

export default SystemAssistant;
