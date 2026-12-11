// src/DeskConfirmationGate.jsx
import React, { useState, useEffect } from 'react';
import { Shield, Lock, Unlock, Smartphone, CheckCircle, AlertTriangle, RefreshCw, LogOut } from 'lucide-react';
import { authFetch } from './api';

const DeskConfirmationGate = ({ currentUser, onVerified, onLogout }) => {
  const initialCo = currentUser?.charge_office || {};
  const [board, setBoard] = useState(initialCo.desks_board || []);
  const [selectedDesk, setSelectedDesk] = useState(initialCo.desk_number || 1);
  const [smsInfo, setSmsInfo] = useState(initialCo.sms_dispatch || null);
  const [codeInput, setCodeInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const refreshBoard = async () => {
    setLoading(true);
    try {
      const res = await authFetch('/api/v1/charge-office/desks/status');
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data.desks_board)) setBoard(data.desks_board);
        if (data.active_session?.is_desk_verified) {
          onVerified(data.active_session);
        }
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshBoard();
  }, []);

  const handleToggleDesk = async (deskObj) => {
    if (deskObj.is_locked || !deskObj.can_toggle) return;
    setErrorMsg(null);
    setSelectedDesk(deskObj.desk_number);
    setLoading(true);
    try {
      const res = await authFetch('/api/v1/charge-office/desks/select-and-send-code', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ desk_number: deskObj.desk_number }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Unable to toggle desk.');
      }
      if (Array.isArray(data.desks_board)) setBoard(data.desks_board);
      if (data.sms_dispatch) setSmsInfo(data.sms_dispatch);
      setCodeInput('');
    } catch (err) {
      setErrorMsg(err.message);
      await refreshBoard();
    } finally {
      setLoading(false);
    }
  };

  const handleVerifySubmit = async (e) => {
    e.preventDefault();
    if (!codeInput.trim()) return;
    setVerifying(true);
    setErrorMsg(null);
    try {
      const res = await authFetch('/api/v1/charge-office/desks/verify-code', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          desk_number: Number(selectedDesk),
          code: codeInput.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Code verification failed.');
      }
      onVerified(data.active_session);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setVerifying(false);
    }
  };

  const deskOfficer = initialCo.desk_officer || {};

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
      <div className="max-w-2xl w-full bg-white rounded-2xl shadow-2xl border border-slate-300 overflow-hidden">
        <div className="bg-slate-900 text-white p-6 flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <Shield className="text-amber-400" size={22} />
              <h1 className="text-base sm:text-lg font-extrabold uppercase tracking-wider">
                Charge Office Desk Verification Gate
              </h1>
            </div>
            <p className="text-xs text-slate-300 mt-1">
              {currentUser?.station} ({currentUser?.region}) • Account: <span className="font-mono font-bold text-amber-300">{currentUser?.fnum}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={onLogout}
            className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-red-700 text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <LogOut size={14} /> Cancel
          </button>
        </div>

        <div className="p-6 space-y-6">
          {errorMsg && (
            <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-bold flex items-center gap-2">
              <AlertTriangle size={16} className="shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* GATEWAY 1: DESK TERMINAL SELECTION & LOCK BOARD */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-black uppercase tracking-wider text-slate-800">
                Gateway 1 — Toggle Your Assigned Charge Office Desk
              </span>
              <button
                type="button"
                onClick={refreshBoard}
                className="text-xs font-bold text-blue-600 hover:underline flex items-center gap-1 cursor-pointer"
              >
                <RefreshCw size={12} className={loading ? 'animate-spin' : ''} /> Refresh Desks
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-5 gap-2.5">
              {(board.length > 0 ? board : [1, 2, 3, 4, 5].map((n) => ({
                desk_number: n,
                desk_label: `DESK ${n}`,
                is_locked: false,
                can_toggle: true,
              }))).map((d) => {
                const isSelected = Number(selectedDesk) === Number(d.desk_number) && !d.is_locked;
                return (
                  <button
                    key={d.desk_number}
                    type="button"
                    disabled={d.is_locked || !d.can_toggle || loading}
                    onClick={() => handleToggleDesk(d)}
                    className={`p-3 rounded-xl border text-left transition flex flex-col justify-between min-h-[96px] ${
                      d.is_locked
                        ? 'bg-red-50 border-red-300 text-red-900 opacity-75 cursor-not-allowed'
                        : isSelected
                          ? 'bg-amber-500 text-slate-950 border-amber-600 ring-2 ring-amber-400 shadow-md cursor-pointer'
                          : 'bg-slate-50 hover:bg-blue-50 border-slate-300 text-slate-800 cursor-pointer'
                    }`}
                  >
                    <div className="flex items-center justify-between w-full">
                      <span className="font-black text-xs">{d.desk_label}</span>
                      {d.is_locked ? <Lock size={14} className="text-red-600" /> : <Unlock size={14} />}
                    </div>

                    {d.is_locked ? (
                      <div className="mt-2">
                        <span className="inline-block text-[9px] font-black uppercase bg-red-600 text-white px-1.5 py-0.5 rounded">
                          Locked
                        </span>
                        <p className="text-[10px] font-bold mt-1 leading-tight truncate">
                          {d.desk_officer?.rank} {d.desk_officer?.name}
                        </p>
                      </div>
                    ) : (
                      <div className="mt-2">
                        <span className={`inline-block text-[9px] font-black uppercase px-1.5 py-0.5 rounded ${
                          isSelected ? 'bg-slate-900 text-amber-300' : 'bg-emerald-100 text-emerald-800'
                        }`}>
                          {isSelected ? 'Selected' : 'Available'}
                        </span>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* GATEWAY 2: PERSONAL PHONE CODE VERIFICATION */}
          <form onSubmit={handleVerifySubmit} className="bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-3">
            <div className="flex items-center gap-2 text-xs font-black uppercase text-slate-800">
              <Smartphone size={16} className="text-blue-600" />
              <span>Gateway 2 — Enter Personal Phone Verification Code for DESK {selectedDesk}</span>
            </div>

            <p className="text-xs text-slate-600 leading-relaxed">
              A 6-digit confirmation code was dispatched to{' '}
              <span className="font-bold text-slate-900">
                {deskOfficer.rank} {deskOfficer.name}
              </span>{' '}
              at <span className="font-mono font-bold text-blue-700">{smsInfo?.masked_phone || deskOfficer.phone}</span>.
              Once verified, <span className="font-bold">DESK {selectedDesk}</span> will lock exclusively to you until shift expiry (12h) or handover.
            </p>

            {smsInfo?.fallback_code && (
              <div className="p-2.5 rounded-lg bg-amber-100 border border-amber-300 text-amber-950 text-xs font-mono font-bold">
                SMS Gateway Notice (Dev/Fallback Mode): Code is {smsInfo.fallback_code}
              </div>
            )}

            <div className="flex flex-col sm:flex-row gap-2">
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                required
                value={codeInput}
                onChange={(e) => setCodeInput(e.target.value.replace(/\D/g, ''))}
                placeholder="Enter 6-digit SMS code"
                className="flex-1 p-3 rounded-xl border border-slate-300 bg-white text-center font-mono text-base font-black tracking-widest uppercase focus:ring-2 focus:ring-blue-600 outline-none"
              />
              <button
                type="submit"
                disabled={verifying || codeInput.length < 6}
                className="px-6 py-3 rounded-xl bg-blue-700 hover:bg-blue-800 disabled:bg-slate-400 text-white font-extrabold text-xs uppercase tracking-wider flex items-center justify-center gap-2 cursor-pointer shadow"
              >
                <CheckCircle size={16} />
                {verifying ? 'Verifying...' : `Confirm & Lock DESK ${selectedDesk}`}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};

export default DeskConfirmationGate;
