import React, { useState, useEffect, useMemo, useRef } from 'react';
import {
  Shield, FileText, RadioReceiver, RefreshCw,
  Send, CheckCircle, AlertTriangle, Lock, Unlock, Home, Plus, X
} from 'lucide-react';
import { authFetch, clearAuthSession } from './api';

const HANDOVER_DISTINCTIONS = [
  { value: 'DUTY HANDOVER', label: 'DUTY HANDOVER' },
  { value: 'DUTY TAKEOVER', label: 'DUTY TAKEOVER' },
  { value: 'BOOK ON DUTY', label: 'BOOK ON DUTY' },
  { value: 'BOOK OFF / OUT OF DUTY', label: 'BOOK OFF / OUT OF DUTY' },
  { value: 'PROPERTY/ITEM HANDOVER', label: 'PROPERTY/ITEM HANDOVER' },
  { value: 'FILE_CASE_REPORT', label: 'FILE A CASE / REPORT / ENTRY (OPEN CRIME REGISTRY)' },
  { value: 'FILE_EXHIBIT', label: 'HANDOVER EXHIBIT / FILE EXHIBIT (OPEN EXHIBITS)' },
  { value: 'LOG_STATISTICS', label: 'LOG OPS STATISTICS (OPEN STATISTICS)' },
  { value: 'LOG_LOCKUP', label: 'DAILY LOCK-UP CENSUS (OPEN LOCK-UP MATRIX)' }
];


const CHARGE_OFFICE_ITEM_TAGS = ['WEAPONS', 'KEYS', 'MONEY', 'ARTICLES'];

const TIME_PERIOD_OPTIONS = [
  { value: 'TODAY', label: 'Today Only' },
  { value: 'YESTERDAY', label: 'Yesterday (Previous Day)' },
  { value: '7_DAYS', label: 'Last 7 Days' },
  { value: '30_DAYS', label: 'Last 30 Days' },
  { value: '90_DAYS', label: 'Last 90 Days' },
  { value: '1_YEAR', label: 'Up to 1 Year (365 Days)' }
];

