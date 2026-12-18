// SystemUserGuideModal.jsx
import React, { useState, useMemo } from 'react';
import { X, BookOpen, Wrench, Search } from 'lucide-react';

const GUIDE_SECTIONS = [
  {
    id: 'auth',
    title: '1. Authentication, Charge Office Desk Gate & Security Curtains',
    body: 'Secure login via uppercase Force/File Number (e.g., A/XXXX or XXXXX) and Security Key with mandatory policy acknowledgment. Includes a 30-second lockout after 3 failed attempts, self-registration with 14-character NIN (CM/CF) and IPPS validation plus mandatory mugshot upload, and Password Reset requests. Dedicated Charge Office accounts (CO-[STATION]) use the Station Desk Login Path—registering the Desk Officer, Duty Officer, SD Constable, and optional shift attachments—followed by the two-step Desk Verification Gate (Gateway 1: select an AVAILABLE desk; Gateway 2: enter the 6-digit SMS OTP to lock the desk for a 12-hour shift). Authenticated Charge Office desks are sandboxed to 6 core station modules. Both the Login Standby Curtain and the Active Workspace Security Curtain (60-second idle guard with 3D KMP globe and national-color bands) protect against shoulder-surfing.'
  },
  {
    id: 'resilience',
    title: '2. Dual-Channel Email Failover, Fault Isolation & Offline Resilience',
    body: 'All outbound emails (onboarding, approvals, password resets, complainant statement receipts, Nominal Roll notices, and 11:00 Hrs compliance alerts) use a two-option delivery pipeline: Option 1 dispatches via the primary institutional onboarding email service, and if it fails or throttles, Option 2 automatically fails over to the Gmail SMTP relay in real time. Every operational page is wrapped in an isolated ErrorBoundary so if one module glitches, the fault stays contained while the sidebar, session, and all other pages keep working normally. Global Observer accounts enforce a DOM/event-level read-only lock (leaving search/filters and AI usable). Live connectivity telemetry queues offline records and flushes them automatically every 30 seconds on reconnection, with idle-aware polling and 60-second backoff on server congestion.'
  },
  {
    id: 'dashboard',
    title: '3. Central Dashboard, Side-Panel Navigation & Compact Split-Pane UI',
    body: 'Central command hub configured at compact 80%-zoom laptop density (at 100% browser zoom) using Tahoma UI typography and Courier New for official receipts. Desktop form-and-ledger modules use a viewport-locked split-pane shell so headers and Submit buttons stay anchored while only the entries ledger scrolls internally. Includes a collapsible left navigation rail with live Active Online / Active Desks presence inspection, top-right Pause/Play Background Motion and Full-Screen toggles, and Expand View (↗) controls on major data grids.'
  },
  {
    id: 'comms',
    title: '4. Command Communications (Admin_Communication)',
    body: 'Internal command dispatch network supporting targeted circulars, directives, technical glitch reports, and inquiries across all KMP, specific regions, specific stations, or individual Force Numbers. Features a Dispatch Console, Command Inbox with pulsing green New Dispatch sidebar alerts and bulk Mark All as Read, Outbox (Sent), time-window filters, and category filters (Notices, Technical Glitches, Complaints, Inquiries/Direct, Appointments/Assignments, Critical Alerts).'
  },
  {
    id: 'crime',
    title: '5. Crime / Incident Registry, Statements & Existing-Case Updates',
    body: 'Core investigative ledger with top Global Command Metrics, Register New / Update Existing tabs, AUTO/MANUAL SD Ref sequencing synced with Charge Office, tactical quick-filters (Agri-Crimes, Accidents, Fires), View Statements repository (with FETCH SHEET .ZIP), and Official Crime Dossier modals. Supports Case Reference Escalation (SD to CRB, CRR, DEF, GEF, CID) and optional complainant SMS/Email receipts (including AES-256 encrypted statement PDFs). To enter a statement for an existing case without creating a duplicate, click Update on that ledger row (or switch to Update Existing / open the Official Crime Dossier and click MODIFY LEDGER or RECORD STATEMENT) and record via Write, Upload .docx, or Scan Handwritten modes.'
  },
  {
    id: 'eru999',
    title: '6. 999 Emergency Response Unit (999 ERU Dispatch Console)',
    body: 'Dedicated real-time emergency call intake and patrol dispatch console (red Siren icon) accessible to Super Admins, Regional/KMP Command, 999/ERU personnel, or officers granted acc_eru_999 clearance. Features Refresh and EXPORT .XLSX controls, 5 live KPI cards (Total ERU Dispatches, Today\'s Calls, Criminal Activity, Accident Evacuations, Avg Response mins), and regional/unit/date/search filters. The crimson LOG 999 ERU DISPATCH form generates auto-formatted ERU References and automatically calculates Time to Scene in minutes from 24-hour Reporting and Actual Arrival times. The 12-column Dispatch Ledger provides Expand view and 9 tactical filter pills (ALL, Accident Casualty Evacuation, Criminal Activity, Fire, Public Disorder, Territorial Support, Escort Duty, Medical Evacuation, False Alarm).'
  },
  {
    id: 'handover',
    title: '7. Charge Office Handover (Station Diary Shift & Custody Log)',
    body: 'Independent Station Diary ledger for Duty Handover, Duty Takeover, Exhibit Handover, and Property/Item Handover so routine shift logs never pollute Crime Registry totals. Features the yellow Active Charge Office Desks ribbon with inline Station Lockup and Region Lockup counters plus an expandable Show Desks drawer. The Charge Office SD Entry form includes Auto SD Ref sync, Jurisdiction & Desk Context selectors, optional For-Record Item Tags (+ WEAPONS, + KEYS, + MONEY, + ARTICLES, + OTHERS / CUSTOM—distinct from formal exhibits), and an anchored RECORD DUTY HANDOVER button, paired with a pinned Active Display Preview above the searchable signed entries ledger.'
  },
  {
    id: 'lockup',
    title: '8. Daily Suspects Lock-Up Matrix & 11:00 Hrs EAT Compliance Sweep',
    body: 'Three-tab detention census module independent of the Crime Registry: (1) LOG CENSUS (green) for station cell counts by sex and age (Adult/Juvenile) with backdating support; (2) MATRIX LEDGER (brown) with Station Logs (1 Day, 2 Days, 3+ Days custody durations), Master Lockup history, and Daily Compliance (Compliant vs. Defaulting Stations with overdue badges and Dispatch Command Alerts); and (3) SUSPECT REGISTER (blue) for individual detainee profiles with custom status toggles and encrypted Excel export. An automated 11:00 Hrs EAT sweep flags defaulting stations daily and dispatches overdue alerts.'
  },
  {
    id: 'stats',
    title: '9. Disruptive OPS & Agricultural Crimes Statistics',
    body: 'Tracks weekly enforcement metrics (Arrested, Given Bond, Cautioned, Pending Court, Taken to Court, Released, Remanded, Convicted) across Station Daily Entry View (REVISED DIV TEMPLATE) and Regional Summation Table View (REVISED REG TEMPLATE). Includes an embedded Accountability Logic & Guide (accountability equals Given Bond + Cautioned + Taken to Court, while Pending Court columns track custody carry-over), the OPS Produce & Recoveries sub-form feeding the Regional Agricultural & Produce Theft Command Ledger, and Friday–Sunday EAT weekly compliance alerts.'
  },
  {
    id: 'exhibits_stories',
    title: '10. Impounded Exhibits, Success Stories & Regional Establishments',
    body: 'Impounded Fleet & Exhibits Register tracks confiscated vehicles, motorcycles, currency, and property across 8 status KPIs (Total Exhibits through Disposed by Court) with Custom Status/Unit toggles, optional S3 photo uploads, Command Audit Trail, and Export Encrypted ZIP. Success Stories documents tactical milestones with rich-text narratives, scene photos, and Achievement Dossier modals. Regional Establishments maps physical divisions, stations, sub-stations, posts, and booths with operational status and manpower allocations.'
  },
  {
    id: 'nominal_hr',
    title: '11. Master Nominal Roll, HR & Establishments Ledger & Notifier',
    body: 'Maintains 29-attribute personnel records with rank and command seniority sorting, automatic tenure/rotation brackets, strict Archive Returnee Conflict checks before accepting new entries, and single/bulk archiving. Single new entries and edits trigger automated +256 SMS and Email verification notices, while bulk Excel/CSV uploads remain silent (with an on-demand Missing Details Campaign). The sidebar HR & Establishments Ledger provides a two-part executive audit: (1) Nominal Roll Aggregates (Manpower Summary) splitting Officers vs. NCOs by Region, Age, Sex Ratio, Education Base, KMP Master Totals, and Overall Grand Total; and (2) expandable Police Establishments extracted directly from the Active Nominal Roll.'
  },
  {
    id: 'consolidated_analytics',
    title: '12. Command Master Ledger, Analytics Dashboard & Documents Hub',
    body: 'Consolidated Entries (Command Master Ledger) provides Region, Station, and From/To Date filters with Export Encrypted Excel, compiling the regional Summary of Crimes & Agricultural Thefts Registered (with Roman numeral rows and regional SUB-TOTAL bands) followed by the unified General Crime & Agricultural Produce Summary executive rollup. Analytics Dashboard visualizes multi-domain trends across 9 tabs, while Documents & Reports provides secure S3 upload, in-browser Read preview, Download, and Delete across Weekly Reports, General Docs, and Command Templates.'
  },
  {
    id: 'ai_governance',
    title: '13. AI Command Console, Access Approvals, Profile & AES-256 Exports',
    body: 'AI Command Console provides OPSEC-scoped Gemini Multimodal RAG and dynamic SQL querying plus real-time SSE guidance grounded in this manual. Access & Command Approvals offers Return to Dashboard, Dispatch Tactical Briefs, Provision Charge Office Desk, Delegate Approval Powers, Sync Queue, Lockdowns, AI DB: ON / Universal AI Kill, and 7 lazy-loaded governance tabs (Authorizations, Clearance Matrix, Directory, HR Transfers, Audit Logs, Account History, Password Resets). Officer Profile supports instant contact updates, deployment Modification Requests, and Security Key rotation. All Master Database, Registry, Suspect, Exhibit, HR, and Audit exports generate forensically stamped AES-256 ZIP archives unlocked exclusively with the downloading officer\'s exact Force Number.'
  }
];

