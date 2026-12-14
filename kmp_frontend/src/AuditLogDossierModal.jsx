// src/components/AuditLogDossierModal.jsx
import React, { useState } from 'react';
import { X, Shield, Clock, Copy, Check, FileText, User, Activity } from 'lucide-react';

export const parsePipeSegments = (details) => {
  const raw = String(details || '').trim();
  if (!raw) return [];
  const parts = raw.split('|').map((p) => p.trim()).filter(Boolean);
  return parts.map((part, idx) => {
    const colonIdx = part.indexOf(':');
    if (colonIdx > 0 && idx > 0) {
      return {
        label: part.slice(0, colonIdx).trim(),
        value: part.slice(colonIdx + 1).trim() || '—',
      };
    }
    return {
      label: idx === 0 ? 'Event Summary' : `Detail ${idx}`,
      value: part,
    };
  });
};

const AuditLogDossierModal = ({ log, onClose }) => {
  const [copied, setCopied] = useState(false);

  if (!log) return null;

  const actorFnum = log.user_fnum || log.fnum || 'SYSTEM';
  const actorName = log.user_name || '';
  const eventType = (log.event_type || log.action || 'EVENT').toUpperCase();
  const moduleName = log.module || 'SYSTEM_AUDIT';
  const timestamp = log.created_at || log.timestamp || 'N/A';
  const rawDetails = log.details || log.changes_summary || log.message || 'No additional details recorded.';
  const segments = Array.isArray(log.parsed_segments) && log.parsed_segments.length > 0
    ? log.parsed_segments
    : parsePipeSegments(rawDetails);

  const handleCopy = () => {
    const formatted = [
      `KMP AUDIT LOG DOSSIER`,
      `Timestamp: ${timestamp}`,
      `Actor: ${actorFnum}${actorName ? ` - ${actorName}` : ''}`,
      `Event Type: ${eventType} (${moduleName})`,
      ...segments.map((s) => `${s.label}: ${s.value}`),
      `Raw Trace: ${rawDetails}`,
    ].join('\n');
    navigator.clipboard?.writeText(formatted).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  return (
    <div
      className="fixed inset-0 bg-black/80 backdrop-blur-xs z-[99999] flex items-center justify-center p-4 animate-in fade-in"
      onClick={onClose}
    >
      <div
        className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-2xl overflow-hidden shadow-2xl text-white flex flex-col max-h-[88vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="bg-slate-950 px-6 py-4 flex justify-between items-center border-b border-slate-800 shrink-0">
          <h3 className="font-extrabold text-xs sm:text-sm uppercase tracking-wider flex items-center gap-2 text-blue-400">
            <FileText size={16} /> Forensic Audit Log Dossier
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer">
            <X size={18} />
          </button>
        </div>

        <div className="p-6 space-y-4 overflow-y-auto custom-scrollbar text-xs">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 bg-slate-950/80 p-4 rounded-xl border border-slate-800">
            <div>
              <span className="text-[10px] uppercase font-bold text-slate-400 flex items-center gap-1">
                <User size={11} className="text-blue-400" /> Actor Account
              </span>
              <span className="font-mono font-extrabold text-blue-300 block mt-0.5 break-all">
                {actorFnum} {actorName ? `— ${actorName}` : ''}
              </span>
            </div>
            <div>
              <span className="text-[10px] uppercase font-bold text-slate-400 flex items-center gap-1">
                <Clock size={11} className="text-amber-400" /> Timestamp (EAT)
              </span>
              <span className="font-mono font-bold text-slate-200 block mt-0.5">{timestamp}</span>
            </div>
            <div>
              <span className="text-[10px] uppercase font-bold text-slate-400 flex items-center gap-1">
                <Activity size={11} className="text-emerald-400" /> Event Type
              </span>
              <span className="inline-block mt-1 px-2.5 py-0.5 rounded-full bg-blue-900/50 border border-blue-700 text-blue-200 font-extrabold text-[10px]">
                {eventType}
              </span>
            </div>
            <div>
              <span className="text-[10px] uppercase font-bold text-slate-400 flex items-center gap-1">
                <Shield size={11} className="text-indigo-400" /> Module / Scope
              </span>
              <span className="font-bold text-slate-200 block mt-0.5">
                {moduleName}
                {log.station || log.region ? ` (${log.station || 'HQ'} / ${log.region || 'KMP'})` : ''}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <h4 className="text-[10px] font-black uppercase tracking-wider text-slate-400">
              Structured Breakdown
            </h4>
            <div className="space-y-2">
              {segments.map((seg, idx) => (
                <div
                  key={idx}
                  className="bg-slate-800/70 border border-slate-700/80 rounded-xl p-3 flex flex-col sm:flex-row sm:items-start gap-1 sm:gap-3"
                >
                  <span className="text-[10px] uppercase font-extrabold text-amber-400 sm:w-36 shrink-0">
                    {seg.label}
                  </span>
                  <span className="text-xs text-slate-100 font-medium break-words flex-1 leading-relaxed">
                    {seg.value}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
            <span className="text-[10px] uppercase font-bold text-slate-400 block mb-1.5">
              Raw Log Entry
            </span>
            <p className="font-mono text-[11px] text-slate-300 break-words whitespace-pre-wrap leading-relaxed">
              {rawDetails}
            </p>
          </div>
        </div>

        <div className="bg-slate-950 px-6 py-3.5 border-t border-slate-800 flex justify-between items-center shrink-0">
          <button
            type="button"
            onClick={handleCopy}
            className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-bold text-xs flex items-center gap-1.5 cursor-pointer transition"
          >
            {copied ? <Check size={14} /> : <Copy size={14} />}
            {copied ? 'Copied Dossier' : 'Copy Formatted Dossier'}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl font-bold text-xs cursor-pointer transition"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
};

export default AuditLogDossierModal;
