// src/components/CanineOperationsTab.jsx
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Shield, PlusCircle, CheckCircle, Search, Eye, Home, X, ArrowRightCircle } from 'lucide-react';
import { authFetch } from '../api';

const COMMON_INCIDENTS = [
  "THEFT / BURGLARY",
  "ROBBERY",
  "MURDER / HOMICIDE",
  "MISSING PERSON",
  "EXPLOSIVES / BOMB SWEEP",
  "NARCOTICS SEARCH",
  "DETERRENT PATROL",
  "ESCORT / VIP SWEEP",
  "CUSTOM"
];

const OUTCOMES = [
  "DISPATCHED",
  "TRACKED_AND_ARRESTED",
  "NO_TRACE",
  "DETERRENT_PATROL",
  "EXPLOSIVES_CLEAR",
  "CANCELLED"
];

function getCommandScopeLabel(user) {
  const role = String(user?.role || '').toUpperCase();
  const pos = String(user?.position || '').toUpperCase();
  if (role === 'SUPER_ADMIN' || role === 'ASSISTANT_SUPER_ADMIN' || pos.includes('KMP COMMANDER')) {
    return 'GLOBAL COMMAND';
  }
  if (['RPC', 'DEPUTY_RPC', 'D_RPC', 'REGIONAL_ADMIN'].includes(role) || pos.includes('RPC')) {
    return `REGIONAL COMMAND (${user?.region || 'AOR'})`;
  }
  if (role === 'DIVISION_ADMIN' || pos.includes('DPC') || pos.includes('DIVISION COMMANDER')) {
    return `DIVISION COMMAND / DPC (${user?.station || 'AOR'})`;
  }
  if (pos.includes('OC STATION') || role === 'STATION_ADMIN') {
    return `OC STATION (${user?.station || 'STATION'})`;
  }
  return `CHARGE OFFICE DESK (${user?.station || 'STATION'})`;
}

