// src/components/DisciplinaryRecords.jsx
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Scale, PlusCircle, RefreshCw, Search, Calendar, History,
  Edit3, CheckCircle, AlertTriangle, X, Users, Filter
} from 'lucide-react';
import { authFetch } from '../api';

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

const STATUS_DECISION_PRESETS = [
  "PENDING HEARING",
  "UNDER INVESTIGATION",
  "INTERDICTED",
  "SUSPENDED FROM DUTY",
  "CAUTIONED / WARNED",
  "REPRIMANDED",
  "SEVERE REPRIMAND",
  "FINE / SALARY DEDUCTION",
  "CONFINED TO BARRACKS",
  "REDUCED IN RANK / DEMOTED",
  "DISMISSED FROM FORCE",
  "ACQUITTED / CASE DISMISSED",
  "REFERRED TO DPP / COURT",
  "CUSTOM"
];

export default function DisciplinaryRecords({
  currentUser,
  canViewGlobal = false,
  isReadOnlyObserver = false,
  setCurrentPage
}) {
  const role = String(currentUser?.role || '').trim().toUpperCase();
  const pos = String(currentUser?.position || '').trim().toUpperCase();
  const isRegionalCmd =
    ['RPC', 'DEPUTY_RPC', 'D_RPC', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN', 'DEPUTY COMMANDER'].includes(role) ||
    ['RPC', 'REGIONAL COMMANDER', 'REGIONAL HR', 'REGIONAL ADMIN'].some((m) => pos.includes(m));

  const defaultRegion = (currentUser?.region || 'KMP HEADQUARTERS').toUpperCase();
  const defaultStation = (currentUser?.station || '').toUpperCase();

  const [records, setRecords] = useState([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [lookingUp, setLookingUp] = useState(false);
  const [feedback, setFeedback] = useState(null);

  // Filters (Search, Calendar Date Range, Region & Station)
  const [searchTerm, setSearchTerm] = useState('');
  const [filterRegion, setFilterRegion] = useState(canViewGlobal ? 'ALL REGIONS' : defaultRegion);
  const [filterStation, setFilterStation] = useState(
    canViewGlobal || isRegionalCmd ? 'ALL STATIONS' : (defaultStation || 'ALL STATIONS')
  );
  const [dateField, setDateField] = useState('date_charged'); // date_charged | date_recorded
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [showLatestOnly, setShowLatestOnly] = useState(false);

  // Form Mode: NEW vs UPDATE (preserves original row on update)
  const [updateTarget, setUpdateTarget] = useState(null);
  const [historyRootId, setHistoryRootId] = useState(null);

  const blankForm = useCallback(() => ({
    f_num: '',
    rank: '',
    name: '',
    region: defaultRegion,
    station: defaultStation || (REGIONAL_HIERARCHY[defaultRegion]?.[0] || ''),
    unit: defaultStation || '',
    dor: '',
    dcr: '',
    crb: '',
    offence: '',
    date_charged: '',
    status_decision: 'PENDING HEARING',
    status_decision_custom: '',
    remarks: '',
  }), [defaultRegion, defaultStation]);

  const [form, setForm] = useState(blankForm);

  const fetchRecords = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') params.set('region', filterRegion);
      if (filterStation && filterStation !== 'ALL STATIONS') params.set('station', filterStation);
      if (dateFrom) params.set('date_from', dateFrom);
      if (dateTo) params.set('date_to', dateTo);
      params.set('date_field', dateField);
      if (showLatestOnly) params.set('latest_only', 'true');

      const res = await authFetch(`/api/v1/disciplinary-records?${params.toString()}`);
      const data = await res.json().catch(() => []);
      if (!res.ok) throw new Error(data.detail || 'Failed to load disciplinary records.');
      setRecords(Array.isArray(data) ? data : []);
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setLoading(false);
    }
  }, [filterRegion, filterStation, dateFrom, dateTo, dateField, showLatestOnly]);

  useEffect(() => {
    fetchRecords();
  }, [fetchRecords]);

  // Auto-lookup officer particulars from Nominal Roll by Force Number
  const handleLookupOfficer = async () => {
    const clean = form.f_num.trim().toUpperCase();
    if (clean.length < 2) return;
    setLookingUp(true);
    try {
      const res = await authFetch(`/api/v1/disciplinary-records/lookup-officer?f_num=${encodeURIComponent(clean)}`);
      if (!res.ok) return;
      const data = await res.json();
      if (data?.found) {
        setForm((prev) => ({
          ...prev,
          rank: data.rank || prev.rank,
          name: data.name || prev.name,
          region: canViewGlobal && data.region ? data.region : prev.region,
          station: (canViewGlobal || isRegionalCmd) && data.station ? data.station : prev.station,
          unit: data.unit || data.station || prev.unit,
        }));
      }
    } catch {
      // non-blocking lookup
    } finally {
      setLookingUp(false);
    }
  };

  const handleLoadForUpdate = (rec) => {
    const upperStatus = String(rec.status_decision || '').trim().toUpperCase();
    const isPreset = STATUS_DECISION_PRESETS.includes(upperStatus) && upperStatus !== 'CUSTOM';

    setUpdateTarget(rec);
    setFeedback(null);
    setForm({
      f_num: rec.f_num || '',
      rank: rec.rank || '',
      name: rec.name || '',
      region: (rec.region || defaultRegion).toUpperCase(),
      station: (rec.station || defaultStation).toUpperCase(),
      unit: rec.unit || rec.station || '',
      dor: rec.dor || '',
      dcr: rec.dcr || '',
      crb: rec.crb || '',
      offence: rec.offence || '',
      date_charged: rec.date_charged || '',
      status_decision: isPreset ? upperStatus : 'CUSTOM',
      status_decision_custom: isPreset ? '' : upperStatus,
      remarks: rec.remarks || '',
    });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const handleCancelUpdate = () => {
    setUpdateTarget(null);
    setForm(blankForm());
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isReadOnlyObserver) return;

    const resolvedStatus =
      form.status_decision === 'CUSTOM'
        ? form.status_decision_custom.trim().toUpperCase()
        : form.status_decision;

    if (!resolvedStatus) {
      setFeedback({ type: 'error', text: 'Please specify Status / Decision.' });
      return;
    }

    setSubmitting(true);
    setFeedback(null);
    try {
      const payload = {
        f_num: form.f_num.trim().toUpperCase(),
        rank: form.rank.trim().toUpperCase(),
        name: form.name.trim().toUpperCase(),
        region: form.region.trim().toUpperCase(),
        station: (form.station || form.unit).trim().toUpperCase(),
        unit: form.unit.trim().toUpperCase(),
        dor: form.dor.trim().toUpperCase() || null,
        dcr: form.dcr.trim().toUpperCase() || null,
        crb: form.crb.trim().toUpperCase() || null,
        offence: form.offence.trim().toUpperCase(),
        date_charged: form.date_charged,
        status_decision: resolvedStatus,
        remarks: form.remarks.trim() || null,
      };

      const url = updateTarget
        ? `/api/v1/disciplinary-records/${updateTarget.id}/update`
        : '/api/v1/disciplinary-records';

      const res = await authFetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to save disciplinary record.');

      setFeedback({
        type: 'ok',
        text: updateTarget
          ? `UPDATE v${data.version_no} logged as S/N #${data.sn} (Original #${data.root_record_id} preserved intact).`
          : `NEW disciplinary record S/N #${data.sn} saved for ${data.f_num} ${data.rank} ${data.name}.`,
      });
      setUpdateTarget(null);
      setForm(blankForm());
      fetchRecords();
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setSubmitting(false);
    }
  };

  // Distinct Region & Station filter lists matching existing hierarchy
  const regionOptions = useMemo(() => {
    const s = new Set([...Object.keys(REGIONAL_HIERARCHY), ...records.map((r) => (r.region || '').toUpperCase()).filter(Boolean)]);
    return ['ALL REGIONS', ...Array.from(s).sort()];
  }, [records]);

  const stationFilterOptions = useMemo(() => {
    const base =
      filterRegion === 'ALL REGIONS'
        ? Object.values(REGIONAL_HIERARCHY).flat()
        : (REGIONAL_HIERARCHY[filterRegion] || []);
    const fromData = records
      .filter((r) => filterRegion === 'ALL REGIONS' || (r.region || '').toUpperCase() === filterRegion)
      .flatMap((r) => [r.station, r.unit])
      .map((v) => String(v || '').trim().toUpperCase())
      .filter(Boolean);
    return ['ALL STATIONS', ...Array.from(new Set([...base, ...fromData])).sort()];
  }, [filterRegion, records]);

  const formStations = useMemo(() => {
    return REGIONAL_HIERARCHY[form.region] || [defaultStation].filter(Boolean);
  }, [form.region, defaultStation]);

  // Client-side instant search across all requested fields
  const visibleRecords = useMemo(() => {
    const q = searchTerm.trim().toUpperCase();
    if (!q) return records;
    return records.filter((r) =>
      [
        r.sn, r.f_num, r.rank, r.name, r.unit, r.station, r.region,
        r.dor, r.dcr, r.crb, r.offence, r.date_charged, r.status_decision,
        r.entered_by, r.entry_mode
      ].some((v) => String(v || '').toUpperCase().includes(q))
    );
  }, [records, searchTerm]);

  const historyChain = useMemo(() => {
    if (!historyRootId) return [];
    return records
      .filter((r) => (r.root_record_id || r.id) === historyRootId)
      .sort((a, b) => (a.version_no || 1) - (b.version_no || 1));
  }, [records, historyRootId]);

  return (
    <div className="p-4 md:p-6 max-w-[1600px] mx-auto space-y-5 font-[Tahoma] text-slate-900 dark:text-slate-100 relative z-10 animate-in fade-in duration-300">
      {/* Header */}
      <div className="bg-slate-900 text-white px-5 py-4 rounded-2xl shadow-lg border border-slate-700 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <Scale className="text-amber-400" size={20} />
            <h1 className="text-base md:text-lg font-black uppercase tracking-wider">
              Nominal Roll — Disciplinary Records
            </h1>
            <span className="bg-amber-500/20 text-amber-300 border border-amber-400/40 text-[10px] font-black px-2.5 py-0.5 rounded-full uppercase">
              Immutable Audit Versioning
            </span>
          </div>
          <p className="text-[11px] text-slate-300 mt-0.5">
            Independent disciplinary ledger tracking DOR, DCR, CRB, charges, and decisions — updates preserve every original entry.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={fetchRecords}
            className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg text-xs font-bold border border-slate-600 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
          {typeof setCurrentPage === 'function' && (
            <button
              type="button"
              onClick={() => setCurrentPage('nominal-roll')}
              className="px-3 py-1.5 bg-purple-600 hover:bg-purple-500 text-white rounded-lg text-xs font-bold flex items-center gap-1.5 cursor-pointer"
            >
              <Users size={13} /> Nominal Roll
            </button>
          )}
        </div>
      </div>

      {feedback && (
        <div
          className={`p-3 rounded-xl text-xs font-bold border flex items-center gap-2 ${
            feedback.type === 'error'
              ? 'bg-red-50 border-red-300 text-red-800'
              : 'bg-emerald-50 border-emerald-300 text-emerald-800'
          }`}
        >
          {feedback.type === 'error' ? <AlertTriangle size={15} /> : <CheckCircle size={15} />}
          <span>{feedback.text}</span>
        </div>
      )}

      {/* NEW / UPDATE Entry Form */}
      {!isReadOnlyObserver && (
        <form
          onSubmit={handleSubmit}
          className={`bg-white dark:bg-slate-900 rounded-2xl border shadow-sm overflow-hidden ${
            updateTarget
              ? 'border-amber-400 dark:border-amber-500 ring-1 ring-amber-400/50'
              : 'border-slate-200 dark:border-slate-700'
          }`}
        >
          <div
            className={`px-5 py-3 flex flex-wrap items-center justify-between gap-2 text-white ${
              updateTarget ? 'bg-amber-700' : 'bg-slate-900'
            }`}
          >
            <span className="text-xs font-black uppercase tracking-wider flex items-center gap-2">
              {updateTarget ? <Edit3 size={15} /> : <PlusCircle size={15} className="text-amber-400" />}
              {updateTarget
                ? `UPDATE MODE — Appending Version v${(updateTarget.version_no || 1) + 1} (Original S/N #${updateTarget.root_record_id || updateTarget.id} Preserved Intact)`
                : 'NEW DISCIPLINARY RECORD ENTRY'}
            </span>
            {updateTarget && (
              <button
                type="button"
                onClick={handleCancelUpdate}
                className="px-2.5 py-1 rounded bg-slate-950/60 hover:bg-slate-950 text-white text-[10px] font-black uppercase flex items-center gap-1 cursor-pointer"
              >
                <X size={12} /> Switch Back to NEW
              </button>
            )}
          </div>

          <div className="p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Force Number (F/No) *
              </label>
              <div className="flex gap-1.5">
                <input
                  required
                  value={form.f_num}
                  onChange={(e) => setForm({ ...form, f_num: e.target.value.toUpperCase() })}
                  onBlur={handleLookupOfficer}
                  placeholder="e.g. 63034 / A/2408"
                  className="flex-1 p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
                />
                <button
                  type="button"
                  onClick={handleLookupOfficer}
                  disabled={lookingUp}
                  className="px-2.5 py-2 rounded-lg bg-slate-800 hover:bg-blue-700 text-white text-[10px] font-bold uppercase cursor-pointer shrink-0"
                  title="Auto-fill from Nominal Roll"
                >
                  {lookingUp ? '...' : 'Lookup'}
                </button>
              </div>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Rank *
              </label>
              <input
                required
                value={form.rank}
                onChange={(e) => setForm({ ...form, rank: e.target.value.toUpperCase() })}
                placeholder="e.g. PC, CPL, SGT, AIP"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Full Name *
              </label>
              <input
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value.toUpperCase() })}
                placeholder="Officer Full Name"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Unit *
              </label>
              <input
                required
                value={form.unit}
                onChange={(e) => setForm({ ...form, unit: e.target.value.toUpperCase() })}
                placeholder="Station / Squad / Unit"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Region *
              </label>
              <select
                value={form.region}
                disabled={!canViewGlobal}
                onChange={(e) => {
                  const nextReg = e.target.value;
                  const firstStn = REGIONAL_HIERARCHY[nextReg]?.[0] || '';
                  setForm({ ...form, region: nextReg, station: firstStn, unit: form.unit || firstStn });
                }}
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              >
                {Object.keys(REGIONAL_HIERARCHY).map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Station / Division *
              </label>
              <select
                value={form.station}
                disabled={!canViewGlobal && !isRegionalCmd}
                onChange={(e) => setForm({ ...form, station: e.target.value, unit: form.unit || e.target.value })}
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              >
                {!formStations.includes(form.station) && form.station && (
                  <option value={form.station}>{form.station}</option>
                )}
                {formStations.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                DOR (Disciplinary Order Ref)
              </label>
              <input
                value={form.dor}
                onChange={(e) => setForm({ ...form, dor: e.target.value.toUpperCase() })}
                placeholder="e.g. DOR/014/2026"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-mono font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                DCR (Disciplinary Case Ref)
              </label>
              <input
                value={form.dcr}
                onChange={(e) => setForm({ ...form, dcr: e.target.value.toUpperCase() })}
                placeholder="e.g. DCR/022/2026"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-mono font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                CRB (If Criminal Case Exists)
              </label>
              <input
                value={form.crb}
                onChange={(e) => setForm({ ...form, crb: e.target.value.toUpperCase() })}
                placeholder="e.g. CRB/109/2026"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-mono font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Date Charged *
              </label>
              <input
                required
                type="date"
                value={form.date_charged}
                onChange={(e) => setForm({ ...form, date_charged: e.target.value })}
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              />
            </div>

            <div className="sm:col-span-2">
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Status / Decision *
              </label>
              <div className="flex gap-2">
                <select
                  value={form.status_decision}
                  onChange={(e) => setForm({ ...form, status_decision: e.target.value })}
                  className="flex-1 p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
                >
                  {STATUS_DECISION_PRESETS.map((st) => (
                    <option key={st} value={st}>{st}</option>
                  ))}
                </select>
                {form.status_decision === 'CUSTOM' && (
                  <input
                    required
                    value={form.status_decision_custom}
                    onChange={(e) => setForm({ ...form, status_decision_custom: e.target.value.toUpperCase() })}
                    placeholder="Specify custom status/decision..."
                    className="flex-1 p-2 rounded-lg border border-amber-400 bg-amber-50 dark:bg-slate-950 font-bold"
                  />
                )}
              </div>
            </div>

            <div className="sm:col-span-2 lg:col-span-3">
              <label className="block text-[10px] font-black uppercase text-slate-600 dark:text-slate-300 mb-1">
                Offence / Particulars of Charge *
              </label>
              <input
                required
                value={form.offence}
                onChange={(e) => setForm({ ...form, offence: e.target.value.toUpperCase() })}
                placeholder="e.g. ABSENCE FROM DUTY WITHOUT LEAVE / DISOBEDIENCE OF LAWFUL ORDERS..."
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
              />
            </div>

            <div className="flex items-end">
              <button
                type="submit"
                disabled={submitting}
                className={`w-full py-2.5 px-4 rounded-xl text-white font-black text-xs uppercase tracking-wider shadow cursor-pointer transition ${
                  updateTarget
                    ? 'bg-amber-600 hover:bg-amber-500'
                    : 'bg-blue-700 hover:bg-blue-600'
                }`}
              >
                {submitting
                  ? 'Saving...'
                  : updateTarget
                  ? `Save Update (Keep Original #${updateTarget.root_record_id || updateTarget.id})`
                  : 'Save New Disciplinary Record'}
              </button>
            </div>
          </div>
        </form>
      )}

      {/* Filters Toolbar: Search + Calendar Date Filter + Region & Station Filters */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-700 p-4 shadow-sm space-y-3">
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-6 gap-2.5 text-xs items-end">
          {/* Search Bar */}
          <div className="lg:col-span-2">
            <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">
              Search Records
            </label>
            <div className="relative">
              <Search size={14} className="absolute left-2.5 top-2.5 text-slate-400" />
              <input
                type="search"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search F/No, Name, DOR, DCR, CRB, Offence, Decision..."
                className="w-full pl-8 pr-3 py-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-medium"
              />
            </div>
          </div>

          {/* Region Filter */}
          <div>
            <label className="block text-[10px] font-black uppercase text-slate-500 mb-1 flex items-center gap-1">
              <Filter size={11} /> Region
            </label>
            <select
              value={filterRegion}
              disabled={!canViewGlobal}
              onChange={(e) => {
                setFilterRegion(e.target.value);
                setFilterStation('ALL STATIONS');
              }}
              className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
            >
              {regionOptions.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </div>

          {/* Station Filter */}
          <div>
            <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">
              Station / Unit
            </label>
            <select
              value={filterStation}
              disabled={!canViewGlobal && !isRegionalCmd}
              onChange={(e) => setFilterStation(e.target.value)}
              className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
            >
              {stationFilterOptions.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
          </div>

          {/* Calendar Date Filter (From -> To) */}
          <div>
            <label className="block text-[10px] font-black uppercase text-slate-500 mb-1 flex items-center gap-1">
              <Calendar size={11} /> From ({dateField === 'date_charged' ? 'Charged' : 'Entered'})
            </label>
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
            />
          </div>

          <div>
            <label className="block text-[10px] font-black uppercase text-slate-500 mb-1 flex items-center gap-1">
              <Calendar size={11} /> To
            </label>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 font-bold"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100 dark:border-slate-800 text-[11px]">
          <div className="flex items-center gap-3 flex-wrap">
            <div className="flex items-center gap-1.5">
              <span className="text-[10px] font-black uppercase text-slate-500">Calendar Basis:</span>
              <select
                value={dateField}
                onChange={(e) => setDateField(e.target.value)}
                className="px-2 py-1 rounded border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 text-[11px] font-bold"
              >
                <option value="date_charged">Date Charged</option>
                <option value="date_recorded">Date Entered</option>
              </select>
            </div>

            <label className="flex items-center gap-1.5 font-bold text-slate-600 dark:text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={showLatestOnly}
                onChange={(e) => setShowLatestOnly(e.target.checked)}
                className="w-3.5 h-3.5 accent-blue-600"
              />
              <span>Show Latest Version Only (uncheck to view Original + All Updates)</span>
            </label>
          </div>

          {(dateFrom || dateTo || searchTerm) && (
            <button
              type="button"
              onClick={() => {
                setSearchTerm('');
                setDateFrom('');
                setDateTo('');
              }}
              className="text-[10px] font-black uppercase text-red-600 hover:underline cursor-pointer"
            >
              Clear Date &amp; Search Filters
            </button>
          )}
        </div>
      </div>

      {/* Ledger Table */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-700 shadow-sm overflow-hidden">
        <div className="bg-slate-900 text-white px-5 py-3 flex items-center justify-between">
          <span className="text-xs font-black uppercase tracking-wider">
            Disciplinary Records Register ({visibleRecords.length})
          </span>
          <span className="text-[10px] text-amber-300 font-bold uppercase">
            Original entries are permanently locked — Updates append new versions
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-[11px]">
            <thead className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 uppercase font-black">
              <tr>
                <th className="p-2.5 text-center">S/N</th>
                <th className="p-2.5 text-left">F/No</th>
                <th className="p-2.5 text-left">Rank</th>
                <th className="p-2.5 text-left">Name</th>
                <th className="p-2.5 text-left">Unit</th>
                <th className="p-2.5 text-left">DOR</th>
                <th className="p-2.5 text-left">DCR</th>
                <th className="p-2.5 text-left">CRB</th>
                <th className="p-2.5 text-left">Offence</th>
                <th className="p-2.5 text-left">Date Charged</th>
                <th className="p-2.5 text-left">Status / Decision</th>
                <th className="p-2.5 text-left">Entered By</th>
                <th className="p-2.5 text-left">Date &amp; Time</th>
                <th className="p-2.5 text-center">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {visibleRecords.map((rec) => {
                const isUpdate = rec.entry_mode === 'UPDATE';
                const rootId = rec.root_record_id || rec.id;

                return (
                  <tr
                    key={rec.id}
                    className={`hover:bg-blue-50/50 dark:hover:bg-slate-800/60 ${
                      !rec.is_latest ? 'opacity-80 bg-slate-50/70 dark:bg-slate-900/40' : ''
                    }`}
                  >
                    <td className="p-2.5 text-center font-mono font-bold whitespace-nowrap">
                      <div>#{rec.sn}</div>
                      <span
                        className={`inline-block mt-0.5 px-1.5 py-0.5 rounded text-[9px] font-black uppercase ${
                          isUpdate
                            ? 'bg-amber-100 text-amber-800 border border-amber-300'
                            : 'bg-blue-100 text-blue-800 border border-blue-300'
                        }`}
                      >
                        {isUpdate ? `UPD v${rec.version_no} (Orig #${rootId})` : `NEW v1`}
                      </span>
                    </td>
                    <td className="p-2.5 font-mono font-black text-blue-700 dark:text-blue-400 whitespace-nowrap">{rec.f_num}</td>
                    <td className="p-2.5 font-bold whitespace-nowrap">{rec.rank}</td>
                    <td className="p-2.5 font-extrabold whitespace-nowrap">{rec.name}</td>
                    <td className="p-2.5">
                      <div className="font-bold">{rec.unit}</div>
                      <div className="text-[9px] text-slate-500">{rec.region} • {rec.station}</div>
                    </td>
                    <td className="p-2.5 font-mono whitespace-nowrap">{rec.dor || '—'}</td>
                    <td className="p-2.5 font-mono whitespace-nowrap">{rec.dcr || '—'}</td>
                    <td className="p-2.5 font-mono whitespace-nowrap">{rec.crb || '—'}</td>
                    <td className="p-2.5 max-w-[220px] whitespace-normal font-semibold">{rec.offence}</td>
                    <td className="p-2.5 font-mono font-bold whitespace-nowrap">{rec.date_charged}</td>
                    <td className="p-2.5">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-black uppercase bg-slate-200 dark:bg-slate-800 text-slate-900 dark:text-amber-300 whitespace-nowrap">
                        {rec.status_decision}
                      </span>
                    </td>
                    <td className="p-2.5 text-[10px] font-bold text-slate-600 dark:text-slate-300 whitespace-nowrap">
                      {rec.entered_by}
                    </td>
                    <td className="p-2.5 font-mono text-[10px] text-slate-500 whitespace-nowrap">
                      {rec.date_recorded}<br />{rec.time_recorded}
                    </td>
                    <td className="p-2.5 text-center whitespace-nowrap">
                      <div className="flex items-center justify-center gap-1.5">
                        {!isReadOnlyObserver && (
                          <button
                            type="button"
                            onClick={() => handleLoadForUpdate(rec)}
                            className="px-2 py-1 rounded bg-amber-500 hover:bg-amber-600 text-slate-950 text-[10px] font-black uppercase cursor-pointer"
                            title="Append a new UPDATE without overwriting this original record"
                          >
                            Update
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setHistoryRootId(rootId)}
                          className="p-1.5 rounded bg-slate-200 dark:bg-slate-800 hover:bg-blue-600 hover:text-white text-slate-700 dark:text-slate-200 cursor-pointer"
                          title="View Original + Update Trail"
                        >
                          <History size={13} />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}

              {visibleRecords.length === 0 && (
                <tr>
                  <td colSpan={14} className="p-8 text-center text-slate-400 font-bold">
                    {loading ? 'Loading disciplinary records...' : 'No disciplinary records match the active filters.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Audit Trail Modal (Original v1 -> Updates v2, v3...) */}
      {historyRootId && (
        <div
          className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[300] flex items-center justify-center p-4"
          onClick={() => setHistoryRootId(null)}
        >
          <div
            className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-300 dark:border-slate-700 shadow-2xl max-w-3xl w-full max-h-[85vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-slate-900 text-white px-5 py-3.5 flex items-center justify-between">
              <div className="text-xs font-black uppercase tracking-wider flex items-center gap-2">
                <History size={16} className="text-amber-400" />
                Complete Version Trail — Original Record #{historyRootId}
              </div>
              <button
                type="button"
                onClick={() => setHistoryRootId(null)}
                className="p-1 rounded hover:bg-slate-800 cursor-pointer"
              >
                <X size={18} />
              </button>
            </div>
            <div className="p-4 overflow-y-auto space-y-3 text-xs">
              {historyChain.map((item) => (
                <div
                  key={item.id}
                  className={`p-3.5 rounded-xl border space-y-1.5 ${
                    item.entry_mode === 'NEW'
                      ? 'bg-blue-50/70 dark:bg-blue-950/30 border-blue-300 dark:border-blue-800'
                      : 'bg-amber-50/70 dark:bg-amber-950/20 border-amber-300 dark:border-amber-800'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-black uppercase text-slate-900 dark:text-white">
                      {item.entry_mode === 'NEW' ? 'ORIGINAL ENTRY (v1)' : `UPDATE (v${item.version_no})`} — S/N #{item.sn}
                    </span>
                    <span className="font-mono text-[10px] text-slate-500">
                      {item.date_recorded} • {item.time_recorded} • By {item.entered_by}
                    </span>
                  </div>
                  <div className="font-bold">
                    {item.f_num} {item.rank} {item.name} — {item.unit} ({item.region})
                  </div>
                  <div className="text-[11px] font-mono">
                    DOR: {item.dor || '—'} | DCR: {item.dcr || '—'} | CRB: {item.crb || '—'} | Charged: {item.date_charged}
                  </div>
                  <div className="text-[11px]">
                    <strong>Offence:</strong> {item.offence}
                  </div>
                  <div className="text-[11px]">
                    <strong>Status / Decision:</strong>{' '}
                    <span className="font-black text-emerald-700 dark:text-emerald-400">{item.status_decision}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
