// src/components/EventsManagement.jsx
import React, { useState, useEffect, useCallback } from 'react';
import { Calendar, MapPin, ShieldCheck, AlertTriangle, CheckCircle, XCircle, Clock, PlusCircle } from 'lucide-react';
import { authFetch } from '../api';

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "FLYING SQUAD", "CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU"]
};

const EVENT_NATURES = [
  "OVERNIGHT PRAYER",
  "OPEN AIR CRUSADE",
  "MUSIC CONCERT/SHOW",
  "POLITICAL ACTIVITY",
  "FOOTBALL MATCH",
  "MUSIC GALLA",
  "SCHOOL ACTIVITY",
  "PROCESSION",
  "WEDDING",
  "GRADUATION CEREMONY",
  "CUSTOM"
];

export default function EventsManagement({ currentUser, highlightAuthNo = '' }) {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState(null);
  const [activeRemarksEvent, setActiveRemarksEvent] = useState(null);

  const [activeHighlight, setActiveHighlight] = useState(() => {
    if (highlightAuthNo) return highlightAuthNo;
    try {
      const saved = sessionStorage.getItem('kmp_event_highlight_auth_no') || '';
      if (saved) sessionStorage.removeItem('kmp_event_highlight_auth_no');
      return saved;
    } catch {
      return '';
    }
  });

  useEffect(() => {
    if (highlightAuthNo) setActiveHighlight(highlightAuthNo);
  }, [highlightAuthNo]);

  useEffect(() => {
    const onOpenAssignment = (e) => {
      const authNo = e?.detail?.highlightAuthNo;
      if (authNo) setActiveHighlight(authNo);
    };
    window.addEventListener('kmp:open-event-assignment', onOpenAssignment);
    return () => window.removeEventListener('kmp:open-event-assignment', onOpenAssignment);
  }, []);

  const [form, setForm] = useState({
    clearance_request_no: '',
    nature_of_event: 'OVERNIGHT PRAYER',
    nature_of_event_custom: '',
    planned_date: '',
    agreed_date: '',
    region: 'KMP EAST',
    station: 'JINJA ROAD',
    exact_address: '',
    organiser_name: '',
    organiser_phone: '',
  });

  const [remarksForm, setRemarksForm] = useState({
    commander_status: 'SUCCESSFULLY_DONE',
    incident_details: '',
    improvement_suggestions: '',
    postpone_cancel_reason: '',
  });

  const fetchEvents = useCallback(async () => {
    setLoading(true);
    try {
      const res = await authFetch('/api/v1/events');
      const data = await res.json().catch(() => []);
      if (!res.ok) throw new Error(data.detail || 'Access denied or failed to load events.');
      setEvents(Array.isArray(data) ? data : []);
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchEvents();
  }, [fetchEvents]);

  const handleCreate = async (e) => {
    e.preventDefault();
    setMsg(null);
    try {
      const res = await authFetch('/api/v1/events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(form),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to register event.');
      setMsg({
        type: 'ok',
        text: `Event Authorised! Auth No: ${data.event_auth_no}. Assigned notification dispatched to: ${(data.notified_officers || []).join(', ') || 'AOR Command'}.`,
      });
      setForm({
        ...form,
        clearance_request_no: '',
        nature_of_event_custom: '',
        exact_address: '',
        organiser_name: '',
        organiser_phone: '',
      });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const handleSaveRemarks = async (e) => {
    e.preventDefault();
    if (!activeRemarksEvent) return;
    try {
      const res = await authFetch(`/api/v1/events/${activeRemarksEvent.id}/remarks`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(remarksForm),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to save remarks.');
      setActiveRemarksEvent(null);
      setMsg({ type: 'ok', text: `Remarks saved for ${data.event_auth_no} (${data.commander_status}).` });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  return (
    <div className="p-4 sm:p-6 max-w-[1600px] mx-auto space-y-6 font-[Tahoma] text-slate-900 dark:text-slate-100">
      <div className="bg-slate-900 text-white px-6 py-4 rounded-2xl shadow flex items-center justify-between">
        <div>
          <h1 className="text-lg font-black uppercase tracking-wider flex items-center gap-2">
            <ShieldCheck className="text-amber-400" /> Events Management &amp; Clearance Desk
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">Senior Command Only — Auto-routed AOR Assignments &amp; Non-Guessable Authorisation Codes</p>
        </div>
      </div>

      {msg && (
        <div className={`p-3 rounded-xl text-xs font-bold border ${msg.type === 'error' ? 'bg-red-50 border-red-300 text-red-800' : 'bg-emerald-50 border-emerald-300 text-emerald-800'}`}>
          {msg.text}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <form onSubmit={handleCreate} className="lg:col-span-4 bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3 text-xs">
          <h2 className="font-black uppercase text-slate-800 dark:text-slate-100 border-b pb-2 flex items-center gap-1.5">
            <PlusCircle size={14} className="text-blue-600" /> Log New Event Clearance
          </h2>

          <div>
            <label className="block text-[10px] font-black uppercase mb-1">Clearance Request No *</label>
            <input required value={form.clearance_request_no} onChange={(e) => setForm({ ...form, clearance_request_no: e.target.value.toUpperCase() })} placeholder="e.g. KMP/EVT/REQ/2026/041" className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" />
          </div>

          <div>
            <label className="block text-[10px] font-black uppercase mb-1">Nature of Event *</label>
            <select value={form.nature_of_event} onChange={(e) => setForm({ ...form, nature_of_event: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold">
              {EVENT_NATURES.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
            {form.nature_of_event === 'CUSTOM' && (
              <input required value={form.nature_of_event_custom} onChange={(e) => setForm({ ...form, nature_of_event_custom: e.target.value.toUpperCase() })} placeholder="Specify custom event nature..." className="mt-2 w-full p-2 rounded border border-amber-400 bg-amber-50 dark:bg-slate-950 font-bold" />
            )}
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Planned Date *</label>
              <input required type="date" value={form.planned_date} onChange={(e) => setForm({ ...form, planned_date: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" />
            </div>
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Agreed Date</label>
              <input type="date" value={form.agreed_date} onChange={(e) => setForm({ ...form, agreed_date: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Region *</label>
              <select value={form.region} onChange={(e) => { const r = e.target.value; setForm({ ...form, region: r, station: (REGIONAL_HIERARCHY[r] || [])[0] || '' }); }} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold">
                {Object.keys(REGIONAL_HIERARCHY).map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">AOR Division / DPC *</label>
              <select value={form.station} onChange={(e) => setForm({ ...form, station: e.target.value })} className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold">
                {(REGIONAL_HIERARCHY[form.region] || []).map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-[10px] font-black uppercase mb-1 flex items-center gap-1"><MapPin size={12} /> Exact Address / Venue *</label>
            <input required value={form.exact_address} onChange={(e) => setForm({ ...form, exact_address: e.target.value })} placeholder="e.g. Lugogo Cricket Oval" className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-bold" />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Organiser Name</label>
              <input value={form.organiser_name} onChange={(e) => setForm({ ...form, organiser_name: e.target.value.toUpperCase() })} placeholder="Optional" className="w-full p-2 rounded border bg-white dark:bg-slate-950" />
            </div>
            <div>
              <label className="block text-[10px] font-black uppercase mb-1">Organiser Phone</label>
              <input value={form.organiser_phone} onChange={(e) => setForm({ ...form, organiser_phone: e.target.value })} placeholder="07XXXXXXXX" className="w-full p-2 rounded border bg-white dark:bg-slate-950" />
            </div>
          </div>

          <button type="submit" className="w-full py-2.5 bg-blue-700 hover:bg-blue-800 text-white font-black rounded-lg uppercase cursor-pointer">
            Generate Auth No &amp; Notify AOR
          </button>
        </form>

        <div className="lg:col-span-8 space-y-3">
          {loading ? (
            <div className="p-8 text-center text-slate-400 font-bold">Loading events...</div>
          ) : events.length === 0 ? (
            <div className="p-8 text-center text-slate-400 font-bold bg-white dark:bg-slate-900 rounded-xl border">No events recorded yet.</div>
          ) : (
            events.map((ev) => {
              const isPending = ev.commander_status === 'PENDING_COMMANDER_REMARKS';
const isHighlighted = activeHighlight && ev.event_auth_no === activeHighlight;
              return (
                <div
                  key={ev.id}
                  className={`p-4 rounded-xl border transition-all text-xs bg-white dark:bg-slate-900 ${
                    isHighlighted ? 'ring-2 ring-amber-400 border-amber-500 shadow-lg' : isPending ? 'border-amber-400/80' : 'border-slate-200 dark:border-slate-800'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
                    <div>
                      <span className="font-mono font-black text-blue-700 dark:text-blue-400 mr-2">S/N #{ev.sn}</span>
                      <span className="font-mono font-black text-emerald-700 dark:text-emerald-400">{ev.event_auth_no}</span>
                    </div>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase ${
                      isPending ? 'bg-amber-100 text-amber-800 animate-pulse' :
                      ev.commander_status === 'SUCCESSFULLY_DONE' ? 'bg-emerald-100 text-emerald-800' :
                      ev.commander_status === 'CONDUCTED_WITH_INCIDENTS' ? 'bg-orange-100 text-orange-800' :
                      'bg-red-100 text-red-800'
                    }`}>
                      {ev.commander_status.replace(/_/g, ' ')}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-2.5 text-[11px]">
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Request No</span><strong>{ev.clearance_request_no}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Nature</span><strong>{ev.nature_of_event_custom || ev.nature_of_event}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Planned / Agreed</span><strong>{ev.planned_date} / {ev.agreed_date || '—'}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">AOR &amp; Venue</span><strong>{ev.region} — {ev.station} ({ev.exact_address})</strong></div>
                  </div>

                  <div className="mt-3 pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-between items-center">
                    <span className="text-[10px] text-slate-400 font-mono"><Clock size={11} className="inline mr-1" />{ev.date_created} {ev.time_created}</span>
                    <button
                      type="button"
                      onClick={() => {
                        setActiveRemarksEvent(ev);
                        setRemarksForm({
                          commander_status: ev.commander_status === 'PENDING_COMMANDER_REMARKS' ? 'SUCCESSFULLY_DONE' : ev.commander_status,
                          incident_details: ev.incident_details || '',
                          improvement_suggestions: ev.improvement_suggestions || '',
                          postpone_cancel_reason: ev.postpone_cancel_reason || '',
                        });
                      }}
                      className={`px-3 py-1.5 rounded-lg text-[10px] font-black uppercase cursor-pointer ${
                        isPending ? 'bg-amber-500 hover:bg-amber-600 text-slate-950' : 'bg-slate-800 hover:bg-slate-700 text-white'
                      }`}
                    >
                      {isPending ? '⚠ Submit AOR Remarks' : 'Update Remarks'}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {activeRemarksEvent && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleSaveRemarks} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-lg p-6 space-y-4 text-xs">
            <h3 className="text-sm font-black uppercase text-amber-400">
              AOR Commander Remarks — {activeRemarksEvent.event_auth_no}
            </h3>

            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-400 mb-1">Outcome Status *</label>
              <select value={remarksForm.commander_status} onChange={(e) => setRemarksForm({ ...remarksForm, commander_status: e.target.value })} className="w-full p-2.5 rounded-lg bg-slate-950 border border-slate-700 font-bold">
                <option value="SUCCESSFULLY_DONE">Successfully Done</option>
                <option value="CONDUCTED_WITH_INCIDENTS">Conducted with Incident(s)</option>
                <option value="POSTPONED">Postponed</option>
                <option value="CANCELLED">Cancelled</option>
              </select>
            </div>

            {remarksForm.commander_status === 'CONDUCTED_WITH_INCIDENTS' && (
              <>
                <div>
                  <label className="block text-[10px] font-bold uppercase text-orange-300 mb-1">Mention Incident(s) *</label>
                  <textarea required rows={3} value={remarksForm.incident_details} onChange={(e) => setRemarksForm({ ...remarksForm, incident_details: e.target.value })} className="w-full p-2 rounded-lg bg-slate-950 border border-slate-700" placeholder="Describe incident(s) observed during the event..." />
                </div>
                <div>
                  <label className="block text-[10px] font-bold uppercase text-blue-300 mb-1">Suggestions / Recommendations for Next Event</label>
                  <textarea rows={3} value={remarksForm.improvement_suggestions} onChange={(e) => setRemarksForm({ ...remarksForm, improvement_suggestions: e.target.value })} className="w-full p-2 rounded-lg bg-slate-950 border border-slate-700" placeholder="Operational improvements for future events..." />
                </div>
              </>
            )}

            {(remarksForm.commander_status === 'POSTPONED' || remarksForm.commander_status === 'CANCELLED') && (
              <div>
                <label className="block text-[10px] font-bold uppercase text-red-300 mb-1">Reason for {remarksForm.commander_status} *</label>
                <textarea required rows={3} value={remarksForm.postpone_cancel_reason} onChange={(e) => setRemarksForm({ ...remarksForm, postpone_cancel_reason: e.target.value })} className="w-full p-2 rounded-lg bg-slate-950 border border-red-500/60" placeholder="Mandatory official reason..." />
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setActiveRemarksEvent(null)} className="px-4 py-2 bg-slate-800 rounded-xl font-bold cursor-pointer">Cancel</button>
              <button type="submit" className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 rounded-xl font-black uppercase cursor-pointer">Save Remarks</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
