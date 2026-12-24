import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';

import {
  Shield, FileText, RadioReceiver, RefreshCw,
  Send, CheckCircle, AlertTriangle, Lock, Unlock, Home, Plus, X, Dog
} from 'lucide-react';
import { authFetch, clearAuthSession } from './api';

const ACTION_NATURE_OPTIONS = [
  { value: 'DUTY HANDOVER', label: 'DUTY HANDOVER', timeGated: false },
  { value: 'DUTY TAKEOVER', label: 'DUTY TAKEOVER', timeGated: false },
  { value: 'BOOK ON DUTY', label: 'BOOK ON DUTY', timeGated: false },
  { value: 'BOOK OFF / OUT OF DUTY', label: 'BOOK OFF / OUT OF DUTY', timeGated: false },
  { value: 'BOOK OUT', label: 'BOOK OUT', timeGated: false },
  { value: 'BOOK BACK', label: 'BOOK BACK', timeGated: false },
  { value: 'GENERAL SD ENTRY', label: 'GENERAL ENTRY (ANY OTHER SD RECORD / OUTSOURCED UNIT)', timeGated: false },
  { value: 'PROPERTY/ITEM HANDOVER', label: 'PROPERTY/ITEM HANDOVER', timeGated: false },
  { value: 'EXHIBIT HANDOVER', label: 'EXHIBIT HANDOVER (LOG FACTS FIRST THEN OPEN EXHIBITS)', timeGated: false },
  { value: 'CLOSE SD', label: 'CLOSE SD (23:59 HRS)', timeGated: true },
  { value: 'OPEN SD', label: 'OPEN SD (00:00 HRS)', timeGated: true },
  { value: 'FILE_CASE_REPORT', label: 'FILE A CASE / REPORT / ENTRY (OPEN CRIME REGISTRY)', timeGated: false },
  { value: 'FILE_EXHIBIT', label: 'HANDOVER EXHIBIT / FILE EXHIBIT (OPEN EXHIBITS)', timeGated: false },
  { value: 'OPEN_CANINE', label: 'CANINE OPERATIONS (OPEN CANINE MODULE)', timeGated: false },
  { value: 'LOG_STATISTICS', label: 'LOG OPS STATISTICS (OPEN STATISTICS)', timeGated: false },
  { value: 'LOG_LOCKUP', label: 'DAILY LOCK-UP CENSUS (OPEN LOCK-UP MATRIX)', timeGated: false }
];


const ALL_ACTION_VALUES = ACTION_NATURE_OPTIONS.map((o) => o.value);

const CHARGE_OFFICE_ITEM_TAGS = ['WEAPONS', 'KEYS', 'MONEY', 'ARTICLES'];

const TIME_PERIOD_OPTIONS = [
  { value: 'TODAY', label: 'Today Only' },
  { value: 'YESTERDAY', label: 'Yesterday (Previous Day)' },
  { value: '7_DAYS', label: 'Last 7 Days' },
  { value: '30_DAYS', label: 'Last 30 Days' },
  { value: '90_DAYS', label: 'Last 90 Days' },
  { value: '1_YEAR', label: 'Up to 1 Year (365 Days)' }
];

const EXPORT_PERIOD_OPTIONS = [
  { value: 'DAY', label: 'Day (Today)' },
  { value: 'WEEK', label: 'Week (7 Days)' },
  { value: '30_DAYS', label: '30 Days' },
  { value: '60_DAYS', label: '60 Days' },
  { value: '90_DAYS', label: '90 Days' },
  { value: '120_DAYS', label: '120 Days' },
  { value: '360_DAYS', label: '360 Days' },
  { value: 'CUSTOM', label: 'Custom Period' }
];

const isDutyHandoverLabel = (lbl = '') =>
  String(lbl || '').trim().toUpperCase().includes('DUTY HANDOVER');

const isExhibitLabel = (lbl = '') => {
  const u = String(lbl || '').trim().toUpperCase();
  return u.includes('EXHIBIT') || u === 'FILE_EXHIBIT';
};

const isRedInkLabel = (lbl = '') =>
  isDutyHandoverLabel(lbl) || isExhibitLabel(lbl);

const isMovementLabel = (lbl = '') => {
  const u = String(lbl || '').trim().toUpperCase();
  return [
    'BOOK OUT',
    'BOOK BACK',
    'BOOK ON DUTY',
    'BOOK OFF / OUT OF DUTY',
    'GENERAL SD ENTRY',
    'GENERAL ENTRY',
  ].includes(u);
};

const getEatClockMinutes = () => {
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Africa/Nairobi',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(new Date());
    const h = Number(parts.find((p) => p.type === 'hour')?.value ?? 0);
    const m = Number(parts.find((p) => p.type === 'minute')?.value ?? 0);
    return { hour: h, minute: m, totalMinutes: h * 60 + m };
  } catch {
    const d = new Date();
    return { hour: d.getHours(), minute: d.getMinutes(), totalMinutes: d.getHours() * 60 + d.getMinutes() };
  }
};

