import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { 
  Shield, PlusCircle, Edit, Search, X, AlertTriangle, CheckCircle, 
  Filter, Save, Truck, Loader2, Lock, RefreshCw, Box, HardDrive, Camera, Home
} from 'lucide-react';
import { stripHtmlTags } from "./helpers";
import { authFetch, hasValidSession } from './api';

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KMP NORTH", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "KMP EAST", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "KMP SOUTH", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

const EXHIBIT_CATEGORIES = [
  'MOTOR VEHICLE', 'MOTORCYCLE', 'ELECTRONICS/COMPUTER', 'FIREARM/AMMUNITION', 
  'CURRENCY/MONEY', 'NARCOTICS/DRUGS', 'DOCUMENTS/VALUABLES', 'WATERCRAFT/BOAT', 'GENERAL PROPERTY'
];

const CASE_REF_TYPES = ['SD REF:', 'CRB:', 'TAR:', 'GEF:', 'DEF:'];

const STATUS_OPTIONS = [
  'UNDER INVESTIGATION', 'PENDING COURT', 'IN COURT', 'UNCLAIMED', 
  'FORFEITED', 'CLEARED', 'DISPOSED BY COURT', 'CUSTOM'
];

const POLICE_UNITS = [
  'CID', 'CRIME INTELLIGENCE', 'TRAFFIC', 'FFU', '999 ERU', 'K9 UNIT', 'COUNTER TERRORISM', 'SFC', 'PPG', 'SHACU', 'IGG', 'EPPU', 'PMPU', 'IOV', 'COURT PROPERTY', 'UPDF', 'MILITARY POLICE', 'CUSTOM'
];

const isStationEquivalent = (statA, statB) => {
  const a = stripHtmlTags(statA || '').trim().toUpperCase();
  const b = stripHtmlTags(statB || '').trim().toUpperCase();
  if (!a || !b) return false;
  if (a === b) return true;

  const cleanA = a.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');
  const cleanB = b.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');

  return cleanA === cleanB && cleanA.length > 0;
};

const getOfficialRegionForStation = (stationName, dbRegion) => {
  const cleanStation = stripHtmlTags(stationName || '').trim().toUpperCase();
  const cleanDbRegion = stripHtmlTags(dbRegion || '').trim().toUpperCase();
  
  if (REGIONAL_HIERARCHY[cleanDbRegion] && REGIONAL_HIERARCHY[cleanDbRegion].some(s => isStationEquivalent(s, cleanStation))) {
    return cleanDbRegion;
  }
  
  for (const [regionName, stationsList] of Object.entries(REGIONAL_HIERARCHY)) {
    if (stationsList.some(s => isStationEquivalent(s, cleanStation))) return regionName;
  }
  return cleanDbRegion || 'KMP GENERAL';
};

const MetricCard = ({ title, value, colorClass }) => (
  <div className="bg-white dark:bg-slate-800 p-2.5 rounded-xl border border-emerald-200 dark:border-emerald-900 shadow-sm flex flex-col items-center justify-center text-center">
    <h4 className="text-[9px] font-extrabold mb-1 uppercase tracking-wider text-emerald-800 dark:text-emerald-400 truncate w-full">{title}</h4>
    <div className={`text-base font-black leading-none ${colorClass}`}>{value}</div>
  </div>
);

