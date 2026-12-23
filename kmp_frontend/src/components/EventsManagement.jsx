// src/components/EventsManagement.jsx
import React, { useState, useEffect, useCallback } from 'react';
import {
  MapPin, ShieldCheck, Clock, PlusCircle, Receipt, Send, CheckCircle2, Filter
} from 'lucide-react';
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

const REQUEST_STATUS_OPTIONS = [
  { value: "PENDING_ACTION", label: "Pending Action" },
  { value: "PENDING_REVIEW", label: "Pending Review" },
  { value: "RECOMMENDED_FOR_REVIEW", label: "Recommended for Review" },
  { value: "DEFERRED", label: "Deferred" },
  { value: "REJECTED", label: "Rejected" },
  { value: "CLEARED", label: "Cleared (Generate Auth No)" },
];

const reqStatusBadgeClass = (st) => {
  switch (String(st || 'PENDING_ACTION').toUpperCase()) {
    case 'CLEARED':
      return 'bg-emerald-100 text-emerald-800 border-emerald-300';
    case 'REJECTED':
      return 'bg-red-100 text-red-800 border-red-300';
    case 'DEFERRED':
      return 'bg-slate-200 text-slate-800 border-slate-300';
    case 'RECOMMENDED_FOR_REVIEW':
      return 'bg-purple-100 text-purple-800 border-purple-300';
    case 'PENDING_REVIEW':
      return 'bg-blue-100 text-blue-800 border-blue-300';
    default:
      return 'bg-amber-100 text-amber-800 border-amber-300';
  }
};

const getExistingCascadeRemark = (ev, actionType) => {
  if (!ev) return '';
  if (actionType === 'KMP_COMMANDER_REMARKS') return ev.kmp_commander_remarks || '';
  if (actionType === 'RPC_REMARKS') return ev.rpc_remarks || '';
  if (actionType === 'DPC_ACKNOWLEDGED') return ev.dpc_acknowledgment || '';
  return '';
};