const ChargeOfficeHandover = ({ currentUser, setCurrentPage, isReadOnlyObserver = false }) => {
  const role = String(currentUser?.role || '').trim().toUpperCase();
  const pos = String(currentUser?.position || '').trim().toUpperCase();
  const isGodMode =
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role) ||
    pos.includes('KMP COMMANDER') ||
    pos.includes('DEPUTY KMP COMMANDER') ||
    pos.includes('KMP ADMIN');

  const isRegionalCommand =
    ['RPC', 'DEPUTY_RPC', 'D_RPC', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN'].includes(role) ||
    pos.includes('RPC') ||
    pos.includes('D/RPC') ||
    pos.includes('DEP RPC') ||
    pos.includes('DEPUTY RPC') ||
    pos.includes('REGIONAL COMMANDER');

  const isDivisionOrStationAdmin =
    ['DPC', 'DIVISION_ADMIN', 'STATION_ADMIN'].includes(role) ||
    pos.includes('DPC') ||
    pos.includes('OC STATION') ||
    pos.includes('OC STN') ||
    pos.includes('OC DIV') ||
    pos.includes('DIVISION COMMANDER');

  const isChargeOffice =
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(role) ||
    pos.includes('CHARGE OFFICE') ||
    /^CO[\s_-]/.test(String(currentUser?.fnum || '').trim().toUpperCase());

    const canViewActiveDesks =
    isGodMode || isRegionalCommand || isDivisionOrStationAdmin || isChargeOffice;

  const todayEAT = () => {
    const d = new Date();
    const dd = String(d.getDate()).padStart(2, '0');
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const yyyy = d.getFullYear();
    return `${dd}/${mm}/${yyyy}`;
  };

  const nowEAT = () => {
    const d = new Date();
    const hh = String(d.getHours()).padStart(2, '0');
    const min = String(d.getMinutes()).padStart(2, '0');
    return `${hh}${min}Hrs`;
  };

  const [formData, setFormData] = useState({
    sd_ref: '',
    station: (currentUser?.station || '').toUpperCase(),
    region: (currentUser?.region || 'KMP HEADQUARTERS').toUpperCase(),
    division: (currentUser?.division || currentUser?.station || '').toUpperCase(),
    date_recorded: todayEAT(),
    time_recorded: nowEAT(),
    shift_label: 'DUTY HANDOVER',
    handover_narrative: ''
  });

  const [selectedTags, setSelectedTags] = useState([]);
  const [customTags, setCustomTags] = useState([]);
  const [showCustomInput, setShowCustomInput] = useState(false);
  const [customTagDraft, setCustomTagDraft] = useState('');

  const [handovers, setHandovers] = useState([]);
  const [coContext, setCoContext] = useState(null);
  const [activeStationsGodView, setActiveStationsGodView] = useState([]);
  const [filterRegion, setFilterRegion] = useState('ALL REGIONS');
  const [filterStation, setFilterStation] = useState('ALL STATIONS');
  const [timePeriod, setTimePeriod] = useState('30_DAYS');
  const [searchTerm, setSearchTerm] = useState('');
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [releasingDesk, setReleasingDesk] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [serverSdRef, setServerSdRef] = useState('');
  const narrativeTextareaRef = useRef(null);

  const handleDistinctionChange = (e) => {
    const val = e.target.value;

    if (val === 'FILE_CASE_REPORT') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('reports');
      }
      return;
    }

    if (val === 'FILE_EXHIBIT') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('exhibits');
      }
      return;
    }

    if (val === 'LOG_STATISTICS') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('statistics');
      }
      return;
    }

    if (val === 'LOG_LOCKUP') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('lockup-matrix');
      }
      return;
    }


    setFormData((prev) => ({
      ...prev,
      shift_label: val
    }));

    if (val === 'BOOK ON DUTY' || val === 'BOOK OFF / OUT OF DUTY') {
      setTimeout(() => {
        narrativeTextareaRef.current?.focus();
      }, 50);
    }
  };

  useEffect(() => {
    setFormData((prev) => ({
      ...prev,
      station: (currentUser?.station || prev.station || '').toUpperCase(),
      region: (currentUser?.region || prev.region || 'KMP HEADQUARTERS').toUpperCase(),
      division: (currentUser?.division || currentUser?.station || prev.division || '').toUpperCase()
    }));
  }, [currentUser?.station, currentUser?.region, currentUser?.division]);

  const computeDerivedSdRef = useMemo(() => {
    const cleanDate = (formData.date_recorded || todayEAT()).trim();
    const cleanStn = (currentUser?.station || formData.station || '').trim().toUpperCase();
    const matchingToday = (Array.isArray(handovers) ? handovers : []).filter(
      (h) =>
        String(h.date_recorded || '').trim() === cleanDate &&
        (!cleanStn || String(h.station || '').trim().toUpperCase() === cleanStn)
    );
    const serial = String(matchingToday.length + 1).padStart(2, '0');
    return `${serial}/${cleanDate}`;
  }, [handovers, formData.date_recorded, formData.station, currentUser?.station]);

  useEffect(() => {
    setFormData((prev) => ({ ...prev, sd_ref: serverSdRef || computeDerivedSdRef }));
  }, [serverSdRef, computeDerivedSdRef]);

  const toggleTag = (tag) => {
    setSelectedTags((prev) =>
      prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag]
    );
  };

  const handleAddCustomTag = () => {
    const clean = customTagDraft.trim().toUpperCase();
    if (!clean) return;
    if (!CHARGE_OFFICE_ITEM_TAGS.includes(clean) && !customTags.includes(clean)) {
      setCustomTags((prev) => [...prev, clean]);
    }
    if (!selectedTags.includes(clean)) {
      setSelectedTags((prev) => [...prev, clean]);
    }
    setCustomTagDraft('');
  };

  const handleRemoveCustomTag = (tag) => {
    setCustomTags((prev) => prev.filter((item) => item !== tag));
    setSelectedTags((prev) => prev.filter((item) => item !== tag));
  };

  const loadHandoverData = async (periodOverride = timePeriod) => {
    if (!currentUser) return;
    setLoading(true);
    try {
      const handoversUrl = `/api/v1/charge-office/handovers?period=${encodeURIComponent(periodOverride || '1_YEAR')}`;
      const promises = [
        authFetch(handoversUrl).catch(() => null),
        isChargeOffice
          ? authFetch('/api/v1/auth/charge-office/context').catch(() => null)
          : Promise.resolve(null),
        canViewActiveDesks
          ? authFetch('/api/v1/charge-office/active-stations').catch(() => null)
          : Promise.resolve(null)
      ];

      const [resHandovers, resContext, resGod] = await Promise.all(promises);

      if (resHandovers && resHandovers.ok) {
        const list = await resHandovers.json();
        setHandovers(Array.isArray(list) ? list : (list.items || list.data || []));
      } else if (resHandovers) {
        const errData = await resHandovers.json().catch(() => ({}));
        setFeedback({
          type: 'error',
          text: errData.detail || `Unable to load handover ledger (HTTP ${resHandovers.status}).`
        });
      }

      if (resContext && resContext.ok) {
        const ctx = await resContext.json();
        setCoContext(ctx);
      }

      if (resGod && resGod.ok) {
        const activeData = await resGod.json();
        setActiveStationsGodView(Array.isArray(activeData) ? activeData : (activeData.stations || []));
      }
    } catch {
      // Handled quietly so transient network/proxy issues don't flood the console
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHandoverData(timePeriod);
  }, [currentUser?.fnum, isChargeOffice, canViewActiveDesks, timePeriod]);

  useEffect(() => {
    const cleanDate = (formData.date_recorded || '').trim();
    if (!currentUser || !/^\d{2}\/\d{2}\/\d{4}$/.test(cleanDate)) {
      setServerSdRef('');
      return;
    }

    let cancelled = false;
    const fetchNextRef = async () => {
      setServerSdRef('');
      const res = await authFetch(
        `/api/v1/charge-office/next-sd-ref?date_recorded=${encodeURIComponent(cleanDate)}`
      ).catch(() => null);

      if (!cancelled && res && res.ok) {
        const refData = await res.json().catch(() => null);
        if (refData?.sd_ref) {
          setServerSdRef(refData.sd_ref);
        }
      }
    };

    fetchNextRef();
    return () => {
      cancelled = true;
    };
  }, [currentUser?.fnum, formData.date_recorded, handovers.length]);

  const activeSession = coContext?.active_session || currentUser?.charge_office || null;
  const activeDeskLabel = activeSession?.desk_label || currentUser?.desk_label || '';
  const activeDeskOfficer = activeSession?.desk_officer || null;
  const activeOfficerSignature =
    activeSession?.officer_signature ||
    (activeDeskLabel ? `${currentUser?.fnum || ''} • ${activeDeskLabel}` : (currentUser?.fnum || ''));

  const activeOcStation = coContext?.oc_station || activeSession?.oc_station || null;
  const activeDutyOfficer = activeSession?.duty_officer || null;
  const activeSdConstable = activeSession?.sd_constable || null;
  const activeAdditionalPersonnel =
    activeSession?.additional_personnel ||
    coContext?.additional_personnel ||
    currentUser?.charge_office?.additional_personnel ||
    [];

  const handleReleaseDeskShift = async () => {
    if (!isChargeOffice || isReadOnlyObserver || releasingDesk) return;
    const confirmed = window.confirm(
      `Confirm Shift Handover & Release ${activeDeskLabel || 'Desk'}?\n\nThis will unlock ${activeDeskLabel || 'this desk'} so the incoming shift officer can sign in and verify via their personal phone.`
    );
    if (!confirmed) return;

    setReleasingDesk(true);
    setFeedback(null);
    try {
      const res = await authFetch('/api/v1/auth/charge-office/handover', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'SHIFT_HANDOVER_DESK_RELEASE' })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Failed to release desk lock.');
      }

      clearAuthSession();
      sessionStorage.removeItem('kmp_currentUser');
      sessionStorage.removeItem('kmp_currentPage');
      window.location.reload();
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
      setReleasingDesk(false);
    }
  };

  const handleSubmitHandover = async (e) => {
    e.preventDefault();
    if (isReadOnlyObserver) return;

    if (!formData.handover_narrative.trim()) {
      setFeedback({
        type: 'error',
        text: 'Please provide detailed facts of what is handed over, taken over, or recorded at the Charge Office.'
      });
      return;
    }

    setSubmitting(true);
    setFeedback(null);
    try {
      const pendingCustom = customTagDraft.trim().toUpperCase();
      const finalTags = [...selectedTags];
      if (pendingCustom && !finalTags.includes(pendingCustom)) {
        finalTags.push(pendingCustom);
      }

      const tagHeader =
        finalTags.length > 0 ? `[RECORD TAGS: ${finalTags.join(', ')}]\n` : '';
      const composedNarrative = `${tagHeader}${formData.handover_narrative.trim()}`.trim();
      const derivedRef = formData.sd_ref.trim().toUpperCase() || computeDerivedSdRef;

      const payload = {
        sd_ref: derivedRef,
        station: (currentUser?.station || formData.station).toUpperCase(),
        region: (currentUser?.region || formData.region).toUpperCase(),
        division: (currentUser?.division || currentUser?.station || formData.division).toUpperCase(),
        date_recorded: formData.date_recorded,
        time_recorded: formData.time_recorded,
        shift_label: formData.shift_label,
        handover_narrative: composedNarrative,
        created_by_account: activeOfficerSignature || currentUser?.fnum || ''
      };

      const res = await authFetch('/api/v1/charge-office/handovers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Failed to record Charge Office handover.');
      }

      setFeedback({
        type: 'success',
        text: `SD Ref ${payload.sd_ref} (${payload.shift_label}) recorded cleanly.`
      });
      setSelectedTags([]);
      setCustomTags([]);
      setCustomTagDraft('');
      setShowCustomInput(false);
      setFormData((prev) => ({
        ...prev,
        date_recorded: todayEAT(),
        time_recorded: nowEAT(),
        handover_narrative: ''
      }));
      await loadHandoverData(timePeriod);
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setSubmitting(false);
    }
  };

  const filteredHandovers = useMemo(() => {
    return (Array.isArray(handovers) ? handovers : []).filter((item) => {
      if (isGodMode) {
        if (filterRegion !== 'ALL REGIONS' && (item.region || '').toUpperCase() !== filterRegion) {
          return false;
        }
        if (filterStation !== 'ALL STATIONS' && (item.station || '').toUpperCase() !== filterStation) {
          return false;
        }
      } else if (isRegionalCommand && currentUser?.region) {
        if ((item.region || '').toUpperCase() !== String(currentUser.region).trim().toUpperCase()) {
          return false;
        }
      }
      if (searchTerm.trim()) {
        const q = searchTerm.trim().toUpperCase();
        const hay = `${item.sd_ref || ''} ${item.station || ''} ${item.region || ''} ${item.shift_label || ''} ${item.handover_narrative || ''} ${item.created_by_account || ''}`.toUpperCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [handovers, isGodMode, isRegionalCommand, currentUser?.region, filterRegion, filterStation, searchTerm]);

  const distinctRegions = useMemo(() => {
    const set = new Set(handovers.map((h) => (h.region || '').toUpperCase()).filter(Boolean));
    return ['ALL REGIONS', ...Array.from(set)];
  }, [handovers]);

  const distinctStations = useMemo(() => {
    const set = new Set(
      handovers
        .filter((h) => filterRegion === 'ALL REGIONS' || (h.region || '').toUpperCase() === filterRegion)
        .map((h) => (h.station || '').toUpperCase())
        .filter(Boolean)
    );
    return ['ALL STATIONS', ...Array.from(set)];
  }, [handovers, filterRegion]);

  return (
    <div className="p-4 md:p-6 max-w-[1550px] mx-auto space-y-6 relative z-10 animate-in fade-in duration-300">
      {/* Header Bar */}
      <div className="bg-slate-900 text-white rounded-2xl p-5 shadow-lg border border-slate-700 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <Shield className="text-amber-400" size={22} />
            <h1 className="text-lg md:text-xl font-extrabold tracking-wide uppercase">
              Charge Office Handover (Station Diary)
            </h1>
            {isChargeOffice && activeDeskLabel && (
              <span className="bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-[10px] font-black px-2.5 py-0.5 rounded-full uppercase tracking-wider">
                {activeDeskLabel} • Verified & Locked
              </span>
            )}
            {isGodMode && (
              <span className="bg-amber-500/20 text-amber-300 border border-amber-400/50 text-[10px] font-black px-2.5 py-0.5 rounded-full uppercase tracking-wider">
                Super Admin God Mode
              </span>
            )}
          </div>
          <p className="text-xs text-slate-300 mt-1">
            Station Diary Charge Office ledger for Duty Handover, Duty Takeover, and Property/Item Handover — independent of Crime Registry.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => loadHandoverData(timePeriod)}
            className="px-3.5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg text-xs font-bold border border-slate-600 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
          {setCurrentPage && !isChargeOffice && (
            <button
              type="button"
              onClick={() => setCurrentPage('home')}
              className="px-3.5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-bold flex items-center gap-1.5 cursor-pointer"
            >
              <Home size={14} /> Dashboard
            </button>
          )}
        </div>
      </div>

      {/* LIVE ACTIVE CHARGE OFFICE DESKS MONITOR (SCOPED BY COMMAND TIER) */}
      {canViewActiveDesks && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-amber-300 dark:border-amber-700/60 shadow-sm overflow-hidden">
          <div className="bg-amber-50 dark:bg-amber-950/50 px-5 py-3.5 border-b border-amber-200 dark:border-amber-800 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <RadioReceiver className="text-amber-600 dark:text-amber-400 animate-pulse" size={18} />
              <h2 className="text-xs font-black uppercase tracking-wider text-slate-900 dark:text-amber-200">
                {isGodMode
                  ? `Global Command Monitor — Active Station Charge Offices (${activeStationsGodView.length})`
                  : isRegionalCommand
                  ? `Regional Active Charge Office Desks — ${currentUser?.region || ''} (${activeStationsGodView.length})`
                  : `Active Charge Office Desks — ${currentUser?.station || ''} (${activeStationsGodView.length})`}
              </h2>
            </div>

            <span className="text-[11px] font-bold text-slate-600 dark:text-slate-400">
              Live visibility across verified Charge Office desks (1–5) & shift officers
            </span>
          </div>

          <div className="p-4">
            {activeStationsGodView.length === 0 ? (
              <p className="text-xs text-slate-500 text-center py-4">
                No active Charge Office sessions currently reported.
              </p>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                {activeStationsGodView.map((st, idx) => (
                  <div
                    key={`${st.station}-${idx}`}
                    className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 space-y-1.5 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-black text-slate-900 dark:text-white uppercase">
                        {st.station}
                      </span>
                      <span className="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-extrabold px-2 py-0.5 rounded-full">
                        {st.active_sessions_count || 1} / {st.max_concurrent_sessions || 5} Desks Locked
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400 font-semibold">
                      Region: {st.region} • OC: {st.oc_station?.rank} {st.oc_station?.name || 'N/A'}
                    </div>
                    <div className="text-[11px] text-slate-700 dark:text-slate-300 flex items-center gap-1.5 flex-wrap">
                      <span className="font-bold">Duty Officer:</span>
                      <span>
                        {st.duty_officer?.fnum} {st.duty_officer?.rank} {st.duty_officer?.name || 'N/A'}
                      </span>
                      {st.duty_officer?.cadence && (
                        <span className="bg-blue-100 text-blue-800 border border-blue-300 text-[9px] font-black px-1.5 py-0.5 rounded uppercase">
                          {st.duty_officer.cadence}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-700 dark:text-slate-300">
                      <span className="font-bold">SD Constable:</span> {st.sd_constable?.fnum} {st.sd_constable?.rank} {st.sd_constable?.name || 'N/A'}
                    </div>

                    {Array.isArray(st.desks) && st.desks.length > 0 && (
                      <div className="pt-1.5 mt-1 border-t border-slate-200 dark:border-slate-700 space-y-1">
                        <div className="text-[10px] font-black uppercase text-emerald-700 dark:text-emerald-400">
                          Active Verified Desks
                        </div>
                        {st.desks.map((dk, dIdx) => (
                          <div
                            key={dk.jti || dIdx}
                            className="flex items-center justify-between gap-2 bg-white dark:bg-slate-900/70 px-2 py-1 rounded border border-slate-200 dark:border-slate-700 text-[10px]"
                          >
                            <span className="font-black text-slate-900 dark:text-amber-300 shrink-0">
                              {dk.desk_label || `DESK ${dk.desk_number}`}
                            </span>
                            <span className="font-semibold text-slate-700 dark:text-slate-200 truncate">
                              {dk.desk_officer?.rank} {dk.desk_officer?.fnum} {dk.desk_officer?.name || 'VERIFIED OFFICER'}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}

                    {Array.isArray(st.additional_personnel) && st.additional_personnel.length > 0 && (
                      <div className="pt-1.5 mt-1 border-t border-slate-200 dark:border-slate-700 space-y-1">
                        {st.additional_personnel.map((p, pIdx) => (
                          <div key={pIdx} className="text-[11px] text-slate-700 dark:text-slate-300">
                            <span className="font-bold uppercase text-amber-700 dark:text-amber-400">
                              {p.responsibility}:
                            </span>{' '}
                            {p.fnum} {p.rank} {p.name}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Split: Charge Office Handover Form (Left) + Charge Office Handover Ledger (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Form */}
        <div className="lg:col-span-5 bg-white dark:bg-slate-900 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden h-fit">
          <div className="bg-slate-900 text-white px-5 py-3.5 flex items-center justify-between gap-2">
            <span className="text-xs font-extrabold uppercase tracking-wider flex items-center gap-2">
              <FileText size={16} className="text-amber-400" /> Charge Office SD Entry
            </span>
            <div className="flex items-center gap-1.5">
              {isChargeOffice && activeDeskLabel && (
                <span className="text-[10px] font-black bg-amber-500 text-slate-950 px-2 py-0.5 rounded uppercase">
                  {activeDeskLabel}
                </span>
              )}
              <span className="text-[10px] font-bold bg-blue-600 px-2.5 py-0.5 rounded">
                Auto SD Ref
              </span>
            </div>
          </div>

          <form onSubmit={handleSubmitHandover} className="p-5 space-y-4">
            {feedback && (
              <div
                className={`p-3 rounded-lg text-xs font-bold flex items-center gap-2 ${
                  feedback.type === 'error'
                    ? 'bg-red-50 text-red-700 border border-red-200'
                    : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                }`}
              >
                {feedback.type === 'error' ? <AlertTriangle size={16} /> : <CheckCircle size={16} />}
                <span>{feedback.text}</span>
              </div>
            )}

            {/* Verified Desk Officer & Digital Signature Card */}
            {isChargeOffice && activeDeskLabel && (
              <div className="bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-300 dark:border-emerald-700/60 rounded-xl p-3 text-xs space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-black uppercase text-emerald-800 dark:text-emerald-300 flex items-center gap-1">
                    <CheckCircle size={12} /> Verified Terminal & Digital Signature
                  </span>
                  <button
                    type="button"
                    disabled={releasingDesk || isReadOnlyObserver}
                    onClick={handleReleaseDeskShift}
                    className="px-2 py-1 rounded bg-slate-900 hover:bg-red-700 disabled:opacity-50 text-white text-[10px] font-extrabold uppercase flex items-center gap-1 cursor-pointer transition"
                    title="End shift and release this desk lock for the incoming officer"
                  >
                    <Unlock size={11} />
                    {releasingDesk ? 'Releasing...' : 'Release Desk'}
                  </button>
                </div>
                <div className="font-black text-slate-900 dark:text-white leading-snug">
                  {activeOfficerSignature}
                </div>
                {activeDeskOfficer?.masked_phone && (
                  <div className="text-[10px] font-semibold text-emerald-800 dark:text-emerald-300">
                    Phone Verified: <span className="font-mono">{activeDeskOfficer.masked_phone}</span> • Auto-stamped on all SD entries
                  </div>
                )}
              </div>
            )}

            {activeOcStation && (
              <div className="bg-slate-100 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded-xl p-3 text-xs">
                <div className="flex items-center justify-between text-[10px] font-extrabold uppercase text-slate-500">
                  <span className="flex items-center gap-1">
                    <Lock size={12} /> OC Station (Auto-Imprinted from Nominal Roll)
                  </span>
                  <span>Locked</span>
                </div>
                <div className="font-black text-slate-700 dark:text-slate-200 mt-1">
                  {activeOcStation.fnum ? `${activeOcStation.fnum} • ` : ''}
                  {activeOcStation.rank} {activeOcStation.name || 'UNASSIGNED OC STATION'}
                </div>
              </div>
            )}

            {activeDutyOfficer?.name && (
              <div className="bg-blue-50 dark:bg-slate-800 border border-blue-200 dark:border-slate-700 rounded-xl p-3 text-xs space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <div className="text-[10px] font-extrabold uppercase text-blue-600 dark:text-blue-400">
                      Active Duty Officer
                    </div>
                    <div className="font-black text-slate-800 dark:text-slate-200 mt-0.5">
                      {activeDutyOfficer.fnum ? `${activeDutyOfficer.fnum} • ` : ''}
                      {activeDutyOfficer.rank} {activeDutyOfficer.name}
                    </div>
                  </div>
                  <span className="bg-blue-600 text-white text-[10px] font-black px-2 py-0.5 rounded uppercase shrink-0">
                    {activeDutyOfficer.cadence || 'DAILY'}
                  </span>
                </div>

                {activeSdConstable?.name && (
                  <div className="pt-1.5 border-t border-blue-200/70 dark:border-slate-700 text-[11px] text-slate-700 dark:text-slate-300">
                    <span className="font-extrabold uppercase text-blue-700 dark:text-blue-400">SD Constable:</span>{' '}
                    {activeSdConstable.fnum ? `${activeSdConstable.fnum} • ` : ''}
                    {activeSdConstable.rank} {activeSdConstable.name}
                  </div>
                )}
              </div>
            )}

            {Array.isArray(activeAdditionalPersonnel) && activeAdditionalPersonnel.length > 0 && (
              <div className="bg-amber-50 dark:bg-slate-800 border border-amber-200 dark:border-amber-700/60 rounded-xl p-3 text-xs space-y-1.5">
                <div className="text-[10px] font-extrabold uppercase text-amber-800 dark:text-amber-400">
                  Additional Shift Personnel ({activeAdditionalPersonnel.length})
                </div>
                <div className="space-y-1">
                  {activeAdditionalPersonnel.map((p, idx) => (
                    <div key={idx} className="text-[11px] text-slate-800 dark:text-slate-200">
                      <span className="font-extrabold uppercase text-amber-900 dark:text-amber-300">
                        {p.responsibility}:
                      </span>{' '}
                      {p.fnum ? `${p.fnum} • ` : ''}
                      {p.rank} {p.name}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Derived SD Ref & Entry Distinction */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                  SD Reference (Serial / Date)
                </label>
                <input
                  type="text"
                  readOnly
                  value={formData.sd_ref}
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 text-xs font-black cursor-not-allowed"
                />
              </div>

              <div>
                <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                  Handover Distinction
                </label>
                <select
                  value={formData.shift_label}
                  onChange={handleDistinctionChange}
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                >
                  {HANDOVER_DISTINCTIONS.map((dist) => (
                    <option key={dist.value} value={dist.value}>{dist.label}</option>
                  ))}
                </select>

              </div>
            </div>

            {/* Autofilled & Locked Jurisdiction */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[10px] font-extrabold text-slate-500 uppercase mb-1">
                  Region (Autofilled)
                </label>
                <input
                  type="text"
                  value={formData.region}
                  disabled
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-bold cursor-not-allowed"
                />
              </div>
              <div>
                <label className="block text-[10px] font-extrabold text-slate-500 uppercase mb-1">
                  Division (Autofilled)
                </label>
                <input
                  type="text"
                  value={formData.division}
                  disabled
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-bold cursor-not-allowed"
                />
              </div>
              <div>
                <label className="block text-[10px] font-extrabold text-slate-500 uppercase mb-1">
                  Station (Autofilled)
                </label>
                <input
                  type="text"
                  value={formData.station}
                  disabled
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-bold cursor-not-allowed"
                />
              </div>
            </div>

            {/* Date & Time */}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                  Date Recorded
                </label>
                <input
                  type="text"
                  value={formData.date_recorded}
                  onChange={(e) => setFormData({ ...formData, date_recorded: e.target.value })}
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                />
              </div>
              <div>
                <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                  Time Recorded
                </label>
                <input
                  type="text"
                  value={formData.time_recorded}
                  onChange={(e) => setFormData({ ...formData, time_recorded: e.target.value })}
                  className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                />
              </div>
            </div>

            {/* Optional Record Item Tags */}
            <div className="space-y-2">
              <label className="block text-[10px] font-extrabold text-slate-500 uppercase">
                For-Record Item Tags (Optional — Not Formal Exhibits)
              </label>
              <div className="flex flex-wrap gap-1.5">
                {CHARGE_OFFICE_ITEM_TAGS.map((tag) => {
                  const active = selectedTags.includes(tag);
                  return (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => toggleTag(tag)}
                      className={`px-2.5 py-1 rounded-lg text-[10px] font-black uppercase border cursor-pointer transition ${
                        active
                          ? 'bg-amber-500 text-slate-950 border-amber-600'
                          : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border-slate-300 dark:border-slate-600'
                      }`}
                    >
                      {active ? '✓ ' : '+ '}
                      {tag}
                    </button>
                  );
                })}
                {customTags.map((tag) => (
                  <span
                    key={tag}
                    className="px-2 py-1 rounded-lg text-[10px] font-black uppercase bg-blue-600 text-white flex items-center gap-1"
                  >
                    {tag}
                    <button
                      type="button"
                      onClick={() => handleRemoveCustomTag(tag)}
                      className="cursor-pointer"
                    >
                      <X size={11} />
                    </button>
                  </span>
                ))}
                <button
                  type="button"
                  onClick={() => setShowCustomInput((prev) => !prev)}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-black uppercase bg-slate-200 dark:bg-slate-700 text-slate-800 dark:text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  <Plus size={11} /> Others / Custom
                </button>
              </div>

              {showCustomInput && (
                <div className="flex items-center gap-2 pt-1">
                  <input
                    type="text"
                    value={customTagDraft}
                    onChange={(e) => setCustomTagDraft(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), handleAddCustomTag())}
                    placeholder="e.g. RADIOS, STAMPS..."
                    className="flex-1 p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                  />
                  <button
                    type="button"
                    onClick={handleAddCustomTag}
                    className="px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold cursor-pointer"
                  >
                    Add
                  </button>
                </div>
              )}
            </div>

            {/* Narrative */}
            <div>
              <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                Detailed Charge Office Facts (Handover / Takeover / Property or Item) *
              </label>
              <textarea
                ref={narrativeTextareaRef}
                rows={5}
                value={formData.handover_narrative}
                onChange={(e) => setFormData({ ...formData, handover_narrative: e.target.value })}

                placeholder="Write full facts of the duty handover, duty takeover, or property/item handed over or received at the Charge Office, including officers involved, descriptions, quantities/serials, and SD remarks..."
                className="w-full p-3 rounded-xl border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs text-slate-900 dark:text-white focus:outline-none focus:border-blue-500"
              />
            </div>

            <button
              type="submit"
              disabled={submitting || isReadOnlyObserver}
              className="w-full py-3 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white font-black text-xs uppercase tracking-wider flex items-center justify-center gap-2 shadow cursor-pointer transition"
            >
              <Send size={14} />
              {submitting ? 'Recording...' : `Record ${formData.shift_label}`}
            </button>
          </form>
        </div>

        {/* Right Ledger */}
        <div className="lg:col-span-7 bg-white dark:bg-slate-900 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden">
          <div className="bg-slate-900 text-white px-5 py-3.5 flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-extrabold uppercase tracking-wider">
              Charge Office Handover Ledger ({filteredHandovers.length})
            </span>

            <div className="flex items-center gap-2 flex-wrap">
              <select
                value={timePeriod}
                onChange={(e) => setTimePeriod(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg bg-slate-800 text-amber-300 text-xs font-bold border border-slate-600 focus:outline-none focus:border-amber-400"
              >
                {TIME_PERIOD_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>

              {isGodMode && (
                <>
                  <select
                    value={filterRegion}
                    onChange={(e) => {
                      setFilterRegion(e.target.value);
                      setFilterStation('ALL STATIONS');
                    }}
                    className="px-2.5 py-1.5 rounded-lg bg-slate-800 text-white text-xs font-bold border border-slate-600"
                  >
                    {distinctRegions.map((reg) => (
                      <option key={reg} value={reg}>{reg}</option>
                    ))}
                  </select>
                  <select
                    value={filterStation}
                    onChange={(e) => setFilterStation(e.target.value)}
                    className="px-2.5 py-1.5 rounded-lg bg-slate-800 text-white text-xs font-bold border border-slate-600"
                  >
                    {distinctStations.map((stn) => (
                      <option key={stn} value={stn}>{stn}</option>
                    ))}
                  </select>
                </>
              )}

              <input
                type="text"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search SD Ref, type, details..."
                className="px-3 py-1.5 rounded-lg bg-slate-800 text-white text-xs border border-slate-600 focus:outline-none focus:border-amber-400"
              />
            </div>
          </div>

          <div className="p-4 space-y-3 max-h-[780px] overflow-y-auto">
            {filteredHandovers.length === 0 ? (
              <p className="text-xs text-slate-500 text-center py-8">
                No Charge Office handover entries match the selected time window or filter.
              </p>
            ) : (
              filteredHandovers.map((item) => (
                <div
                  key={item.id || `${item.sd_ref}-${item.time_recorded}`}
                  className="p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-black text-blue-700 dark:text-blue-400 uppercase">
                        SD REF: {item.sd_ref}
                      </span>
                      <span className="text-[10px] font-black px-2 py-0.5 rounded bg-amber-100 text-amber-900 border border-amber-300 uppercase">
                        {item.shift_label || 'DUTY HANDOVER'}
                      </span>
                      <span className="text-[11px] font-bold text-slate-700 dark:text-slate-300 uppercase">
                        {item.station} ({item.region})
                      </span>
                    </div>
                    <span className="text-[11px] font-mono font-bold text-slate-500 dark:text-slate-400">
                      {item.date_recorded} • {item.time_recorded}
                    </span>
                  </div>

                  <p className="text-xs text-slate-800 dark:text-slate-200 whitespace-pre-line leading-relaxed">
                    {item.handover_narrative}
                  </p>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-slate-200/80 dark:border-slate-700 text-[10px] font-bold text-slate-500 dark:text-slate-400">
                    <span>Signed By / Desk: {item.created_by_account || 'CHARGE_OFFICE'}</span>
                    {item.division && <span>Division: {item.division}</span>}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default ChargeOfficeHandover;