const ExpandableTableCard = ({ title, children, onToggle }) => {
  const [expanded, setExpanded] = useState(false);
  return (
    <>
      {expanded && <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[9990] animate-in fade-in" />}
      <div className={expanded ? "fixed inset-4 sm:inset-10 z-[9999] bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-emerald-500 flex flex-col animate-in zoom-in-95 duration-200 overflow-hidden" : "bg-white dark:bg-slate-800 rounded-2xl shadow-sm border border-emerald-200 dark:border-slate-700 overflow-hidden flex flex-col"}>
        <div className="bg-emerald-900 dark:bg-slate-950 px-5 py-3.5 border-b border-emerald-800 flex justify-between items-center shrink-0 text-white">
          <h3 className="font-extrabold text-xs uppercase tracking-wider flex items-center"><Box size={16} className="mr-2 text-emerald-400"/> {stripHtmlTags(title)}</h3>
          <button onClick={(e) => { e.stopPropagation(); const nextState = !expanded; setExpanded(nextState); if (onToggle) onToggle(nextState); }} className="text-[11px] text-emerald-300 hover:text-white font-bold transition flex items-center bg-emerald-950 px-3 py-1 rounded-lg border border-emerald-700 cursor-pointer">
            {expanded ? 'Collapse View ↙' : 'Expand View ↗'}
          </button>
        </div>
        <div className={`w-full ${expanded ? 'flex-1 overflow-hidden [&>div]:max-h-full [&>div]:h-full' : ''}`}>
          {children}
        </div>
      </div>
    </>
  );
};

const ExhibitsRegistry = ({ currentUser, canViewGlobal = false, setSidebarOpen = () => {}, isReadOnlyObserver = false, setCurrentPage }) => {
  const [serverExhibits, setServerExhibits] = useState([]);
  const [isFetching, setIsFetching] = useState(false);
  const [operation, setOperation] = useState('new');
  const [notification, setNotification] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [dateFilter, setDateFilter] = useState('ALL TIME');

  const userRoleClean = stripHtmlTags(currentUser?.role || '').toUpperCase();
  const userPosClean = stripHtmlTags(currentUser?.position || '').toUpperCase();
  const userRegClean = stripHtmlTags(currentUser?.region || '').toUpperCase();

  const isGlobalTier = ['SUPER_ADMIN', 'ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(userRoleClean) || 
    ['KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN OFFICER'].includes(userPosClean) || 
    currentUser?.permissions?.view_global_roster === true;

  const isKmpSystemManager = userRoleClean === 'SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');
  const isKmpSpecialist = userRoleClean === 'ASSISTANT_SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');

  const canViewGlobalLevel = canViewGlobal || isGlobalTier || isKmpSystemManager || isKmpSpecialist;
  const canViewGlobalActive = canViewGlobalLevel;
  
  const isRegionalCommand = ['RPC', 'DEPUTY_RPC', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN', 'STATION_ADMIN', 'DIVISION_ADMIN'].includes(userRoleClean) && !canViewGlobalLevel;

  const isChargeOfficeDesk =
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(userRoleClean) ||
    userPosClean.includes('CHARGE OFFICE') ||
    stripHtmlTags(currentUser?.fnum || '').toUpperCase().startsWith('CO-') ||
    stripHtmlTags(currentUser?.fnum || '').toUpperCase().startsWith('CO_');

  const [deskHandoff, setDeskHandoff] = useState(() => {
    try {
      const raw = sessionStorage.getItem('kmp_charge_office_desk_handoff');
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed?.from_charge_office && (!parsed.target_page || parsed.target_page === 'exhibits')) {
        return parsed;
      }
    } catch {
      // ignore storage errors
    }
    return null;
  });

  useEffect(() => {
    const handleDeskHandoff = (e) => {
      const detail = e?.detail;
      if (detail?.from_charge_office && (!detail.target_page || detail.target_page === 'exhibits')) {
        setDeskHandoff(detail);
      }
    };
    window.addEventListener('kmp:charge-office-desk-handoff', handleDeskHandoff);
    return () => window.removeEventListener('kmp:charge-office-desk-handoff', handleDeskHandoff);
  }, []);

  const activeDeskSignature =
    deskHandoff?.officer_signature ||
    deskHandoff?.created_by_account ||
    currentUser?.charge_office?.officer_signature ||
    '';

  const resolvedActorLabel = activeDeskSignature
    ? stripHtmlTags(activeDeskSignature)
    : `${stripHtmlTags(currentUser?.name || '')} (${stripHtmlTags(currentUser?.fnum || '')})`;

  const handleReturnDashboard = useCallback(() => {
    let returnTarget = isChargeOfficeDesk ? 'charge_office_handover' : 'home';
    try {
      const raw = sessionStorage.getItem('kmp_charge_office_desk_handoff');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed?.from_charge_office) {
          returnTarget =
            parsed.return_page === 'charge-office'
              ? 'charge_office_handover'
              : (parsed.return_page || 'charge_office_handover');
        }
      }
      sessionStorage.removeItem('kmp_charge_office_desk_handoff');
    } catch {
      // ignore storage errors
    }
    if (typeof setCurrentPage === 'function') {
      setCurrentPage(returnTarget);
    }
  }, [isChargeOfficeDesk, setCurrentPage]);

  const [filterRegion, setFilterRegion] = useState(canViewGlobalActive ? 'ALL REGIONS' : userRegClean);
  const [filterStation, setFilterStation] = useState((canViewGlobalActive || isRegionalCommand) ? 'ALL STATIONS' : stripHtmlTags(currentUser?.station || '').toUpperCase());

  // Custom Input Toggle States
  const [isCustomUnit, setIsCustomUnit] = useState(false);
  const [customUnitInput, setCustomUnitInput] = useState('');

  const isFilterInitialized = useRef(false);
  useEffect(() => {
    if (!isFilterInitialized.current && currentUser?.station) {
      if (canViewGlobalActive) {
        setFilterRegion('ALL REGIONS');
        setFilterStation('ALL STATIONS');
      } else if (isRegionalCommand) {
        setFilterRegion(userRegClean);
        setFilterStation('ALL STATIONS');
      } else {
        setFilterRegion(userRegClean);
        setFilterStation(stripHtmlTags(currentUser?.station || '').toUpperCase());
      }
      isFilterInitialized.current = true;
    }
  }, [canViewGlobalActive, isRegionalCommand, userRegClean, currentUser?.station]);

  const [filterCaseType, setFilterCaseType] = useState('ALL');
  const [filterStatus, setFilterStatus] = useState('ALL');
  const [filterUnit, setFilterUnit] = useState('ALL');
  
  const [customStatusInput, setCustomStatusInput] = useState('');

  const getTodayString = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Nairobi' }).split(',')[0].replace(/\//g, '-');

  const getDateRangeParams = (filterOption) => {
    if (filterOption === 'ALL TIME') return { start: null, end: null };
    const end = new Date();
    const start = new Date();
    if (filterOption === 'LAST 7 DAYS') { start.setDate(start.getDate() - 7); }
    else if (filterOption === 'LAST 30 DAYS') { start.setDate(start.getDate() - 30); }
    else if (filterOption === 'LAST 90 DAYS') { start.setDate(start.getDate() - 90); }
    const pad = (n) => n.toString().padStart(2, '0');
    const format = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    
    if (filterOption === 'TODAY') return { start: format(start), end: format(start) };
    
    return { start: format(start), end: format(end) };
  };

  const [formData, setFormData] = useState({
    id: null,
    category: 'MOTOR VEHICLE',
    reg_no: '',
    type_make: '',
    colour: '',
    date_impounded: getTodayString(),
    case_no_prefix: '',
    case_no_value: '',
    reason: '',
    status: 'UNDER INVESTIGATION',
    unit_responsible: 'CID',
    assorted_items: 'NIL',
    comment: 'NIL',
    photo_url: '',
    region: userRegClean,
    station: stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || ''),
    impounded_by_fnum: stripHtmlTags(currentUser?.fnum || ''),
    impounded_by_rank: stripHtmlTags(currentUser?.rank || ''),
    impounded_by_name: stripHtmlTags(currentUser?.name || ''),
    date_cleared: '',
    entered_by: resolvedActorLabel
  });

  useEffect(() => {
    if (!deskHandoff || operation !== 'new') return;
    setFormData((prev) => {
      const next = {
        ...prev,
        region: deskHandoff.region ? stripHtmlTags(deskHandoff.region).toUpperCase() : prev.region,
        station: deskHandoff.station ? stripHtmlTags(deskHandoff.station).toUpperCase() : prev.station,
        entered_by: resolvedActorLabel,
      };
      if (deskHandoff.sd_ref && !prev.case_no_value) {
        const rawRef = stripHtmlTags(deskHandoff.sd_ref).trim().toUpperCase();
        const basePrefixes = ['SD REF', 'CRB', 'TAR', 'GEF', 'DEF'];
        const matchingBase = basePrefixes.find((p) => rawRef.startsWith(p));
        if (matchingBase) {
          let val = rawRef.substring(matchingBase.length).trim();
          if (val.startsWith(':') || val.startsWith('-')) val = val.substring(1).trim();
          next.case_no_prefix = `${matchingBase}:`;
          next.case_no_value = val;
        } else {
          next.case_no_prefix = 'SD REF:';
          next.case_no_value = rawRef;
        }
      }
      return next;
    });
  }, [deskHandoff, operation, resolvedActorLabel]);

  // 🟢 NEW: Intercept URL parameters from CrimeIncidentRegistry cross-link
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const incidentRef = params.get('incident_ref');
    const suspectId = params.get('suspect_id');

    if (incidentRef) {
      let extractedPrefix = '';
      let extractedValue = incidentRef;
      
      const basePrefixes = ['SD REF', 'CRB', 'TAR', 'GEF', 'DEF'];
      const matchingBase = basePrefixes.find(p => incidentRef.toUpperCase().startsWith(p));
      
      if (matchingBase) {
        extractedPrefix = matchingBase + ':';
        extractedValue = incidentRef.substring(matchingBase.length).trim();
        if (extractedValue.startsWith(':') || extractedValue.startsWith('-')) {
          extractedValue = extractedValue.substring(1).trim();
        }
      }

      setFormData(prev => ({
        ...prev,
        case_no_prefix: extractedPrefix,
        case_no_value: extractedValue,
        comment: suspectId ? `LINKED TO SUSPECT ID: ${suspectId}` : 'NIL'
      }));
      
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, []);

  useEffect(() => {
    const handler = setTimeout(() => setDebouncedSearch(searchQuery), 400);
    return () => clearTimeout(handler);
  }, [searchQuery]);

  const fetchExhibits = useCallback(async () => {
    if (!hasValidSession()) return;
    setIsFetching(true);
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
      if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
      
      if (filterCaseType && filterCaseType !== 'ALL') params.append('case_type', filterCaseType);
      if (filterStatus && filterStatus !== 'ALL') params.append('status_filter', filterStatus);
      if (filterUnit && filterUnit !== 'ALL') params.append('unit', filterUnit);
      
      if (debouncedSearch) params.append('search', debouncedSearch);

      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);

      params.append('limit', '300');

      const res = await authFetch(`/api/v1/exhibits?${params.toString()}`);
      if (res && res.ok) {
        const data = await res.json();
        setServerExhibits(Array.isArray(data) ? data : []);
      }
    } catch (err) {
      console.error("Failed to load exhibits:", err);
    } finally {
      setIsFetching(false);
    }
  }, [filterRegion, filterStation, filterCaseType, filterStatus, filterUnit, debouncedSearch, dateFilter]);

  useEffect(() => {
    fetchExhibits();
  }, [fetchExhibits]);

  const resetForm = () => {
    setOperation('new');
    setFormData({
      id: null,
      category: 'MOTOR VEHICLE',
      reg_no: '',
      type_make: '',
      colour: '',
      date_impounded: getTodayString(),
      case_no_prefix: '',
      case_no_value: '',
      reason: '',
      status: 'UNDER INVESTIGATION',
      unit_responsible: 'CID',
      assorted_items: 'NIL',
      comment: 'NIL',
      photo_url: '',
      region: deskHandoff?.region ? stripHtmlTags(deskHandoff.region).toUpperCase() : userRegClean,
      station: deskHandoff?.station
        ? stripHtmlTags(deskHandoff.station).toUpperCase()
        : stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || ''),
      impounded_by_fnum: stripHtmlTags(currentUser?.fnum || ''),
      impounded_by_rank: stripHtmlTags(currentUser?.rank || ''),
      impounded_by_name: stripHtmlTags(currentUser?.name || ''),
      date_cleared: '',
      entered_by: resolvedActorLabel
    });
    setCustomStatusInput('');
    setIsCustomUnit(false);
    setCustomUnitInput('');
  };

  const handleInputChange = (e) => {
    const { name, value } = e.target;
    const clean = stripHtmlTags(value);
    
    if (name === 'status' && clean === 'CUSTOM') {
      setFormData(prev => ({ ...prev, status: 'CUSTOM' }));
      return;
    }

    if (name === 'unit_responsible') {
      if (clean === 'CUSTOM') {
        setIsCustomUnit(true);
        setFormData(prev => ({ ...prev, unit_responsible: 'CUSTOM' }));
      } else {
        setIsCustomUnit(false);
        setFormData(prev => ({ ...prev, unit_responsible: clean.toUpperCase() }));
      }
      return;
    }

    if (name === 'region') {
      setFormData(prev => ({ ...prev, region: clean, station: REGIONAL_HIERARCHY[clean]?.[0] || '' }));
    } else {
      setFormData(prev => ({ ...prev, [name]: clean.toUpperCase() }));
    }
  };

  // 🟢 NEW: S3 Photo Upload handler mapped exactly to the backend /api/v1/investigation/upload
  const handleExhibitPhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification({ type: 'success', text: "⏳ Uploading exhibit photo securely to S3 Vault..." });
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("category", "exhibit_photo");
      uploadData.append("case_id", stripHtmlTags(formData.case_no_value || "NEW_EXHIBIT"));

      try {
        const token = localStorage.getItem('kmp_authToken') || sessionStorage.getItem('kmp_authToken');
        const API_URL = import.meta.env?.VITE_API_URL || "https://kmp-tracker-system-centralised-security.onrender.com";
          
        const response = await fetch(`${API_URL}/api/v1/investigation/upload`, { 
            method: "POST", 
            headers: { "Authorization": `Bearer ${token}` }, 
            body: uploadData 
        });
          
        if (!response.ok) throw new Error("Upload failed");
          
        const data = await response.json();
          
        if (data.full_s3_url || data.cloud_storage_path || data.url) {
          setFormData(prev => ({ 
              ...prev, 
              photo_url: stripHtmlTags(data.url || data.full_s3_url || `https://kmp-tracker-system-tu-16-06-26.s3.eu-central-1.amazonaws.com/${data.cloud_storage_path}`) 
          }));
          setNotification({ type: 'success', text: "✅ Exhibit photo uploaded successfully!" });
        } else {
            throw new Error("Invalid response");
        }
      } catch (error) {
        console.error("Upload error:", error);
        setFormData(prev => ({ ...prev, photo_url: URL.createObjectURL(file) }));
        setNotification({ type: 'error', text: "⚠️ API unreachable. Using temporary local preview." });
      }
    }
  };

  const handleFormSubmit = async (e) => {
    e.preventDefault();
    if (isReadOnlyObserver) return alert("SECURITY RESTRICTION: Read-Only mode active.");

    const finalCaseNo = formData.case_no_prefix 
      ? `${formData.case_no_prefix} ${formData.case_no_value}`.trim() 
      : formData.case_no_value.trim();

    if (!finalCaseNo || !formData.type_make) {
      return setNotification({ type: 'error', text: 'Item Description and Case Number are required.' });
    }

    const finalStatus = formData.status === 'CUSTOM' ? customStatusInput.toUpperCase() : formData.status;
    const finalUnit = formData.unit_responsible === 'CUSTOM' ? customUnitInput.toUpperCase() : formData.unit_responsible;

    const payload = {
      ...formData,
      reg_no: formData.reg_no.trim() || 'NIL',
      case_no: finalCaseNo,
      status: finalStatus,
      unit_responsible: finalUnit,
      region: getOfficialRegionForStation(formData.station, formData.region),
      entered_by: resolvedActorLabel,
      timestamp: new Date().toISOString(),
      date_cleared: formData.date_cleared === '' ? null : formData.date_cleared
    };

    try {
      const endpoint = operation === 'update' && formData.id ? `/api/v1/exhibits/${formData.id}` : `/api/v1/exhibits`;
      const method = operation === 'update' && formData.id ? 'PUT' : 'POST';

      const res = await authFetch(endpoint, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || "Server rejected exhibit record.");
      }

      setNotification({ type: 'success', text: operation === 'update' ? '✅ Exhibit record updated successfully!' : '✅ Exhibit successfully impounded & logged!' });
      fetchExhibits();
      resetForm();
      setTimeout(() => setNotification(null), 4000);
    } catch (err) {
      setNotification({ type: 'error', text: `❌ ${err.message}` });
    }
  };

  const populateEditForm = (item) => {
    if (isReadOnlyObserver) return;
    setOperation('update');
    
    let isStandardStatus = STATUS_OPTIONS.includes((item.status || '').toUpperCase());
    let isStandardUnit = POLICE_UNITS.includes((item.unit_responsible || '').toUpperCase());
    
    let extractedPrefix = '';
    let extractedValue = item.case_no || '';
    
    const basePrefixes = ['SD REF', 'CRB', 'TAR', 'GEF', 'DEF'];
    const matchingBase = basePrefixes.find(p => extractedValue.toUpperCase().startsWith(p));
    
    if (matchingBase) {
      extractedPrefix = matchingBase + ':';
      extractedValue = extractedValue.substring(matchingBase.length).trim();
      if (extractedValue.startsWith(':') || extractedValue.startsWith('-')) {
        extractedValue = extractedValue.substring(1).trim();
      }
    }

    let extractedCategory = item.category || 'MOTOR VEHICLE';
    let extractedTypeMake = item.type_make || '';
    
    if (!item.category && extractedTypeMake.includes(' - ')) {
      const parts = extractedTypeMake.split(' - ');
      if (EXHIBIT_CATEGORIES.includes(parts[0].trim())) {
        extractedCategory = parts[0].trim();
        extractedTypeMake = parts.slice(1).join(' - ').trim();
      }
    }

    setFormData({
      ...item,
      id: item.id || item.sn,
      category: extractedCategory,
      type_make: extractedTypeMake,
      status: isStandardStatus ? item.status : 'CUSTOM',
      unit_responsible: isStandardUnit ? item.unit_responsible : 'CUSTOM',
      date_cleared: item.date_cleared || '',
      case_no_prefix: extractedPrefix,
      case_no_value: extractedValue,
      photo_url: item.photo_url || ''
    });
    
    if (!isStandardStatus) {
      setCustomStatusInput(item.status);
    }

    if (!isStandardUnit) {
      setIsCustomUnit(true);
      setCustomUnitInput(item.unit_responsible);
    } else {
      setIsCustomUnit(false);
      setCustomUnitInput('');
    }
    
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const filteredExhibits = useMemo(() => {
    return [...serverExhibits];
  }, [serverExhibits]);

  const metrics = useMemo(() => {
    const getCount = (statusName) => 
      filteredExhibits.filter(e => (e.status || '').toUpperCase() === statusName).length;

    return {
      total: filteredExhibits.length,
      investigating: getCount('UNDER INVESTIGATION'),
      pendingCourt: getCount('PENDING COURT'),
      inCourt: getCount('IN COURT'),
      unclaimed: getCount('UNCLAIMED'),
      forfeited: getCount('FORFEITED'),
      cleared: getCount('CLEARED'),
      disposed: getCount('DISPOSED BY COURT')
    };
  }, [filteredExhibits]);

  const getRegPlaceholder = () => {
    if (['MOTOR VEHICLE', 'MOTORCYCLE'].includes(formData.category)) return "e.g. UGH 190C";
    if (formData.category === 'ELECTRONICS/COMPUTER') return "e.g. SERIAL NUMBER / MAC ADDRESS";
    if (formData.category === 'CURRENCY/MONEY') return "e.g. BATCH NO / TRACE ID (Or type NIL)";
    if (formData.category === 'WATERCRAFT/BOAT') return "e.g. REGISTRATION NO / HULL ID";
    return "e.g. SERIAL NO OR 'NIL'";
  };

  const handleExportFilteredData = async () => {
    if (!serverExhibits.length) {
      alert("No records available to export for the selected filters.");
      return;
    }
    
    setNotification({ type: 'success', text: "⏳ Generating official Encrypted ZIP export from database. Please wait..." });
    
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
      if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
      
      if (filterCaseType && filterCaseType !== 'ALL') params.append('case_type', filterCaseType);
      if (filterStatus && filterStatus !== 'ALL') params.append('status_filter', filterStatus);
      if (filterUnit && filterUnit !== 'ALL') params.append('unit', filterUnit);
      
      if (debouncedSearch) params.append('search', debouncedSearch);

      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);

      const response = await authFetch(`/api/v1/exhibits/export?${params.toString()}`);
      if (!response.ok) throw new Error("Export failed on server.");
      
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      
      const disposition = response.headers.get('Content-Disposition');
      let filename = 'KMP_EXHIBITS_ENCRYPTED_EXPORT.zip';
      if (disposition && disposition.indexOf('filename=') !== -1) {
          filename = disposition.split('filename=')[1].replace(/["']/g, '');
      } else {
          const timestamp = new Date().toISOString().split('T')[0];
          filename = `KMP_EXHIBITS_ENCRYPTED_${timestamp}.zip`;
      }

      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      setNotification(null);
    } catch (err) {
      console.error("Export error:", err);
      setNotification({ type: 'error', text: "❌ Failed to generate export file." });
    }
  };

  return (
    <div className="p-4 max-w-[1800px] mx-auto space-y-6 relative z-10 font-sans">
      
      <div className="bg-emerald-950 text-white px-6 py-5 rounded-2xl shadow-xl flex flex-col md:flex-row items-center justify-between gap-4 border border-emerald-800">
        <div className="flex items-center space-x-4">
          <img src="/upf_badge.png" alt="UPF Logo" className="w-12 h-12 object-contain contrast-200 brightness-110 drop-shadow-md" onError={(e) => e.target.style.display = 'none'} />
          <div>
            <h1 className="text-xl font-black tracking-wide uppercase flex items-center">
              <Box className="w-5 h-5 mr-2 text-emerald-400" /> Impounded Fleet & Exhibits Register
            </h1>
            <p className="text-xs text-emerald-300 mt-1 uppercase tracking-wider font-semibold">
              Command accounting and ledger for all impounded vehicles, electronics, currency, and property exhibits.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {activeDeskSignature && (
            <span className="bg-emerald-900/90 text-emerald-200 border border-emerald-500/50 text-[10px] font-black px-2.5 py-1.5 rounded-lg uppercase tracking-wider">
              Active Desk: {activeDeskSignature}
            </span>
          )}
          {isReadOnlyObserver && (
            <span className="bg-amber-500/20 text-amber-300 border border-amber-500/40 text-xs font-black px-3 py-1.5 rounded-lg flex items-center">
              <Lock size={13} className="mr-1.5"/> Read-Only Mode Active
            </span>
          )}
          {typeof setCurrentPage === 'function' && (
            <button
              type="button"
              onClick={handleReturnDashboard}
              className="px-3.5 py-2 bg-slate-900 hover:bg-emerald-800 text-white rounded-lg text-xs font-extrabold uppercase tracking-wider flex items-center gap-1.5 border border-emerald-700 shadow-sm cursor-pointer transition-colors"
            >
              <Home size={14} className="text-amber-400" />
              {deskHandoff?.from_charge_office || isChargeOfficeDesk
                ? 'Charge Office Dashboard'
                : 'Home Dashboard'}
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2.5">
        <MetricCard title="Total Exhibits" value={metrics.total} colorClass="text-emerald-950 dark:text-emerald-100" />
        <MetricCard title="Under Investigation" value={metrics.investigating} colorClass="text-purple-700 dark:text-purple-400" />
        <MetricCard title="Pending Court" value={metrics.pendingCourt} colorClass="text-indigo-700 dark:text-indigo-400" />
        <MetricCard title="In Court" value={metrics.inCourt} colorClass="text-blue-700 dark:text-blue-400" />
        <MetricCard title="Unclaimed" value={metrics.unclaimed} colorClass="text-slate-700 dark:text-slate-300" />
        <MetricCard title="Forfeited" value={metrics.forfeited} colorClass="text-red-700 dark:text-red-400" />
        <MetricCard title="Cleared" value={metrics.cleared} colorClass="text-emerald-700 dark:text-emerald-400" />
        <MetricCard title="Disposed By Court" value={metrics.disposed} colorClass="text-teal-700 dark:text-teal-400" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        
        {!isReadOnlyObserver && (
          <div className="lg:col-span-4 space-y-4">
            <div className={`rounded-2xl shadow-sm border overflow-hidden transition-colors ${operation === 'update' ? 'bg-amber-50 border-amber-300 dark:bg-amber-950/20 dark:border-amber-700/50' : 'bg-white dark:bg-slate-900 border-emerald-200 dark:border-slate-700'}`}>
              <div className={`px-4 py-3 flex justify-between items-center ${operation === 'update' ? 'bg-amber-700 text-white' : 'bg-emerald-900 text-white'}`}>
                <h3 className="font-extrabold text-xs uppercase tracking-wider flex items-center">
                  {operation === 'new' ? <PlusCircle size={15} className="mr-1.5" /> : <Edit size={15} className="mr-1.5" />}
                  {operation === 'new' ? 'Impound New Exhibit' : `Updating Record #${formData.id}`}
                </h3>
                {operation === 'update' && (
                  <button type="button" onClick={resetForm} className="text-[10px] bg-white/20 hover:bg-white/30 text-white px-2 py-1 rounded font-bold cursor-pointer flex items-center transition-colors">
                    <RefreshCw size={12} className="mr-1"/> Switch to New Entry
                  </button>
                )}
              </div>

              {notification && (
                <div className={`m-3 p-2.5 rounded-lg text-xs font-bold flex items-center ${notification.type === 'error' ? 'bg-red-50 text-red-700 border border-red-200' : 'bg-emerald-50 text-emerald-800 border border-emerald-200'}`}>
                  {notification.type === 'error' ? <AlertTriangle size={14} className="mr-2 text-red-500 shrink-0"/> : <CheckCircle size={14} className="mr-2 text-emerald-600 shrink-0"/>}
                  {notification.text}
                </div>
              )}

              <form onSubmit={handleFormSubmit} className="p-4 space-y-3 text-xs">
                
                <div className="grid grid-cols-2 gap-3">
                  <div className="col-span-1">
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Exhibit Category *</label>
                    <select name="category" value={formData.category} onChange={handleInputChange} className="w-full border rounded-lg p-2 font-bold bg-emerald-50 dark:bg-slate-800 text-emerald-900 dark:text-emerald-100 border-emerald-300 dark:border-slate-600 outline-none focus:ring-2 focus:ring-emerald-500">
                      {EXHIBIT_CATEGORIES.map(cat => <option key={cat} value={cat}>{cat}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Date In *</label>
                    <input type="date" name="date_impounded" required value={formData.date_impounded} onChange={handleInputChange} className="w-full border rounded-lg p-2 font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1" title="Leave blank or type NIL if no identifier exists">Identifier (Reg / Serial) </label>
                    <input type="text" name="reg_no" value={formData.reg_no} onChange={handleInputChange} placeholder={getRegPlaceholder()} className="w-full border rounded-lg p-2 uppercase font-black text-emerald-800 bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                  </div>
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Item Desc (Make/Type) *</label>
                    <input type="text" name="type_make" required value={formData.type_make} onChange={handleInputChange} placeholder="e.g. DELL LAPTOP / 50K NOTES" className="w-full border rounded-lg p-2 uppercase font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                  </div>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Colour / Physical Features *</label>
                  <input type="text" name="colour" required value={formData.colour} onChange={handleInputChange} placeholder="e.g. SILVER WITH CRACKED SCREEN / RED" className="w-full border rounded-lg p-2 uppercase font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="col-span-2">
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Case No (SD/CRB/TAR) *</label>
                    <div className="flex shadow-sm rounded-lg">
                      <select 
                        name="case_no_prefix" 
                        value={formData.case_no_prefix} 
                        onChange={handleInputChange} 
                        className="border border-r-0 rounded-l-lg p-2 bg-slate-100 dark:bg-slate-700 font-bold text-slate-700 dark:text-slate-200 outline-none cursor-pointer"
                      >
                        <option value="">No Prefix</option>
                        {CASE_REF_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
                      </select>
                      <input 
                        type="text" 
                        name="case_no_value" 
                        required 
                        value={formData.case_no_value} 
                        onChange={handleInputChange} 
                        placeholder="e.g. 030/2026" 
                        className="w-full border rounded-r-lg p-2 uppercase font-bold text-blue-700 bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" 
                      />
                    </div>
                  </div>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Reason (Offence / Context) *</label>
                  <input type="text" name="reason" required value={formData.reason} onChange={handleInputChange} placeholder="e.g. MURDER BY MOB / MONEY LAUNDERING" className="w-full border rounded-lg p-2 uppercase font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Status</label>
                    <select name="status" value={formData.status} onChange={handleInputChange} className="w-full border rounded-lg p-2 font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500">
                      {STATUS_OPTIONS.map(opt => <option key={opt} value={opt}>{opt}</option>)}
                    </select>
                    {formData.status === 'CUSTOM' && (
                      <input type="text" placeholder="Specify Status" value={customStatusInput} onChange={(e) => setCustomStatusInput(e.target.value)} required className="w-full border rounded-lg p-2 mt-1 uppercase font-bold bg-amber-50 dark:bg-slate-700 outline-none focus:ring-2 focus:ring-amber-500" />
                    )}
                  </div>
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Unit Responsible</label>
                    <select name="unit_responsible" value={formData.unit_responsible} onChange={handleInputChange} className="w-full border rounded-lg p-2 font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500">
                      <option value="GENERAL">GENERAL POLICE</option>
                      {POLICE_UNITS.map(unit => <option key={unit} value={unit}>{unit}</option>)}
                    </select>
                    {formData.unit_responsible === 'CUSTOM' && (
                      <input type="text" placeholder="Specify Unit" value={customUnitInput} onChange={(e) => setCustomUnitInput(e.target.value)} required className="w-full border rounded-lg p-2 mt-1 uppercase font-bold bg-amber-50 dark:bg-slate-700 outline-none focus:ring-2 focus:ring-amber-500" />
                    )}
                  </div>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Assorted Items / Accessories</label>
                  <input type="text" name="assorted_items" value={formData.assorted_items} onChange={handleInputChange} placeholder="e.g. KEYS / CHARGER" className="w-full border rounded-lg p-2 uppercase font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                </div>

                {/* 🟢 NEW: Exhibit Photographic Evidence Section */}
                <div className="bg-emerald-50 dark:bg-slate-800/60 p-3 rounded-xl border border-emerald-200 dark:border-emerald-900 space-y-2 mt-3">
                  <label className="block text-[10px] font-bold text-emerald-800 dark:text-emerald-400 mb-1.5 flex items-center">
                    <Camera size={14} className="mr-1.5"/> Photographic Evidence (Optional)
                  </label>
                  <div className="flex items-center space-x-3">
                    {formData.photo_url ? ( 
                      <img src={formData.photo_url} alt="Exhibit" className="w-16 h-16 rounded object-cover border-2 border-emerald-300 dark:border-emerald-800 shadow-sm" /> 
                    ) : ( 
                      <div className="w-16 h-16 rounded bg-emerald-100 dark:bg-emerald-950 flex flex-col items-center justify-center text-emerald-400 dark:text-emerald-500 border border-dashed border-emerald-300 dark:border-emerald-800 text-center p-1 text-[9px]">
                        <Camera size={16} className="mb-1 opacity-60"/>
                        No Photo
                      </div> 
                    )}
                    <input 
                      type="file" 
                      accept="image/*" 
                      onChange={handleExhibitPhotoUpload} 
                      className="text-[11px] file:mr-3 file:py-1.5 file:px-3 file:rounded file:border-0 file:text-[11px] file:font-bold file:bg-emerald-700 file:text-white hover:file:bg-emerald-800 w-full cursor-pointer text-slate-700 dark:text-slate-300" 
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3 mt-3">
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Region *</label>
                    <select name="region" value={formData.region} onChange={handleInputChange} disabled={!canViewGlobalLevel} className="w-full border rounded-lg p-2 font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-50">
                      {canViewGlobalLevel ? Object.keys(REGIONAL_HIERARCHY).map(reg => <option key={reg} value={reg}>{reg}</option>) : <option value={userRegClean}>{userRegClean}</option>}
                    </select>
                  </div>
                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Station *</label>
                    <select name="station" value={formData.station} onChange={handleInputChange} disabled={!(canViewGlobalLevel || isRegionalCommand)} className="w-full border rounded-lg p-2 font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-50">
                      {(canViewGlobalLevel || isRegionalCommand) ? (REGIONAL_HIERARCHY[formData.region] || []).map(stn => <option key={stn} value={stn}>{stn}</option>) : <option value={stripHtmlTags(currentUser?.station || '')}>{stripHtmlTags(currentUser?.station || '')}</option>}
                    </select>
                  </div>
                </div>

                <div className="bg-emerald-50 dark:bg-slate-800/60 p-3 rounded-xl border border-emerald-200 dark:border-emerald-900 space-y-2">
                  <h4 className="font-extrabold text-emerald-900 dark:text-emerald-400 uppercase text-[10px]">Command Audit Trail</h4>
                  <div className="grid grid-cols-3 gap-2">
                    <input type="text" name="impounded_by_fnum" value={formData.impounded_by_fnum} onChange={handleInputChange} placeholder="F/No" className="border rounded p-1.5 uppercase font-mono text-[11px] bg-white dark:bg-slate-800 dark:text-slate-100 outline-none" title="Impounding Officer F/No" />
                    <input type="text" name="impounded_by_rank" value={formData.impounded_by_rank} onChange={handleInputChange} placeholder="Rank" className="border rounded p-1.5 uppercase font-bold text-[11px] bg-white dark:bg-slate-800 dark:text-slate-100 outline-none" title="Impounding Officer Rank" />
                    <input type="text" name="impounded_by_name" value={formData.impounded_by_name} onChange={handleInputChange} placeholder="Name" className="border rounded p-1.5 uppercase font-bold text-[11px] bg-white dark:bg-slate-800 dark:text-slate-100 outline-none" title="Impounding Officer Name" />
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-400 mb-0.5">Date Cleared (Update Later)</label>
                    <input type="date" name="date_cleared" value={formData.date_cleared} onChange={handleInputChange} className="w-full border rounded p-1.5 text-xs bg-white dark:bg-slate-800 dark:text-slate-100 outline-none" />
                  </div>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Comment</label>
                  <input type="text" name="comment" value={formData.comment} onChange={handleInputChange} className="w-full border rounded-lg p-2 uppercase font-bold bg-white dark:bg-slate-800 dark:text-slate-100 outline-none focus:ring-2 focus:ring-emerald-500" />
                </div>

                <button type="submit" className={`w-full text-white font-black py-3 rounded-xl shadow-md transition cursor-pointer uppercase tracking-wider text-xs flex items-center justify-center ${operation === 'update' ? 'bg-amber-700 hover:bg-amber-800' : 'bg-emerald-800 hover:bg-emerald-900'}`}>
                  <Save size={15} className="mr-1.5"/> {operation === 'new' ? 'Commit Exhibit Record' : 'Save Record Updates'}
                </button>
              </form>
            </div>
          </div>
        )}

        <div className={isReadOnlyObserver ? "lg:col-span-12 space-y-4" : "lg:col-span-8 space-y-4"}>
          
          <div className="bg-white dark:bg-slate-900 p-4 rounded-2xl shadow-sm border border-emerald-200 dark:border-slate-800 flex flex-col gap-3">
            
            <div className="flex flex-col sm:flex-row gap-3 items-center justify-between w-full">
              <div className="relative flex-1 w-full">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 w-4 h-4" />
                <input 
                  type="text" 
                  value={searchQuery} 
                  onChange={(e) => setSearchQuery(e.target.value)} 
                  placeholder="Search Reg No, Category, Serial, Case No, Reason..." 
                  className="w-full pl-9 pr-3 py-2 border dark:border-slate-700 rounded-xl text-xs font-bold outline-none focus:border-emerald-500 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100" 
                />
                {searchQuery && <button onClick={() => setSearchQuery('')} className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 font-bold">×</button>}
              </div>

              <div className="flex items-center gap-2 w-full sm:w-auto">
                <select value={dateFilter} onChange={(e) => setDateFilter(e.target.value)} className="border dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-bold bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none cursor-pointer">
                  <option value="ALL TIME">ALL TIME</option>
                  <option value="TODAY">TODAY ONLY</option>
                  <option value="LAST 7 DAYS">LAST 7 DAYS</option>
                  <option value="LAST 30 DAYS">LAST 30 DAYS</option>
                  <option value="LAST 90 DAYS">LAST 90 DAYS</option>
                </select>

                <select value={filterRegion} onChange={(e) => { setFilterRegion(stripHtmlTags(e.target.value)); setFilterStation('ALL STATIONS'); }} disabled={!canViewGlobalLevel} className="border dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-bold bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 disabled:opacity-50 outline-none cursor-pointer">
                  {canViewGlobalLevel ? (<><option value="ALL REGIONS">ALL REGIONS</option>{Object.keys(REGIONAL_HIERARCHY).map(reg => <option key={reg} value={reg}>{reg}</option>)}</>) : <option value={userRegClean}>{userRegClean}</option>}
                </select>

                <select value={filterStation} onChange={(e) => setFilterStation(stripHtmlTags(e.target.value))} disabled={!(canViewGlobalLevel || isRegionalCommand)} className="border dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-bold bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 disabled:opacity-50 outline-none cursor-pointer">
                  {(canViewGlobalLevel || isRegionalCommand) ? (<><option value="ALL STATIONS">ALL STATIONS</option>{filterRegion !== 'ALL REGIONS' && REGIONAL_HIERARCHY[filterRegion] ? REGIONAL_HIERARCHY[filterRegion].map(stn => <option key={stn} value={stn}>{stn}</option>) : null}</>) : <option value={stripHtmlTags(currentUser?.station || '').toUpperCase()}>{stripHtmlTags(currentUser?.station || '').toUpperCase()}</option>}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 border-t dark:border-slate-800 pt-3">
              <span className="text-[10px] font-black text-slate-500 uppercase tracking-wider flex items-center"><Filter size={12} className="mr-1"/> Logic Filters:</span>
              
              <select value={filterCaseType} onChange={(e) => setFilterCaseType(e.target.value)} className="border dark:border-slate-700 rounded-lg px-2 py-1.5 text-[11px] font-bold bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 outline-none cursor-pointer shadow-sm">
                <option value="ALL">ANY CASE TYPE</option>
                {CASE_REF_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
              </select>

              <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)} className="border dark:border-slate-700 rounded-lg px-2 py-1.5 text-[11px] font-bold bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 outline-none cursor-pointer shadow-sm">
                <option value="ALL">ANY STATUS</option>
                {STATUS_OPTIONS.map(status => <option key={status} value={status}>{status}</option>)}
              </select>

              <select value={filterUnit} onChange={(e) => setFilterUnit(e.target.value)} className="border dark:border-slate-700 rounded-lg px-2 py-1.5 text-[11px] font-bold bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 outline-none cursor-pointer shadow-sm">
                <option value="ALL">ANY UNIT RESPONSIBLE</option>
                {POLICE_UNITS.map(unit => <option key={unit} value={unit}>{unit}</option>)}
              </select>

              {(filterCaseType !== 'ALL' || filterStatus !== 'ALL' || filterUnit !== 'ALL') && (
                <button onClick={() => { setFilterCaseType('ALL'); setFilterStatus('ALL'); setFilterUnit('ALL'); }} className="text-[10px] text-red-500 font-bold hover:underline cursor-pointer ml-2 flex items-center">
                  <X size={10} className="mr-1"/> Clear Advanced
                </button>
              )}

              <button type="button" onClick={handleExportFilteredData} className="ml-auto px-3 py-1.5 text-[11px] font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer bg-emerald-700 text-white border-emerald-800 hover:bg-emerald-800">
                <HardDrive className="w-3 h-3 mr-1.5" />
                Export Encrypted ZIP
              </button>
            </div>

          </div>

          <ExpandableTableCard title="Impounded Fleet & Property Exhibits Ledger" onToggle={(expanded) => { setSidebarOpen?.(!expanded); }}>
            <div className="overflow-x-auto w-full max-h-[65vh] custom-scrollbar">
              <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-700 text-xs whitespace-nowrap">
                <thead className="bg-emerald-900 text-white sticky top-0 z-10 font-black text-[10px]">
                  <tr>
                    <th className="px-3 py-3 text-center w-12">S/NO</th>
                    <th className="px-3 py-3 text-center w-12"><Camera size={14} className="mx-auto" /></th>
                    <th className="px-3 py-3 text-left">IDENTIFIER (REG/SERIAL)</th>
                    <th className="px-3 py-3 text-left">CATEGORY</th>
                    <th className="px-3 py-3 text-left">DESCRIPTION</th>
                    <th className="px-3 py-3 text-left">COLOUR/FEATURES</th>
                    <th className="px-3 py-3 text-center">DATE IN</th>
                    <th className="px-3 py-3 text-left">CASE NO.</th>
                    <th className="px-3 py-3 text-left">REASON</th>
                    <th className="px-3 py-3 text-center">STATUS</th>
                    <th className="px-3 py-3 text-center">UNIT RESP</th>
                    <th className="px-3 py-3 text-left">ASSORTED ITEMS</th>
                    <th className="px-3 py-3 text-left">IMPOUNDED BY</th>
                    <th className="px-3 py-3 text-left">ENTERED BY</th>
                    <th className="px-3 py-3 text-left">COMMENT</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-700 font-medium">
                  {isFetching ? (
                    <tr><td colSpan="15" className="text-center py-8 text-slate-500 animate-pulse"><Loader2 className="w-6 h-6 mx-auto animate-spin mb-2 text-emerald-600" /> Syncing exhibit records...</td></tr>
                  ) : filteredExhibits.length === 0 ? (
                    <tr><td colSpan="15" className="text-center py-8 text-slate-400 font-bold">No impounded fleet or exhibits found matching your filters.</td></tr>
                  ) : (
                    filteredExhibits.map((item, index) => {
                      
                      let displayCategory = item.category || 'MOTOR VEHICLE';
                      let displayType = stripHtmlTags(item.type_make);
                      if (!item.category && displayType.includes(' - ')) {
                        const parts = displayType.split(' - ');
                        if (EXHIBIT_CATEGORIES.includes(parts[0].trim())) {
                          displayCategory = parts[0].trim();
                          displayType = parts.slice(1).join(' - ').trim();
                        }
                      }

                      return (
                        <tr key={item.id || item.sn || index} onClick={() => populateEditForm(item)} title="Click to edit this record" className="hover:bg-amber-50 dark:hover:bg-slate-800 transition-colors cursor-pointer group">
                          <td className="px-3 py-2.5 text-center font-black">{filteredExhibits.length - index}</td>
                          
                          {/* 🟢 NEW: Renders the photo preview directly in the table if it exists */}
                          <td className="px-3 py-2.5 text-center">
                            {item.photo_url ? (
                              <img src={item.photo_url} alt="Exhibit" className="w-8 h-8 rounded object-cover border border-emerald-300 dark:border-emerald-700 shadow-sm inline-block" />
                            ) : (
                              <span className="text-slate-300 dark:text-slate-600">-</span>
                            )}
                          </td>
                          
                          <td className="px-3 py-2.5 font-extrabold text-emerald-800 dark:text-emerald-400 group-hover:text-amber-700">{stripHtmlTags(item.reg_no)}</td>
                          <td className="px-3 py-2.5 font-black text-[10px] text-slate-500">{displayCategory}</td>
                          <td className="px-3 py-2.5 font-bold uppercase">{displayType}</td>
                          <td className="px-3 py-2.5 uppercase">{stripHtmlTags(item.colour)}</td>
                          <td className="px-3 py-2.5 text-center font-mono">{stripHtmlTags(item.date_impounded)}</td>
                          <td className="px-3 py-2.5 font-extrabold text-blue-700 dark:text-blue-400">{stripHtmlTags(item.case_no)}</td>
                          <td className="px-3 py-2.5 uppercase font-semibold">{stripHtmlTags(item.reason)}</td>
                          <td className="px-3 py-2.5 text-center">
                            <span className={`px-2 py-0.5 rounded-full font-extrabold text-[9px] ${
                            (item.status || '').toUpperCase() === 'IN COURT' ? 'bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300' :
                            (item.status || '').toUpperCase() === 'PENDING COURT' ? 'bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300' :
                            (item.status || '').toUpperCase() === 'UNDER INVESTIGATION' ? 'bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300' :
                            (item.status || '').toUpperCase() === 'CLEARED' || (item.status || '').toUpperCase() === 'DISPOSED BY COURT' ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300' :
                            (item.status || '').toUpperCase() === 'FORFEITED' ? 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300' :
                            'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                            }`}>
                              {stripHtmlTags(item.status)}
                            </span>
                          </td>
                          <td className="px-3 py-2.5 text-center font-bold">{stripHtmlTags(item.unit_responsible)}</td>
                          <td className="px-3 py-2.5">{stripHtmlTags(item.assorted_items || 'NIL')}</td>
                          <td className="px-3 py-2.5 text-[11px] font-semibold">{item.impounded_by_rank ? `${item.impounded_by_rank} ${item.impounded_by_name} (${item.impounded_by_fnum})` : 'N/A'}</td>
                          <td className="px-3 py-2.5 text-[10px] text-slate-500">{stripHtmlTags(item.entered_by)}</td>
                          <td className="px-3 py-2.5 italic text-slate-600 dark:text-slate-400">{stripHtmlTags(item.comment || 'NIL')}</td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </ExpandableTableCard>
        </div>
      </div>
    </div>
  );
};

export default ExhibitsRegistry;