const DIAGNOSTIC_ITEMS = [
  {
    symptom: 'Single page glitches or displays an error screen',
    cause: 'Per-module ErrorBoundary caught and isolated a runtime fault in that screen.',
    fix: 'Use the left sidebar—all other modules remain active. Refresh the affected page; if it persists on a specific record, report the module name via Command Communications → Technical Glitches.'
  },
  {
    symptom: 'Login locked for 30 seconds or new signup cannot sign in',
    cause: '3 failed login attempts trigger a 30s lockout; new accounts stay PENDING until Command approval.',
    fix: 'Wait 30s and confirm uppercase Force Number (e.g., A/XXXX or XXXXX). For new accounts, ask Regional Command or Super Admin to vet and approve under Access Approvals → AUTHORIZATIONS.'
  },
  {
    symptom: 'Charge Office terminal stuck on Desk Verification Gate or missing modules',
    cause: 'CO-* terminals require an AVAILABLE desk + 6-digit SMS OTP and are restricted to 6 station modules.',
    fix: 'Click Refresh Desks, pick an AVAILABLE desk, and enter the 6-digit SMS code. For HR, Analytics, or 999 ERU access, sign in with your personal Force Number account.'
  },
  {
    symptom: 'Need to enter a statement for an existing case without duplicating it',
    cause: 'Form is on Register New instead of Update Existing / Dossier statement mode.',
    fix: 'Find the case in the Crime Registry Ledger and click Update (or open Official Crime Dossier → RECORD STATEMENT / MODIFY LEDGER), then use Write, Upload .docx, or Scan Handwritten.'
  },
  {
    symptom: '999 ERU missing from dashboard, or Time to Scene not calculating',
    cause: 'User lacks acc_eru_999 clearance, or reporting/arrival times are not in 24-hour format.',
    fix: 'Admin enables acc_eru_999 in Access Approvals → CLEARANCE MATRIX. Enter both times in 24-hour format (e.g., 1209hrs and 1335hrs) and click the ALL pill to view all records.'
  },
  {
    symptom: 'Forms greyed out / cannot edit or submit (Read-Only)',
    cause: 'Global Observer Read-Only Mode is active on the account.',
    fix: 'Search/filter controls and AI Console remain usable. Super Admin must grant write clearance in Access Approvals → CLEARANCE MATRIX if data entry is required.'
  },
  {
    symptom: 'Onboarding, password reset, or complainant email delayed or missing',
    cause: 'Primary email provider failed over to Option 2 (Gmail SMTP relay), or address had a typo.',
    fix: 'Check both Inbox and Spam/Junk folders for the Gmail failover message and verify the email address has no typos or spaces.'
  },
  {
    symptom: 'Station flagged as DEFAULTING in Lock-Up Matrix / 11:00 Hrs alert',
    cause: 'No independent daily cell census was submitted before 11:00 AM EAT.',
    fix: 'Open Daily Lock-up Matrix → LOG CENSUS, select Region, Station, and Date (backdating supported), enter totals (even if 0), and click SAVE CENSUS TO LEDGER.'
  },
  {
    symptom: 'Downloaded .zip export asks for a password',
    cause: 'All system exports are forensically encrypted with AES-256 keyed to the officer.',
    fix: 'Enter the downloading officer\'s exact case-sensitive Force Number (e.g., A/XXXX or XXXXX) as the ZIP password.'
  },
  {
    symptom: 'Access Approvals table looks empty or AI Console refuses DB queries',
    cause: 'Governance tabs are lazy-loaded; AI DB queries may be paused via Universal AI Kill.',
    fix: 'Click one of the 7 governance tabs to fetch live rows. Verify AI DB: ON in the Approvals toolbar and confirm acc_ai clearance is enabled.'
  },
  {
    symptom: 'Pages look oversized, spinning globe appears, or mobile ISP cannot load app',
    cause: 'Browser zoom > 100%, 60s idle curtain engaged, or local ISP DNS blocking .vercel.app.',
    fix: 'Press Ctrl + 0 (100% zoom). Move mouse or click Continue Session to dismiss the curtain. On mobile in Uganda, set Private DNS to dns.google.'
  }
];