const ChargeOfficeHandover = ({ currentUser, setCurrentPage, isReadOnlyObserver = false, onOpenCanine }) => {
  const role = String(currentUser?.role || '').trim().toUpperCase();
  const pos = String(currentUser?.position || '').trim().toUpperCase();
  const isGodMode =
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role) ||
    pos.includes('KMP COMMANDER') ||
    pos.includes('DEPUTY KMP COMMANDER') ||
    pos.includes('KMP ADMIN') ||
    pos.includes('KMP CID COMMANDER') ||
    pos.includes('CID COMMANDER KMP');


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
    try {
      return new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Africa/Nairobi',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
      }).format(new Date());
    } catch {
      const d = new Date();
      const dd = String(d.getDate()).padStart(2, '0');
      const mm = String(d.getMonth() + 1).padStart(2, '0');
      const yyyy = d.getFullYear();
      return `${dd}/${mm}/${yyyy}`;
    }
  };

  const nowEAT = () => {
    const { hour, minute } = getEatClockMinutes();
    return `${String(hour).padStart(2, '0')}${String(minute).padStart(2, '0')}Hrs`;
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
  const [lockupMetrics, setLockupMetrics] = useState(null);
  const [sdLifecycle, setSdLifecycle] = useState(null);

  // Non-interfering typing state & UI toggles
  const [isTyping, setIsTyping] = useState(false);
  const [desksExpanded, setDesksExpanded] = useState(false);
  const [activeDossier, setActiveDossier] = useState(null);
  const [dossierExpanded, setDossierExpanded] = useState(false);

  // Pre-navigation exhibit handover state ("Who Brought What")
  const [pendingExhibitRedirect, setPendingExhibitRedirect] = useState(false);
  const [exhibitPromptActive, setExhibitPromptActive] = useState(false);
  const [openCanineAfterSave, setOpenCanineAfterSave] = useState(false);

  const triggerCanineDoor = (handoff = null) => {
    if (handoff) {
      try {
        sessionStorage.setItem('kmp_canine_handoff', JSON.stringify(handoff));
      } catch {
        // ignore storage errors
      }
      window.dispatchEvent(new CustomEvent('kmp:open-canine-handoff', { detail: handoff }));
    }
    if (typeof onOpenCanine === 'function') {
      onOpenCanine(handoff);
    } else if (typeof setCurrentPage === 'function') {
      setCurrentPage('canine');
    }
  };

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
  const [targetDesk, setTargetDesk] = useState('ALL / COMMAND');
  const [establishmentsList, setEstablishmentsList] = useState([]);

  // 🟢 ENTERED BY / LOGGER IDENTIFICATION GATE
  const [selectedLoggerKey, setSelectedLoggerKey] = useState('');
  const [otherOfficer, setOtherOfficer] = useState({
    fnum: '',
    rank: '',
    name: '',
    phone: '',
    email: ''
  });

  // 🔒 SECURE AES-256 ENCRYPTED ZIP EXPORT STATE
  const [exportPeriod, setExportPeriod] = useState('30_DAYS');
  const [exportStartDate, setExportStartDate] = useState('');
  const [exportEndDate, setExportEndDate] = useState('');
  const [downloadingExport, setDownloadingExport] = useState(false);

  const handleSecureChargeOfficeExport = async () => {
    if (downloadingExport) return;
    if (exportPeriod === 'CUSTOM' && (!exportStartDate || !exportEndDate)) {
      setFeedback({ type: 'error', text: 'Select both Start Date and End Date for a Custom Period export.' });
      return;
    }

    setDownloadingExport(true);
    setFeedback(null);
    try {
      const params = new URLSearchParams({
        period: exportPeriod,
        region: isGodMode ? filterRegion : (currentUser?.region || 'ALL REGIONS'),
        station: isGodMode ? filterStation : (isRegionalCommand ? 'ALL STATIONS' : (currentUser?.station || 'ALL STATIONS')),
        search: searchTerm.trim()
      });

      if (exportPeriod === 'CUSTOM') {
        params.set('start_date', exportStartDate);
        params.set('end_date', exportEndDate);
      }

      const res = await authFetch(`/api/v1/charge-office/handovers/export?${params.toString()}`, {
        method: 'GET'
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Encrypted export failed (HTTP ${res.status})`);
      }

      const disposition = res.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const filename = match?.[1]?.trim() || `SECURE_CHARGE_OFFICE_LEDGER_${todayEAT().replace(/\//g, '-')}.zip`;

      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.style.display = 'none';
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();

      setTimeout(() => {
        document.body.removeChild(link);
        window.URL.revokeObjectURL(url);
      }, 2000);

      setFeedback({
        type: 'success',
        text: `Encrypted ZIP downloaded (${filename}). Password: your Force Number (${currentUser?.fnum}).`
      });
    } catch (err) {
      setFeedback({ type: 'error', text: `Secure Export Failed: ${err.message}` });
    } finally {
      setDownloadingExport(false);
    }
  };

  const isActionEnabled = useCallback(
    (actionValue) => {
      const { totalMinutes } = getEatClockMinutes();
      const needsOpenSd = Boolean(sdLifecycle?.needs_open_sd);
      const needsCloseSd =
        !needsOpenSd && (totalMinutes === 1439 || Boolean(sdLifecycle?.needs_close_sd));
      const needsDutyTakeover =
        !needsOpenSd && !needsCloseSd && Boolean(sdLifecycle?.needs_duty_takeover);

      // Gate 1: After CLOSE SD -> only OPEN SD is enabled
      if (needsOpenSd) {
        return actionValue === 'OPEN SD';
      }

      // Gate 2: At 23:59 HRS -> only CLOSE SD is enabled
      if (needsCloseSd) {
        return actionValue === 'CLOSE SD';
      }

      // Gate 3: After DUTY HANDOVER -> only DUTY TAKEOVER is enabled
      if (needsDutyTakeover) {
        return actionValue === 'DUTY TAKEOVER';
      }

      // Normal operations: all actions ungrayed except time-gated CLOSE SD / OPEN SD
      if (actionValue === 'CLOSE SD' || actionValue === 'OPEN SD') {
        return false;
      }

      return ALL_ACTION_VALUES.includes(actionValue);
    },
    [sdLifecycle]
  );

  const allowedActionValues = useMemo(
    () => ACTION_NATURE_OPTIONS.map((opt) => opt.value).filter((val) => isActionEnabled(val)),
    [isActionEnabled]
  );

  // Auto-select required gate action (CLOSE SD -> OPEN SD, or DUTY TAKEOVER)
  useEffect(() => {
    const forced = sdLifecycle?.auto_select_action;
    if (forced && isActionEnabled(forced) && formData.shift_label !== forced) {
      setFormData((prev) => ({ ...prev, shift_label: forced }));
      return;
    }
    if (!isActionEnabled(formData.shift_label)) {
      const fallback = allowedActionValues[0] || 'DUTY HANDOVER';
      setFormData((prev) => ({
        ...prev,
        shift_label: fallback
      }));
    }
  }, [sdLifecycle?.auto_select_action, allowedActionValues, formData.shift_label, isActionEnabled]);

  const handleDistinctionChange = (e) => {
    const val = e.target.value;
    if (!isActionEnabled(val)) return;

    if (val === 'FILE_CASE_REPORT') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('reports');
      }
      return;
    }

    if (val === 'FILE_EXHIBIT' || val === 'EXHIBIT HANDOVER') {
      setPendingExhibitRedirect(true);
      setExhibitPromptActive(true);
      setFormData((prev) => ({
        ...prev,
        shift_label: 'EXHIBIT HANDOVER'
      }));
      setTimeout(() => {
        narrativeTextareaRef.current?.focus();
      }, 50);
      return;
    }

    setPendingExhibitRedirect(false);
    setExhibitPromptActive(false);

    if (val === 'OPEN_CANINE') {
      triggerCanineDoor(null);
      return;
    }

    if (!isMovementLabel(val)) {
      setOpenCanineAfterSave(false);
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

    if (val === 'OPEN_COMMUNICATIONS') {
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('Admin_Communication');
      }
      return;
    }

    setFormData((prev) => ({
      ...prev,
      shift_label: val
    }));

    if (
      val === 'BOOK ON DUTY' ||
      val === 'BOOK OFF / OUT OF DUTY' ||
      val === 'BOOK OUT' ||
      val === 'BOOK BACK' ||
      val === 'GENERAL SD ENTRY' ||
      val === 'CLOSE SD' ||
      val === 'OPEN SD'
    ) {
      setTimeout(() => {
        narrativeTextareaRef.current?.focus();
      }, 50);
    }
  };

  useEffect(() => {
    setFormData((prev) => {
      if (isGodMode && prev.station) return prev;
      return {
        ...prev,
        station: (currentUser?.station || prev.station || '').toUpperCase(),
        region: (currentUser?.region || prev.region || 'KMP HEADQUARTERS').toUpperCase(),
        division: (currentUser?.division || currentUser?.station || prev.division || '').toUpperCase()
      };
    });
  }, [currentUser?.station, currentUser?.region, currentUser?.division, isGodMode]);

  const computeDerivedSdRef = useMemo(() => {
    const cleanDate = (formData.date_recorded || todayEAT()).trim();
    const cleanStn = (
      isGodMode ? (formData.station || currentUser?.station || '') : (currentUser?.station || formData.station || '')
    ).trim().toUpperCase();
    const matchingToday = (Array.isArray(handovers) ? handovers : []).filter(
      (h) =>
        String(h.date_recorded || '').trim() === cleanDate &&
        (!cleanStn || String(h.station || '').trim().toUpperCase() === cleanStn)
    );
    const serial = String(matchingToday.length + 1).padStart(2, '0');
    return `${serial}/${cleanDate}`;
  }, [handovers, formData.date_recorded, formData.station, currentUser?.station, isGodMode]);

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
          : Promise.resolve(null),
        isGodMode
          ? authFetch('/api/v1/establishments').catch(() => null)
          : Promise.resolve(null),
        authFetch('/api/v1/charge-office/lockup-metrics').catch(() => null)
      ];

      const [resHandovers, resContext, resGod, resEst, resLockup] = await Promise.all(promises);

      if (resHandovers && resHandovers.ok) {
        const list = await resHandovers.json();
        setHandovers(Array.isArray(list) ? list : (list.items || list.data || []));
      } else if (resHandovers) {
        const errData = await resHandovers.json().catch(() => ({}));
        setFeedback({
          type: 'error',
          text: errData.detail || `Unable to load Charge Office entries (HTTP ${resHandovers.status}).`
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

      if (resEst && resEst.ok) {
        const estPayload = await resEst.json().catch(() => []);
        const rows = Array.isArray(estPayload)
          ? estPayload
          : (estPayload.items || estPayload.establishments || estPayload.data || []);
        setEstablishmentsList(rows);
      }

      if (resLockup && resLockup.ok) {
        setLockupMetrics(await resLockup.json().catch(() => null));
      }
    } catch {
      // Handled quietly so transient network/proxy issues don't flood the console
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHandoverData(timePeriod);
  }, [currentUser?.fnum, isChargeOffice, canViewActiveDesks, isGodMode, timePeriod]);

  useEffect(() => {
    const cleanDate = (formData.date_recorded || '').trim();
    if (!currentUser || !/^\d{2}\/\d{2}\/\d{4}$/.test(cleanDate)) {
      setServerSdRef('');
      return;
    }

    const targetStation = (
      isGodMode ? (formData.station || currentUser?.station || '') : (currentUser?.station || '')
    ).trim().toUpperCase();

    let cancelled = false;
    const fetchNextRef = async () => {
      setServerSdRef('');
      const stnQuery = targetStation ? `&station=${encodeURIComponent(targetStation)}` : '';
      const res = await authFetch(
        `/api/v1/charge-office/next-sd-ref?date_recorded=${encodeURIComponent(cleanDate)}${stnQuery}`
      ).catch(() => null);

      if (!cancelled && res && res.ok) {
        const refData = await res.json().catch(() => null);
        if (refData?.sd_ref) {
          setServerSdRef(refData.sd_ref);
        }
        if (refData?.sd_lifecycle) {
          setSdLifecycle(refData.sd_lifecycle);
        }
      }
    };

    fetchNextRef();
    return () => {
      cancelled = true;
    };
  }, [currentUser?.fnum, currentUser?.station, formData.date_recorded, formData.station, isGodMode, handovers.length]);

  const normalizedEstablishments = useMemo(() => {
    const seen = new Set();
    const list = [];

    (Array.isArray(establishmentsList) ? establishmentsList : []).forEach((item) => {
      const reg = String(item.region || '').trim().toUpperCase();
      const div = String(item.district || item.division || item.station || '').trim().toUpperCase();
      const stn = String(item.station || item.name || '').trim().toUpperCase();
      if (!reg && !div && !stn) return;
      const key = `${reg}|${div}|${stn}`;
      if (!seen.has(key)) {
        seen.add(key);
        list.push({ region: reg, division: div, station: stn });
      }
    });

    (Array.isArray(handovers) ? handovers : []).forEach((h) => {
      const reg = String(h.region || '').trim().toUpperCase();
      const div = String(h.division || h.station || '').trim().toUpperCase();
      const stn = String(h.station || '').trim().toUpperCase();
      if (!reg && !div && !stn) return;
      const key = `${reg}|${div}|${stn}`;
      if (!seen.has(key)) {
        seen.add(key);
        list.push({ region: reg, division: div, station: stn });
      }
    });

    return list;
  }, [establishmentsList, handovers]);

  const godRegions = useMemo(() => {
    const s = new Set(normalizedEstablishments.map((e) => e.region).filter(Boolean));
    return Array.from(s).sort();
  }, [normalizedEstablishments]);

  const godDivisions = useMemo(() => {
    const reg = String(formData.region || '').trim().toUpperCase();
    const s = new Set(
      normalizedEstablishments
        .filter((e) => !reg || e.region === reg)
        .map((e) => e.division)
        .filter(Boolean)
    );
    return Array.from(s).sort();
  }, [normalizedEstablishments, formData.region]);

  const godStations = useMemo(() => {
    const reg = String(formData.region || '').trim().toUpperCase();
    const div = String(formData.division || '').trim().toUpperCase();
    const s = new Set(
      normalizedEstablishments
        .filter((e) => (!reg || e.region === reg) && (!div || e.division === div))
        .map((e) => e.station)
        .filter(Boolean)
    );
    return Array.from(s).sort();
  }, [normalizedEstablishments, formData.region, formData.division]);

  const handleGodRegionChange = (nextRegion) => {
    const reg = String(nextRegion || '').trim().toUpperCase();
    const matchingDivs = Array.from(
      new Set(
        normalizedEstablishments
          .filter((e) => e.region === reg)
          .map((e) => e.division)
          .filter(Boolean)
      )
    ).sort();
    const firstDiv = matchingDivs[0] || '';
    const matchingStns = Array.from(
      new Set(
        normalizedEstablishments
          .filter((e) => e.region === reg && (!firstDiv || e.division === firstDiv))
          .map((e) => e.station)
          .filter(Boolean)
      )
    ).sort();

    setFormData((prev) => ({
      ...prev,
      region: reg,
      division: firstDiv,
      station: matchingStns[0] || ''
    }));
  };

  const handleGodDivisionChange = (nextDivision) => {
    const div = String(nextDivision || '').trim().toUpperCase();
    const reg = String(formData.region || '').trim().toUpperCase();
    const matchingStns = Array.from(
      new Set(
        normalizedEstablishments
          .filter((e) => (!reg || e.region === reg) && e.division === div)
          .map((e) => e.station)
          .filter(Boolean)
      )
    ).sort();

    setFormData((prev) => ({
      ...prev,
      division: div,
      station: matchingStns[0] || ''
    }));
  };

  const handleGodStationChange = (nextStation) => {
    const stn = String(nextStation || '').trim().toUpperCase();
    const exact = normalizedEstablishments.find((e) => e.station === stn);
    setFormData((prev) => ({
      ...prev,
      station: stn,
      region: exact?.region || prev.region,
      division: exact?.division || prev.division
    }));
  };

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

  // Build deduplicated list of personnel currently on duty for this shift
  const onDutyPersonnelOptions = useMemo(() => {
    const rawList = [];

    if (activeDeskOfficer?.fnum || activeDeskOfficer?.name) {
      rawList.push({
        roleTag: 'DESK OFFICER',
        fnum: activeDeskOfficer.fnum || '',
        rank: activeDeskOfficer.rank || '',
        name: activeDeskOfficer.name || '',
        phone: activeDeskOfficer.phone || activeDeskOfficer.masked_phone || '',
        email: activeDeskOfficer.email || ''
      });
    }

    if (activeSdConstable?.fnum || activeSdConstable?.name) {
      rawList.push({
        roleTag: 'SD CONSTABLE',
        fnum: activeSdConstable.fnum || '',
        rank: activeSdConstable.rank || '',
        name: activeSdConstable.name || '',
        phone: activeSdConstable.phone || '',
        email: activeSdConstable.email || ''
      });
    }

    const shiftSdConstables = coContext?.sd_constables || currentUser?.charge_office?.sd_constables || [];
    (Array.isArray(shiftSdConstables) ? shiftSdConstables : []).forEach((c) => {
      if (c?.fnum || c?.name) {
        rawList.push({
          roleTag: 'SD CONSTABLE',
          fnum: c.fnum || '',
          rank: c.rank || '',
          name: c.name || '',
          phone: c.phone || '',
          email: c.email || ''
        });
      }
    });

    if (activeDutyOfficer?.fnum || activeDutyOfficer?.name) {
      rawList.push({
        roleTag: 'DUTY OFFICER',
        fnum: activeDutyOfficer.fnum || '',
        rank: activeDutyOfficer.rank || '',
        name: activeDutyOfficer.name || '',
        phone: activeDutyOfficer.phone || '',
        email: activeDutyOfficer.email || ''
      });
    }

    (Array.isArray(activeAdditionalPersonnel) ? activeAdditionalPersonnel : []).forEach((p) => {
      if (p?.fnum || p?.name) {
        rawList.push({
          roleTag: String(p.responsibility || 'ON DUTY').toUpperCase(),
          fnum: p.fnum || '',
          rank: p.rank || '',
          name: p.name || '',
          phone: p.phone || p.contact || '',
          email: p.email || ''
        });
      }
    });

    const seen = new Set();
    return rawList
      .filter((p) => {
        const key = `${p.fnum}|${p.name}`.trim().toUpperCase();
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .map((p, idx) => ({
        ...p,
        key: `DUTY_${idx}_${p.fnum || p.name}`,
        displayLabel: `${p.roleTag}: ${[p.rank, p.fnum, p.name].filter(Boolean).join(' ')}`
      }));
  }, [
    activeDeskOfficer,
    activeSdConstable,
    coContext?.sd_constables,
    currentUser?.charge_office?.sd_constables,
    activeDutyOfficer,
    activeAdditionalPersonnel
  ]);

  // Check if the Log/Record button is unlocked
  const isOtherLoggerValid = Boolean(
    otherOfficer.fnum.trim() &&
    otherOfficer.rank.trim() &&
    otherOfficer.name.trim() &&
    otherOfficer.phone.trim()
  );

  const isLoggerUnlocked =
    isGodMode ||
    (selectedLoggerKey === 'OTHER'
      ? isOtherLoggerValid
      : Boolean(selectedLoggerKey));

  // Format the final Desk + Officer Particulars string stamped on the entry
  const resolvedLoggerSignature = useMemo(() => {
    const deskPrefix = activeDeskLabel || (isGodMode ? targetDesk : 'CHARGE OFFICE');

    if (selectedLoggerKey === 'OTHER') {
      const parts = [
        `${deskPrefix} [OTHER OFFICER]`,
        `${otherOfficer.rank.trim().toUpperCase()} ${otherOfficer.fnum.trim().toUpperCase()} ${otherOfficer.name.trim().toUpperCase()}`,
        `TEL: ${otherOfficer.phone.trim()}`,
        otherOfficer.email.trim() ? `EMAIL: ${otherOfficer.email.trim()}` : ''
      ].filter(Boolean);
      return parts.join(' • ');
    }

    const picked = onDutyPersonnelOptions.find((p) => p.key === selectedLoggerKey);
    if (picked) {
      const parts = [
        deskPrefix,
        `${[picked.rank, picked.fnum, picked.name].filter(Boolean).join(' ').toUpperCase()}`,
        picked.phone ? `TEL: ${picked.phone}` : '',
        picked.email ? `EMAIL: ${picked.email}` : ''
      ].filter(Boolean);
      return parts.join(' • ');
    }

    return activeOfficerSignature || currentUser?.fnum || '';
  }, [
    activeDeskLabel,
    isGodMode,
    targetDesk,
    selectedLoggerKey,
    otherOfficer,
    onDutyPersonnelOptions,
    activeOfficerSignature,
    currentUser?.fnum
  ]);

  const handleReleaseDeskShift = async () => {
    if (!isChargeOffice || isReadOnlyObserver || releasingDesk) return;
    const confirmed = window.confirm(
      `Confirm Shift Handover & Release ${activeDeskLabel || 'Desk'}?\n\nThis will unlock ${activeDeskLabel || 'this desk'} so the incoming shift officer can sign in and verify via Duty Officer Email/SMS OTP.`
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

const formatApiError = (detail, fallback = 'Request failed.') => {
  if (!detail) return fallback;
  if (typeof detail === 'string') return detail;
  if (typeof detail === 'object') {
    const base = detail.message || fallback;
    if (Array.isArray(detail.unverified_personnel) && detail.unverified_personnel.length > 0) {
      const list = detail.unverified_personnel
        .map((p) => `${p.slot || p.role}: ${p.f_num} ${p.name}`.trim())
        .join(' | ');
      return `${base} [${list}]`;
    }
    return base;
  }
  return fallback;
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

    if (!isLoggerUnlocked) {
      setFeedback({
        type: 'error',
        text: 'Select the officer on duty (or fill all required OTHER officer particulars) to unlock logging.'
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
      const rawNarrative = `${tagHeader}${formData.handover_narrative.trim()}`.trim();
      const composedNarrative = isDutyHandoverLabel(formData.shift_label)
        ? rawNarrative.toUpperCase()
        : rawNarrative;
      const derivedRef = formData.sd_ref.trim().toUpperCase() || computeDerivedSdRef;

      const finalStation = (
        isGodMode ? (formData.station || currentUser?.station || 'HQ') : (currentUser?.station || formData.station)
      ).trim().toUpperCase();
      const finalRegion = (
        isGodMode ? (formData.region || currentUser?.region || 'KMP HEADQUARTERS') : (currentUser?.region || formData.region)
      ).trim().toUpperCase();
      const finalDivision = (
        isGodMode
          ? (formData.division || finalStation)
          : (currentUser?.division || currentUser?.station || formData.division || finalStation)
      ).trim().toUpperCase();

      const actorSignature = isGodMode
        ? (targetDesk && targetDesk !== 'ALL / COMMAND'
            ? `${currentUser?.fnum || 'SUPER_ADMIN'} • ${targetDesk}`
            : (currentUser?.fnum || 'SUPER_ADMIN'))
        : resolvedLoggerSignature;

      const pickedOfficer =
        selectedLoggerKey === 'OTHER'
          ? {
              fnum: otherOfficer.fnum.trim().toUpperCase(),
              rank: otherOfficer.rank.trim().toUpperCase(),
              name: otherOfficer.name.trim().toUpperCase(),
              phone: otherOfficer.phone.trim(),
              email: otherOfficer.email.trim()
            }
          : onDutyPersonnelOptions.find((p) => p.key === selectedLoggerKey) || null;

      const shouldOpenExhibits = pendingExhibitRedirect || isExhibitLabel(formData.shift_label);
      const shouldOpenCanine = openCanineAfterSave && isMovementLabel(formData.shift_label);

      const payload = {
        sd_ref: derivedRef,
        station: finalStation,
        region: finalRegion,
        division: finalDivision,
        date_recorded: formData.date_recorded,
        time_recorded: formData.time_recorded,
        shift_label: formData.shift_label,
        handover_narrative: composedNarrative,
        created_by_account: actorSignature,
        entered_by_fnum: pickedOfficer?.fnum || undefined,
        entered_by_rank: pickedOfficer?.rank || undefined,
        entered_by_name: pickedOfficer?.name || undefined,
        entered_by_phone: pickedOfficer?.phone || undefined,
        entered_by_email: pickedOfficer?.email || undefined,
        open_exhibits_after_save: shouldOpenExhibits,
        open_canine_after_save: shouldOpenCanine
      };

      const res = await authFetch('/api/v1/charge-office/handovers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Failed to record Charge Office entry.');
      }

      if (data.sd_lifecycle) {
        setSdLifecycle(data.sd_lifecycle);
      }

      setSelectedTags([]);
      setCustomTags([]);
      setCustomTagDraft('');
      setShowCustomInput(false);
      if (selectedLoggerKey === 'OTHER') {
        setSelectedLoggerKey('');
        setOtherOfficer({ fnum: '', rank: '', name: '', phone: '', email: '' });
      }
      setFormData((prev) => ({
        ...prev,
        date_recorded: todayEAT(),
        time_recorded: nowEAT(),
        handover_narrative: ''
      }));
      await loadHandoverData(timePeriod);

      if (data.next_action === 'OPEN_EXHIBITS' || shouldOpenExhibits) {
        setPendingExhibitRedirect(false);
        setExhibitPromptActive(false);
        const handoffState = data.exhibits_handoff || {
          desk_officer: actorSignature,
          sd_ref: payload.sd_ref,
          charge_office_entry_id: data.id,
          handover_facts: composedNarrative,
          station: finalStation,
          region: finalRegion,
        };
        try {
          sessionStorage.setItem('kmp_exhibits_handoff', JSON.stringify(handoffState));
        } catch {
          // ignore storage errors
        }
        window.dispatchEvent(new CustomEvent('kmp:open-exhibits-handoff', { detail: handoffState }));
        if (typeof setCurrentPage === 'function') {
          setCurrentPage('exhibits');
        }
        return;
      }

      if (data.next_action === 'OPEN_CANINE' || shouldOpenCanine) {
        setOpenCanineAfterSave(false);
        const handoffState = data.movement_handoff || {
          action: payload.shift_label,
          sd_ref: payload.sd_ref,
          station: finalStation,
          region: finalRegion,
          date_recorded: payload.date_recorded,
          time_recorded: payload.time_recorded,
          desk_officer: actorSignature,
          charge_office_entry_id: data.id,
          narrative: composedNarrative,
        };
        triggerCanineDoor(handoffState);
        return;
      }

      setFeedback({
        type: 'success',
        text: `SD Ref ${payload.sd_ref} (${payload.shift_label}) recorded cleanly for ${payload.station}.`
      });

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
    const set = new Set([
      ...normalizedEstablishments.map((e) => e.region),
      ...handovers.map((h) => (h.region || '').toUpperCase())
    ].filter(Boolean));
    return ['ALL REGIONS', ...Array.from(set).sort()];
  }, [normalizedEstablishments, handovers]);

  const distinctStations = useMemo(() => {
    const set = new Set([
      ...normalizedEstablishments
        .filter((e) => filterRegion === 'ALL REGIONS' || e.region === filterRegion)
        .map((e) => e.station),
      ...handovers
        .filter((h) => filterRegion === 'ALL REGIONS' || (h.region || '').toUpperCase() === filterRegion)
        .map((h) => (h.station || '').toUpperCase())
    ].filter(Boolean));
    return ['ALL STATIONS', ...Array.from(set).sort()];
  }, [normalizedEstablishments, handovers, filterRegion]);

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

        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={() => triggerCanineDoor(null)}
            className="px-3.5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-bold border border-indigo-400/50 flex items-center gap-1.5 cursor-pointer"
          >
            <Dog size={14} /> Canine Ops
          </button>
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

      {/* ACTIVE CHARGE OFFICE DESKS BAR + HORIZONTAL LEFT-TO-RIGHT DROPDOWN */}
      {canViewActiveDesks && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-amber-300 dark:border-amber-700/60 shadow-sm overflow-hidden">
          <button
            type="button"
            onClick={() => setDesksExpanded((prev) => !prev)}
            className="w-full bg-amber-50 dark:bg-amber-950/50 px-5 py-3 border-b border-amber-200 dark:border-amber-800 flex flex-wrap items-center justify-between gap-2 text-left cursor-pointer"
          >
            <div className="flex items-center gap-2 flex-wrap">
              <RadioReceiver className="text-amber-600 dark:text-amber-400 animate-pulse" size={18} />
              <h2 className="text-xs font-black uppercase tracking-wider text-slate-900 dark:text-amber-200">
                {isGodMode
                  ? `Active Charge Office Desks — Global (${activeStationsGodView.length})`
                  : isRegionalCommand
                  ? `Active Charge Office Desks — ${currentUser?.region || ''} (${activeStationsGodView.length})`
                  : `Active Charge Office Desks — ${currentUser?.station || ''} (${activeStationsGodView.length})`}
              </h2>
              {lockupMetrics && (
                <div className="flex items-center gap-2 ml-2 text-[10px] font-black uppercase">
                  <span className="px-2 py-0.5 rounded bg-blue-100 text-blue-900 border border-blue-300">
                    Station Lockup: {lockupMetrics.station_lockup ?? 0}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-900 border border-emerald-300">
                    Region Lockup: {lockupMetrics.region_lockup ?? 0}
                  </span>
                </div>
              )}
            </div>

            <span className="text-[11px] font-black uppercase text-amber-900 dark:text-amber-300">
              {desksExpanded ? 'Hide Desks ▲' : 'Show Desks ▼'}
            </span>
          </button>

          {desksExpanded && (
            <div className="p-4 space-y-4">
              {activeStationsGodView.length === 0 ? (
                <p className="text-xs text-slate-500 text-center py-3">
                  No active Charge Office desks currently reported.
                </p>
              ) : (
                <div className="flex flex-row items-stretch gap-3 overflow-x-auto pb-2">
                  {activeStationsGodView.map((st, idx) => {
                    const ocPhone = st.oc_station?.phone || st.oc_station?.contact || st.oc_contact || 'NO PHONE';
                    const ocEmail = st.oc_station?.email || st.oc_email || 'NO EMAIL';
                    const desksList = Array.isArray(st.desks) ? st.desks : [];
                    const sdConstablesList = Array.isArray(st.sd_constables) ? st.sd_constables : [];

                    return (
                      <div
                        key={`${st.station}-${idx}`}
                        className="min-w-[350px] max-w-[440px] shrink-0 p-3.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 space-y-2 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-black text-slate-900 dark:text-white uppercase">
                            {st.station}
                          </span>
                          <span className="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-extrabold px-2 py-0.5 rounded-full">
                            {st.active_sessions_count || 1} / {st.max_concurrent_sessions || 5} Desks
                          </span>
                        </div>

                        <div className="text-[11px] text-slate-600 dark:text-slate-300 font-semibold leading-snug">
                          <span className="font-bold">OC:</span> {st.oc_station?.rank} {st.oc_station?.name || 'N/A'}{' '}
                          <span className="font-mono text-[10px] text-blue-700 dark:text-blue-300">
                            • {ocPhone} • {ocEmail}
                          </span>
                        </div>

                        <div className="text-[11px] text-slate-700 dark:text-slate-300">
                          <span className="font-bold">Duty Officer (Supervisor):</span>{' '}
                          {st.duty_officer?.fnum} {st.duty_officer?.rank} {st.duty_officer?.name || 'N/A'}{' '}
                          {(st.duty_officer?.email || st.duty_officer?.phone) && (
                            <span className="font-mono text-[10px] text-emerald-700 dark:text-emerald-300">
                              • {st.duty_officer?.email || 'NO EMAIL'} • {st.duty_officer?.phone || 'NO PHONE'}
                            </span>
                          )}
                          {st.duty_officer?.cadence && (
                            <span className="ml-1 bg-blue-100 text-blue-800 border border-blue-300 text-[9px] font-black px-1.5 py-0.5 rounded uppercase">
                              {st.duty_officer.cadence}
                            </span>
                          )}
                        </div>

                        <div className="text-[11px] text-slate-700 dark:text-slate-300">
                          <span className="font-bold">SD Constable(s):</span>{' '}
                          {sdConstablesList.length > 0
                            ? sdConstablesList
                                .map((c) => `${c.fnum || ''} ${c.rank || ''} ${c.name || ''}`.trim())
                                .join(' | ')
                            : `${st.sd_constable?.fnum || ''} ${st.sd_constable?.rank || ''} ${st.sd_constable?.name || 'N/A'}`.trim()}
                        </div>

                        {desksList.length > 0 && (
                          <div className="pt-1.5 border-t border-slate-200 dark:border-slate-700 flex flex-row gap-2 overflow-x-auto">
                            {desksList.map((dk, dIdx) => (
                              <div
                                key={dk.jti || dIdx}
                                className="min-w-[145px] bg-white dark:bg-slate-900/80 px-2.5 py-1.5 rounded border border-slate-200 dark:border-slate-700 text-[10px]"
                              >
                                <div className="font-black text-slate-900 dark:text-amber-300">
                                  {dk.desk_label || `DESK ${dk.desk_number}`}
                                </div>
                                <div className="font-semibold text-slate-700 dark:text-slate-200 truncate">
                                  {dk.desk_officer?.rank} {dk.desk_officer?.name || dk.officer_signature || 'VERIFIED'}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}

                        {Array.isArray(st.additional_personnel) && st.additional_personnel.length > 0 && (
                          <div className="pt-1.5 border-t border-slate-200 dark:border-slate-700 space-y-1">
                            <div className="text-[10px] font-black uppercase text-amber-700 dark:text-amber-400">
                              Shift / Additional Officers
                            </div>
                            {st.additional_personnel.map((p, pIdx) => (
                              <div key={pIdx} className="text-[11px] text-slate-700 dark:text-slate-300">
                                <span className="font-bold uppercase text-amber-800 dark:text-amber-300">
                                  {p.responsibility}:
                                </span>{' '}
                                {p.fnum} {p.rank} {p.name}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* 🔒 HIDDEN SECURE AES-ZIP EXPORT BAR (INSIDE OC DETAILS / DESKS DRAWER) */}
              <div className="pt-3 border-t border-amber-200 dark:border-slate-700 flex flex-wrap items-end justify-between gap-3 bg-slate-50 dark:bg-slate-800/60 p-3.5 rounded-xl">
                <div className="space-y-1">
                  <div className="text-[11px] font-black uppercase tracking-wider text-slate-800 dark:text-amber-300 flex items-center gap-1.5">
                    <Lock size={13} className="text-amber-600" />
                    Secure Charge Office Archive (AES-256 Encrypted ZIP • XLSX)
                  </div>
                  <p className="text-[10px] font-semibold text-slate-500 dark:text-slate-400">
                    Password: Your Force Number ({currentUser?.fnum}) • Embedded User Audit Metadata
                  </p>
                </div>

                <div className="flex flex-wrap items-end gap-2">
                  <div>
                    <label className="block text-[9px] font-black uppercase text-slate-500 mb-1">
                      Export Period
                    </label>
                    <select
                      value={exportPeriod}
                      onChange={(e) => setExportPeriod(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-800 dark:text-white"
                    >
                      {EXPORT_PERIOD_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  {exportPeriod === 'CUSTOM' && (
                    <>
                      <div>
                        <label className="block text-[9px] font-black uppercase text-slate-500 mb-1">
                          Start Date
                        </label>
                        <input
                          type="date"
                          value={exportStartDate}
                          onChange={(e) => setExportStartDate(e.target.value)}
                          className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-800 dark:text-white"
                        />
                      </div>
                      <div>
                        <label className="block text-[9px] font-black uppercase text-slate-500 mb-1">
                          End Date
                        </label>
                        <input
                          type="date"
                          value={exportEndDate}
                          onChange={(e) => setExportEndDate(e.target.value)}
                          className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-800 dark:text-white"
                        />
                      </div>
                    </>
                  )}

                  <button
                    type="button"
                    disabled={downloadingExport}
                    onClick={handleSecureChargeOfficeExport}
                    className="px-3.5 py-2 rounded-lg bg-slate-900 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-black uppercase tracking-wider flex items-center gap-1.5 cursor-pointer transition shadow-sm"
                  >
                    <Lock size={13} />
                    {downloadingExport ? 'Encrypting ZIP...' : 'Export Encrypted ZIP'}
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Non-interfering 23:59 / 00:00 EAT SD Lifecycle Notice */}
      {(sdLifecycle?.warning_message || getEatClockMinutes().totalMinutes === 1439) && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-xl border border-amber-400 bg-amber-50 dark:bg-amber-950/40 px-4 py-3 text-xs font-bold text-amber-950 dark:text-amber-200 flex flex-wrap items-center justify-between gap-2"
        >
          <span>
            {sdLifecycle?.warning_message ||
              '23:59 HRS NOTICE: Please record CLOSE SD for the day, then record OPEN SD at 00:00 HRS.'}
          </span>
          <span className="uppercase text-[11px] text-amber-800 dark:text-amber-300">
            Allowed: {allowedActionValues.join(' / ')}
          </span>
        </div>
      )}

      {exhibitPromptActive && (
        <div className="rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-xs font-bold text-red-700">
          EXHIBIT HANDOVER GATE: Receiving Desk Officer ({activeOfficerSignature || currentUser?.fnum}) captured. Enter detailed Charge Office facts of WHO BROUGHT WHAT below; the Exhibits page will open right after saving.
        </div>
      )}

      {/* Main Split: Charge Office SD Entry (Left) + Live Charge Office Entries (Right) */}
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

            {/* Verified Terminal, Duty Officer & Digital Signature Card */}
            {isChargeOffice && activeDeskLabel && (
              <div className="bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-300 dark:border-emerald-700/60 rounded-xl p-3 text-xs space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-black uppercase text-emerald-800 dark:text-emerald-300 flex items-center gap-1">
                    <CheckCircle size={12} /> Verified Terminal &amp; Digital Signature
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

                {activeDutyOfficer?.name && (
                  <div className="text-[10px] font-semibold text-slate-700 dark:text-slate-300">
                    Duty Officer (Supervisor):{' '}
                    <span className="font-bold">
                      {activeDutyOfficer.rank} {activeDutyOfficer.name}
                    </span>
                    {activeDutyOfficer.email && (
                      <span className="font-mono text-emerald-700 dark:text-emerald-300">
                        {' '}• {activeDutyOfficer.email}
                      </span>
                    )}
                  </div>
                )}

                {(activeDutyOfficer?.email || activeDutyOfficer?.phone || activeDeskOfficer?.masked_phone) && (
                  <div className="text-[10px] font-semibold text-emerald-800 dark:text-emerald-300">
                    OTP Verified:{' '}
                    <span className="font-mono">
                      {activeDutyOfficer?.email || activeDutyOfficer?.phone || activeDeskOfficer?.masked_phone}
                    </span>{' '}
                    • Auto-stamped on all SD entries
                  </div>
                )}
              </div>
            )}

            {/* Derived SD Ref & ACTION / NATURE OF REPORT */}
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
                  ACTION / NATURE OF REPORT
                </label>
                <select
                  value={formData.shift_label}
                  onFocus={() => setIsTyping(true)}
                  onBlur={() => setIsTyping(false)}
                  onChange={handleDistinctionChange}
                  className={`w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold ${
                    isRedInkLabel(formData.shift_label) ? 'text-red-600' : 'text-slate-900 dark:text-white'
                  }`}
                >
                  {ACTION_NATURE_OPTIONS.map((dist) => {
                    const enabled = isActionEnabled(dist.value);
                    return (
                      <option key={dist.value} value={dist.value} disabled={!enabled}>
                        {dist.label}
                        {!enabled ? (dist.timeGated ? ' (TIME-GATED)' : ' (LOCKED)') : ''}
                      </option>
                    );
                  })}
                </select>
              </div>
            </div>

            {/* Jurisdiction: Cascading Selector in Super Admin God Mode, Locked for Standard/Desk Users */}
            {isGodMode ? (
              <div className="space-y-3 bg-amber-50/60 dark:bg-amber-950/20 border border-amber-300/70 dark:border-amber-700/50 rounded-xl p-3">
                <div className="text-[10px] font-black uppercase text-amber-800 dark:text-amber-300">
                  Target Jurisdiction & Desk Context (Super Admin Command Reach)
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                      Region
                    </label>
                    <select
                      value={formData.region}
                      onChange={(e) => handleGodRegionChange(e.target.value)}
                      className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                    >
                      {!godRegions.includes(formData.region) && formData.region && (
                        <option value={formData.region}>{formData.region}</option>
                      )}
                      {godRegions.map((reg) => (
                        <option key={reg} value={reg}>{reg}</option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                      Division (District)
                    </label>
                    <select
                      value={formData.division}
                      onChange={(e) => handleGodDivisionChange(e.target.value)}
                      className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                    >
                      {!godDivisions.includes(formData.division) && formData.division && (
                        <option value={formData.division}>{formData.division}</option>
                      )}
                      {godDivisions.map((div) => (
                        <option key={div} value={div}>{div}</option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                      Station / Post
                    </label>
                    <select
                      value={formData.station}
                      onChange={(e) => handleGodStationChange(e.target.value)}
                      className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                    >
                      {!godStations.includes(formData.station) && formData.station && (
                        <option value={formData.station}>{formData.station}</option>
                      )}
                      {godStations.map((stn) => (
                        <option key={stn} value={stn}>{stn}</option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                    Charge Office / Desk Context
                  </label>
                  <select
                    value={targetDesk}
                    onChange={(e) => setTargetDesk(e.target.value)}
                    className="w-full p-2.5 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-white"
                  >
                    <option value="ALL / COMMAND">COMMAND / ALL DESKS (STATION LEVEL)</option>
                    <option value="DESK 1">DESK 1</option>
                    <option value="DESK 2">DESK 2</option>
                    <option value="DESK 3">DESK 3</option>
                    <option value="DESK 4">DESK 4</option>
                    <option value="DESK 5">DESK 5</option>
                  </select>
                </div>
              </div>
            ) : (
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
            )}

            {/* Date & Time */}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                  Date Recorded
                </label>
                <input
                  type="text"
                  value={formData.date_recorded}
                  onFocus={() => setIsTyping(true)}
                  onBlur={() => setIsTyping(false)}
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
                  onFocus={() => setIsTyping(true)}
                  onBlur={() => setIsTyping(false)}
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
                    onFocus={() => setIsTyping(true)}
                    onBlur={() => setIsTyping(false)}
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
                Detailed Charge Office Facts (Handover / Takeover / Who Brought What / SD Remarks) *
              </label>
              <textarea
                ref={narrativeTextareaRef}
                rows={5}
                value={formData.handover_narrative}
                onFocus={() => setIsTyping(true)}
                onBlur={() => setIsTyping(false)}
                onChange={(e) => setFormData({ ...formData, handover_narrative: e.target.value })}
                placeholder="Write full facts of the duty handover, duty takeover, who brought what exhibit/property, descriptions, quantities/serials, and SD remarks..."
                className={`w-full p-3 rounded-xl border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-xs focus:outline-none focus:border-blue-500 ${
                  isDutyHandoverLabel(formData.shift_label)
                    ? 'uppercase text-red-600 font-bold'
                    : isExhibitLabel(formData.shift_label)
                    ? 'text-red-600 font-semibold'
                    : 'text-slate-900 dark:text-white'
                }`}
              />
            </div>

            {/* 🟢 OFFICER LOGGING GATE (UNLOCKS SUBMIT BUTTON) */}
            {!isGodMode && (
              <div className="p-3.5 rounded-xl border border-blue-200 dark:border-blue-800 bg-blue-50/60 dark:bg-slate-800/70 space-y-3">
                <div>
                  <label className="block text-[11px] font-black text-blue-900 dark:text-blue-300 uppercase mb-1">
                    Entered By (Select Officer on Duty or Other) *
                  </label>
                  <select
                    value={selectedLoggerKey}
                    onFocus={() => setIsTyping(true)}
                    onBlur={() => setIsTyping(false)}
                    onChange={(e) => setSelectedLoggerKey(e.target.value)}
                    className="w-full p-2.5 rounded-lg border border-blue-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                  >
                    <option value="">-- Select Officer to Unlock Log Button --</option>
                    {onDutyPersonnelOptions.map((person) => (
                      <option key={person.key} value={person.key}>
                        {person.displayLabel}
                      </option>
                    ))}
                    <option value="OTHER">OTHER (Transfer / Different Beat / Visiting Officer)</option>
                  </select>
                </div>

                {selectedLoggerKey === 'OTHER' && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-2 border-t border-blue-200 dark:border-slate-700">
                    <div>
                      <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                        Force Number *
                      </label>
                      <input
                        type="text"
                        value={otherOfficer.fnum}
                        onFocus={() => setIsTyping(true)}
                        onBlur={() => setIsTyping(false)}
                        onChange={(e) => setOtherOfficer({ ...otherOfficer, fnum: e.target.value })}
                        placeholder="e.g. 63034 / A/2408"
                        className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                      />
                    </div>
                    <div>
                      <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                        Rank *
                      </label>
                      <input
                        type="text"
                        value={otherOfficer.rank}
                        onFocus={() => setIsTyping(true)}
                        onBlur={() => setIsTyping(false)}
                        onChange={(e) => setOtherOfficer({ ...otherOfficer, rank: e.target.value })}
                        placeholder="e.g. PC, CPL, SGT, AIP"
                        className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                        Full Name *
                      </label>
                      <input
                        type="text"
                        value={otherOfficer.name}
                        onFocus={() => setIsTyping(true)}
                        onBlur={() => setIsTyping(false)}
                        onChange={(e) => setOtherOfficer({ ...otherOfficer, name: e.target.value })}
                        placeholder="Officer's full name"
                        className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                      />
                    </div>
                    <div>
                      <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                        Phone Contact *
                      </label>
                      <input
                        type="tel"
                        value={otherOfficer.phone}
                        onFocus={() => setIsTyping(true)}
                        onBlur={() => setIsTyping(false)}
                        onChange={(e) => setOtherOfficer({ ...otherOfficer, phone: e.target.value })}
                        placeholder="+2567XXXXXXXX"
                        className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                      />
                    </div>
                    <div>
                      <label className="block text-[10px] font-extrabold text-slate-600 dark:text-slate-300 uppercase mb-1">
                        Email (Optional)
                      </label>
                      <input
                        type="email"
                        value={otherOfficer.email}
                        onFocus={() => setIsTyping(true)}
                        onBlur={() => setIsTyping(false)}
                        onChange={(e) => setOtherOfficer({ ...otherOfficer, email: e.target.value })}
                        placeholder="officer@upf.go.ug"
                        className="w-full p-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-slate-900 dark:text-white"
                      />
                    </div>
                  </div>
                )}
              </div>
            )}

            {isMovementLabel(formData.shift_label) && (
              <label className="flex items-center gap-2 p-2.5 rounded-xl border border-indigo-300 dark:border-indigo-700 bg-indigo-50/70 dark:bg-indigo-950/30 text-xs font-bold text-indigo-900 dark:text-indigo-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={openCanineAfterSave}
                  onChange={(e) => setOpenCanineAfterSave(e.target.checked)}
                  className="w-4 h-4 accent-indigo-600 cursor-pointer"
                />
                <span>
                  Open Canine Operations after saving to auto-fill this {formData.shift_label} SD Ref
                </span>
              </label>
            )}

            <button
              type="submit"
              disabled={submitting || isReadOnlyObserver || !isLoggerUnlocked}
              className="w-full py-3 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white font-black text-xs uppercase tracking-wider flex items-center justify-center gap-2 shadow cursor-pointer transition"
            >
              {!isLoggerUnlocked ? <Lock size={14} /> : <Send size={14} />}
              {!isLoggerUnlocked
                ? 'Select Officer Particulars Above to Unlock'
                : submitting
                ? 'Recording...'
                : pendingExhibitRedirect || isExhibitLabel(formData.shift_label)
                ? 'Save Charge Office Entry & Open Exhibits'
                : openCanineAfterSave && isMovementLabel(formData.shift_label)
                ? 'Save Charge Office Entry & Open Canine'
                : `Record ${formData.shift_label}`}
            </button>
          </form>
        </div>

        {/* Right Side: Instant Red-Ink Display + CHARGE OFFICE ENTRIES (N) */}
        <div className="lg:col-span-7 space-y-4">
          {/* Live right-side display turning RED immediately when DUTY HANDOVER is selected */}
          <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 p-4">
            <div className="flex items-center justify-between gap-2 pb-2 border-b border-slate-200 dark:border-slate-700">
              <span className="text-[11px] font-black uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Active Display Preview — SD REF: {formData.sd_ref || computeDerivedSdRef}
              </span>
              <span
                className={`text-[10px] font-black px-2.5 py-0.5 rounded uppercase ${
                  isRedInkLabel(formData.shift_label)
                    ? 'bg-red-100 text-red-600 border border-red-300'
                    : 'bg-slate-100 text-slate-800 border border-slate-300'
                }`}
              >
                {formData.shift_label}
              </span>
            </div>
            <p
              className={`mt-2.5 text-xs whitespace-pre-line leading-relaxed ${
                isDutyHandoverLabel(formData.shift_label)
                  ? 'uppercase text-red-600 font-bold'
                  : isExhibitLabel(formData.shift_label)
                  ? 'text-red-600 font-semibold'
                  : 'text-slate-800 dark:text-slate-200'
              }`}
            >
              {(() => {
                const baseText = formData.handover_narrative || 'Selected entry text will appear here.';
                return isDutyHandoverLabel(formData.shift_label) ? baseText.toUpperCase() : baseText;
              })()}
            </p>
          </div>

          {/* Renamed Ledger: CHARGE OFFICE ENTRIES (N) */}
          <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden">
            <div className="bg-slate-900 text-white px-5 py-3.5 flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-extrabold uppercase tracking-wider">
                CHARGE OFFICE ENTRIES ({filteredHandovers.length})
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
                  No Charge Office entries match the selected time window or filter.
                </p>
              ) : (
                filteredHandovers.map((item) => {
                  const lbl = String(item.shift_label || 'DUTY HANDOVER').toUpperCase();
                  const isDutyHo = isDutyHandoverLabel(lbl);
                  const redInk = Boolean(item.is_red_ink || isRedInkLabel(lbl));
                  const bodyText = isDutyHo
                    ? String(item.handover_narrative || '').toUpperCase()
                    : item.handover_narrative;

                  return (
                    <div
                      key={item.id || `${item.sd_ref}-${item.time_recorded}`}
                      onClick={() => {
                        setActiveDossier(item);
                        setDossierExpanded(false);
                      }}
                      title="Click to open full A4 Charge Office Dossier"
                      className="p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 hover:bg-blue-50/50 dark:hover:bg-slate-800 hover:border-blue-400 dark:hover:border-blue-500 space-y-2 cursor-pointer transition-all group"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-xs font-black text-blue-700 dark:text-blue-400 uppercase group-hover:underline">
                            SD REF: {item.sd_ref}
                          </span>
                          <span
                            className={`text-[10px] font-black px-2 py-0.5 rounded border uppercase ${
                              redInk
                                ? 'bg-red-50 text-red-600 border-red-300'
                                : 'bg-amber-100 text-amber-900 border-amber-300'
                            }`}
                          >
                            {lbl}
                          </span>
                          <span className="text-[11px] font-bold text-slate-700 dark:text-slate-300 uppercase">
                            {item.station} ({item.region})
                          </span>
                        </div>
                        <span className="text-[11px] font-mono font-bold text-slate-500 dark:text-slate-400">
                          {item.date_recorded} • {item.time_recorded}
                        </span>
                      </div>

                      <p
                        className={`text-xs whitespace-pre-line leading-relaxed ${
                          redInk ? 'text-red-600 font-semibold' : 'text-slate-800 dark:text-slate-200'
                        } ${isDutyHo ? 'uppercase font-bold' : ''}`}
                      >
                        {bodyText}
                      </p>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-slate-200/80 dark:border-slate-700 text-[10px] font-bold text-slate-500 dark:text-slate-400">
                        <span>Signed By / Desk: {item.created_by_account || 'CHARGE_OFFICE'}</span>
                        <div className="flex items-center gap-2">
                          {item.division && <span>Division: {item.division}</span>}
                          {isMovementLabel(lbl) && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                triggerCanineDoor({
                                  action: lbl,
                                  sd_ref: item.sd_ref,
                                  station: item.station,
                                  region: item.region,
                                  date_recorded: item.date_recorded,
                                  time_recorded: item.time_recorded,
                                  desk_officer: item.created_by_account || 'CHARGE_OFFICE',
                                  charge_office_entry_id: item.id,
                                  narrative: item.handover_narrative,
                                });
                              }}
                              className="px-2 py-0.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[10px] font-black uppercase flex items-center gap-1 cursor-pointer"
                            >
                              <Dog size={11} /> Use in Canine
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
        </div>
      </div>

      {/* A4 Size Expandable / Collapsible Dossier Modal */}
      {activeDossier && (
        <div
          className="fixed inset-0 z-[250] bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto"
          onClick={() => {
            setActiveDossier(null);
            setDossierExpanded(false);
          }}
        >
          <div
            className={`bg-white dark:bg-slate-900 rounded-xl border border-slate-300 dark:border-slate-700 shadow-2xl flex flex-col overflow-hidden transition-all duration-300 max-h-[95vh] ${
              dossierExpanded ? 'w-full max-w-[1200px]' : 'w-full max-w-[210mm]'
            }`}
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Toolbar */}
            <div className="bg-slate-900 text-white px-5 py-3 flex flex-wrap items-center justify-between gap-3 shrink-0 print:hidden">
              <div>
                <div className="text-[10px] font-black uppercase tracking-wider text-amber-400 flex items-center gap-2">
                  <span>SD REF: {activeDossier.sd_ref}</span>
                  <span className="bg-slate-700 text-slate-200 px-2 py-0.5 rounded">
                    {dossierExpanded ? 'Expanded View' : 'A4 Sheet View'}
                  </span>
                </div>
                <div
                  className={`text-sm font-black uppercase mt-0.5 ${
                    isRedInkLabel(activeDossier.shift_label) ? 'text-red-400' : 'text-white'
                  }`}
                >
                  {activeDossier.shift_label} — {activeDossier.station} ({activeDossier.region})
                </div>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setDossierExpanded((prev) => !prev)}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold border border-slate-600 cursor-pointer"
                >
                  {dossierExpanded ? 'Collapse to A4' : 'Expand View'}
                </button>
                <button
                  type="button"
                  onClick={() => window.print()}
                  className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold cursor-pointer"
                >
                  Print A4
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setActiveDossier(null);
                    setDossierExpanded(false);
                  }}
                  className="px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold cursor-pointer"
                >
                  Close
                </button>
              </div>
            </div>

            {/* A4 Document Sheet */}
            <div className="overflow-y-auto bg-slate-100 dark:bg-slate-950 p-4 sm:p-6 flex justify-center flex-1">
              <div
                className={`bg-white text-slate-900 border border-slate-300 shadow-md p-8 sm:p-10 transition-all duration-300 flex flex-col justify-between ${
                  dossierExpanded ? 'w-full' : 'w-[210mm] min-h-[297mm]'
                }`}
              >
                <div>
                  {/* Official A4 Header */}
                  <div className="border-b-2 border-slate-900 pb-4 mb-6 flex flex-wrap justify-between items-start gap-4">
                    <div>
                      <h2 className="text-lg font-black uppercase tracking-wide text-slate-900">
                        Uganda Police Force — Charge Office Station Diary
                      </h2>
                      <p className="text-xs font-bold text-slate-600 uppercase mt-1">
                        {activeDossier.region} • Division: {activeDossier.division || activeDossier.station} • Station: {activeDossier.station}
                      </p>
                    </div>
                    <div className="text-right font-mono text-xs">
                      <div className="font-black text-blue-800">
                        SD REF: {activeDossier.sd_ref}
                      </div>
                      <div className="text-slate-600 font-bold mt-0.5">
                        {activeDossier.date_recorded} • {activeDossier.time_recorded}
                      </div>
                    </div>
                  </div>

                  {/* Classification & Signatory Box */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 bg-slate-50 border border-slate-200 p-4 rounded-lg mb-6 text-xs">
                    <div>
                      <span className="block text-[10px] font-bold uppercase text-slate-500">
                        Action / Nature of Report
                      </span>
                      <span
                        className={`font-black uppercase ${
                          isRedInkLabel(activeDossier.shift_label) ? 'text-red-600' : 'text-slate-900'
                        }`}
                      >
                        {activeDossier.shift_label}
                      </span>
                    </div>
                    <div>
                      <span className="block text-[10px] font-bold uppercase text-slate-500">
                        Signed By / Verified Desk
                      </span>
                      <span className="font-bold text-slate-900">
                        {activeDossier.created_by_account || 'CHARGE_OFFICE'}
                      </span>
                    </div>
                  </div>

                  {/* Detailed Charge Office Facts */}
                  <div className="mb-8">
                    <h3 className="text-xs font-black uppercase tracking-wider text-slate-600 border-b border-slate-200 pb-1.5 mb-3">
                      Detailed Charge Office Facts / SD Remarks
                    </h3>
                    <p
                      className={`text-sm whitespace-pre-wrap leading-relaxed ${
                        isRedInkLabel(activeDossier.shift_label)
                          ? 'text-red-600 font-semibold'
                          : 'text-slate-900'
                      } ${isDutyHandoverLabel(activeDossier.shift_label) ? 'uppercase font-bold' : ''}`}
                    >
                      {isDutyHandoverLabel(activeDossier.shift_label)
                        ? String(activeDossier.handover_narrative || '').toUpperCase()
                        : activeDossier.handover_narrative}
                    </p>
                  </div>
                </div>

                {/* Official A4 Footer */}
                <div className="mt-12 pt-4 border-t border-slate-300 flex flex-wrap justify-between items-end gap-4 text-xs text-slate-600">
                  <div>
                    <span className="block text-[10px] font-bold uppercase text-slate-400">
                      Digital Signature / Desk Stamp
                    </span>
                    <span className="font-bold text-slate-900">
                      {activeDossier.created_by_account || 'CHARGE_OFFICE'}
                    </span>
                  </div>
                  <div className="text-right font-mono text-[10px] text-slate-500">
                    KMP Centralised Security Data Management System
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ChargeOfficeHandover;