export default function CanineOperationsTab({
  currentUser,
  canCreate = true,
  setCurrentPage,
  chargeOfficeHandoff = null,
  onClearHandoff,
}) {
  const [ops, setOps] = useState([]);
  const [chargeRefs, setChargeRefs] = useState([]);
  const [msg, setMsg] = useState(null);
  const [search, setSearch] = useState('');
  const [bookBackTarget, setBookBackTarget] = useState(null);
  const [bookBackForm, setBookBackForm] = useState({
    book_back_ref: '',
    book_back_time: '',
    deployment_outcome: 'NO_TRACE',
    handler_remarks: '',
  });

  const [activeHandoff, setActiveHandoff] = useState(() => {
    if (chargeOfficeHandoff) return chargeOfficeHandoff;
    try {
      const saved = sessionStorage.getItem('kmp_canine_handoff');
      if (saved) {
        sessionStorage.removeItem('kmp_canine_handoff');
        return JSON.parse(saved);
      }
    } catch {
      // ignore storage errors
    }
    return null;
  });

  const [form, setForm] = useState({
    f_num: '',
    rank: '',
    handler_name: '',
    dog_name: '',
    region: currentUser?.region || 'KMP HEADQUARTERS',
    station: currentUser?.station || '',
    nature_of_incident: 'THEFT / BURGLARY',
    nature_of_incident_custom: '',
    incident_reference: '',
    book_out_ref: '',
    book_back_ref: '',
    book_back_time: '',
    deployment_outcome: 'DISPATCHED',
    handler_remarks: '',
  });

  const scopeBadge = useMemo(() => getCommandScopeLabel(currentUser), [currentUser]);

  const dismissHandoff = useCallback(() => {
    setActiveHandoff(null);
    try {
      sessionStorage.removeItem('kmp_canine_handoff');
    } catch {
      // ignore storage errors
    }
    if (typeof onClearHandoff === 'function') {
      onClearHandoff();
    }
  }, [onClearHandoff]);

  // Sync incoming handoff from App.jsx prop
  useEffect(() => {
    if (chargeOfficeHandoff) {
      setActiveHandoff(chargeOfficeHandoff);
    }
  }, [chargeOfficeHandoff]);

  // Listen for live handoff events dispatched from ChargeOfficeHandover.jsx
  useEffect(() => {
    const onHandoffEvent = (e) => {
      if (e?.detail) {
        setActiveHandoff(e.detail);
      }
    };
    window.addEventListener('kmp:open-canine-handoff', onHandoffEvent);
    return () => window.removeEventListener('kmp:open-canine-handoff', onHandoffEvent);
  }, []);

  // Pre-fill form fields automatically whenever a Charge Office handoff is active
  useEffect(() => {
    if (!activeHandoff) return;
    const action = String(activeHandoff.action || '').trim().toUpperCase();
    const sdRef = String(activeHandoff.sd_ref || '').trim().toUpperCase();
    const timeRec = String(activeHandoff.time_recorded || '').trim();
    const isReturnAction = action === 'BOOK BACK' || action === 'BOOK OFF / OUT OF DUTY';
    const isDispatchOrGeneral = [
      'BOOK OUT',
      'BOOK ON DUTY',
      'GENERAL SD ENTRY',
      'GENERAL ENTRY',
    ].includes(action);

    setForm((prev) => ({
      ...prev,
      region: (activeHandoff.region || prev.region || 'KMP HEADQUARTERS').toUpperCase(),
      station: (activeHandoff.station || prev.station || '').toUpperCase(),
      book_out_ref: isDispatchOrGeneral && sdRef ? sdRef : prev.book_out_ref,
      book_back_ref: isReturnAction && sdRef ? sdRef : prev.book_back_ref,
      book_back_time: isReturnAction && timeRec ? timeRec : prev.book_back_time,
    }));
  }, [activeHandoff]);

  const fetchData = useCallback(async () => {
    try {
      const [opsRes, refsRes] = await Promise.all([
        authFetch('/api/v1/canine'),
        authFetch(`/api/v1/canine/charge-office-refs?station=${encodeURIComponent(currentUser?.station || '')}`),
      ]);
      if (opsRes.ok) setOps(await opsRes.json());
      if (refsRes.ok) setChargeRefs(await refsRes.json());
    } catch (err) {
      console.error(err);
    }
  }, [currentUser?.station]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const lookupRefTime = async (refValue, setter, field) => {
    const clean = (refValue || '').trim().toUpperCase();
    if (clean.length < 3) return;
    const matched = chargeRefs.find((r) => r.ref_no === clean);
    if (matched?.recorded_time) {
      setter((prev) => ({ ...prev, [field]: matched.recorded_time }));
      return;
    }
    try {
      const res = await authFetch(`/api/v1/canine/charge-office-ref-lookup?ref_no=${encodeURIComponent(clean)}`);
      if (!res.ok) return;
      const data = await res.json();
      if (data?.found && data.recorded_time) {
        setter((prev) => ({ ...prev, [field]: data.recorded_time }));
      }
    } catch {
      // non-blocking lookup
    }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setMsg(null);
    try {
      const res = await authFetch('/api/v1/canine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(form),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to save Canine entry.');
      setMsg({ type: 'ok', text: `Canine Deployment #${data.sn} recorded under Charge Office (${data.book_out_ref}).` });
      dismissHandoff();
      setForm({
        ...form,
        f_num: '',
        rank: '',
        handler_name: '',
        dog_name: '',
        nature_of_incident_custom: '',
        incident_reference: '',
        book_out_ref: '',
        book_back_ref: '',
        book_back_time: '',
        handler_remarks: '',
      });
      fetchData();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const handleBookBack = async (e) => {
    e.preventDefault();
    if (!bookBackTarget) return;
    try {
      const res = await authFetch(`/api/v1/canine/${bookBackTarget.id}/book-back`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bookBackForm),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to record Book Back.');
      setBookBackTarget(null);
      dismissHandoff();
      setMsg({ type: 'ok', text: `Book Back recorded (${bookBackForm.book_back_ref}) at ${bookBackForm.book_back_time || 'EAT'}.` });
      fetchData();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const isBookBackHandoff = ['BOOK BACK', 'BOOK OFF / OUT OF DUTY'].includes(
    String(activeHandoff?.action || '').trim().toUpperCase()
  );

  const openBookBackModal = (op) => {
    setBookBackTarget(op);
    setBookBackForm({
      book_back_ref: isBookBackHandoff ? String(activeHandoff.sd_ref || '').toUpperCase() : '',
      book_back_time: isBookBackHandoff ? String(activeHandoff.time_recorded || '') : '',
      deployment_outcome: 'NO_TRACE',
      handler_remarks: op.handler_remarks || '',
    });
  };

  const visibleOps = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return ops;
    return ops.filter((op) =>
      [op.f_num, op.handler_name, op.dog_name, op.station, op.region, op.book_out_ref, op.book_back_ref, op.incident_reference]
        .some((v) => String(v || '').toLowerCase().includes(q))
    );
  }, [ops, search]);

  return (
    <div className="space-y-5 font-[Tahoma] text-slate-900 dark:text-slate-100">
      <div className="bg-slate-900 text-white px-5 py-3.5 rounded-xl flex flex-wrap items-center justify-between gap-2 border border-slate-800">
        <div>
          <h2 className="text-sm font-black uppercase tracking-wider flex items-center gap-2">
            <Shield size={16} className="text-amber-400" /> Canine Operations Module
          </h2>
          <p className="text-[11px] text-slate-400">
            Independent K9 deployment ledger linked to Charge Office BOOK OUT / BOOK BACK SD references
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <span className="px-3 py-1 rounded-full text-[10px] font-black uppercase bg-amber-500/20 text-amber-300 border border-amber-500/40 flex items-center gap-1.5">
            <Eye size={12} /> {scopeBadge}
          </span>
          {typeof setCurrentPage === 'function' && (
            <>
              <button
                type="button"
                onClick={() => setCurrentPage('charge_office_handover')}
                className="px-3 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-300 border border-slate-700 text-[10px] font-black uppercase cursor-pointer"
              >
                Charge Office Door
              </button>
              <button
                type="button"
                onClick={() => setCurrentPage('home')}
                className="px-3 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-[10px] font-black uppercase flex items-center gap-1 cursor-pointer"
              >
                <Home size={12} /> Dashboard
              </button>
            </>
          )}
        </div>
      </div>

      {/* Active Charge Office Handoff Banner */}
      {activeHandoff && (
        <div className="p-3.5 rounded-xl border border-indigo-400 bg-indigo-50 dark:bg-indigo-950/50 text-indigo-950 dark:text-indigo-100 flex flex-wrap items-start justify-between gap-3 text-xs">
          <div className="space-y-1">
            <div className="font-black uppercase flex items-center gap-1.5 text-indigo-700 dark:text-indigo-300">
              <ArrowRightCircle size={14} />
              Charge Office {activeHandoff.action || 'MOVEMENT'} Handoff Active — SD Ref: {activeHandoff.sd_ref}
              {activeHandoff.time_recorded ? ` (${activeHandoff.time_recorded})` : ''}
            </div>
            <p className="text-[11px]">
              {isBookBackHandoff
                ? 'Click "+ Record Book Back" on the returning K9 deployment in the ledger below to auto-fill this Book Back SD Ref and time.'
                : 'Book Out SD Ref, Region, and Station have been pre-filled in the Canine entry form below.'}
            </p>
            {activeHandoff.narrative && (
              <p className="text-[10px] text-slate-600 dark:text-slate-300 italic line-clamp-2">
                SD Note: {activeHandoff.narrative}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={dismissHandoff}
            className="p-1 rounded-lg hover:bg-indigo-200 dark:hover:bg-indigo-900 cursor-pointer"
            title="Dismiss Handoff"
          >
            <X size={15} />
          </button>
        </div>
      )}

      {msg && (
        <div className={`p-3 rounded-xl text-xs font-bold border flex items-center gap-2 ${msg.type === 'error' ? 'bg-red-50 border-red-300 text-red-800' : 'bg-emerald-50 border-emerald-300 text-emerald-800'}`}>
          {msg.type === 'ok' && <CheckCircle size={14} />}
          <span>{msg.text}</span>
        </div>
      )}

      <div className={`grid grid-cols-1 ${canCreate ? 'lg:grid-cols-12' : 'lg:grid-cols-1'} gap-5`}>
        {canCreate && (
          <form onSubmit={handleCreate} className="lg:col-span-4 bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3 text-xs h-fit">
            <h3 className="font-black uppercase border-b pb-2 flex items-center gap-1.5">
              <PlusCircle size={14} className="text-blue-600" /> Canine Deployment Entry
            </h3>

            <div className="grid grid-cols-2 gap-2">
              <div><label className="block text-[10px] font-black uppercase mb-1">F/No *</label><input required value={form.f_num} onChange={(e) => setForm({ ...form, f_num: e.target.value.toUpperCase() })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" /></div>
              <div><label className="block text-[10px] font-black uppercase mb-1">Rank *</label><input required value={form.rank} onChange={(e) => setForm({ ...form, rank: e.target.value.toUpperCase() })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" /></div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div><label className="block text-[10px] font-black uppercase mb-1">Handler Name *</label><input required value={form.handler_name} onChange={(e) => setForm({ ...form, handler_name: e.target.value.toUpperCase() })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" /></div>
              <div><label className="block text-[10px] font-black uppercase mb-1">Dog Name *</label><input required value={form.dog_name} onChange={(e) => setForm({ ...form, dog_name: e.target.value.toUpperCase() })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" /></div>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Nature of Incident *</label>
              <select value={form.nature_of_incident} onChange={(e) => setForm({ ...form, nature_of_incident: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold">
                {COMMON_INCIDENTS.map((i) => <option key={i} value={i}>{i}</option>)}
              </select>
              {form.nature_of_incident === 'CUSTOM' && (
                <input required value={form.nature_of_incident_custom} onChange={(e) => setForm({ ...form, nature_of_incident_custom: e.target.value.toUpperCase() })} placeholder="Specify incident..." className="mt-2 w-full p-2 rounded border border-amber-400 bg-amber-50 dark:bg-slate-950 font-bold" />
              )}
            </div>

            <div><label className="block text-[10px] font-black uppercase mb-1">Incident Reference (SD/CRB)</label><input value={form.incident_reference} onChange={(e) => setForm({ ...form, incident_reference: e.target.value.toUpperCase() })} className="w-full p-2 rounded border bg-white dark:bg-slate-950" /></div>

            <div className="space-y-1.5">
              <label className="block text-[10px] font-black uppercase">Book Out Ref (Charge Office SD) *</label>
              {chargeRefs.length > 0 && (
                <select
                  value=""
                  onChange={(e) => {
                    if (e.target.value) setForm((prev) => ({ ...prev, book_out_ref: e.target.value }));
                  }}
                  className="w-full p-1.5 rounded border border-amber-400/60 bg-slate-950 text-[11px] text-amber-300"
                >
                  <option value="">Select recent Charge Office SD ref...</option>
                  {chargeRefs.map((r) => (
                    <option key={r.ref_no} value={r.ref_no}>{r.ref_no} — {r.recorded_time}</option>
                  ))}
                </select>
              )}
              <input required value={form.book_out_ref} onChange={(e) => setForm({ ...form, book_out_ref: e.target.value.toUpperCase() })} placeholder="e.g. 04/23/12/2026" className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-mono font-bold" />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[10px] font-black uppercase mb-1">Book Back Ref</label>
                <input
                  value={form.book_back_ref}
                  onChange={(e) => setForm({ ...form, book_back_ref: e.target.value.toUpperCase() })}
                  onBlur={(e) => lookupRefTime(e.target.value, setForm, 'book_back_time')}
                  placeholder="Optional now"
                  className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-mono"
                />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase mb-1">Book Back Time</label>
                <input value={form.book_back_time} readOnly placeholder="Auto EAT" className="w-full p-2 rounded border bg-slate-100 dark:bg-slate-900 font-mono text-[10px]" />
              </div>
            </div>

            <div><label className="block text-[10px] font-black uppercase mb-1">Handler Remarks</label><textarea rows={2} value={form.handler_remarks} onChange={(e) => setForm({ ...form, handler_remarks: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950" /></div>

            <button type="submit" className="w-full py-2.5 bg-blue-700 hover:bg-blue-800 text-white font-black rounded-lg uppercase cursor-pointer">
              Save Canine Deployment Entry
            </button>
          </form>
        )}

        <div className={`${canCreate ? 'lg:col-span-8' : 'lg:col-span-1'} bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden`}>
          <div className="p-3 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-2">
            <span className="text-xs font-black uppercase">Scoped Canine Ledger ({visibleOps.length})</span>
            <div className="relative w-60">
              <Search size={13} className="absolute left-2.5 top-2 text-slate-400" />
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search dog, F/No, station, SD..." className="w-full pl-8 pr-2 py-1 text-xs rounded border bg-white dark:bg-slate-950" />
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-[11px]">
              <thead className="bg-slate-900 text-white uppercase font-black">
                <tr>
                  <th className="p-2 text-center">S/N</th>
                  <th className="p-2 text-left">Station / AOR</th>
                  <th className="p-2 text-left">Handler &amp; Dog</th>
                  <th className="p-2 text-left">Incident / Ref</th>
                  <th className="p-2 text-left">Book Out / Back</th>
                  <th className="p-2 text-center">Outcome</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {visibleOps.map((op) => (
                  <tr key={op.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                    <td className="p-2 text-center font-mono font-bold">#{op.sn}</td>
                    <td className="p-2 font-bold">{op.station || '—'}<br /><span className="text-[10px] text-slate-400">{op.region}</span></td>
                    <td className="p-2"><strong>{op.f_num} {op.rank} {op.handler_name}</strong><br /><span className="text-amber-600 font-bold">K9: {op.dog_name}</span></td>
                    <td className="p-2">{op.nature_of_incident_custom || op.nature_of_incident}<br /><span className="font-mono text-[10px] text-slate-400">{op.incident_reference || '—'}</span></td>
                    <td className="p-2 font-mono text-[10px]">
                      OUT: {op.book_out_ref}<br />
                      {op.book_back_ref ? (
                        <span className="text-emerald-600">BACK: {op.book_back_ref} ({op.book_back_time})</span>
                      ) : canCreate ? (
                        <button
                          type="button"
                          onClick={() => openBookBackModal(op)}
                          className={`underline font-bold cursor-pointer ${
                            isBookBackHandoff ? 'text-indigo-600 dark:text-indigo-400 animate-pulse' : 'text-blue-600'
                          }`}
                        >
                          {isBookBackHandoff ? `+ Apply ${activeHandoff.sd_ref} (Book Back)` : '+ Record Book Back'}
                        </button>
                      ) : (
                        <span className="text-amber-500">Pending Book Back</span>
                      )}
                    </td>
                    <td className="p-2 text-center">
                      <span className="px-2 py-0.5 rounded-full text-[9px] font-black bg-slate-200 dark:bg-slate-800">
                        {op.deployment_outcome.replace(/_/g, ' ')}
                      </span>
                    </td>
                  </tr>
                ))}
                {visibleOps.length === 0 && (
                  <tr><td colSpan={6} className="p-6 text-center text-slate-400 font-bold">No Canine records in your command jurisdiction.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {bookBackTarget && canCreate && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleBookBack} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-md p-5 space-y-3 text-xs">
            <h3 className="font-black uppercase text-amber-400">Charge Office Book Back — K9 {bookBackTarget.dog_name} (#{bookBackTarget.sn})</h3>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[10px] font-bold uppercase mb-1">Book Back Ref *</label>
                <input
                  required
                  value={bookBackForm.book_back_ref}
                  onChange={(e) => setBookBackForm({ ...bookBackForm, book_back_ref: e.target.value.toUpperCase() })}
                  onBlur={(e) => lookupRefTime(e.target.value, setBookBackForm, 'book_back_time')}
                  className="w-full p-2 rounded bg-slate-950 border border-slate-700 font-mono font-bold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-bold uppercase mb-1">Auto Timestamp</label>
                <input value={bookBackForm.book_back_time} readOnly placeholder="EAT" className="w-full p-2 rounded bg-slate-800 border border-slate-700 font-mono" />
              </div>
            </div>
            <div><label className="block text-[10px] font-bold uppercase mb-1">Outcome</label><select value={bookBackForm.deployment_outcome} onChange={(e) => setBookBackForm({ ...bookBackForm, deployment_outcome: e.target.value })} className="w-full p-2 rounded bg-slate-950 border border-slate-700 font-bold">{OUTCOMES.map((o) => <option key={o} value={o}>{o.replace(/_/g, ' ')}</option>)}</select></div>
            <div><label className="block text-[10px] font-bold uppercase mb-1">Remarks</label><textarea rows={2} value={bookBackForm.handler_remarks} onChange={(e) => setBookBackForm({ ...bookBackForm, handler_remarks: e.target.value })} className="w-full p-2 rounded bg-slate-950 border border-slate-700" /></div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setBookBackTarget(null)} className="px-4 py-1.5 bg-slate-800 rounded font-bold cursor-pointer">Cancel</button>
              <button type="submit" className="px-4 py-1.5 bg-emerald-600 rounded font-black uppercase cursor-pointer">Confirm Book Back</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
