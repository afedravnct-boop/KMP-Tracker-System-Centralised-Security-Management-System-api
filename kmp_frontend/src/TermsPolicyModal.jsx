// TermsPolicyModal.jsx
import React from 'react';
import { X, Shield } from 'lucide-react';

export default function TermsPolicyModal({ isOpen, onClose }) {
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[300] flex items-center justify-center p-4 animate-in fade-in">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl max-w-4xl w-full overflow-hidden border border-slate-300 dark:border-slate-700 flex flex-col max-h-[85vh]">
        <div className="bg-slate-900 text-white px-6 py-4 flex justify-between items-center shrink-0 border-b border-slate-800">
          <div className="flex items-center space-x-2">
            <Shield className="w-5 h-5 text-blue-400" />
            <h3 className="font-extrabold uppercase text-xs tracking-wider">
              UGANDA POLICE FORCE — KAMPALA METROPOLITAN POLICE (KMP-CSDMS)
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="hover:bg-slate-800 p-1.5 rounded transition cursor-pointer text-slate-300 hover:text-white"
            aria-label="Close Document"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-6 overflow-y-auto space-y-6 text-xs text-slate-700 dark:text-slate-300 leading-relaxed custom-scrollbar bg-slate-50 dark:bg-slate-900/60 flex-1">
          <div className="text-center font-bold tracking-wide uppercase border-b border-slate-200 dark:border-slate-700 pb-4 text-slate-900 dark:text-white">
            <p>UGANDA POLICE FORCE</p>
            <p>KAMPALA METROPOLITAN POLICE</p>
            <p className="text-blue-700 dark:text-blue-400">
              Centralised Security Data Management System (KMP-CSDMS)
            </p>
            <p className="text-[10px] text-slate-500 dark:text-slate-400 font-normal normal-case mt-1">
              Terms and Conditions, User Policy, Comprehensive System User Guide &amp; Technical Diagnostics
            </p>
          </div>

          {/* PART 1: TERMS AND CONDITIONS */}
          <div>
            <h4 className="font-black text-sm text-slate-900 dark:text-white uppercase border-b border-slate-200 dark:border-slate-700 pb-2 mb-3">
              Part 1: Terms and Conditions of Use
            </h4>
            <div className="space-y-3">
              <div>
                <strong className="text-slate-900 dark:text-slate-100">1. Acceptance of Terms</strong>
                <p className="mt-1">
                  By accessing, logging into, or utilizing the Kampala Metropolitan Police Centralised Security Data Management System (KMP-CSDMS), you (&ldquo;the User&rdquo;) formally acknowledge, accept, and agree to be bound by these Terms and Conditions, the User Policy, and all operational directives issued by the Uganda Police Force (UPF) command. If you do not agree to these terms, you must immediately terminate any attempt to access the platform.
                </p>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">2. Authorized Use &amp; Eligibility</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Law Enforcement Restriction:</strong> The KMP-CSDMS is a secure, restricted government asset intended solely for authorized personnel of the Uganda Police Force and designated national security stakeholders.
                  </li>
                  <li>
                    <strong>Active Status Requirement:</strong> Access rights are strictly contingent upon an officer&rsquo;s active deployment status and formal Command approval. Any transfer, suspension, or termination of active police service instantly revokes system access privileges.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">3. Intellectual Property &amp; System Ownership</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    All software architecture, databases, UI designs, AI models, forensic watermarking protocols, and compiled templates within KMP-CSDMS are the exclusive property of the Uganda Police Force.
                  </li>
                  <li>
                    Unauthorized replication, reverse engineering, extraction of source code, or redistribution of platform components is strictly prohibited and subject to legal prosecution.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">4. Limitation of Liability</strong>
                <p className="mt-1">
                  The UPF Command and system administrators maintain the platform with high-grade security and redundancy standards. However, the command assumes no liability for operational delays, local hardware malfunctions, network interruptions, or unauthorized data access resulting from individual user negligence or credential compromise.
                </p>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">5. Modification of Terms</strong>
                <p className="mt-1">
                  Command authorities reserve the right to alter, update, or revise these Terms and Conditions at any time to align with evolving national security frameworks or technical enhancements. Continued use of the platform following updates constitutes formal acceptance of the revised terms.
                </p>
              </div>
            </div>
          </div>

          {/* PART 2: USER POLICY */}
          <div>
            <h4 className="font-black text-sm text-slate-900 dark:text-white uppercase border-b border-slate-200 dark:border-slate-700 pb-2 mb-3">
              Part 2: User Policy (Information Security, Data Privacy &amp; Acceptable Use)
            </h4>
            <div className="space-y-3">
              <div>
                <strong className="text-slate-900 dark:text-slate-100">1. Purpose &amp; Scope</strong>
                <p className="mt-1">
                  This policy establishes the mandatory security standards, operational guardrails, and behavioral protocols for all personnel authorized to access and utilize the KMP-CSDMS platform. Given the sensitive nature of police records, nominal rolls, crime registers, detention censuses, and intelligence databases, strict adherence to this policy is required to maintain operational security (OPSEC) and public trust.
                </p>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">2. Account Security, Charge Office Terminals &amp; Credential Integrity</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Personal Accountability:</strong> System access credentials (Force/File Number and Secret Key/Password) are strictly personal and non-transferable. Officers are fully accountable for all activities, queries, and data submissions executed under their assigned credentials.
                  </li>
                  <li>
                    <strong>Shared Charge Office Desk Accountability:</strong> Officers signing into dedicated Charge Office terminals (<code>CO-[STATION]</code>) must register exact shift personnel and verify their assigned desk via personal-phone 6-digit SMS OTP. Once locked, the desk binds exclusively to the verified officer for the 12-hour shift or until formal handover.
                  </li>
                  <li>
                    <strong>Session Management:</strong> Personnel must never leave an active terminal unattended. Officers must utilize the system&rsquo;s 60-second Active Workspace Security Curtain or manually log out when stepping away from a workstation to prevent unauthorized access.
                  </li>
                  <li>
                    <strong>Credential Sharing Prohibited:</strong> Sharing passwords, OTP verification codes, or allowing secondary users to operate under another officer&rsquo;s active session constitutes a severe disciplinary breach.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">3. Acceptable Use of System Modules &amp; Four-Tier OPSEC</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Law Enforcement Purpose Only:</strong> All modules—including Crime Registry, 999 ERU, Charge Office Handover, Daily Lock-Up Matrix, Disruptive OPS &amp; Agricultural Statistics, Impounded Exhibits, Success Stories, Establishments, HR &amp; Establishments Ledger, Command Master Ledger, Analytics Dashboard, Nominal Roll, Documents &amp; Reports, and AI Command Console—shall be accessed strictly for official Uganda Police Force operations and investigations.
                  </li>
                  <li>
                    <strong>Hierarchical Scoping &amp; Observer Mode:</strong> Every query and mutation is scoped to the officer&rsquo;s clearance tier (Global Command, Regional HR Trace, Regional Command, or Station/Post). Global Observer accounts operate under a strict read-only lock and must not attempt to bypass write restrictions.
                  </li>
                  <li>
                    <strong>Prohibition of Unauthorized Queries:</strong> Using system search tools or AI prompts to conduct personal lookups, verify non-official records, or query data outside an officer&rsquo;s lawful jurisdiction is strictly prohibited.
                  </li>
                  <li>
                    <strong>AI Interaction Guardrails:</strong> When interacting with the AI Command Console or SSE Operational Guide, officers must ensure prompts do not expose unverified live tactical positions or compromise ongoing sensitive operations.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">4. Data Classification &amp; Forensic Watermarking</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Restricted Status:</strong> All documents, exports (.xlsx, .docx, .pdf), and intelligence briefs downloaded or generated via the Universal File Intake Hub, Statements Repository, Command Master Ledger, or Master Database Export are classified as RESTRICTED / LAW ENFORCEMENT RECORDS.
                  </li>
                  <li>
                    <strong>Cryptographic Traceability:</strong> Downloaded files are dynamically stamped with forensic metadata, digital receipts, and a unique cryptographic audit token identifying the downloading officer and encrypted via AES-256 password protection (keyed to the officer&rsquo;s exact Force Number). Removing, altering, or tampering with these embedded forensic stamps is a violation of command protocol.
                  </li>
                  <li>
                    <strong>Data Leakage Prevention:</strong> Disseminating restricted system data to unauthorized external parties, social media platforms, or non-law-enforcement personnel will result in immediate revocation of access and disciplinary proceedings.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">5. Audit Logging &amp; Command Oversight</strong>
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Universal Tracking:</strong> Every action performed within the KMP-CSDMS—including page access, record modifications, statement entries, queries, and AES-encrypted file exports—is automatically tracked by the system&rsquo;s forensic audit and activity logging engines.
                  </li>
                  <li>
                    <strong>Supervisory Review:</strong> System Administrators, Regional Police Commanders (RPCs), and Super Admins retain the right to review audit logs, trigger emergency system lockdowns, engage the Universal AI Kill-Switch, and investigate anomalous activity at any time.
                  </li>
                </ul>
              </div>
              <div>
                <strong className="text-slate-900 dark:text-slate-100">6. Compliance &amp; Enforcement</strong>
                <p className="mt-1">
                  Failure to comply with this User &amp; Security Policy will result in immediate suspension of system privileges, formal investigation by command authorities, and appropriate disciplinary or legal action under the laws of Uganda and Uganda Police Force standing orders. By logging into the KMP-CSDMS platform, you formally acknowledge that you have read, understood, and agreed to abide by the terms set forth in this Operational Security Policy.
                </p>
              </div>
            </div>
          </div>

          {/* PART 3: COMPREHENSIVE SYSTEM USER GUIDE */}
          <div>
            <h4 className="font-black text-sm text-slate-900 dark:text-white uppercase border-b border-slate-200 dark:border-slate-700 pb-2 mb-3">
              Part 3: Comprehensive System User Guide
            </h4>
            <p className="mb-3">
              This guide details the navigation, workflows, and operational features of all modules integrated within the KMP-CSDMS platform.
            </p>

            <div className="space-y-4">
              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 1: Authentication, Charge Office Desk Gate &amp; Resilience Architecture
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Secure Login:</strong> Sign in using your uppercase Force/File Number (e.g., <code>A/XXXX</code> or <code>XXXXX</code>) and Security Key. Entering wrong credentials 3 consecutive times triggers a mandatory 30-second security lockout.
                  </li>
                  <li>
                    <strong>New Account Sign-Up &amp; Validation:</strong> Click <em>Sign Up (Request Access)</em> to submit Force/File Number, numeric IPPS, 14-character NIN starting with <code>CM</code> or <code>CF</code>, Full Name, Rank, Gender/Sex, Region, Station, Official Position/Title, Email, 10-digit Telephone (normalized to <code>+256XXXXXXXXX</code>), and a mandatory identification photo uploaded to AWS S3. Accounts remain <strong>PENDING</strong> until vetted by Command.
                  </li>
                  <li>
                    <strong>Charge Office Desk Login Path &amp; Verification Gate:</strong> Dedicated station accounts (<code>CO-[STATION]</code>) expand to capture Active Desk Officer (with personal phone), Duty Officer, SD Constable, and optional shift roles (+ STANDBY CID, + CELLS GUARD, + STATION GUARD). After login, the <strong>Desk Verification Gate</strong> requires selecting an <strong>AVAILABLE</strong> desk (Gateway 1) and entering the 6-digit SMS OTP (Gateway 2) to lock the desk for 12 hours. Charge Office accounts are sandboxed to 6 station-desk modules.
                  </li>
                  <li>
                    <strong>Two-Option Email Failover (Onboarding Email + Gmail):</strong> All outbound system emails (onboarding confirmations, approvals, password resets, complainant receipts, Nominal Roll notices, and 11:00 Hrs compliance alerts) attempt Option 1 (primary institutional onboarding email) and automatically fail over to Option 2 (Gmail SMTP relay) if Option 1 fails or throttles.
                  </li>
                  <li>
                    <strong>Glitched Page Fault Isolation (ErrorBoundary):</strong> Every operational page runs inside its own isolated ErrorBoundary. If one page experiences a runtime glitch, the fault stays contained in that module while the left navigation rail, active session, and all other pages continue working uninterrupted.
                  </li>
                  <li>
                    <strong>Security Curtains &amp; Idle Guard:</strong> Both the Login Standby Curtain and the 60-second Active Workspace Security Curtain (national-color bands with 3D spinning KMP globe) protect unattended terminals against shoulder-surfing.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 2: Central Dashboard, Side-Panel Navigation &amp; Split-Pane UI
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Compact Laptop Density &amp; Viewport-Locked Split Panes:</strong> Engineered at compact 80%-zoom density (at 100% browser zoom) with native Tahoma typography (Courier New for official receipts). Desktop form-and-ledger modules lock to viewport height so headers and Submit buttons remain anchored while only the entries ledger scrolls internally.
                  </li>
                  <li>
                    <strong>Collapsible Left Navigation Rail:</strong> Provides clearance-scoped module links, pulsing green <em>New Dispatch</em> alerts on Command Communications, expandable <em>Active Online / Active Desks</em> presence inspection, <em>Reports &amp; Ledgers</em> shortcuts, Officer Profile, and Secure Logout.
                  </li>
                  <li>
                    <strong>Workspace Controls &amp; Network Telemetry:</strong> Top-right controls toggle Pause/Play Background Motion and Full-Screen sidebar collapse; live connectivity telemetry tracks offline queue packets and auto-flushes every 30 seconds on reconnection.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 3: Command Communications &amp; Direct Messaging (Admin_Communication)
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Dispatch Console, Command Inbox &amp; Outbox:</strong> Broadcast directives, technical glitch reports, complaints, and direct inquiries across all KMP, specific regions, specific stations, or individual Force Numbers.
                  </li>
                  <li>
                    <strong>Filters &amp; Read Tracking:</strong> Filter by time window and category (Notices, Technical Glitches, Complaints, Inquiries/Direct, Appointments/Assignments, Critical Alerts), clear alerts with <em>Mark All as Read</em>, and monitor acknowledgments via Read Receipts.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 4: Crime / Incident Registry, Statements &amp; Existing-Case Updates
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Registration, Auto SD Sync &amp; Quick Filters:</strong> Register cases with AUTO/MANUAL reference sequencing synced directly with Charge Office (<code>SD Ref:</code>, <code>CRB:</code>, <code>DEF:</code>, <code>GEF:</code>, <code>TAR:</code>, <code>CID:</code>), Operation Focus categories, rich-text narratives, suspect custody linking, and one-click tactical filters (Agri-Crimes, Accidents, Fires).
                  </li>
                  <li>
                    <strong>Entering Statements for Existing Cases (Update Button):</strong> Officers never need to duplicate a case to add statements. Click <strong>Update</strong> on any existing ledger row (or switch File Controls to <em>Update Existing</em> / open the <strong>Official Crime Dossier</strong> and click <strong>MODIFY LEDGER</strong> or <strong>RECORD STATEMENT</strong>) to append Complainant, Witness, Accused, Suspect, or Charge &amp; Caution statements via <em>Write</em>, <em>Upload .docx</em>, or <em>Scan Handwritten</em> modes.
                  </li>
                  <li>
                    <strong>Case Escalation, Statements Repository &amp; Complainant Receipts:</strong> Escalate references chronologically (e.g., SD → CRB/CID), view and export digital statements via <strong>View Statements</strong> (<em>FETCH SHEET .ZIP</em>), and dispatch optional complainant SMS/Email receipts (including AES-256 encrypted statement PDFs).
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 5: 999 Emergency Response Unit (999 ERU Dispatch Console)
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>KPI Strip &amp; Multi-Criteria Filtering:</strong> Tracks <em>Total ERU Dispatches</em>, <em>Today&rsquo;s Calls</em>, <em>Criminal Activity</em>, <em>Accident Evacuations</em>, and <em>Avg Response (mins)</em> with Refresh, <strong>EXPORT .XLSX</strong>, Region/Unit/Period/Calendar filters, and instant search.
                  </li>
                  <li>
                    <strong>Log 999 ERU Dispatch &amp; Auto-Calculated Time to Scene:</strong> Generates auto-formatted ERU References and automatically calculates response minutes from 24-hour Reporting and Actual Arrival times (e.g., <code>1209hrs</code> → <code>1335hrs</code>), capturing incident, location, action taken, responsible officer, and patrol vehicle.
                  </li>
                  <li>
                    <strong>9-Category Dispatch Ledger:</strong> Filter dispatches rapidly across <em>ALL</em>, <em>Accident Casualty Evacuation</em>, <em>Criminal Activity</em>, <em>Fire</em>, <em>Public Disorder</em>, <em>Territorial Support</em>, <em>Escort Duty</em>, <em>Medical Evacuation</em>, and <em>False Alarm</em>.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 6: Charge Office Handover (Station Diary Shift &amp; Custody Log)
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Independent Station Diary Ledger:</strong> Logs Duty Handover, Duty Takeover, Exhibit Handover, and Property/Item Handover independently of the Crime Registry so routine shift logs never distort crime counts.
                  </li>
                  <li>
                    <strong>Active Desks Ribbon, For-Record Tags &amp; Preview:</strong> Displays live Global Active Desks, inline Station/Region Lockup counters, expandable <em>Show Desks</em> drawer, <em>Auto SD Ref</em> sync, optional For-Record Item Tags (<code>+ WEAPONS</code>, <code>+ KEYS</code>, <code>+ MONEY</code>, <code>+ ARTICLES</code>, <code>+ OTHERS / CUSTOM</code>), and a pinned <em>Active Display Preview</em> above searchable signed shift entries.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 7: Daily Suspects Lock-Up Matrix &amp; 11:00 Hrs EAT Compliance Sweep
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Three-Tab Custody Architecture:</strong> (1) <em>LOG CENSUS</em> for station cell counts (Male/Female Adults &amp; Juveniles with backdating); (2) <em>MATRIX LEDGER</em> with Station Logs (1 Day, 2 Days, 3+ Days custody durations), Master Lockup history, and Daily Compliance (Compliant vs. Defaulting Stations with Dispatch Command Alerts); and (3) <em>SUSPECT REGISTER</em> for individual detainee profiles.
                  </li>
                  <li>
                    <strong>Automated 11:00 Hrs EAT Sweep:</strong> Scans reporting stations daily at 11:00 AM EAT, logs defaulters, posts urgent Command Inbox alerts, and dispatches compliance emails.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 8: Disruptive OPS &amp; Agricultural Crimes Statistics
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Weekly Aggregates &amp; Accountability Logic:</strong> Tracks Arrested, Given Bond, Cautioned, Pending Court (Prev Day / Today&rsquo;s OPS), Taken to Court, Released, Remanded, and Convicted across Divisional and Regional summation views. Accountability equals <em>Given Bond + Cautioned + Taken to Court</em>, while Pending Court tracks custody carry-over.
                  </li>
                  <li>
                    <strong>Agricultural Produce &amp; Weekly EAT Compliance:</strong> Logs stolen/recovered produce and livestock into the Regional Agricultural Command Ledger, with Friday–Sunday EAT compliance warnings for non-reporting stations.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 9: Impounded Exhibits, Success Stories &amp; Regional Establishments
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Impounded Fleet &amp; Exhibits Register:</strong> Chain-of-custody ledger across 8 status KPIs (Total Exhibits through Disposed by Court) with Custom Status/Unit toggles, optional S3 photos, Command Audit Trail, and Export Encrypted ZIP.
                  </li>
                  <li>
                    <strong>Success Stories &amp; Establishments:</strong> Document tactical milestones with scene photos and Achievement Dossiers, and map physical Divisions, Stations, Sub-Stations, Posts, and Booths with operational status.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 10: Master Nominal Roll &amp; HR and Establishments Ledger
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Personnel Ledger &amp; Archive Integrity:</strong> Tracks 29 standardized officer attributes with rank/command seniority sorting, automatic tenure/rotation brackets, strict Archive Returnee Conflict checks before accepting new entries, and automated +256 SMS/Email verification notices on single entries/edits (bulk Excel uploads remain silent; on-demand Missing Details Campaign available).
                  </li>
                  <li>
                    <strong>HR &amp; Establishments Ledger:</strong> Accessible via sidebar <em>Reports &amp; Ledgers</em>, presenting (1) <em>Nominal Roll Aggregates (Manpower Summary)</em> splitting Officers vs. NCOs by Region, Age, Sex Ratio, Education Base, KMP Master Totals, and Overall Grand Total; and (2) expandable <em>Police Establishments</em> extracted live from the Active Nominal Roll.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-blue-300 block mb-1">
                  Section 11: Command Master Ledger, Analytics, Documents, AI Console &amp; Approvals
                </strong>
                <ul className="list-disc pl-5 space-y-1">
                  <li>
                    <strong>Consolidated Master Ledger (Command Master Ledger):</strong> Compiles date-filtered regional <em>Summary of Crimes &amp; Agricultural Thefts Registered</em> (with Roman numeral rows and regional SUB-TOTAL bands) followed by the unified <em>General Crime &amp; Agricultural Produce Summary</em> executive rollup with Export Encrypted Excel.
                  </li>
                  <li>
                    <strong>Analytics Dashboard &amp; Documents Hub:</strong> Cross-domain analytics across 9 tabs, plus AWS S3 document repository with Read, Download, and Delete across Weekly Reports, General Docs, and Command Templates.
                  </li>
                  <li>
                    <strong>AI Command Console &amp; SSE Guide:</strong> OPSEC-scoped Gemini RAG, dynamic SQL querying, and real-time SSE operational guidance grounded in the Master Technical Manual.
                  </li>
                  <li>
                    <strong>Access &amp; Command Approvals (7-Tab Governance Suite):</strong> Features Dispatch Tactical Briefs, Provision Charge Office Desk, Delegate Approval Powers, Sync Queue, Lockdowns, AI DB: ON / Universal AI Kill, and 7 lazy-loaded tabs (Authorizations, Clearance Matrix, Directory, HR Transfers, Audit Logs, Account History, Password Resets).
                  </li>
                  <li>
                    <strong>AES-256 Master Database &amp; Module Exports:</strong> Forensically stamped exports packaged in AES-256 encrypted ZIP archives unlocked strictly with the downloading officer&rsquo;s exact Force Number.
                  </li>
                </ul>
              </div>
            </div>
          </div>

          {/* PART 4: TECHNICAL TROUBLESHOOTING & DIAGNOSTICS */}
          <div>
            <h4 className="font-black text-sm text-slate-900 dark:text-white uppercase border-b border-slate-200 dark:border-slate-700 pb-2 mb-3">
              Part 4: Technical Troubleshooting &amp; System-Wide Diagnostics
            </h4>
            <p className="mb-3">
              Step-by-step diagnostic resolutions for station data officers, Charge Office desks, regional commanders, and system administrators.
            </p>

            <div className="space-y-4">
              <div>
                <strong className="text-slate-900 dark:text-amber-400 block mb-1">
                  Section 1: Authentication, Charge Office Desks &amp; Email Failover
                </strong>
                <ul className="list-disc pl-5 space-y-2">
                  <li>
                    <strong>Login Rejected or 30-Second Lockout:</strong> Confirm uppercase Force Number format (e.g., <code>A/XXXX</code> or <code>XXXXX</code>). After 3 failed tries, wait 30 seconds or use <em>Forgot Security Key?</em>.
                  </li>
                  <li>
                    <strong>Pending Account Approval:</strong> Newly registered accounts require Command vetting in <em>Access Approvals → AUTHORIZATIONS</em> (verifying 14-character CM/CF NIN, IPPS, and mugshot).
                  </li>
                  <li>
                    <strong>Charge Office Stuck on Desk Verification Gate / Missing Modules:</strong> Click <em>Refresh Desks</em>, pick an <strong>AVAILABLE</strong> desk, and enter the 6-digit SMS OTP. <code>CO-*</code> accounts are intentionally limited to 6 station-desk modules; use your personal Force Number account for HR, Analytics, or 999 ERU.
                  </li>
                  <li>
                    <strong>Missing Onboarding, Reset, or Complainant Email:</strong> Check both Inbox and Spam/Junk—if Option 1 (primary onboarding email) stalls, the backend automatically fails over to Option 2 (Gmail SMTP relay).
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-amber-400 block mb-1">
                  Section 2: Fault Isolation, Offline Queue &amp; Connectivity
                </strong>
                <ul className="list-disc pl-5 space-y-2">
                  <li>
                    <strong>Single Page Glitches / Error Screen:</strong> Each module is wrapped in an isolated <code>ErrorBoundary</code>. All other sidebar modules remain operational; reload the affected page or report via <em>Command Communications → Technical Glitches</em>.
                  </li>
                  <li>
                    <strong>Offline Mode Pulsing or Slow Sync:</strong> Records queue locally and auto-flush every 30 seconds once <em>Live Sync Active</em> returns. Server congestion (HTTP 429/5xx) triggers a protective 60-second backoff.
                  </li>
                  <li>
                    <strong>Cannot Reach App on Mobile ISP in Uganda:</strong> Open device Settings → Network &amp; Internet → Private DNS, set hostname to <code>dns.google</code>, and reload.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-amber-400 block mb-1">
                  Section 3: Crime Statements, 999 ERU, Lock-Up &amp; Observer Mode
                </strong>
                <ul className="list-disc pl-5 space-y-2">
                  <li>
                    <strong>Adding Statements to Existing Cases Without Duplicates:</strong> Do not use <em>Register New</em>; click <strong>Update</strong> on the existing Crime Registry row (or open Official Crime Dossier → <strong>RECORD STATEMENT</strong> / <strong>MODIFY LEDGER</strong>).
                  </li>
                  <li>
                    <strong>999 ERU Missing or Time to Scene Not Calculating:</strong> Request <code>acc_eru_999</code> clearance in <em>Access Approvals → CLEARANCE MATRIX</em>. Enter both Reporting and Actual Arrival times in 24-hour format (e.g., <code>1209hrs</code> → <code>1335hrs</code>) and click the <strong>ALL</strong> pill to view all dispatches.
                  </li>
                  <li>
                    <strong>Station Flagged as DEFAULTING in Lock-Up Matrix:</strong> Open <em>Daily Lock-Up Matrix → LOG CENSUS</em> before 11:00 AM EAT, enter totals (even if <code>0</code>), and click <strong>SAVE CENSUS TO LEDGER</strong>.
                  </li>
                  <li>
                    <strong>Forms Locked / Greyed Out:</strong> Account has <strong>Global Observer Read-Only Mode</strong> enabled. Search, filters, and AI Command Console remain active; Super Admin must grant write clearance if edits are needed.
                  </li>
                </ul>
              </div>

              <div>
                <strong className="text-slate-900 dark:text-amber-400 block mb-1">
                  Section 4: Exports, Approvals, AI Kill-Switch &amp; Display Scaling
                </strong>
                <ul className="list-disc pl-5 space-y-2">
                  <li>
                    <strong>ZIP Export Password Prompt:</strong> Enter the downloading officer&rsquo;s exact case-sensitive Force Number (e.g., <code>A/XXXX</code> or <code>XXXXX</code>) to decrypt AES-256 archives.
                  </li>
                  <li>
                    <strong>Access Approvals Empty Panel / AI Queries Refused:</strong> Click any of the 7 lazy-loaded governance tabs to fetch live rows. Verify <strong>AI DB: ON</strong> (not <em>Universal AI Kill</em>) and confirm <code>acc_ai</code> clearance.
                  </li>
                  <li>
                    <strong>Oversized Layout or Spinning Globe Curtain:</strong> Reset browser zoom to 100% (<code>Ctrl + 0</code>) so root compact scaling renders cleanly. Move the mouse or click <strong>Continue Session</strong> to dismiss the 60-second idle curtain; if <em>Ghost Session Detected</em> appears, click <strong>Force Clear &amp; Restart App</strong>.
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </div>

        <div className="bg-white dark:bg-slate-900 p-4 border-t border-slate-200 dark:border-slate-800 flex justify-end shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="px-5 py-2.5 bg-slate-900 hover:bg-slate-800 dark:bg-blue-600 dark:hover:bg-blue-500 text-white rounded-xl font-black text-xs uppercase tracking-wider shadow cursor-pointer transition"
          >
            Close Document
          </button>
        </div>
      </div>
    </div>
  );
}
