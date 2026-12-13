import React, { useState } from 'react';
import { ArrowUpRight, X, Loader2, Save } from 'lucide-react';
import { authFetch } from '../../api';

const stripHtmlTags = (str) => {
  if (str === null || str === undefined) return '';
  return String(str).replace(/<[^>]*>?/gm, '');
};

const ReferenceEscalator = ({ report, onClose, onEscalationComplete }) => {
  const [refType, setRefType] = useState('CRB:');
  const [refNumber, setRefNumber] = useState('');
  const [reason, setReason] = useState('');
  const [isSaving, setIsSaving] = useState(false);

  const oldRef = stripHtmlTags(report?.sdRef || report?.sd_ref || 'UNKNOWN');

  const handleSave = async (e) => {
    e.preventDefault();

    const cleanRefNumber = refNumber.trim().toUpperCase();
    const finalRef = `${refType} ${cleanRefNumber}`.trim();

    const caseRegex = /^\d{1,4}\/\d{4}$/;
    if (!caseRegex.test(cleanRefNumber)) {
      return alert(
        `Invalid ${refType} format! Must follow the format 001/2026 (Incident Number / Year).`
      );
    }

    setIsSaving(true);
    const now = new Date();

    const payload = {
      new_reference: finalRef,
      reason: reason.trim().toUpperCase(),
      date_recorded: now
        .toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit' })
        .replace(/ /g, ' ')
        .toUpperCase(),
      time_recorded:
        now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') +
        'C',
    };

    try {
      const reportId = report.sn || report.id;
      const res = await authFetch(`/api/v1/reports/${reportId}/upgrade-reference`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.detail || 'Database rejected escalation.');
      }
      alert(`✅ Case successfully escalated to ${finalRef}.`);
      if (onEscalationComplete) onEscalationComplete();
      onClose();
    } catch (err) {
      alert(`Error: ${err.message}`);
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-slate-900/80 z-[99999] flex items-center justify-center p-4">
      <div className="bg-white dark:bg-slate-900 w-full max-w-lg rounded-xl shadow-2xl overflow-hidden border border-blue-400">
        <div className="bg-blue-700 text-white px-5 py-3 flex justify-between items-center shrink-0">
          <h3 className="font-extrabold flex items-center text-xs tracking-wider uppercase">
            <ArrowUpRight size={16} className="mr-2" /> Escalate / Transition Case Reference
          </h3>
          <button onClick={onClose} className="hover:bg-blue-800 p-1 rounded transition">
            <X size={16} />
          </button>
        </div>

        <div className="p-6 bg-slate-50 dark:bg-slate-900 space-y-4">
          <div className="bg-slate-200 dark:bg-slate-800 p-3 rounded text-center">
            <div className="text-[10px] font-bold text-slate-500 uppercase tracking-widest">
              Current Reference
            </div>
            <div className="font-black text-lg text-slate-800 dark:text-slate-200">{oldRef}</div>
          </div>

          <div>
            <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-1">
              New Upgraded Reference Prefix &amp; Number *
            </label>
            <div className="flex shadow-sm rounded w-full">
              <select
                value={refType}
                onChange={(e) => setRefType(e.target.value)}
                className="bg-blue-100 dark:bg-blue-900 border border-blue-300 dark:border-blue-700 text-blue-900 dark:text-blue-200 text-xs rounded-l px-3 py-2 font-bold focus:ring-blue-500 outline-none cursor-pointer"
              >
                <option value="CRB:">CRB:</option>
                <option value="CRR:">CRR:</option>
                <option value="DEF:">DEF:</option>
                <option value="GEF:">GEF:</option>
                <option value="CID:">CID:</option>
              </select>
              <input
                type="text"
                value={refNumber}
                onChange={(e) => setRefNumber(e.target.value)}
                required
                className="flex-1 text-xs border-blue-300 dark:border-blue-700 border-y border-r rounded-r p-2 font-bold text-blue-700 dark:text-blue-400 uppercase outline-none bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100"
                placeholder="e.g. 001/2026"
              />
            </div>
          </div>

          <div>
            <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1 text-xs">
              Reason for Transition / Escalation *
            </label>
            <textarea
              rows="3"
              placeholder="e.g. Investigations revealed malice, upgrading to CRB..."
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              required
              className="w-full p-2 border border-slate-300 dark:border-slate-700 rounded outline-none uppercase font-bold text-xs bg-white dark:bg-slate-950 custom-scrollbar"
            />
          </div>
        </div>

        <div className="bg-slate-100 dark:bg-slate-800 p-3 border-t dark:border-slate-700 flex justify-end space-x-2">
          <button
            onClick={onClose}
            className="px-3 py-1.5 bg-slate-300 hover:bg-slate-400 text-slate-800 rounded font-bold text-xs cursor-pointer"
          >
            Cancel
          </button>
          <button
            onClick={handleSave}
            disabled={isSaving || !refNumber || !reason}
            className="px-4 py-1.5 bg-blue-700 hover:bg-blue-800 disabled:bg-blue-900 text-white rounded font-bold text-xs uppercase shadow cursor-pointer flex items-center"
          >
            {isSaving ? (
              <Loader2 size={14} className="mr-2 animate-spin" />
            ) : (
              <Save size={14} className="mr-2" />
            )}
            Commit Transition
          </button>
        </div>
      </div>
    </div>
  );
};

export default ReferenceEscalator;