export default function EventsManagement({ currentUser, highlightAuthNo = '' }) {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState(null);
  const [statusFilter, setStatusFilter] = useState('ALL');

  const [capabilities, setCapabilities] = useState({
    tier: 'SENIOR_OFFICER',
    can_manage_intake_and_decision: false,
    can_edit_ground_command_remarks: false,
    allowed_command_actions: [],
  });

  // Modals
  const [activeRemarksEvent, setActiveRemarksEvent] = useState(null);
  const [activeUraEvent, setActiveUraEvent] = useState(null);
  const [uraReceiptInput, setUraReceiptInput] = useState('');

  const [activeDecisionEvent, setActiveDecisionEvent] = useState(null);
  const [decisionForm, setDecisionForm] = useState({ request_status: 'CLEARED', decision_notes: '' });

  const [activeCascadeEvent, setActiveCascadeEvent] = useState(null);
  const [cascadeForm, setCascadeForm] = useState({ action_type: '', remarks: '' });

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
    organiser_email: '',
    ura_receipt_no: '',
  });

  const [remarksForm, setRemarksForm] = useState({
    commander_status: 'SUCCESSFULLY_DONE',
    incident_details: '',
    improvement_suggestions: '',
    postpone_cancel_reason: '',
  });

  const fetchCapabilities = useCallback(async () => {
    try {
      const res = await authFetch('/api/v1/events/my-capabilities');
      if (res.ok) {
        const data = await res.json();
        setCapabilities(data);
      }
    } catch {
      // keep safe read-only defaults
    }
  }, []);

  const fetchEvents = useCallback(async () => {
    setLoading(true);
    try {
      const qs = statusFilter !== 'ALL' ? `?request_status=${encodeURIComponent(statusFilter)}` : '';
      const res = await authFetch(`/api/v1/events${qs}`);
      const data = await res.json().catch(() => []);
      if (!res.ok) throw new Error(data.detail || 'Access denied or failed to load events.');
      setEvents(Array.isArray(data) ? data : []);
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    fetchCapabilities();
  }, [fetchCapabilities]);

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
      if (!res.ok) throw new Error(data.detail || 'Failed to register event request.');
      setMsg({
        type: 'ok',
        text: `Request ${data.clearance_request_no} logged (${(data.request_status || 'PENDING_ACTION').replace(/_/g, ' ')}). Organiser notification queued via Email/SMS.`,
      });
      setForm({
        ...form,
        clearance_request_no: '',
        nature_of_event_custom: '',
        exact_address: '',
        organiser_name: '',
        organiser_phone: '',
        organiser_email: '',
        ura_receipt_no: '',
      });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const handleConfirmUra = async (e) => {
    e.preventDefault();
    if (!activeUraEvent) return;
    setMsg(null);
    try {
      const res = await authFetch(`/api/v1/events/${activeUraEvent.id}/ura-payment`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ura_receipt_no: uraReceiptInput }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to confirm URA receipt.');
      setActiveUraEvent(null);
      setUraReceiptInput('');
      setMsg({
        type: 'ok',
        text: `URA Receipt ${data.ura_receipt_no} confirmed for ${data.clearance_request_no}. Status moved to PENDING REVIEW & organiser notified.`,
      });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const handleSaveDecision = async (e) => {
    e.preventDefault();
    if (!activeDecisionEvent) return;
    setMsg(null);
    try {
      const res = await authFetch(`/api/v1/events/${activeDecisionEvent.id}/decision`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(decisionForm),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to update clearance decision.');
      setActiveDecisionEvent(null);
      const authMsg = data.event_auth_no ? ` | Auto-Generated Auth No: ${data.event_auth_no}` : '';
      setMsg({
        type: 'ok',
        text: `Decision saved for ${data.clearance_request_no}: ${(data.request_status || '').replace(/_/g, ' ')}${authMsg}. Organiser & Command notified.`,
      });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  const handleSaveCascade = async (e) => {
    e.preventDefault();
    if (!activeCascadeEvent) return;
    setMsg(null);
    try {
      const res = await authFetch(`/api/v1/events/${activeCascadeEvent.id}/command-cascade`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cascadeForm),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to record command action.');
      setActiveCascadeEvent(null);
      setMsg({
        type: 'ok',
        text: `Command cascade recorded for ${data.event_auth_no || data.clearance_request_no}.${(data.cascaded_to || []).length ? ` Forwarded to: ${data.cascaded_to.join(', ')}` : ''}`,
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
      setMsg({ type: 'ok', text: `Post-event remarks saved for ${data.event_auth_no || data.clearance_request_no} (${data.commander_status}).` });
      fetchEvents();
    } catch (err) {
      setMsg({ type: 'error', text: err.message });
    }
  };

  return (
    <div className="p-4 sm:p-6 max-w-[1600px] mx-auto space-y-6 font-[Tahoma] text-slate-900 dark:text-slate-100">
      <div className="bg-slate-900 text-white px-6 py-4 rounded-2xl shadow flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-black uppercase tracking-wider flex items-center gap-2">
            <ShieldCheck className="text-amber-400" /> Events Management &amp; Clearance Desk
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            Intake → URA Revenue Confirmation → Clearance Decision &amp; Auto-Generated Auth No → Tier-Gated Command Cascade
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="px-2.5 py-1 rounded-lg bg-slate-800 border border-slate-700 text-[10px] font-black uppercase text-amber-300">
            Tier: {String(capabilities.tier || 'SENIOR_OFFICER').replace(/_/g, ' ')}
          </span>
          <div className="flex items-center gap-1.5 bg-slate-800 border border-slate-700 rounded-lg px-2 py-1">
            <Filter size={12} className="text-slate-400" />
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="bg-transparent text-[11px] font-bold text-white outline-none cursor-pointer"
            >
              <option value="ALL" className="text-slate-900">All Request Statuses</option>
              {REQUEST_STATUS_OPTIONS.map((o) => (
                <option key={o.value} value={o.value} className="text-slate-900">{o.label}</option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {msg && (
        <div className={`p-3 rounded-xl text-xs font-bold border ${msg.type === 'error' ? 'bg-red-50 border-red-300 text-red-800' : 'bg-emerald-50 border-emerald-300 text-emerald-800'}`}>
          {msg.text}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {capabilities.can_manage_intake_and_decision && (
          <form onSubmit={handleCreate} className="lg:col-span-4 bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3 text-xs h-fit">
            <h2 className="font-black uppercase text-slate-800 dark:text-slate-100 border-b pb-2 flex items-center gap-1.5">
              <PlusCircle size={14} className="text-blue-600" /> Stage 1: Log Event Clearance Request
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
                <label className="block text-[10px] font-black uppercase mb-1">Organiser Name *</label>
                <input required value={form.organiser_name} onChange={(e) => setForm({ ...form, organiser_name: e.target.value.toUpperCase() })} placeholder="Full Name / Entity" className="w-full p-2 rounded border bg-white dark:bg-slate-950" />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase mb-1">Organiser Phone (SMS)</label>
                <input value={form.organiser_phone} onChange={(e) => setForm({ ...form, organiser_phone: e.target.value })} placeholder="+2567XXXXXXXX" className="w-full p-2 rounded border bg-white dark:bg-slate-950" />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[10px] font-black uppercase mb-1">Organiser Email</label>
                <input type="email" value={form.organiser_email} onChange={(e) => setForm({ ...form, organiser_email: e.target.value })} placeholder="organiser@domain.com" className="w-full p-2 rounded border bg-white dark:bg-slate-950" />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase mb-1">URA Receipt (If Paid)</label>
                <input value={form.ura_receipt_no} onChange={(e) => setForm({ ...form, ura_receipt_no: e.target.value.toUpperCase() })} placeholder="Optional at intake" className="w-full p-2 rounded border bg-white dark:bg-slate-950 font-mono" />
              </div>
            </div>

            <button type="submit" className="w-full py-2.5 bg-blue-700 hover:bg-blue-800 text-white font-black rounded-lg uppercase cursor-pointer">
              Log Request &amp; Notify Organiser
            </button>
          </form>
        )}

        <div className={`${capabilities.can_manage_intake_and_decision ? 'lg:col-span-8' : 'lg:col-span-12'} space-y-3`}>
          {loading ? (
            <div className="p-8 text-center text-slate-400 font-bold">Loading events...</div>
          ) : events.length === 0 ? (
            <div className="p-8 text-center text-slate-400 font-bold bg-white dark:bg-slate-900 rounded-xl border">No events recorded yet.</div>
          ) : (
            events.map((ev) => {
              const reqStatus = String(ev.request_status || (ev.event_auth_no ? 'CLEARED' : 'PENDING_ACTION')).toUpperCase();
              const cmdStatus = String(ev.commander_status || 'PENDING_COMMANDER_REMARKS').toUpperCase();
              const isPendingRemarks = cmdStatus === 'PENDING_COMMANDER_REMARKS';
              const isHighlighted = activeHighlight && (ev.event_auth_no === activeHighlight || ev.clearance_request_no === activeHighlight);

              return (
                <div
                  key={ev.id}
                  className={`p-4 rounded-xl border transition-all text-xs bg-white dark:bg-slate-900 ${
                    isHighlighted ? 'ring-2 ring-amber-400 border-amber-500 shadow-lg' : 'border-slate-200 dark:border-slate-800'
                  }`}
                >
                  {/* Header: S/N + Auto-Generated Auth No + Request Status */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-black text-blue-700 dark:text-blue-400">S/N #{ev.sn}</span>
                      {ev.event_auth_no ? (
                        <span className="font-mono font-black px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-700">
                          AUTH NO: {ev.event_auth_no}
                        </span>
                      ) : (
                        <span className="font-mono font-bold px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500 text-[10px]">
                          AUTH NO: PENDING CLEARANCE
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase border ${reqStatusBadgeClass(reqStatus)}`}>
                        {reqStatus.replace(/_/g, ' ')}
                      </span>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase ${
                        isPendingRemarks ? 'bg-amber-100 text-amber-800' :
                        cmdStatus === 'SUCCESSFULLY_DONE' ? 'bg-emerald-100 text-emerald-800' :
                        cmdStatus === 'CONDUCTED_WITH_INCIDENTS' ? 'bg-orange-100 text-orange-800' :
                        'bg-red-100 text-red-800'
                      }`}>
                        {cmdStatus.replace(/_/g, ' ')}
                      </span>
                    </div>
                  </div>

                  {/* Core Metadata */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-2.5 text-[11px]">
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Request No</span><strong>{ev.clearance_request_no}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Nature</span><strong>{ev.nature_of_event_custom || ev.nature_of_event}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">Planned / Agreed</span><strong>{ev.planned_date} / {ev.agreed_date || '—'}</strong></div>
                    <div><span className="text-slate-400 block text-[9px] uppercase font-bold">AOR &amp; Venue</span><strong>{ev.region} — {ev.station} ({ev.exact_address})</strong></div>
                  </div>

                  {/* Organiser & URA Strip */}
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 mt-2 pt-2 border-t border-slate-100 dark:border-slate-800 text-[11px]">
                    <div>
                      <span className="text-slate-400 block text-[9px] uppercase font-bold">Organiser</span>
                      <strong>{ev.organiser_name || 'N/A'}</strong>
                      <span className="block text-[10px] text-slate-500">{ev.organiser_phone || 'No Phone'} {ev.organiser_email ? `• ${ev.organiser_email}` : ''}</span>
                    </div>
                    <div>
                      <span className="text-slate-400 block text-[9px] uppercase font-bold">URA Payment Confirmation</span>
                      <strong className={ev.ura_receipt_no ? 'text-emerald-700 dark:text-emerald-400 font-mono' : 'text-amber-600'}>
                        {ev.ura_receipt_no || 'Awaiting URA Receipt'}
                      </strong>
                    </div>
                    {ev.decision_notes && (
                      <div>
                        <span className="text-slate-400 block text-[9px] uppercase font-bold">Desk Decision Notes</span>
                        <span className="text-[11px]">{ev.decision_notes}</span>
                      </div>
                    )}
                  </div>

                  {/* Cascading Ground Command Trail (Read-Only Visibility for All Tiers) */}
                  {(ev.kmp_commander_remarks || ev.rpc_remarks || ev.dpc_acknowledgment) && (
                    <div className="mt-2.5 p-2.5 rounded-lg bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 space-y-1.5 text-[11px]">
                      <div className="text-[9px] font-black uppercase text-slate-400 tracking-wider">Command Implementation Cascade</div>
                      {ev.kmp_commander_remarks && (
                        <div><strong className="text-amber-700 dark:text-amber-400">KMP Commander → RPC:</strong> {ev.kmp_commander_remarks} <span className="text-[9px] text-slate-400">({ev.kmp_commander_signed_by})</span></div>
                      )}
                      {ev.rpc_remarks && (
                        <div><strong className="text-blue-700 dark:text-blue-400">RPC → DPC:</strong> {ev.rpc_remarks} <span className="text-[9px] text-slate-400">({ev.rpc_signed_by})</span></div>
                      )}
                      {ev.dpc_acknowledgment && (
                        <div><strong className="text-emerald-700 dark:text-emerald-400">DPC Acknowledged:</strong> {ev.dpc_acknowledgment} <span className="text-[9px] text-slate-400">({ev.dpc_signed_by})</span></div>
                      )}
                    </div>
                  )}

                  {/* Post-Event Outcome Details (Read-Only Visibility for All Tiers) */}
                  {!isPendingRemarks && (ev.incident_details || ev.improvement_suggestions || ev.postpone_cancel_reason || ev.commander_remarks_by) && (
                    <div className="mt-2 p-2.5 rounded-lg bg-amber-50/60 dark:bg-slate-950 border border-amber-200/80 dark:border-slate-800 space-y-1 text-[11px]">
                      <div className="text-[9px] font-black uppercase text-amber-700 dark:text-amber-400 tracking-wider">
                        Post-Event AOR Commander Outcome {ev.commander_remarks_by ? `— ${ev.commander_remarks_by}` : ''}
                      </div>
                      {ev.incident_details && (
                        <div><strong className="text-orange-700 dark:text-orange-400">Incident(s):</strong> {ev.incident_details}</div>
                      )}
                      {ev.improvement_suggestions && (
                        <div><strong className="text-blue-700 dark:text-blue-400">Recommendations:</strong> {ev.improvement_suggestions}</div>
                      )}
                      {ev.postpone_cancel_reason && (
                        <div><strong className="text-red-700 dark:text-red-400">Reason:</strong> {ev.postpone_cancel_reason}</div>
                      )}
                    </div>
                  )}

                  {/* Action Footer */}
                  <div className="mt-3 pt-2 border-t border-slate-100 dark:border-slate-800 flex flex-wrap justify-between items-center gap-2">
                    <span className="text-[10px] text-slate-400 font-mono"><Clock size={11} className="inline mr-1" />{ev.date_created} {ev.time_created}</span>
                    <div className="flex flex-wrap gap-1.5">
                      {capabilities.can_manage_intake_and_decision && !ev.ura_receipt_no && (
                        <button
                          type="button"
                          onClick={() => { setActiveUraEvent(ev); setUraReceiptInput(''); }}
                          className="px-2.5 py-1.5 rounded-lg text-[10px] font-black uppercase bg-indigo-600 hover:bg-indigo-700 text-white cursor-pointer flex items-center gap-1"
                        >
                          <Receipt size={12} /> Confirm URA Payment
                        </button>
                      )}

                      {capabilities.can_manage_intake_and_decision && (
                        <button
                          type="button"
                          onClick={() => {
                            setActiveDecisionEvent(ev);
                            setDecisionForm({
                              request_status: reqStatus === 'PENDING_ACTION' ? 'PENDING_REVIEW' : reqStatus,
                              decision_notes: ev.decision_notes || '',
                            });
                          }}
                          className="px-2.5 py-1.5 rounded-lg text-[10px] font-black uppercase bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer flex items-center gap-1"
                        >
                          <CheckCircle2 size={12} /> Update Decision
                        </button>
                      )}

                      {capabilities.can_edit_ground_command_remarks && capabilities.allowed_command_actions.length > 0 && (
                        <button
                          type="button"
                          onClick={() => {
                            const defaultAction = capabilities.allowed_command_actions[0].value;
                            setActiveCascadeEvent(ev);
                            setCascadeForm({
                              action_type: defaultAction,
                              remarks: getExistingCascadeRemark(ev, defaultAction),
                            });
                          }}
                          className="px-2.5 py-1.5 rounded-lg text-[10px] font-black uppercase bg-amber-500 hover:bg-amber-600 text-slate-950 cursor-pointer flex items-center gap-1"
                        >
                          <Send size={12} /> Command Cascade
                        </button>
                      )}

                      {capabilities.can_edit_ground_command_remarks && (
                        <button
                          type="button"
                          onClick={() => {
                            setActiveRemarksEvent(ev);
                            setRemarksForm({
                              commander_status: isPendingRemarks ? 'SUCCESSFULLY_DONE' : cmdStatus,
                              incident_details: ev.incident_details || '',
                              improvement_suggestions: ev.improvement_suggestions || '',
                              postpone_cancel_reason: ev.postpone_cancel_reason || '',
                            });
                          }}
                          className="px-2.5 py-1.5 rounded-lg text-[10px] font-black uppercase bg-slate-800 hover:bg-slate-700 text-white cursor-pointer"
                        >
                          {isPendingRemarks ? 'Post-Event Remarks' : 'Update Outcome'}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Stage 2 Modal: URA Payment Confirmation */}
      {activeUraEvent && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleConfirmUra} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-md p-6 space-y-4 text-xs">
            <h3 className="text-sm font-black uppercase text-indigo-400">
              Confirm URA Payment — {activeUraEvent.clearance_request_no}
            </h3>
            <p className="text-slate-400 text-[11px]">
              Entering the URA receipt automatically moves this request to <strong>PENDING REVIEW</strong> and notifies the organiser via Email &amp; SMS.
            </p>
            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-300 mb-1">URA Receipt / Payment Reference *</label>
              <input
                required
                value={uraReceiptInput}
                onChange={(e) => setUraReceiptInput(e.target.value.toUpperCase())}
                placeholder="e.g. URA-PRN-2026-99812"
                className="w-full p-2.5 rounded-lg bg-slate-950 border border-slate-700 font-mono font-bold"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setActiveUraEvent(null)} className="px-4 py-2 bg-slate-800 rounded-xl font-bold cursor-pointer">Cancel</button>
              <button type="submit" className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 rounded-xl font-black uppercase cursor-pointer">Confirm &amp; Notify</button>
            </div>
          </form>
        </div>
      )}

      {/* Stage 3 & 4 Modal: Clearance Decision */}
      {activeDecisionEvent && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleSaveDecision} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-md p-6 space-y-4 text-xs">
            <h3 className="text-sm font-black uppercase text-emerald-400">
              Clearance Decision — {activeDecisionEvent.clearance_request_no}
            </h3>
            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-300 mb-1">Request Status *</label>
              <select
                value={decisionForm.request_status}
                onChange={(e) => setDecisionForm({ ...decisionForm, request_status: e.target.value })}
                className="w-full p-2.5 rounded-lg bg-slate-950 border border-slate-700 font-bold"
              >
                {REQUEST_STATUS_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>
            {decisionForm.request_status === 'CLEARED' && !activeDecisionEvent.ura_receipt_no && (
              <div className="p-2.5 rounded-lg bg-amber-950/60 border border-amber-500/50 text-amber-200 text-[11px]">
                Note: No URA receipt is logged on this request yet. Confirm whether this event is revenue-exempt before issuing final clearance.
              </div>
            )}
            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-300 mb-1">Decision Notes / Conditions</label>
              <textarea
                rows={3}
                value={decisionForm.decision_notes}
                onChange={(e) => setDecisionForm({ ...decisionForm, decision_notes: e.target.value })}
                placeholder="Optional remarks or conditions sent to the organiser..."
                className="w-full p-2 rounded-lg bg-slate-950 border border-slate-700"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setActiveDecisionEvent(null)} className="px-4 py-2 bg-slate-800 rounded-xl font-bold cursor-pointer">Cancel</button>
              <button type="submit" className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 rounded-xl font-black uppercase cursor-pointer">Save Decision &amp; Notify</button>
            </div>
          </form>
        </div>
      )}

      {/* Tier-Gated Ground Command Cascade Modal */}
      {activeCascadeEvent && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleSaveCascade} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-md p-6 space-y-4 text-xs">
            <h3 className="text-sm font-black uppercase text-amber-400">
              Command Cascade — {activeCascadeEvent.event_auth_no || activeCascadeEvent.clearance_request_no}
            </h3>
            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-300 mb-1">Command Action (Scoped to Your Tier) *</label>
              <select
                value={cascadeForm.action_type}
                onChange={(e) => {
                  const nextAction = e.target.value;
                  setCascadeForm({
                    action_type: nextAction,
                    remarks: getExistingCascadeRemark(activeCascadeEvent, nextAction),
                  });
                }}
                className="w-full p-2.5 rounded-lg bg-slate-950 border border-slate-700 font-bold"
              >
                {capabilities.allowed_command_actions.map((a) => (
                  <option key={a.value} value={a.value}>{a.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[10px] font-bold uppercase text-slate-300 mb-1">Instructions / Acknowledgment *</label>
              <textarea
                required
                rows={3}
                value={cascadeForm.remarks}
                onChange={(e) => setCascadeForm({ ...cascadeForm, remarks: e.target.value })}
                placeholder={
                  cascadeForm.action_type === 'DPC_ACKNOWLEDGED'
                    ? 'e.g. Received for Action — deployment roster prepared.'
                    : 'Enter operational instructions for the next command tier...'
                }
                className="w-full p-2 rounded-lg bg-slate-950 border border-slate-700"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setActiveCascadeEvent(null)} className="px-4 py-2 bg-slate-800 rounded-xl font-bold cursor-pointer">Cancel</button>
              <button type="submit" className="px-4 py-2 bg-amber-500 hover:bg-amber-400 text-slate-950 rounded-xl font-black uppercase cursor-pointer">Submit &amp; Cascade</button>
            </div>
          </form>
        </div>
      )}

      {/* Post-Event AOR Commander Remarks Modal */}
      {activeRemarksEvent && capabilities.can_edit_ground_command_remarks && (
        <div className="fixed inset-0 bg-black/80 z-[9999] flex items-center justify-center p-4">
          <form onSubmit={handleSaveRemarks} className="bg-slate-900 text-white border border-slate-700 rounded-2xl w-full max-w-lg p-6 space-y-4 text-xs">
            <h3 className="text-sm font-black uppercase text-amber-400">
              AOR Commander Remarks — {activeRemarksEvent.event_auth_no || activeRemarksEvent.clearance_request_no}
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
