import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Siren, PlusCircle, RefreshCw, Download, Search, Clock, ShieldAlert,
  CheckCircle, AlertTriangle, Maximize2, Minimize2, Edit, RotateCcw, Save
} from 'lucide-react';
import { authFetch } from './api';

const ERU_REPORT_CATEGORIES = [
  'ACCIDENT CASUALTY EVACUATION',
  'CRIMINAL ACTIVITY',
  'FIRE',
  'PUBLIC DISORDER',
  'TERRITORIAL SUPPORT',
  'ESCORT DUTY',
  'MEDICAL EVACUATION',
  'FALSE ALARM'
];

const REGIONAL_UNITS = {
  'KMP NORTH': [
    'KMP NORTH HEADQUARTERS', 'KAWEMPE', 'KAKIRI', 'KASANGATI',
    'MATUGGA', 'NANSANA', 'OLD KAMPALA', 'WAKISO', 'WANDEGEYA'
  ],
  'KMP EAST': [
    'KMP EAST HEADQUARTERS', 'JINJA ROAD', 'KIRA', 'KIRA DIV',
    'KIRA ROAD', 'MUKONO', 'NAGGALAMA', 'SEETA'
  ],
  'KMP SOUTH': [
    'KMP SOUTH HEADQUARTERS', 'NATEETE', 'CPS KAMPALA', 'PARLIAMENT',
    'ENTEBBE', 'KABALAGALA', 'KAJJANSI', 'KASENYI', 'KATWE', 'KYENGERA', 'NSANGI'
  ],
  'KMP HEADQUARTERS': [
    'KMP HEADQUARTERS', 'KMP CID', 'KMP TRAFFIC', 'KMP ICT',
    'KMP FLYING SQUAD', 'KMP CRIME INTELLIGENCE'
  ],
  'POLICE HEADQUARTERS': [
    'NAGURU', 'OPERATIONS', 'CRIME INTELLIGENCE', 'CID',
    'LOGISTICS & ENGINEERING', 'ICT', 'CT', 'FIRE & RESCUE'
  ]
};

const PERIOD_OPTIONS = [
  { value: 'TODAY', label: 'Today' },
  { value: 'YESTERDAY', label: 'Yesterday' },
  { value: '7_DAYS', label: 'Last 7 Days' },
  { value: '30_DAYS', label: 'Last 30 Days' },
  { value: '90_DAYS', label: 'Last 90 Days' },
  { value: '1_YEAR', label: 'Last 1 Year' },
  { value: 'ALL', label: 'All Dates' }
];

const CATEGORY_BADGE_STYLES = {
  'ACCIDENT CASUALTY EVACUATION': 'bg-amber-100 text-amber-800 border-amber-300',
  'CRIMINAL ACTIVITY': 'bg-red-100 text-red-800 border-red-300',
  'FIRE': 'bg-orange-100 text-orange-800 border-orange-300',
  'PUBLIC DISORDER': 'bg-purple-100 text-purple-800 border-purple-300',
  'TERRITORIAL SUPPORT': 'bg-blue-100 text-blue-800 border-blue-300',
  'ESCORT DUTY': 'bg-indigo-100 text-indigo-800 border-indigo-300',
  'MEDICAL EVACUATION': 'bg-emerald-100 text-emerald-800 border-emerald-300',
  'FALSE ALARM': 'bg-slate-200 text-slate-700 border-slate-400'
};

const parseClockToMinutes = (val = '') => {
  const cleaned = String(val || '')
    .trim()
    .toUpperCase()
    .replace(/\s*(HRS|HR|H)\s*$/, '')
    .replace(':', '')
    .trim();
  if (!/^\d{3,4}$/.test(cleaned)) return null;
  const pad = cleaned.padStart(4, '0');
  const hh = Number(pad.slice(0, 2));
  const mm = Number(pad.slice(2, 4));
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59) return null;
  return hh * 60 + mm;
};

