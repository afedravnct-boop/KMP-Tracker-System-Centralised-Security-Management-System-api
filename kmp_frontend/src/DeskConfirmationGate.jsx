// src/DeskConfirmationGate.jsx
import React, { useState, useEffect } from 'react';
import {
  Shield,
  Lock,
  Unlock,
  Smartphone,
  Mail,
  CheckCircle,
  AlertTriangle,
  RefreshCw,
  LogOut,
  Clock,
  Send,
  UserCheck,
  UserX,
  KeyRound
} from 'lucide-react';
import { authFetch } from './api';

const formatCountdown = (totalSeconds) => {
  const safe = Math.max(0, Number(totalSeconds) || 0);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

const DeskConfirmationGate = ({ currentUser, onVerified, onLogout }) => {
  const initialCo = currentUser?.charge_office || {};
  const [board, setBoard] = useState(initialCo.desks_board || []);
  const [selectedDesk, setSelectedDesk] = useState(initialCo.desk_number || 1);
  const [otpEmail, setOtpEmail] = useState(
    initialCo.duty_officer?.email ||
      initialCo.desk_officer?.email ||
      currentUser?.email ||
      ''
  );
  const [smsInfo, setSmsInfo] = useState(initialCo.sms_dispatch || null);
  const [otpSecondsLeft, setOtpSecondsLeft] = useState(
    Number(initialCo.otp_expires_in_seconds || 0)
  );
  const [resendCooldown, setResendCooldown] = useState(0);
  const [codeInput, setCodeInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);
  const [infoMsg, setInfoMsg] = useState(null);

  // Regain Access OTP state (for locked desks inside their running 12h shift)
  const [regainDesk, setRegainDesk] = useState(null); // locked desk object from board
  const [regainIdentityChoice, setRegainIdentityChoice] = useState(null); // 'SELF' | 'OTHER' | null
  const [regainOtpSent, setRegainOtpSent] = useState(false);

  const refreshBoard = async () => {
    setLoading(true);
    try {
      const res = await authFetch('/api/v1/charge-office/desks/status');
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data.desks_board)) setBoard(data.desks_board);
        if (data.active_session?.is_desk_verified) {
          onVerified(data.active_session);
          return;
        }
        if (typeof data.active_session?.otp_expires_in_seconds === 'number') {
          setOtpSecondsLeft(data.active_session.otp_expires_in_seconds);
        }
        if (data.active_session?.desk_number) {
          setSelectedDesk(data.active_session.desk_number);
        }
        const sessionEmail =
          data.active_session?.duty_officer?.email ||
          data.active_session?.desk_officer?.email;
        if (sessionEmail && !otpEmail.trim()) {
          setOtpEmail(sessionEmail);
        }
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshBoard();
  }, []);

  useEffect(() => {
    if (otpSecondsLeft <= 0) return;
    const timer = setInterval(() => {
      setOtpSecondsLeft((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [otpSecondsLeft > 0]);

  useEffect(() => {
    if (resendCooldown <= 0) return;
    const timer = setInterval(() => {
      setResendCooldown((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [resendCooldown > 0]);

  const requestDeskCode = async (deskNumber, forceResend = false) => {
    setErrorMsg(null);
    setInfoMsg(null);
    setSelectedDesk(deskNumber);
    if (forceResend) {
      setResending(true);
    } else {
      setLoading(true);
    }

    const cleanEmail = otpEmail.trim();

    try {
      const res = await authFetch('/api/v1/charge-office/desks/select-and-send-code', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          desk_number: Number(deskNumber),
          force_resend: Boolean(forceResend),
          officer_email: cleanEmail || null,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Unable to dispatch verification code.');
      }

      if (data.status === 'already_verified' && data.active_session) {
        onVerified(data.active_session);
        return;
      }

      if (Array.isArray(data.desks_board)) setBoard(data.desks_board);
      if (data.sms_dispatch) setSmsInfo(data.sms_dispatch);

      const remaining =
        typeof data.otp_expires_in_seconds === 'number'
          ? data.otp_expires_in_seconds
          : Number(data.active_session?.otp_expires_in_seconds || 0);
      setOtpSecondsLeft(remaining);

      if (data.sms_dispatch?.reused) {
        setInfoMsg(
          `An active verification code for DESK ${deskNumber} is still valid. Enter it below or click Resend Code.`
        );
      } else {
        setResendCooldown(60);
        setInfoMsg(`Fresh verification code dispatched for DESK ${deskNumber}.`);
      }

      setCodeInput('');
    } catch (err) {
      setErrorMsg(err.message);
      await refreshBoard();
    } finally {
      setLoading(false);
      setResending(false);
    }
  };

  const requestRegainCode = async (deskObj, forceResend = false) => {
    if (!deskObj) return;
    setErrorMsg(null);
    setInfoMsg(null);
    if (forceResend) {
      setResending(true);
    } else {
      setLoading(true);
    }

    const activeOfficerFnum =
      deskObj.desk_officer?.fnum || deskObj.officer_fnum || '';

    try {
      const res = await authFetch('/api/v1/charge-office/desks/request-regain-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          desk_number: Number(deskObj.desk_number),
          officer_fnum: activeOfficerFnum,
          officer_email: otpEmail.trim() || null,
          force_resend: Boolean(forceResend),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Unable to dispatch Regain Access OTP.');
      }

      if (data.sms_dispatch) setSmsInfo(data.sms_dispatch);
      const remaining =
        typeof data.otp_expires_in_seconds === 'number'
          ? data.otp_expires_in_seconds
          : 300;
      setOtpSecondsLeft(remaining);
      setRegainOtpSent(true);
      setResendCooldown(60);
      setCodeInput('');
      setInfoMsg(
        `Regain Access OTP dispatched to ${deskObj.desk_officer?.rank || ''} ${deskObj.desk_officer?.name || 'Active Officer'} for DESK ${deskObj.desk_number}.`
      );
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setLoading(false);
      setResending(false);
    }
  };

  const handleToggleDesk = async (deskObj) => {
    setErrorMsg(null);
    setInfoMsg(null);

    if (deskObj.is_locked) {
      // Enter Regain Access flow for this locked 12-hour desk
      setRegainDesk(deskObj);
      setSelectedDesk(deskObj.desk_number);
      setRegainIdentityChoice(null);
      setRegainOtpSent(false);
      setCodeInput('');
      setOtpSecondsLeft(0);
      if (deskObj.desk_officer?.email) {
        setOtpEmail(deskObj.desk_officer.email);
      }
      return;
    }

    if (!deskObj.can_toggle) return;
    setRegainDesk(null);
    setRegainIdentityChoice(null);
    setRegainOtpSent(false);
    await requestDeskCode(deskObj.desk_number, false);
  };

  const handleResendCode = async () => {
    if (resendCooldown > 0 || resending || loading) return;
    if (regainDesk && regainIdentityChoice === 'SELF') {
      await requestRegainCode(regainDesk, true);
      return;
    }
    await requestDeskCode(selectedDesk, true);
  };

  const handleVerifySubmit = async (e) => {
    e.preventDefault();
    if (!codeInput.trim()) return;
    setVerifying(true);
    setErrorMsg(null);

    const isRegainMode = Boolean(regainDesk && regainIdentityChoice === 'SELF');
    const endpoint = isRegainMode
      ? '/api/v1/charge-office/desks/verify-regain-otp'
      : '/api/v1/charge-office/desks/verify-code';

    const payload = isRegainMode
      ? {
          desk_number: Number(regainDesk.desk_number),
          officer_fnum: regainDesk.desk_officer?.fnum || regainDesk.officer_fnum || '',
          code: codeInput.trim(),
        }
      : {
          desk_number: Number(selectedDesk),
          code: codeInput.trim(),
        };

    try {
      const res = await authFetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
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

  const otpRecipient = regainDesk
    ? (regainDesk.desk_officer || {})
    : (initialCo.duty_officer?.name || initialCo.duty_officer?.email || initialCo.duty_officer?.phone
        ? initialCo.duty_officer
        : (initialCo.desk_officer || {}));

  const hasDispatchedCode =
    Boolean(smsInfo?.sent) &&
    smsInfo?.mode !== 'AWAITING_DESK_SELECTION' &&
    otpSecondsLeft > 0;
  const deliveryChannels = Array.isArray(smsInfo?.channels) ? smsInfo.channels : [];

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
              {currentUser?.station} ({currentUser?.region}) • Account:{' '}
              <span className="font-mono font-bold text-amber-300">{currentUser?.fnum}</span>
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

          {infoMsg && !errorMsg && (
            <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-bold flex items-center gap-2">
              <CheckCircle size={16} className="shrink-0" />
              <span>{infoMsg}</span>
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
              {(board.length > 0
                ? board
                : [1, 2, 3, 4, 5].map((n) => ({
                    desk_number: n,
                    desk_label: `DESK ${n}`,
                    is_locked: false,
                    can_toggle: true,
                  }))
              ).map((d) => {
                const isSelected = Number(selectedDesk) === Number(d.desk_number);
                const isRegainSelected = regainDesk && Number(regainDesk.desk_number) === Number(d.desk_number);
                return (
                  <button
                    key={d.desk_number}
                    type="button"
                    disabled={(!d.is_locked && !d.can_toggle) || loading}
                    onClick={() => handleToggleDesk(d)}
                    className={`p-3 rounded-xl border text-left transition flex flex-col justify-between min-h-[96px] cursor-pointer ${
                      d.is_locked
                        ? isRegainSelected
                          ? 'bg-red-100 border-red-600 text-red-950 ring-2 ring-red-400 shadow-md'
                          : 'bg-red-50 hover:bg-red-100 border-red-300 text-red-900'
                        : isSelected && !regainDesk
                          ? 'bg-amber-500 text-slate-950 border-amber-600 ring-2 ring-amber-400 shadow-md'
                          : 'bg-slate-50 hover:bg-blue-50 border-slate-300 text-slate-800'
                    }`}
                  >
                    <div className="flex items-center justify-between w-full">
                      <span className="font-black text-xs">{d.desk_label}</span>
                      {d.is_locked ? <Lock size={14} className="text-red-600" /> : <Unlock size={14} />}
                    </div>

                    {d.is_locked ? (
                      <div className="mt-2">
                        <span className="inline-block text-[9px] font-black uppercase bg-red-600 text-white px-1.5 py-0.5 rounded">
                          Locked • Regain
                        </span>
                        <p className="text-[10px] font-bold mt-1 leading-tight truncate">
                          {d.desk_officer?.rank} {d.desk_officer?.name}
                        </p>
                      </div>
                    ) : (
                      <div className="mt-2">
                        <span
                          className={`inline-block text-[9px] font-black uppercase px-1.5 py-0.5 rounded ${
                            isSelected && !regainDesk ? 'bg-slate-900 text-amber-300' : 'bg-emerald-100 text-emerald-800'
                          }`}
                        >
                          {isSelected && !regainDesk ? 'Selected' : 'Available'}
                        </span>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* REGAIN ACCESS IDENTITY PROMPT (SHOWN WHEN A LOCKED 12H DESK IS CLICKED) */}
          {regainDesk && (
            <div className="bg-amber-50 border border-amber-300 rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-black uppercase text-amber-950">
                  <KeyRound size={16} className="text-amber-700" />
                  <span>Who Is Regaining Access to DESK {regainDesk.desk_number}?</span>
                </div>
                <span className="text-[10px] font-black uppercase bg-red-600 text-white px-2 py-0.5 rounded">
                  12h Shift Active
                </span>
              </div>

              <p className="text-xs text-amber-900 leading-relaxed">
                <span className="font-bold">DESK {regainDesk.desk_number}</span> is currently locked to{' '}
                <span className="font-black">
                  {regainDesk.desk_officer?.rank} {regainDesk.desk_officer?.name}
                </span>
                {regainDesk.desk_officer?.fnum ? ` (${regainDesk.desk_officer.fnum})` : ''}. Confirm who is attempting to resume this desk:
              </p>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setRegainIdentityChoice('SELF');
                    setErrorMsg(null);
                    setInfoMsg(null);
                  }}
                  className={`p-3 rounded-xl border text-left text-xs font-bold flex items-center gap-2 cursor-pointer transition ${
                    regainIdentityChoice === 'SELF'
                      ? 'bg-emerald-700 text-white border-emerald-800 shadow'
                      : 'bg-white hover:bg-emerald-50 text-slate-800 border-amber-300'
                  }`}
                >
                  <UserCheck size={16} className="shrink-0" />
                  <span>
                    I am {regainDesk.desk_officer?.rank} {regainDesk.desk_officer?.name || 'the active desk officer'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setRegainIdentityChoice('OTHER');
                    setRegainOtpSent(false);
                    setErrorMsg(null);
                    setInfoMsg(null);
                  }}
                  className={`p-3 rounded-xl border text-left text-xs font-bold flex items-center gap-2 cursor-pointer transition ${
                    regainIdentityChoice === 'OTHER'
                      ? 'bg-red-700 text-white border-red-800 shadow'
                      : 'bg-white hover:bg-red-50 text-slate-800 border-amber-300'
                  }`}
                >
                  <UserX size={16} className="shrink-0" />
                  <span>Someone else</span>
                </button>
              </div>

              {regainIdentityChoice === 'OTHER' && (
                <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-800 text-xs font-semibold">
                  DESK {regainDesk.desk_number} is locked to{' '}
                  <span className="font-black">
                    {regainDesk.desk_officer?.rank} {regainDesk.desk_officer?.name}
                  </span>{' '}
                  for the active 12-hour shift. Please select an available desk above, or wait for the current officer to complete handover / shift expiry.
                </div>
              )}

              {regainIdentityChoice === 'SELF' && !regainOtpSent && (
                <div className="pt-1 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-2">
                  <span className="text-[11px] font-semibold text-amber-900">
                    A 6-digit Regain Access OTP will be sent to your registered Email / Phone without resetting your 12-hour timer.
                  </span>
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => requestRegainCode(regainDesk, false)}
                    className="px-4 py-2 rounded-xl bg-emerald-700 hover:bg-emerald-800 disabled:bg-slate-400 text-white text-xs font-extrabold uppercase tracking-wider flex items-center justify-center gap-1.5 cursor-pointer shrink-0 shadow"
                  >
                    <Send size={13} />
                    {loading ? 'Sending OTP...' : 'Send Regain OTP'}
                  </button>
                </div>
              )}
            </div>
          )}

          {/* GATEWAY 2: OUT-OF-BAND OTP VERIFICATION (STANDARD DESK OR REGAIN ACCESS) */}
          {(!regainDesk || regainIdentityChoice === 'SELF') && (
            <form onSubmit={handleVerifySubmit} className="bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-black uppercase text-slate-800">
                  <Mail size={16} className="text-emerald-700" />
                  <span>
                    {regainDesk
                      ? `Gateway 2 — Regain Active DESK ${regainDesk.desk_number} via OTP`
                      : `Gateway 2 — Verify DESK ${selectedDesk} via Duty Officer OTP`}
                  </span>
                </div>

                {otpSecondsLeft > 0 ? (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-blue-100 text-blue-800 text-[11px] font-mono font-black">
                    <Clock size={12} /> Expires in {formatCountdown(otpSecondsLeft)}
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-slate-200 text-slate-700 text-[11px] font-bold">
                    {regainDesk ? 'Click Send Regain OTP Above' : 'Awaiting Desk Toggle'}
                  </span>
                )}
              </div>

              {/* EMAIL SLOT FOR COST-FREE PRIMARY / SMS-FALLBACK OTP */}
              <div className="space-y-1">
                <label
                  htmlFor="desk-otp-email"
                  className="flex items-center gap-1.5 text-[11px] font-bold text-slate-700"
                >
                  <Mail size={13} className="text-emerald-700 shrink-0" />
                  <span>
                    {regainDesk
                      ? 'Active Desk Officer Email Address (Primary OTP & SMS Backup)'
                      : 'Duty Officer Email Address (Primary Cost-Free OTP & SMS Backup)'}
                  </span>
                </label>
                <input
                  id="desk-otp-email"
                  type="email"
                  value={otpEmail}
                  onChange={(e) => setOtpEmail(e.target.value)}
                  placeholder="duty.officer@upf.go.ug or duty.email@example.com"
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-semibold text-slate-900 focus:ring-2 focus:ring-blue-600 outline-none"
                />
                <p className="text-[10px] text-slate-500">
                  Enter or confirm the officer&apos;s email before sending or resending (Email is sent first; SMS is only used as backup).
                </p>
              </div>

              {hasDispatchedCode ? (
                <div className="text-xs text-slate-600 leading-relaxed space-y-1">
                  <p>
                    A 6-digit {regainDesk ? 'regain access' : 'verification'} code was sent to{' '}
                    <span className="font-bold text-slate-900">
                      {otpRecipient.rank} {otpRecipient.name}
                    </span>
                    :
                  </p>
                  <div className="flex flex-wrap items-center gap-3 pt-0.5">
                    {smsInfo?.masked_email && (
                      <span className="inline-flex items-center gap-1 font-mono font-bold text-emerald-700">
                        <Mail size={13} />
                        {smsInfo.masked_email}
                      </span>
                    )}
                    {(smsInfo?.masked_phone || otpRecipient.masked_phone || otpRecipient.phone) && (
                      <span className="inline-flex items-center gap-1 font-mono font-bold text-blue-700">
                        <Smartphone size={13} />
                        {smsInfo?.masked_phone || otpRecipient.masked_phone || otpRecipient.phone}
                      </span>
                    )}
                    {deliveryChannels.length > 0 && (
                      <span className="text-[10px] font-black uppercase bg-slate-200 text-slate-700 px-2 py-0.5 rounded">
                        Via {deliveryChannels.join(' + ')}
                      </span>
                    )}
                  </div>
                </div>
              ) : (
                <p className="text-xs text-slate-600 leading-relaxed">
                  {regainDesk ? (
                    <>
                      Click <span className="font-bold text-slate-900">Send Regain OTP</span> above to dispatch a 6-digit
                      recovery code to{' '}
                      <span className="font-bold text-slate-900">
                        {otpRecipient.rank} {otpRecipient.name}
                      </span>{' '}
                      and resume your running 12-hour shift on <span className="font-bold">DESK {regainDesk.desk_number}</span>.
                    </>
                  ) : (
                    <>
                      Select an available desk in <span className="font-bold text-slate-900">Gateway 1</span> above to send a
                      6-digit verification code to{' '}
                      <span className="font-bold text-slate-900">
                        {otpRecipient.rank} {otpRecipient.name}
                      </span>{' '}
                      (
                      <span className="font-mono font-bold text-emerald-700">
                        {otpEmail.trim() || smsInfo?.masked_email || smsInfo?.masked_phone || otpRecipient.masked_phone || otpRecipient.phone}
                      </span>
                      ). Once verified, <span className="font-bold">DESK {selectedDesk}</span> locks exclusively to you until shift expiry (12h) or handover.
                    </>
                  )}
                </p>
              )}

              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  inputMode="numeric"
                  maxLength={6}
                  required
                  value={codeInput}
                  onChange={(e) => setCodeInput(e.target.value.replace(/\D/g, ''))}
                  placeholder="Enter 6-digit OTP code"
                  className="flex-1 p-3 rounded-xl border border-slate-300 bg-white text-center font-mono text-base font-black tracking-widest uppercase focus:ring-2 focus:ring-blue-600 outline-none"
                />
                <button
                  type="submit"
                  disabled={verifying || codeInput.length < 6}
                  className={`px-6 py-3 rounded-xl text-white font-extrabold text-xs uppercase tracking-wider flex items-center justify-center gap-2 cursor-pointer shadow disabled:bg-slate-400 ${
                    regainDesk
                      ? 'bg-emerald-700 hover:bg-emerald-800'
                      : 'bg-blue-700 hover:bg-blue-800'
                  }`}
                >
                  <CheckCircle size={16} />
                  {verifying
                    ? 'Verifying...'
                    : regainDesk
                      ? `Verify & Resume DESK ${regainDesk.desk_number}`
                      : `Confirm & Lock DESK ${selectedDesk}`}
                </button>
              </div>

              <div className="flex items-center justify-between pt-1">
                <span className="text-[11px] text-slate-500">
                  Didn&apos;t receive the code via Email or SMS?
                </span>
                <button
                  type="button"
                  disabled={resendCooldown > 0 || resending || loading}
                  onClick={handleResendCode}
                  className="text-xs font-bold text-blue-700 hover:underline disabled:text-slate-400 disabled:no-underline flex items-center gap-1 cursor-pointer"
                >
                  <Send size={12} />
                  {resending
                    ? 'Sending...'
                    : resendCooldown > 0
                      ? `Resend in ${resendCooldown}s`
                      : 'Resend Code'}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};

export default DeskConfirmationGate;
