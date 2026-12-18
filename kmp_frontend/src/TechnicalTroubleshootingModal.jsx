// src/components/TechnicalTroubleshootingModal.jsx
import React, { useState } from 'react';
import { X, HelpCircle, Wrench, Send, CheckCircle2 } from 'lucide-react';
import SystemAssistant from './SystemAssistant';
import { authFetch, API_BASE_URL } from '../api';

export default function TechnicalTroubleshootingModal({ isOpen, onClose, fileOrForceNumber }) {
  // Hooks must always run before any conditional return
  const [helpCategory, setHelpCategory] = useState('LOGIN_AUTH_FAILURE');
  const [helpDescription, setHelpDescription] = useState('');
  const [isSubmittingHelp, setIsSubmittingHelp] = useState(false);
  const [helpSuccess, setHelpSuccess] = useState('');
  const [helpError, setHelpError] = useState('');

  if (!isOpen) return null;

  const handleSendHelpTicket = async (e) => {
    e.preventDefault();
    if (!helpDescription.trim()) return;

    setIsSubmittingHelp(true);
    setHelpSuccess('');
    setHelpError('');

    const payload = {
      glitch_category: helpCategory,
      page_name: 'Login / Authentication Portal',
      element_point: 'Sign-In Form / Access Barrier',
      description: `[PUBLIC LOGIN SUPPORT TICKET] User ID/Force No: ${fileOrForceNumber || 'UNKNOWN'}. Details: ${helpDescription.trim()}`,
      console_logs: [navigator.userAgent, `Timestamp: ${new Date().toISOString()}`],
      network_errors: ['Authentication / Portal Support']
    };

    try {
      const response = await authFetch('/api/v1/ai/report-crash', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      if (!response.ok) throw new Error('Primary dispatch failed');

      setHelpSuccess('✅ Ticket routed to High Command IT Support and Command Communications inbox.');
      setHelpDescription('');
      setTimeout(() => {
        setHelpSuccess('');
        onClose();
      }, 2800);
    } catch {
      try {
        const baseUrl =
          API_BASE_URL ||
          import.meta.env.VITE_API_URL ||
          'https://kmp-ops-data.onrender.com';

        const fallbackRes = await fetch(`${baseUrl}/api/v1/ai/report-crash`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...payload,
            element_point: 'Sign-In Form / Unauthenticated Fallback'
          })
        });

        if (!fallbackRes.ok) throw new Error(`HTTP ${fallbackRes.status}`);

        setHelpSuccess('✅ Support ticket dispatched successfully.');
        setHelpDescription('');
        setTimeout(() => {
          setHelpSuccess('');
          onClose();
        }, 2500);
      } catch {
        setHelpError('❌ Failed to transmit ticket. Check your internet connection or set mobile Private DNS to dns.google.');
      }
    } finally {
      setIsSubmittingHelp(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[300] flex items-center justify-center p-4 animate-in fade-in">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl max-w-md w-full overflow-hidden border border-slate-300 dark:border-slate-700 flex flex-col max-h-[88vh]">
        
        {/* Header */}
        <div className="bg-slate-900 text-white px-4 py-3 flex justify-between items-center shrink-0 border-b border-slate-800">
          <div className="flex items-center space-x-2">
            <HelpCircle className="w-4 h-4 text-blue-400" />
            <h3 className="font-extrabold uppercase text-xs tracking-wider">
              Help & Technical Support
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="hover:bg-slate-800 p-1 rounded transition cursor-pointer text-slate-300 hover:text-white"
            aria-label="Close Help"
          >
            <X size={16} />
          </button>
        </div>

        {/* Content Body */}
        <div className="p-4 overflow-y-auto space-y-3 text-xs text-slate-700 dark:text-slate-300 leading-relaxed custom-scrollbar bg-slate-50 dark:bg-slate-900/60 flex-1">
          
          {/* Quick Self-Fix Tips */}
          <div className="bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900 rounded-lg p-2.5 text-[10px] space-y-1">
            <div className="font-extrabold text-blue-900 dark:text-blue-300 uppercase flex items-center gap-1">
              <CheckCircle2 size={12} /> Quick Portal Checks
            </div>
            <ul className="list-disc pl-4 space-y-0.5 text-slate-700 dark:text-slate-300">
              <li>Use uppercase Force No. (e.g., <strong>A/XXXX</strong> or <strong>XXXXX</strong>). 3 failed tries trigger a 30s lockout.</li>
              <li><strong>Charge Office (CO-*):</strong> Pick an <strong>AVAILABLE</strong> desk and enter the 6-digit SMS OTP.</li>
              <li><strong>Missing Email:</strong> Check Spam/Junk (system auto-fails over to Gmail if primary email stalls).</li>
              <li><strong>Site Won&apos;t Load on Mobile:</strong> Set Private DNS to <strong>dns.google</strong>.</li>
            </ul>
          </div>

          {/* Interactive Assistant integrated in limited mode */}
          <div className="border border-slate-200 dark:border-slate-700 rounded-lg overflow-hidden bg-white dark:bg-slate-950 p-1.5 shadow-inner">
            <div className="text-[9px] font-extrabold text-slate-400 uppercase px-1.5 py-0.5">
              Interactive Help Assistant
            </div>
            <div className="relative h-44 w-full">
              <SystemAssistant limitedMode={true} />
            </div>
          </div>

          <hr className="border-slate-200 dark:border-slate-800 my-1" />

          {/* Manual Fault / Help Ticket Form */}
          <form onSubmit={handleSendHelpTicket} className="space-y-2">
            <h4 className="font-extrabold text-slate-800 dark:text-slate-200 uppercase tracking-tight text-[10px] flex items-center gap-1">
              <Wrench size={12} className="text-amber-500" /> Manual Fault Ticket
            </h4>

            {helpSuccess && (
              <div className="p-2 bg-emerald-50 dark:bg-emerald-950/50 border border-emerald-200 dark:border-emerald-800 text-emerald-800 dark:text-emerald-300 rounded-lg font-bold text-[10px]">
                {helpSuccess}
              </div>
            )}

            {helpError && (
              <div className="p-2 bg-red-50 dark:bg-red-950/50 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 rounded-lg font-bold text-[10px]">
                {helpError}
              </div>
            )}

            <div>
              <label className="block font-bold text-slate-700 dark:text-slate-300 uppercase mb-0.5 text-[10px]">
                Category
              </label>
              <select
                value={helpCategory}
                onChange={(e) => setHelpCategory(e.target.value)}
                className="w-full p-1.5 bg-white dark:bg-slate-950 border border-slate-300 dark:border-slate-700 rounded-md font-bold text-slate-900 dark:text-slate-100 text-[11px] outline-none focus:border-blue-600"
              >
                <option value="LOGIN_AUTH_FAILURE">Login / Authentication or 30s Lockout</option>
                <option value="CHARGE_OFFICE_DESK_OTP">Charge Office Desk Lock / SMS OTP Issue</option>
                <option value="EMAIL_RESET_DELAY">Missing Onboarding / Password Reset Email</option>
                <option value="ACCOUNT_UNAPPROVED">Account Pending Approval / Unrecognized</option>
                <option value="RENDER_SERVER_SLEEP">Server Unresponsive / Cold Start / DNS Issue</option>
                <option value="WHITE_SCREEN_ERROR">Page Glitch / Isolated Module Error</option>
              </select>
            </div>

            <div>
              <label className="block font-bold text-slate-700 dark:text-slate-300 uppercase mb-0.5 text-[10px]">
                Description *
              </label>
              <textarea
                rows={2}
                required
                value={helpDescription}
                onChange={(e) => setHelpDescription(e.target.value)}
                placeholder="Describe the issue, station, or error message..."
                className="w-full p-1.5 bg-white dark:bg-slate-950 border border-slate-300 dark:border-slate-700 rounded-md text-[11px] text-slate-900 dark:text-slate-100 outline-none focus:border-blue-600"
              />
            </div>

            <div className="flex justify-end gap-1.5 pt-1">
              <button
                type="button"
                onClick={onClose}
                className="px-3 py-1.5 bg-slate-200 hover:bg-slate-300 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-200 rounded-lg font-bold text-[11px] transition cursor-pointer"
              >
                Close
              </button>
              <button
                type="submit"
                disabled={isSubmittingHelp}
                className="px-3.5 py-1.5 bg-blue-700 hover:bg-blue-800 text-white rounded-lg font-extrabold text-[11px] flex items-center gap-1 transition cursor-pointer shadow disabled:opacity-50"
              >
                {isSubmittingHelp ? 'Sending...' : <><Send size={11} /> Send</>}
              </button>
            </div>
          </form>
        </div>

      </div>
    </div>
  );
}