const computeMinutesToScene = (reportedTime, actualResponseTime) => {
  const repMin = parseClockToMinutes(reportedTime);
  const arrMin = parseClockToMinutes(actualResponseTime);
  if (repMin === null || arrMin === null) return null;
  const diff = arrMin - repMin;
  return diff < 0 ? diff + 1440 : diff;
};

const todayEAT = () => {
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Africa/Nairobi',
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
    }).format(new Date());
  } catch {
    const d = new Date();
    return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}`;
  }
};

const nowActualTimeEAT = () => {
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Africa/Nairobi',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(new Date());
    const h = parts.find((p) => p.type === 'hour')?.value ?? '00';
    const m = parts.find((p) => p.type === 'minute')?.value ?? '00';
    return `${h}${m}hrs`;
  } catch {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, '0')}${String(d.getMinutes()).padStart(2, '0')}hrs`;
  }
};

const Eru999 = ({ currentUser, isReadOnlyObserver = false }) => {
  const defaultRegion = Object.keys(REGIONAL_UNITS).includes(String(currentUser?.region || '').toUpperCase())
    ? String(currentUser.region).toUpperCase()
    : 'KMP HEADQUARTERS';
  const defaultUnit = REGIONAL_UNITS[defaultRegion]?.[0] || 'KMP HEADQUARTERS';

  const makeBlankForm = useCallback((reg = defaultRegion, unit = defaultUnit) => ({
    date: todayEAT(),
    time_of_reporting: nowActualTimeEAT(),
    eru_ref: '',
    category: 'CRIMINAL ACTIVITY',
    incident: '',
    place_location: '',
    response_time: '',
    action_taken: '',
    responsible_officer: '',
    region: reg,
    unit: unit,
    patrol_vehicle: ''
  }), [defaultRegion, defaultUnit]);

  const [form, setForm] = useState(() => makeBlankForm());
  const [customCategory, setCustomCategory] = useState('');
  const [editingId, setEditingId] = useState(null);
  const [isLedgerExpanded, setIsLedgerExpanded] = useState(false);


  const [incidents, setIncidents] = useState([]);
  const [metrics, setMetrics] = useState({
    total_incidents: 0,
    today_incidents: 0,
    crime_scene_dispatches: 0,
    accident_scene_dispatches: 0,
    false_alarms: 0,
    avg_response_minutes: 0,
    fastest_response_minutes: 0,
    by_category: {}
  });

  // Filters: Calendar / Date range, Period, Region, Unit, Category, Search
  const [filterRegion, setFilterRegion] = useState('ALL REGIONS');
  const [filterUnit, setFilterUnit] = useState('ALL UNITS');
  const [filterCategory, setFilterCategory] = useState('ALL');
  const [period, setPeriod] = useState('30_DAYS');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [search, setSearch] = useState('');

  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const liveResponseMinutes = useMemo(
    () => computeMinutesToScene(form.time_of_reporting, form.response_time),
    [form.time_of_reporting, form.response_time]
  );

  const buildQueryString = useCallback(() => {
    const params = new URLSearchParams();
    if (filterRegion && filterRegion !== 'ALL REGIONS') params.set('region', filterRegion);
    if (filterUnit && filterUnit !== 'ALL UNITS') params.set('unit', filterUnit);
    if (filterCategory && filterCategory !== 'ALL') params.set('category', filterCategory);
    if (dateFrom || dateTo) {
      params.set('period', 'ALL');
      if (dateFrom) params.set('date_from', dateFrom);
      if (dateTo) params.set('date_to', dateTo);
    } else if (period) {
      params.set('period', period);
    }
    if (search.trim()) params.set('search', search.trim());
    return params.toString();
  }, [filterRegion, filterUnit, filterCategory, period, dateFrom, dateTo, search]);

  const fetchNextRef = useCallback(async (reg, un, dtStr) => {
    try {
      const qs = new URLSearchParams({
        region: reg || 'KMP HEADQUARTERS',
        unit: un || '999',
        date: dtStr || todayEAT()
      });
      const res = await authFetch(`/api/v1/eru-999/next-ref?${qs.toString()}`);
      if (res.ok) {
        const data = await res.json();
        if (data?.eru_ref) {
          setForm((prev) => ({ ...prev, eru_ref: data.eru_ref }));
        }
      }
    } catch {
      // ignore transient error
    }
  }, []);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const qs = buildQueryString();
      const [resList, resMetrics] = await Promise.all([
        authFetch(`/api/v1/eru-999/incidents?${qs}`).catch(() => null),
        authFetch(`/api/v1/eru-999/metrics?${qs}`).catch(() => null)
      ]);

      if (resList && resList.ok) {
        const list = await resList.json();
        setIncidents(Array.isArray(list) ? list : []);
      }
      if (resMetrics && resMetrics.ok) {
        const m = await resMetrics.json();
        setMetrics(m);
      }
    } finally {
      setLoading(false);
    }
  }, [buildQueryString]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!editingId) {
      fetchNextRef(form.region, form.unit, form.date);
    }
  }, [editingId, form.region, form.unit, form.date, fetchNextRef]);

  const handleRegionChange = (nextReg) => {
    const firstUnit = REGIONAL_UNITS[nextReg]?.[0] || '';
    setForm((prev) => ({ ...prev, region: nextReg, unit: firstUnit }));
  };

  const handleResetToNew = useCallback(() => {
    setEditingId(null);
    setCustomCategory('');
    setFeedback(null);
    const nextReg = form.region || defaultRegion;
    const nextUnit = form.unit || defaultUnit;
    setForm(makeBlankForm(nextReg, nextUnit));
    fetchNextRef(nextReg, nextUnit, todayEAT());
  }, [form.region, form.unit, defaultRegion, defaultUnit, makeBlankForm, fetchNextRef]);


  const handleStartEdit = (row) => {
    if (isReadOnlyObserver) return;
    setEditingId(row.id);
    setIsLedgerExpanded(false);
    setFeedback({
      type: 'info',
      text: `Editing ${row.eru_ref} — modify category or facts below and click Update Entry.`
    });
    const rowReg = Object.keys(REGIONAL_UNITS).includes(String(row.region || '').toUpperCase())
      ? String(row.region).toUpperCase()
      : defaultRegion;
    const rowCat = String(row.category || 'CRIMINAL ACTIVITY').trim().toUpperCase();
    const isPresetCat = ERU_REPORT_CATEGORIES.includes(rowCat);
    setCustomCategory(isPresetCat ? '' : rowCat);

    setForm({
      date: row.date || todayEAT(),
      time_of_reporting: row.time_of_reporting || '',
      eru_ref: row.eru_ref || '',
      category: isPresetCat ? rowCat : 'CUSTOM',

      incident: row.incident || '',
      place_location: row.place_location || '',
      response_time: row.response_time || '',
      action_taken: row.action_taken || '',
      responsible_officer: row.responsible_officer || '',
      region: rowReg,
      unit: row.unit || REGIONAL_UNITS[rowReg]?.[0] || '',
      patrol_vehicle: row.patrol_vehicle || ''
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isReadOnlyObserver || submitting) return;

    setSubmitting(true);
    setFeedback(null);
    const isUpdating = Boolean(editingId);
    try {
      const endpoint = isUpdating
        ? `/api/v1/eru-999/incidents/${editingId}`
        : '/api/v1/eru-999/incidents';
      const method = isUpdating ? 'PUT' : 'POST';

      const resolvedCategory =
        form.category === 'CUSTOM'
          ? customCategory.trim().toUpperCase()
          : form.category;

      if (!resolvedCategory) {
        throw new Error('Please type a custom report/response category.');
      }

      const res = await authFetch(endpoint, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...form, category: resolvedCategory })
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Failed to ${isUpdating ? 'update' : 'log'} 999 ERU incident.`);
      }

      setFeedback({
        type: 'success',
        text: isUpdating
          ? `Updated ${data.eru_ref} [${data.category}] — Response: ${data.response_time_display || data.response_time}`
          : `Logged ${data.eru_ref} [${data.category}] — Response: ${data.response_time_display || data.response_time}`
      });

      setEditingId(null);
      setCustomCategory('');
      const keepReg = form.region;
      const keepUnit = form.unit;
      setForm(makeBlankForm(keepReg, keepUnit));
      await loadData();
      await fetchNextRef(keepReg, keepUnit, todayEAT());
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setSubmitting(false);
    }
  };

  const handleExportXlsx = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const qs = buildQueryString();
      const res = await authFetch(`/api/v1/eru-999/export?${qs}`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Export failed (HTTP ${res.status})`);
      }
      const disp = res.headers.get('Content-Disposition') || '';
      const match = disp.match(/filename="?([^";]+)"?/i);
      const filename = match?.[1] || `999_ERU_INCIDENTS.xlsx`;

      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
      }, 1500);
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setExporting(false);
    }
  };

  const allLedgerCategories = useMemo(() => {
    const extras = new Set();
    Object.keys(metrics?.by_category || {}).forEach((c) => {
      const clean = String(c || '').trim().toUpperCase();
      if (clean && !ERU_REPORT_CATEGORIES.includes(clean)) extras.add(clean);
    });
    incidents.forEach((row) => {
      const clean = String(row?.category || '').trim().toUpperCase();
      if (clean && !ERU_REPORT_CATEGORIES.includes(clean)) extras.add(clean);
    });
    return [...ERU_REPORT_CATEGORIES, ...Array.from(extras).sort()];
  }, [metrics?.by_category, incidents]);


  const availableFilterUnits = useMemo(() => {
    if (filterRegion === 'ALL REGIONS') {
      return ['ALL UNITS', ...Array.from(new Set(Object.values(REGIONAL_UNITS).flat())).sort()];
    }
    return ['ALL UNITS', ...(REGIONAL_UNITS[filterRegion] || [])];
  }, [filterRegion]);

  const renderLedgerContent = () => (
    <>
      {/* Compact Category Filter Pills inside Ledger */}
      <div className="px-3 py-2 bg-slate-50 dark:bg-slate-800/70 border-b border-slate-200 dark:border-slate-700 flex flex-wrap items-center gap-1">
        <button
          type="button"
          onClick={() => setFilterCategory('ALL')}
          className={`px-2 py-0.5 rounded-full text-[9px] font-black uppercase border transition cursor-pointer ${
            filterCategory === 'ALL'
              ? 'bg-slate-900 text-white border-slate-900 dark:bg-blue-600 dark:border-blue-500'
              : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-300 dark:border-slate-600 hover:bg-slate-100'
          }`}
        >
          All ({metrics.total_incidents})
        </button>
        {allLedgerCategories.map((cat) => {
          const active = filterCategory === cat;
          return (
            <button
              key={cat}
              type="button"
              onClick={() => setFilterCategory(active ? 'ALL' : cat)}
              className={`px-2 py-0.5 rounded-full text-[9px] font-black uppercase border transition cursor-pointer ${
                active
                  ? 'bg-red-700 text-white border-red-700 shadow-sm'
                  : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-300 dark:border-slate-600 hover:bg-slate-100'
              }`}
            >
              {cat}
            </button>
          );
        })}
      </div>


      <div className="overflow-x-auto custom-scrollbar">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 uppercase text-[10px] font-black border-b border-slate-200 dark:border-slate-700">
              <th className="p-3">SN</th>
              <th className="p-3">Date</th>
              <th className="p-3">Time Reported</th>
              <th className="p-3">ERU Reference</th>
              <th className="p-3">Category</th>
              <th className="p-3">Incident</th>
              <th className="p-3">Place/Location</th>
              <th className="p-3">Response Time</th>
              <th className="p-3">Action Taken</th>
              <th className="p-3">Responsible Officer</th>
              <th className="p-3">Entered By</th>
              {!isReadOnlyObserver && <th className="p-3 text-center">Action</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {incidents.length === 0 ? (
              <tr>
                <td colSpan={isReadOnlyObserver ? 11 : 12} className="p-8 text-center text-slate-500">
                  No 999 ERU records found for the selected filters.
                </td>
              </tr>
            ) : (
              incidents.map((row, idx) => (
                <tr
                  key={row.id || idx}
                  className={`align-top transition-colors ${
                    editingId === row.id
                      ? 'bg-amber-50 dark:bg-amber-900/20'
                      : 'hover:bg-slate-50 dark:hover:bg-slate-800/50'
                  }`}
                >
                  <td className="p-3 font-bold">{row.sn || idx + 1}</td>
                  <td className="p-3 whitespace-nowrap font-mono">{row.date}</td>
                  <td className="p-3 whitespace-nowrap font-mono font-bold">{row.time_of_reporting}</td>
                  <td className="p-3 font-mono font-bold text-blue-700 dark:text-blue-400">{row.eru_ref}</td>
                  <td className="p-3 whitespace-nowrap">
                    <span
                      className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-black uppercase border ${
                        CATEGORY_BADGE_STYLES[row.category] || 'bg-slate-100 text-slate-700 border-slate-300'
                      }`}
                    >
                      {row.category || 'CRIMINAL ACTIVITY'}
                    </span>
                  </td>
                  <td className="p-3 font-bold">{row.incident}</td>
                  <td className="p-3">{row.place_location}</td>
                  <td className="p-3 whitespace-nowrap font-mono font-bold text-emerald-700 dark:text-emerald-400">
                    {row.response_time_display || row.response_time}
                  </td>
                  <td className="p-3 max-w-xs whitespace-pre-line">{row.action_taken}</td>
                  <td className="p-3 font-semibold">{row.responsible_officer}</td>
                  <td className="p-3 text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                    <div>{row.entered_by || row.recorded_by || 'N/A'}</div>
                    {row.last_updated_by && row.last_updated_by !== row.entered_by && (
                      <div className="text-[10px] text-amber-600 dark:text-amber-400 mt-0.5">
                        Upd: {row.last_updated_by}
                      </div>
                    )}
                  </td>
                  {!isReadOnlyObserver && (
                    <td className="p-3 text-center whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => handleStartEdit(row)}
                        className="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-black uppercase inline-flex items-center gap-1 cursor-pointer"
                        title="Edit / Reclassify Entry"
                      >
                        <Edit size={12} /> Update
                      </button>
                    </td>
                  )}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </>
  );

  return (
    <div className="min-h-full bg-slate-100 dark:bg-slate-950 p-3 md:p-4 max-w-[1600px] mx-auto space-y-3.5 relative z-10">
      {/* Compact Header */}
      <div className="bg-slate-900 text-white rounded-xl px-4 py-2.5 border border-slate-700 flex flex-wrap items-center justify-between gap-2 shadow-sm">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Siren className="text-red-500 shrink-0" size={17} />
            <h1 className="text-sm md:text-base font-black uppercase tracking-wide truncate">
              999 ERU — Emergency Response Unit
            </h1>
          </div>
          <p className="text-[11px] text-slate-300 mt-0.5 truncate">
            Emergency calls, patrol dispatches, response-category tracking &amp; auto-calculated response minutes.
          </p>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={loadData}
            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-[11px] font-bold border border-slate-600 flex items-center gap-1 cursor-pointer"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
          <button
            type="button"
            disabled={exporting}
            onClick={handleExportXlsx}
            className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-[11px] font-black uppercase flex items-center gap-1 cursor-pointer"
          >
            <Download size={12} /> {exporting ? 'Exporting...' : 'Export XLSX'}
          </button>
        </div>
      </div>

      {/* Compact Metrics Row */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
        <div className="bg-white dark:bg-slate-900 rounded-lg px-3 py-2 border border-slate-200 dark:border-slate-700 flex items-center justify-between">
          <div>
            <div className="text-[9px] font-black uppercase text-slate-500">Total ERU Dispatches</div>
            <div className="text-base md:text-lg font-black text-slate-900 dark:text-white leading-tight">{metrics.total_incidents}</div>
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-lg px-3 py-2 border border-slate-200 dark:border-slate-700 flex items-center justify-between">
          <div>
            <div className="text-[9px] font-black uppercase text-slate-500">Today&apos;s Calls</div>
            <div className="text-base md:text-lg font-black text-red-600 leading-tight">{metrics.today_incidents}</div>
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-lg px-3 py-2 border border-slate-200 dark:border-slate-700 flex items-center justify-between">
          <div>
            <div className="text-[9px] font-black uppercase text-slate-500">Criminal Activity</div>
            <div className="text-base md:text-lg font-black text-blue-700 dark:text-blue-400 leading-tight">{metrics.crime_scene_dispatches}</div>
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-lg px-3 py-2 border border-slate-200 dark:border-slate-700 flex items-center justify-between">
          <div>
            <div className="text-[9px] font-black uppercase text-slate-500">Accident Evacuations</div>
            <div className="text-base md:text-lg font-black text-amber-600 leading-tight">{metrics.accident_scene_dispatches}</div>
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-lg px-3 py-2 border border-slate-200 dark:border-slate-700 col-span-2 sm:col-span-1 flex items-center justify-between">
          <div>
            <div className="text-[9px] font-black uppercase text-slate-500 flex items-center gap-1">
              <Clock size={10} /> Avg Response
            </div>
            <div className="text-base md:text-lg font-black text-emerald-700 dark:text-emerald-400 leading-tight">
              {metrics.avg_response_minutes} <span className="text-[10px] font-bold">mins</span>
            </div>
          </div>
        </div>
      </div>


      {/* Filter & Search Bar */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl p-4 border border-slate-200 dark:border-slate-700 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 items-end">
        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Region</label>
          <select
            value={filterRegion}
            onChange={(e) => {
              setFilterRegion(e.target.value);
              setFilterUnit('ALL UNITS');
            }}
            className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
          >
            <option value="ALL REGIONS">ALL REGIONS</option>
            {Object.keys(REGIONAL_UNITS).map((reg) => (
              <option key={reg} value={reg}>{reg}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Regional Unit</label>
          <select
            value={filterUnit}
            onChange={(e) => setFilterUnit(e.target.value)}
            className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
          >
            {availableFilterUnits.map((u) => (
              <option key={u} value={u}>{u}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Period</label>
          <select
            value={period}
            onChange={(e) => {
              setPeriod(e.target.value);
              setDateFrom('');
              setDateTo('');
            }}
            className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
          >
            {PERIOD_OPTIONS.map((p) => (
              <option key={p.value} value={p.value}>{p.label}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">From Date (Calendar)</label>
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
          />
        </div>

        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">To Date (Calendar)</label>
          <input
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
          />
        </div>

        <div>
          <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Search</label>
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-2.5 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="ERU ref, category, incident, officer..."
              className="w-full pl-8 pr-2.5 py-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
            />
          </div>
        </div>
      </div>

      {/* Main Layout: Log/Update Form (Left) + Register Table (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-4 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-700 overflow-hidden h-fit">
          <div
            className={`${
              editingId ? 'bg-amber-700' : 'bg-red-700'
            } text-white px-5 py-3.5 text-xs font-black uppercase tracking-wider flex items-center justify-between gap-2`}
          >
            <span className="flex items-center gap-2">
              <ShieldAlert size={16} />
              {editingId ? 'Update 999 ERU Dispatch' : 'Log 999 ERU Dispatch'}
            </span>
            <button
              type="button"
              onClick={handleResetToNew}
              className="px-2.5 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-white text-[10px] font-black uppercase flex items-center gap-1 cursor-pointer"
              title="Reset form to create a new entry"
            >
              <RotateCcw size={12} /> New
            </button>
          </div>

          <form onSubmit={handleSubmit} className="p-5 space-y-3.5">
            {feedback && (
              <div
                className={`p-3 rounded-lg text-xs font-bold flex items-center gap-2 ${
                  feedback.type === 'error'
                    ? 'bg-red-50 text-red-700 border border-red-200'
                    : feedback.type === 'info'
                    ? 'bg-amber-50 text-amber-800 border border-amber-200'
                    : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                }`}
              >
                {feedback.type === 'error' ? <AlertTriangle size={15} /> : <CheckCircle size={15} />}
                <span>{feedback.text}</span>
              </div>
            )}

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Region</label>
                <select
                  value={form.region}
                  onChange={(e) => handleRegionChange(e.target.value)}
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                >
                  {Object.keys(REGIONAL_UNITS).map((reg) => (
                    <option key={reg} value={reg}>{reg}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Regional Unit</label>
                <select
                  value={form.unit}
                  onChange={(e) => setForm({ ...form, unit: e.target.value })}
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                >
                  {(REGIONAL_UNITS[form.region] || []).map((u) => (
                    <option key={u} value={u}>{u}</option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Date *</label>
                <input
                  type="text"
                  required
                  value={form.date}
                  onChange={(e) => setForm({ ...form, date: e.target.value })}
                  placeholder="DD/MM/YYYY"
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">ERU Reference *</label>
                <input
                  type="text"
                  required
                  value={form.eru_ref}
                  onChange={(e) => setForm({ ...form, eru_ref: e.target.value })}
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">
                Report / Response Category *
              </label>
              <select
                required
                value={form.category}
                onChange={(e) => {
                  const val = e.target.value;
                  setForm({ ...form, category: val });
                  if (val !== 'CUSTOM') setCustomCategory('');
                }}
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
              >
                {ERU_REPORT_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>{cat}</option>
                ))}
                <option value="CUSTOM">+ CUSTOM (MANUAL ENTRY)</option>
              </select>

              {form.category === 'CUSTOM' && (
                <input
                  type="text"
                  required
                  value={customCategory}
                  onChange={(e) => setCustomCategory(e.target.value.toUpperCase())}
                  placeholder="e.g. OPERATION, CORDON AND SEARCH, SCENE OF CRIME RECONSTRUCTION"
                  className="mt-2 w-full p-2 rounded-lg border border-amber-400 dark:border-amber-500 bg-amber-50/40 dark:bg-slate-800 text-xs font-bold uppercase"
                />
              )}
            </div>


            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">
                  Time of Reporting Incident *
                </label>
                <input
                  type="text"
                  required
                  value={form.time_of_reporting}
                  onChange={(e) => setForm({ ...form, time_of_reporting: e.target.value })}
                  placeholder="e.g. 1310hrs"
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">
                  Response Time (Actual Arrival) *
                </label>
                <input
                  type="text"
                  required
                  value={form.response_time}
                  onChange={(e) => setForm({ ...form, response_time: e.target.value })}
                  placeholder="e.g. 1335hrs"
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
            </div>

            <div className="px-3 py-2 rounded-lg bg-slate-100 dark:bg-slate-800 text-xs font-bold flex items-center justify-between">
              <span className="text-slate-600 dark:text-slate-300">Auto-Calculated Time to Scene:</span>
              <span className="text-emerald-700 dark:text-emerald-400 font-black">
                {liveResponseMinutes !== null ? `${liveResponseMinutes} mins` : 'Enter actual times (e.g. 1310hrs → 1335hrs)'}
              </span>
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Incident *</label>
              <input
                type="text"
                required
                value={form.incident}
                onChange={(e) => setForm({ ...form, incident: e.target.value })}
                placeholder="e.g. Road Traffic Accident / Fire / Armed Robbery"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Place / Location *</label>
              <input
                type="text"
                required
                value={form.place_location}
                onChange={(e) => setForm({ ...form, place_location: e.target.value })}
                placeholder="Exact scene / junction / stage"
                className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Action Taken *</label>
              <textarea
                rows={3}
                required
                value={form.action_taken}
                onChange={(e) => setForm({ ...form, action_taken: e.target.value })}
                placeholder="Patrol vehicle dispatched, scene verified, casualties assisted, handed over to station..."
                className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-semibold"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Responsible Officer *</label>
                <input
                  type="text"
                  required
                  value={form.responsible_officer}
                  onChange={(e) => setForm({ ...form, responsible_officer: e.target.value })}
                  placeholder="Rank, F/No & Name"
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-black uppercase text-slate-500 mb-1">Patrol Vehicle (Optional)</label>
                <input
                  type="text"
                  value={form.patrol_vehicle}
                  onChange={(e) => setForm({ ...form, patrol_vehicle: e.target.value })}
                  placeholder="e.g. UP 5432"
                  className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold"
                />
              </div>
            </div>

            <div className="flex gap-2">
              <button
                type="submit"
                disabled={submitting || isReadOnlyObserver}
                className={`flex-1 py-2.5 rounded-xl ${
                  editingId
                    ? 'bg-amber-600 hover:bg-amber-500'
                    : 'bg-red-700 hover:bg-red-600'
                } disabled:opacity-50 text-white text-xs font-black uppercase tracking-wider flex items-center justify-center gap-2 cursor-pointer`}
              >
                {editingId ? <Save size={15} /> : <PlusCircle size={15} />}
                {submitting
                  ? 'Saving...'
                  : editingId
                  ? 'Update Entry'
                  : 'Save New Entry'}
              </button>

              {editingId && (
                <button
                  type="button"
                  onClick={handleResetToNew}
                  className="px-4 py-2.5 rounded-xl bg-slate-200 hover:bg-slate-300 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-100 text-xs font-black uppercase cursor-pointer"
                >
                  Cancel
                </button>
              )}
            </div>
          </form>
        </div>

        {/* Register Table with Expand / Collapse Button */}
        <div className="lg:col-span-8 bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-700 overflow-hidden flex flex-col shadow-sm">
          <div className="bg-slate-900 text-white px-4 py-2 text-[11px] font-black uppercase tracking-wider flex items-center justify-between">
            <span>999 ERU Dispatch Ledger ({incidents.length})</span>
            <button
              type="button"
              onClick={() => setIsLedgerExpanded(true)}
              className="px-2 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 flex items-center gap-1 text-[9.5px] font-bold cursor-pointer"
              title="Expand Ledger to Full Screen"
            >
              <Maximize2 size={12} /> Expand
            </button>
          </div>
          {renderLedgerContent()}
        </div>
      </div>

      {/* Full-Screen Expanded Ledger Modal */}
      {isLedgerExpanded && (
        <div className="fixed inset-0 z-[150] bg-slate-950/90 backdrop-blur-sm p-4 sm:p-6 flex flex-col animate-in fade-in duration-200">
          <div className="bg-slate-900 text-white px-5 py-3.5 rounded-t-2xl border border-slate-700 flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-black uppercase tracking-wider">
              <Siren className="text-red-500" size={18} />
              999 ERU Dispatch Ledger ({incidents.length}) — Full Screen
            </div>
            <button
              type="button"
              onClick={() => setIsLedgerExpanded(false)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-white border border-slate-600 flex items-center gap-1.5 text-xs font-bold cursor-pointer"
              title="Collapse Ledger"
            >
              <Minimize2 size={15} /> Collapse
            </button>
          </div>
          <div className="bg-white dark:bg-slate-900 flex-1 overflow-auto rounded-b-2xl border-x border-b border-slate-700">
            {renderLedgerContent()}
          </div>
        </div>
      )}
    </div>
  );
};

export default Eru999;