export default function SystemUserGuideModal({ isOpen, onClose }) {
  const [activeTab, setActiveTab] = useState('guide');
  const [searchQuery, setSearchQuery] = useState('');

  const filteredGuide = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return GUIDE_SECTIONS;
    return GUIDE_SECTIONS.filter(
      (s) => s.title.toLowerCase().includes(q) || s.body.toLowerCase().includes(q)
    );
  }, [searchQuery]);

  const filteredDiagnostics = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return DIAGNOSTIC_ITEMS;
    return DIAGNOSTIC_ITEMS.filter(
      (d) =>
        d.symptom.toLowerCase().includes(q) ||
        d.cause.toLowerCase().includes(q) ||
        d.fix.toLowerCase().includes(q)
    );
  }, [searchQuery]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[300] flex items-center justify-center p-4 animate-in fade-in">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl max-w-4xl w-full overflow-hidden border border-slate-300 dark:border-slate-700 flex flex-col max-h-[88vh]">
        {/* Header */}
        <div className="bg-slate-900 text-white px-5 py-3.5 flex justify-between items-center shrink-0 border-b border-slate-800">
          <div className="flex items-center space-x-2">
            <BookOpen className="w-5 h-5 text-blue-400" />
            <div>
              <h3 className="font-extrabold uppercase text-xs tracking-wider">
                KMP-CSDMS-TRACKER SYSTEM USER GUIDE & DIAGNOSTICS
              </h3>
              <p className="text-[10px] text-slate-400">
                Master Operational Workflows, Module Reference & Troubleshooting Matrix
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="hover:bg-slate-800 p-1.5 rounded transition cursor-pointer text-slate-300 hover:text-white"
            aria-label="Close Guide"
          >
            <X size={18} />
          </button>
        </div>

        {/* Tabs & Search Bar */}
        <div className="bg-slate-100 dark:bg-slate-950 px-5 py-2.5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 shrink-0">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveTab('guide')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-extrabold uppercase tracking-wider transition cursor-pointer ${
                activeTab === 'guide'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-700 hover:bg-slate-50'
              }`}
            >
              <BookOpen size={14} /> Operational Manual ({GUIDE_SECTIONS.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('diagnostics')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-extrabold uppercase tracking-wider transition cursor-pointer ${
                activeTab === 'diagnostics'
                  ? 'bg-amber-600 text-white shadow-sm'
                  : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-700 hover:bg-slate-50'
              }`}
            >
              <Wrench size={14} /> Quick Diagnostics ({DIAGNOSTIC_ITEMS.length})
            </button>
          </div>

          <div className="relative flex-1 sm:max-w-xs">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search module, feature, or error..."
              className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
        </div>

        {/* Content Body */}
        <div className="p-5 overflow-y-auto space-y-3 text-xs text-slate-700 dark:text-slate-300 leading-relaxed custom-scrollbar bg-slate-50 dark:bg-slate-900/60 flex-1">
          {activeTab === 'guide' ? (
            <>
              <h4 className="font-black text-xs text-slate-900 dark:text-white uppercase tracking-wider border-b border-slate-200 dark:border-slate-700 pb-1.5">
                Comprehensive Navigation & Operational Manual
              </h4>
              {filteredGuide.length === 0 ? (
                <p className="text-center text-slate-500 py-6">No guide sections match "{searchQuery}".</p>
              ) : (
                <div className="space-y-2.5">
                  {filteredGuide.map((section) => (
                    <div
                      key={section.id}
                      className="bg-white dark:bg-slate-900 p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs"
                    >
                      <p>
                        <strong className="text-slate-900 dark:text-blue-300">{section.title}:</strong>{' '}
                        {section.body}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : (
            <>
              <h4 className="font-black text-xs text-slate-900 dark:text-white uppercase tracking-wider border-b border-slate-200 dark:border-slate-700 pb-1.5">
                System-Wide Diagnostics & Troubleshooting Matrix
              </h4>
              {filteredDiagnostics.length === 0 ? (
                <p className="text-center text-slate-500 py-6">No diagnostics match "{searchQuery}".</p>
              ) : (
                <div className="space-y-2.5">
                  {filteredDiagnostics.map((item, idx) => (
                    <div
                      key={idx}
                      className="bg-white dark:bg-slate-900 p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-1"
                    >
                      <div className="font-extrabold text-slate-900 dark:text-amber-400">
                        {item.symptom}
                      </div>
                      <div className="text-slate-500 dark:text-slate-400">
                        <strong className="text-slate-700 dark:text-slate-300">Cause:</strong> {item.cause}
                      </div>
                      <div>
                        <strong className="text-emerald-700 dark:text-emerald-400">Resolution:</strong> {item.fix}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <div className="bg-white dark:bg-slate-900 px-5 py-3 border-t border-slate-200 dark:border-slate-800 flex justify-between items-center shrink-0">
          <span className="text-[10px] font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">
            KMP CSDMS • Operational Security & User Reference
          </span>
          <button
            type="button"
            onClick={onClose}
            className="px-5 py-2 bg-slate-900 hover:bg-slate-800 dark:bg-blue-600 dark:hover:bg-blue-500 text-white rounded-xl font-black text-xs uppercase tracking-wider shadow cursor-pointer transition"
          >
            Close Guide
          </button>
        </div>
      </div>
    </div>
  );
}
