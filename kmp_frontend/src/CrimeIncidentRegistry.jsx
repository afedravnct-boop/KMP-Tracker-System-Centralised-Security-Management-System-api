// src/CrimeIncidentRegistry.jsx
import React, { useState, useEffect, useMemo, useCallback, useRef, Suspense, lazy } from 'react';

import {  
  Shield, Users, PlusCircle, Edit, Search, X, AlertTriangle, CheckCircle, Lock, Camera, HardDrive, Save, Sprout, Loader2, Car, Flame, Box, FileText, Download, ArrowUpRight, Printer, Home
} from 'lucide-react';
import ReactQuill from 'react-quill-new';
import 'react-quill-new/dist/quill.snow.css';
import { authFetch, hasValidSession } from './api';
import { printAppReceipt } from './utils/printAppReceipt';
import PrisonerPropertyAppModal from './components/crime/PrisonerPropertyAppModal';
import ReferenceEscalator from './components/crime/ReferenceEscalator';
import StatementRecorder from './components/crime/StatementRecorder';

 
export const stripHtmlTags = (str) => {
  if (str === null || str === undefined) return '';
  return String(str).replace(/<[^>]*>?/gm, '');
};

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE", "TRAFFIC", "LOGISTICS", "FLYING SQUAD", "CRIME INTELLIGENCE", "PRO"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

const KMP_HQ_STATIONS = new Set([
  "KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE",
  "KMP", "KMP HQ", "KMP CI", "KMP OPS", "KMP OPERATIONS", "KMP 999", "KMP ERU", "KMP SOCO",
  "TRAFFIC", "LOGISTICS", "FLYING SQUAD", "CRIME INTELLIGENCE", "PRO"
]);

const extractIsoDateFromRef = (val) => {
  const clean = stripHtmlTags(val || '').replace(/\s+/g, '');
  const m = clean.match(/(\d{2})\/(\d{2})\/(\d{4})$/);
  if (!m) return null;
  const [, dd, mm, yyyy] = m;
  const dNum = Number(dd), mNum = Number(mm), yNum = Number(yyyy);
  if (mNum < 1 || mNum > 12 || dNum < 1 || dNum > 31 || yNum < 1990 || yNum > 2100) return null;
  return `${yyyy}-${mm}-${dd}`;
};


const STANDARD_OFFENCES = ["Murder", "Aggravated Robbery", "Theft", "Assault", "Burglary", "Defilement / Rape", "Traffic Accident (Fatal)", "Traffic Accident (Minor)", "Fraud / Forgery", "Drug Offenses"];
const EXHIBIT_CATEGORIES = ['MOTOR VEHICLE', 'MOTORCYCLE', 'ELECTRONICS/COMPUTER', 'FIREARM/AMMUNITION', 'CURRENCY/MONEY', 'NARCOTICS/DRUGS', 'DOCUMENTS/VALUABLES', 'WATERCRAFT/BOAT', 'GENERAL PROPERTY'];

const CASE_STATUS_OPTIONS = [
  "ACTIVE INVESTIGATION",
  "FILE SANCTIONED",
  "FORWARDED TO DPP/RSA",
  "SUSPECT(S) APPEARED",
  "BAIL",
  "ACQUITTED",
  "CLOSED",
  "CONVICTED",
  "COURT RECOMMENDED ADR",
  "PARTIES SOUGHT ADR",
  "FILE PUT AWAY",
  "COMPLAINANT WITHDREW INTEREST"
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

const INVALID_SUSPECT_REFS = new Set([
  '', 'N/A', 'NA', 'NONE', 'NULL', 'NIL', 'PENDING', 'PENDING SD REF', 'SYNCING...'
]);

const normalizeSuspectRef = (val) =>
  stripHtmlTags(val || '')
    .trim()
    .toUpperCase()
    .replace(/:\s*/g, ': ')   // standardize "CRB:001/2026" -> "CRB: 001/2026"
    .replace(/\s+/g, ' ');

const normalizeSuspectName = (val) =>
  stripHtmlTags(val || '').trim().toUpperCase().replace(/\s+/g, ' ');


// Canonical form for matching & deduplication (treats "CRB: 001/2026" and "CRB 001/2026" as identical)
const canonicalSuspectRef = (val) =>
  normalizeSuspectRef(val).replace(/:/g, '').replace(/\s+/g, ' ').trim();

const hasValidSuspectRef = (val) => {
  const norm = normalizeSuspectRef(val);
  if (!norm || INVALID_SUSPECT_REFS.has(norm)) return false;
  // Must contain at least one digit (blocks bare prefixes like "SD REF:", "CRB:", "OB:", etc.)
  return /\d/.test(norm);
};

const buildSuspectCompositeKey = (station, ref, name) =>
  `${normalizeSuspectName(station)}::${canonicalSuspectRef(ref)}::${normalizeSuspectName(name)}`;


const resolveActiveCaseRef = (operation, formData) => {
  if (operation === 'update') {
    return normalizeSuspectRef(formData.sd_ref);
  }
  const cleanNum = stripHtmlTags(formData.ref_number || '').trim();
  if (!cleanNum || cleanNum.toUpperCase() === 'SYNCING...') return '';

  const rawPrefix = stripHtmlTags(formData.ref_type || '').trim();
  if (!rawPrefix || rawPrefix.toUpperCase() === 'OTHER') {
    return normalizeSuspectRef(cleanNum);
  }

  const barePrefix = rawPrefix.replace(/:$/, '').trim();
  const alreadyHasPrefix =
    barePrefix &&
    new RegExp(`^${barePrefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?::\\s*|\\s+)`, 'i').test(cleanNum);

  return normalizeSuspectRef(alreadyHasPrefix ? cleanNum : `${rawPrefix} ${cleanNum}`);
};


const getOfficialRegionForStation = (stationName, dbRegion) => {
  const cleanStation = stripHtmlTags(stationName || '').trim().toUpperCase();
  const cleanDbRegion = stripHtmlTags(dbRegion || '').trim().toUpperCase();

  if (REGIONAL_HIERARCHY[cleanDbRegion] && REGIONAL_HIERARCHY[cleanDbRegion].some(s => isStationEquivalent(s, cleanStation))) {
    return cleanDbRegion;
  }

  for (const [regionName, stationsList] of Object.entries(REGIONAL_HIERARCHY)) {
    if (stationsList.some(s => isStationEquivalent(s, cleanStation))) {
      return regionName;
    }
  }

  return cleanDbRegion || 'KMP GENERAL';
};

const autoCapitalize = (text) => {
  if (!text) return '';
  return stripHtmlTags(text).replace(/(^\s*(?:<[^>]+>\s*)*|[\.\!\?]\s+(?:<[^>]+>\s*)*|<(?:p|br|div|li|h[1-6])[^>]*>\s*)([a-z])/gi, (match, prefix, letter) => {
    return prefix + letter.toUpperCase();
  });
};

const extractPlainText = (htmlString) => {
  if (!htmlString) return '';
  return stripHtmlTags(htmlString);
};

const MetricCard = ({ title, value, colorClass }) => {
  const isKMPMaster = title === 'KMP Master Lock-up' || title === 'KMP Master';
  return (
    <div className={`bg-white dark:bg-slate-800 p-2 rounded-lg border border-slate-200 dark:border-slate-700 shadow-[0_1px_2px_rgba(0,0,0,0.05)] flex flex-col items-center justify-center text-center hover:bg-slate-50 dark:hover:bg-slate-700/50 transition-colors ${isKMPMaster ? 'bg-amber-50/80 dark:bg-amber-950/40 border-amber-300 dark:border-amber-800 ring-1 ring-amber-300 dark:ring-amber-800 shadow-md scale-[1.02]' : ''}`}>
      <h4 className={`text-[8px] font-extrabold mb-0.5 uppercase tracking-wider leading-tight w-full break-words ${isKMPMaster ? 'text-amber-800 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'}`}>
        {stripHtmlTags(title)}
      </h4>
      <div className={`text-sm font-black leading-none flex items-center justify-center ${colorClass}`}>
        {value === "Pending" ? (
          <span className="text-[10px] text-red-600 dark:text-red-400 bg-red-50 dark:bg-red-950 px-1.5 py-0.5 rounded border border-red-200 dark:border-red-900 animate-pulse">Pending</span>
        ) : (
          stripHtmlTags(String(value))
        )}
      </div>
    </div>
  );
};

const ExpandableTableCard = ({ title, children, onToggle }) => {
  const [expanded, setExpanded] = useState(false);
  return (
    <>
      {expanded && <div className="fixed inset-0 bg-slate-950/80 z-[9990] animate-in fade-in" />}
      <div className={expanded ? "fixed inset-4 sm:inset-10 z-[9999] bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-300 dark:border-slate-700 flex flex-col animate-in zoom-in-95 duration-200 overflow-hidden" : "bg-white dark:bg-slate-800 rounded-xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden flex flex-col"}>
        <div className="bg-slate-900 dark:bg-slate-950 px-3.5 py-2.5 sm:px-5 sm:py-3 border-b border-slate-200 dark:border-slate-800 flex justify-between items-center shrink-0">
          <h3 className="font-extrabold text-white text-xs uppercase tracking-wider">{stripHtmlTags(title)}</h3>
          <button onClick={(e) => { e.stopPropagation(); const nextState = !expanded; setExpanded(nextState); if (onToggle) onToggle(nextState); }} className="text-[11px] text-blue-400 hover:text-white font-bold transition flex items-center bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded-md border border-slate-700 shadow-inner cursor-pointer">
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


// 🟢 EMBEDDED COMPONENT: Direct Statements Directory (Browse & Fetch without Case Ref)
const StatementsDirectoryModal = ({ filterRegion, filterStation, onClose }) => {
    const [statements, setStatements] = useState([]);
    const [loading, setLoading] = useState(true);
    const [searchTerm, setSearchTerm] = useState('');
    const [categoryFilter, setCategoryFilter] = useState('ALL');
    const [activeStmt, setActiveStmt] = useState(null);
    const [downloadingId, setDownloadingId] = useState(null);

    const fetchStatements = useCallback(async () => {
        setLoading(true);
        try {
            const params = new URLSearchParams();
            if (filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
            if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
            if (categoryFilter && categoryFilter !== 'ALL') params.append('category', categoryFilter);
            if (searchTerm.trim()) params.append('search', searchTerm.trim());
            params.append('limit', '150');

            const res = await authFetch(`/api/v1/reports/statements?${params.toString()}`);
            if (res.ok) {
                const data = await res.json();
                setStatements(Array.isArray(data) ? data : []);
            }
        } catch (err) {
            console.error('Failed to load statements directory:', err);
        } finally {
            setLoading(false);
        }
    }, [filterRegion, filterStation, categoryFilter, searchTerm]);

    useEffect(() => {
        const timer = setTimeout(() => {
            fetchStatements();
        }, 300);
        return () => clearTimeout(timer);
    }, [fetchStatements]);

    const handleDownloadSheet = async (stmt) => {
        setDownloadingId(stmt.id);
        try {
            const response = await authFetch(`/api/v1/reports/statements/${stmt.id}/export`);
            if (!response.ok) {
                const errData = await response.json().catch(() => ({}));
                throw new Error(errData.detail || 'Failed to export statement.');
            }
            const blob = await response.blob();
            const url = URL.createObjectURL(blob);
            const disposition = response.headers.get('Content-Disposition');
            let filename = `SECURE_STATEMENT_${String(stmt.sd_ref || stmt.id).replace(/[^A-Za-z0-9]+/g, '_')}.zip`;
            if (disposition && disposition.indexOf('filename=') !== -1) {
                filename = disposition.split('filename=')[1].replace(/["']/g, '').trim();
            }
            const link = document.createElement('a');
            link.href = url;
            link.setAttribute('download', filename);
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            URL.revokeObjectURL(url);
        } catch (err) {
            alert(`Download Failed: ${err.message}`);
        } finally {
            setDownloadingId(null);
        }
    };

    return (
        <div className="fixed inset-0 bg-slate-950/85 z-[99990] flex items-center justify-center p-2 sm:p-4 animate-in fade-in">
            <div className="bg-white dark:bg-slate-900 w-[96vw] max-w-[1250px] h-[90vh] rounded-xl shadow-2xl border border-amber-500/60 overflow-hidden flex flex-col">
                <div className="bg-slate-900 px-5 py-3 flex justify-between items-center text-white border-b border-amber-500 shrink-0">
                    <div className="flex items-center gap-2.5">
                        <FileText className="w-4 h-4 text-amber-400" />
                        <h3 className="font-black text-xs sm:text-sm uppercase tracking-wider">
                            Statements Repository ({statements.length})
                        </h3>
                    </div>
                    <button onClick={onClose} className="hover:bg-slate-700 p-1.5 rounded transition cursor-pointer">
                        <X size={18} />
                    </button>
                </div>

                {/* Search & Category Filter Bar */}
                <div className="p-3 bg-slate-100 dark:bg-slate-950 border-b border-slate-200 dark:border-slate-800 flex flex-wrap gap-2.5 items-center shrink-0">
                    <div className="relative flex-1 min-w-[220px]">
                        <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400 w-3.5 h-3.5" />
                        <input
                            type="text"
                            placeholder="Search by person name, station, content, or ref..."
                            value={searchTerm}
                            onChange={(e) => setSearchTerm(stripHtmlTags(e.target.value))}
                            className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                        />
                    </div>
                    <select
                        value={categoryFilter}
                        onChange={(e) => setCategoryFilter(e.target.value)}
                        className="px-3 py-1.5 text-xs font-bold rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500 cursor-pointer"
                    >
                        <option value="ALL">ALL CATEGORIES</option>
                        <option value="COMPLAINANT">COMPLAINANT</option>
                        <option value="WITNESS">WITNESS</option>
                        <option value="SUSPECT">SUSPECT</option>
                        <option value="ACCUSED">ACCUSED</option>
                        <option value="CHARGE AND CAUTION">CHARGE AND CAUTION</option>
                    </select>
                </div>

                {/* Split Pane: List on Left | Statement Sheet Preview on Right */}
                <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
                    <div className="lg:col-span-5 border-r border-slate-200 dark:border-slate-800 overflow-y-auto custom-scrollbar bg-slate-50 dark:bg-slate-950/60 divide-y divide-slate-200 dark:divide-slate-800">
                        {loading ? (
                            <div className="p-8 text-center text-xs text-slate-500">
                                <Loader2 className="w-5 h-5 mx-auto animate-spin mb-2 text-amber-500" />
                                Loading statements...
                            </div>
                        ) : statements.length === 0 ? (
                            <div className="p-8 text-center text-xs text-slate-500 font-medium">
                                No recorded statements found for this filter.
                            </div>
                        ) : (
                            statements.map((stmt) => {
                                const isSelected = activeStmt?.id === stmt.id;
                                return (
                                    <div
                                        key={stmt.id}
                                        onClick={() => setActiveStmt(stmt)}
                                        className={`p-3.5 cursor-pointer transition-colors ${
                                            isSelected
                                                ? 'bg-amber-50 dark:bg-amber-950/40 border-l-4 border-l-amber-600'
                                                : 'hover:bg-white dark:hover:bg-slate-900'
                                        }`}
                                    >
                                        <div className="flex justify-between items-start gap-2">
                                            <span className="px-2 py-0.5 rounded bg-amber-100 dark:bg-amber-900/50 text-amber-800 dark:text-amber-300 text-[9px] font-black uppercase">
                                                {stmt.statement_category}
                                            </span>
                                            <span className="text-[10px] font-mono font-bold text-slate-500">
                                                {stmt.date_recorded} • {stmt.time_recorded}
                                            </span>
                                        </div>
                                        <div className="mt-1.5 text-xs font-extrabold text-slate-900 dark:text-slate-100 uppercase line-clamp-2">
                                            {stmt.person_name}
                                        </div>
                                        <div className="mt-1 flex justify-between items-center text-[10px] text-slate-500 font-bold">
                                            <span className="text-blue-700 dark:text-blue-400">{stmt.sd_ref}</span>
                                            <span>{stmt.station || stmt.place_recorded}</span>
                                        </div>
                                    </div>
                                );
                            })
                        )}
                    </div>

                    <div className="lg:col-span-7 overflow-y-auto custom-scrollbar p-5 sm:p-6 bg-white dark:bg-slate-900">
                        {!activeStmt ? (
                            <div className="h-full flex flex-col items-center justify-center text-slate-400 text-xs space-y-2">
                                <FileText className="w-10 h-10 opacity-40" />
                                <p className="font-bold">Select any statement on the left to inspect or fetch its sheet.</p>
                            </div>
                        ) : (
                            <div className="space-y-4">
                                <div className="flex justify-end">
                                    <button
                                        type="button"
                                        onClick={() => handleDownloadSheet(activeStmt)}
                                        disabled={downloadingId === activeStmt.id}
                                        className="px-3.5 py-1.5 bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white rounded-lg text-xs font-black uppercase shadow flex items-center cursor-pointer"
                                    >
                                        {downloadingId === activeStmt.id ? (
                                            <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />
                                        ) : (
                                            <Download className="w-3.5 h-3.5 mr-1.5" />
                                        )}
                                        Fetch Sheet (.zip)
                                    </button>
                                </div>

                                                                {/* Mirror of Official Statement Sheet Layout */}
                                <div className="border border-slate-300 dark:border-slate-700 rounded-xl p-5 grid grid-cols-12 gap-4 bg-slate-50/40 dark:bg-slate-950/40">
                                    <div className="col-span-4 sm:col-span-3 border-r border-slate-300 dark:border-slate-700 pr-3 space-y-3 text-[11px]">
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Date</div>
                                            <div className="font-mono font-bold text-slate-800 dark:text-slate-200">{activeStmt.date_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Time</div>
                                            <div className="font-mono font-bold text-slate-800 dark:text-slate-200">{activeStmt.time_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Place</div>
                                            <div className="font-bold text-slate-800 dark:text-slate-200 uppercase">{activeStmt.place_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Ref</div>
                                            <div className="font-extrabold text-blue-700 dark:text-blue-400 uppercase break-words">{activeStmt.sd_ref}</div>
                                        </div>
                                    </div>

                                    <div className="col-span-8 sm:col-span-9 pl-1 space-y-3">
                                        <h4 className="text-center font-black text-sm uppercase underline underline-offset-4 text-slate-900 dark:text-slate-100">
                                            STATEMENT OF {activeStmt.statement_category}
                                        </h4>
                                        <div className="font-bold text-xs uppercase text-slate-900 dark:text-slate-100 leading-snug text-justify">
                                            {activeStmt.person_name}
                                        </div>
                                        <div className="text-xs text-slate-800 dark:text-slate-200 whitespace-pre-wrap leading-relaxed font-medium text-justify">
                                            {activeStmt.content}
                                        </div>
                                        <div className="pt-4 border-t border-slate-200 dark:border-slate-800 text-[9px] text-slate-400 font-bold uppercase flex justify-between">
                                            <span>Recorded By: {activeStmt.recorded_by}</span>
                                            <span>KMP-CSDMS</span>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
};


export function CrimeIncidentRegistry({ currentUser, canViewGlobal = false, setReports, setSidebarOpen, isReadOnlyObserver, setCurrentPage }) {
  const [serverReports, setServerReports] = useState([]);
  const [serverTotalCount, setServerTotalCount] = useState(null);
  const [isFetchingReports, setIsFetchingReports] = useState(false);

  const [lockupData, setLockupData] = useState([]);
  const [showAgriculturalOnly, setShowAgriculturalOnly] = useState(false);
  const [showAccidentsOnly, setShowAccidentsOnly] = useState(false);
  const [showFiresOnly, setShowFiresOnly] = useState(false);

  const userRoleClean = stripHtmlTags(currentUser?.role || '').toUpperCase();
  const userPosClean = stripHtmlTags(currentUser?.position || '').toUpperCase();
  const userRegClean = stripHtmlTags(currentUser?.region || '').toUpperCase();
  const userStnClean = stripHtmlTags(currentUser?.station || '').toUpperCase();

  let userPerms = currentUser?.permissions || {};
  if (typeof userPerms === 'string') {
    try { userPerms = JSON.parse(userPerms); } catch { userPerms = {}; }
  }

  const isGlobalTier =
    ['SUPER_ADMIN', 'ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(userRoleClean) ||
    userRegClean === 'POLICE HEADQUARTERS' ||
    ['KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN', 'KMP CID'].some(m => userPosClean.includes(m)) ||
    userPerms.view_global_roster === true ||
    userPerms.global_observer === true ||
    userPerms.global_open === true ||
    userPerms.view_all_reports === true;

  // KMP HQ / KMP CID / KMP Departmental Units & their Data Assistants -> ENTIRE KMP
  const isKmpHqWide =
    userRegClean === 'KMP HEADQUARTERS' ||
    KMP_HQ_STATIONS.has(userStnClean) ||
    (['SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER'].includes(userRoleClean) && userPosClean.includes('KMP'));

  const canViewGlobalLevel = canViewGlobal || isGlobalTier || isKmpHqWide;
  const canViewGlobalActive = canViewGlobalLevel;

  const isRegionalCommand =
    ['RPC', 'DEPUTY_RPC', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN', 'DIVISION_ADMIN'].includes(userRoleClean) &&
    !canViewGlobalLevel;

  const isChargeOfficeDesk =
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(userRoleClean) ||
    userPosClean.includes('CHARGE OFFICE') ||
    stripHtmlTags(currentUser?.fnum || '').toUpperCase().startsWith('CO-') ||
    stripHtmlTags(currentUser?.fnum || '').toUpperCase().startsWith('CO_');

  // Charge Office is strictly AUTO; other users default to MANUAL with DUO toggle to AUTO for proxy station entries
  const [refMode, setRefMode] = useState(isChargeOfficeDesk ? 'AUTO' : 'MANUAL');
  const [isLoadingNextRef, setIsLoadingNextRef] = useState(false);


  const [deskHandoff, setDeskHandoff] = useState(() => {
    try {
      const raw = sessionStorage.getItem('kmp_charge_office_desk_handoff');
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed?.from_charge_office && (!parsed.target_page || parsed.target_page === 'reports')) {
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
      if (detail?.from_charge_office && (!detail.target_page || detail.target_page === 'reports')) {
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
    : `${stripHtmlTags(currentUser?.name)} (${stripHtmlTags(currentUser?.fnum)})`;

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

  const [operation, setOperation] = useState('new');
  const [notification, setNotification] = useState(null);
  const [selectedCase, setSelectedCase] = useState(null);
  const selectedCaseRef = useRef(null);
  selectedCaseRef.current = selectedCase;
  const setReportsRef = useRef(setReports);
  setReportsRef.current = setReports;
  const reportsAbortRef = useRef(null);
  
  const [showStatementRecorder, setShowStatementRecorder] = useState(false);
  const [showReferenceEscalator, setShowReferenceEscalator] = useState(false);
  const [showStatementsDirectory, setShowStatementsDirectory] = useState(false);
    
  const [showHqGrandModal, setShowHqGrandModal] = useState(false);
  const [hqGrandTotalInput, setHqGrandTotalInput] = useState('');
  const [showLockupMatrixModal, setShowLockupMatrixModal] = useState(false);  

  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
    
  const [dateFilter, setDateFilter] = useState('ALL TIME');
  const [updateSearch, setUpdateSearch] = useState('');
  
  const [filterOffence, setFilterOffence] = useState('ALL OFFENCES');
  const [uniqueOffences, setUniqueOffences] = useState([]);

  const [showLockup, setShowLockup] = useState(false);
  const [newSuspect, setNewSuspect] = useState({ name: '', sex: 'MALE', age: '', tribe: '', nationality: '', residence: '', contact: '', mental_health_status: 'NORMAL', photo_url: '', app: null, linked_custody_match: null });
  const [editingSuspectId, setEditingSuspectId] = useState(null);
  const [identityMatches, setIdentityMatches] = useState([]);
  const [dismissedMatchIds, setDismissedMatchIds] = useState([]);

  // 🟢 APP (Acknowledgement of Prisoner's Property) State
  const [showAppModal, setShowAppModal] = useState(false);
  const [appModalTarget, setAppModalTarget] = useState({ mode: 'draft', suspectId: null, report: null }); // 'draft' | 'list' | 'dossier'
  const [appCustomTag, setAppCustomTag] = useState('');
  const [isSavingApp, setIsSavingApp] = useState(false);
  const [appDraft, setAppDraft] = useState({
    id: null,
    sd_ref: '',
    suspect_name: '',
    sex: 'MALE',
    age: '',
    residence: '',
    nationality: '',
    property_tags: [],
    property_details: '',
    suspect_sign: '',
    officer_sign: '',
    release_sign: '',
    release_status: 'IN CUSTODY',
    entered_by: '',
    created_at: ''
  });

  const getActiveCaseSdRef = (overrideReport = null) => {
    if (overrideReport) {
      return stripHtmlTags(overrideReport.sdRef || overrideReport.sd_ref || '').trim().toUpperCase();
    }
    if (operation === 'update' && formData.sd_ref) {
      return stripHtmlTags(formData.sd_ref).trim().toUpperCase();
    }
    const combined = `${stripHtmlTags(formData.ref_type || 'SD Ref:')} ${stripHtmlTags(formData.ref_number || '')}`.trim();
    return (combined || stripHtmlTags(formData.sd_ref || 'PENDING SD REF')).toUpperCase();
  };

  const defaultOfficerSig = (
    activeDeskSignature ||
    `${stripHtmlTags(currentUser?.fnum || '')} ${stripHtmlTags(currentUser?.rank || '')} ${stripHtmlTags(currentUser?.name || '')}`
  ).trim().toUpperCase();


  const openAppModal = (suspectObj, mode = 'draft', reportObj = null) => {
    const existing = suspectObj?.app || {};
    const autofillRef = existing.sd_ref || getActiveCaseSdRef(reportObj);
    setAppModalTarget({ mode, suspectId: suspectObj?.id || null, report: reportObj });
    setAppCustomTag('');
    setAppDraft({
      id: existing.id || null,
      sn: existing.sn || existing.id || null,
      sd_ref: autofillRef,
      suspect_name: (existing.suspect_name || suspectObj?.name || '').toUpperCase(),
      sex: (existing.sex || suspectObj?.sex || 'MALE').toUpperCase(),
      age: existing.age !== undefined && existing.age !== null ? String(existing.age) : (suspectObj?.age ? String(suspectObj.age) : ''),
      residence: (existing.residence || suspectObj?.residence || '').toUpperCase(),
      nationality: (existing.nationality || suspectObj?.nationality || '').toUpperCase(),
      property_tags: Array.isArray(existing.property_tags) ? existing.property_tags : [],
      property_details: existing.property_details || '',
      suspect_sign: existing.suspect_sign || '',
      officer_sign: existing.officer_sign || defaultOfficerSig,
      release_sign: existing.release_sign || '',
      release_status: existing.release_status || 'IN CUSTODY',
      entered_by: existing.entered_by || defaultOfficerSig,
      created_at: existing.created_at || new Date().toLocaleString('en-GB')
    });
    setShowAppModal(true);
  };

  const handleToggleAppTag = (tag) => {
    setAppDraft((prev) => {
      const exists = prev.property_tags.includes(tag);
      return {
        ...prev,
        property_tags: exists
          ? prev.property_tags.filter((t) => t !== tag)
          : [...prev.property_tags, tag]
      };
    });
  };

  const handleAddCustomAppTag = () => {
    const clean = stripHtmlTags(appCustomTag).trim().toUpperCase();
    if (!clean) return;
    if (!appDraft.property_tags.includes(clean)) {
      setAppDraft((prev) => ({ ...prev, property_tags: [...prev.property_tags, clean] }));
    }
    setAppCustomTag('');
  };

  const handleSaveAppModal = async () => {
    if (!appDraft.suspect_name.trim()) return alert("Suspect's name is required on the APP.");
    if (!appDraft.property_details.trim() && appDraft.property_tags.length === 0) {
      return alert("Select at least one property item or describe the property received.");
    }

    const cleanApp = {
      ...appDraft,
      sd_ref: stripHtmlTags(appDraft.sd_ref).toUpperCase(),
      suspect_name: stripHtmlTags(appDraft.suspect_name).toUpperCase(),
      residence: stripHtmlTags(appDraft.residence).toUpperCase(),
      nationality: stripHtmlTags(appDraft.nationality).toUpperCase(),
      property_details: stripHtmlTags(appDraft.property_details).trim(),
      suspect_sign: stripHtmlTags(appDraft.suspect_sign).toUpperCase(),
      officer_sign: stripHtmlTags(appDraft.officer_sign || defaultOfficerSig).toUpperCase(),
      release_sign: stripHtmlTags(appDraft.release_sign).toUpperCase(),
      station: stripHtmlTags(appModalTarget.report?.station || formData.station || currentUser?.station || '').toUpperCase(),
      region: stripHtmlTags(appModalTarget.report?.region || formData.region || currentUser?.region || '').toUpperCase()
    };

    // Saving directly from Official Crime Dossier -> persist straight to backend
    if (appModalTarget.mode === 'dossier' && appModalTarget.report) {
      setIsSavingApp(true);
      try {
        const reportSn = appModalTarget.report.sn || appModalTarget.report.id;
        const res = await authFetch(`/api/v1/reports/${reportSn}/app`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...cleanApp,
            suspect_id: appModalTarget.suspectId
          })
        });
        const saved = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(saved.detail || 'Failed to save APP record.');

        setAppDraft(saved);
        fetchFilteredDatabaseReports();
        setNotification(`✅ APP SN #${saved.sn || saved.id} logged for ${saved.suspect_name}!`);
      } catch (err) {
        alert(`APP Save Error: ${err.message}`);
      } finally {
        setIsSavingApp(false);
      }
      return;
    }

    // Saving inside Suspect Lockup Register form (new or editing suspect)
    if (appModalTarget.mode === 'draft') {
      setNewSuspect((prev) => ({ ...prev, app: cleanApp }));
    } else if (appModalTarget.mode === 'list' && appModalTarget.suspectId) {
      setFormData((prev) => ({
        ...prev,
        suspectDetails: prev.suspectDetails.map((s) =>
          s.id === appModalTarget.suspectId ? { ...s, app: cleanApp } : s
        )
      }));
    }

    setNotification(`✅ APP attached for ${cleanApp.suspect_name}. You can print the receipt now or after submitting.`);
    setShowAppModal(false);
  };

  const [showExhibitModal, setShowExhibitModal] = useState(false);
  const [currentExhibitSuspectId, setCurrentExhibitSuspectId] = useState(null);
  const [newExhibit, setNewExhibit] = useState({
    category: 'GENERAL PROPERTY', type_make: '', colour: '', assorted_items: 'NIL', reason: '', status: 'UNDER INVESTIGATION', photo_url: ''
  });


  const getTodayString = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Nairobi' }).split(',')[0].replace(/\//g, '-');

  const getDateRangeParams = (filterOption) => {
    if (filterOption === 'ALL TIME') return { start: null, end: null };
    
    const end = new Date();
    const start = new Date();
    
    if (filterOption === 'TODAY') { /* start and end both today */ }
    else if (filterOption === 'LAST 7 DAYS') { start.setDate(start.getDate() - 7); }
    else if (filterOption === 'LAST 14 DAYS') { start.setDate(start.getDate() - 14); }
    else if (filterOption === 'LAST 21 DAYS') { start.setDate(start.getDate() - 21); }
    else if (filterOption === 'LAST 30 DAYS') { start.setDate(start.getDate() - 30); }
    else if (filterOption === 'LAST 60 DAYS') { start.setDate(start.getDate() - 60); }
    else if (filterOption === 'LAST 90 DAYS') { start.setDate(start.getDate() - 90); }
    else if (filterOption === 'LAST 120 DAYS') { start.setDate(start.getDate() - 120); }
    else if (filterOption === 'LAST 180 DAYS') { start.setDate(start.getDate() - 180); }
    
    const pad = (n) => n.toString().padStart(2, '0');
    const format = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    
    return { start: format(start), end: format(end) };
  };

  const handleSelectSuspectToEdit = (suspect) => {
    setNewSuspect({
      name: suspect.name || '',
      sex: suspect.sex || 'MALE',
      age: suspect.age !== null && suspect.age !== undefined ? String(suspect.age) : '',
      tribe: suspect.tribe || '',
      nationality: suspect.nationality || '',
      residence: suspect.residence || '',
      contact: suspect.contact || '',
      mental_health_status: suspect.mental_health_status || 'NORMAL',
      photo_url: suspect.photo_url || '',
      app: suspect.app || null
    });
    setEditingSuspectId(suspect.id);
  };


  const [formData, setFormData] = useState({
    sn: null, sd_ref: '', ref_type: 'SD Ref:', ref_number: '',
    region: userRegClean, station: stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || ''),
    date: getTodayString(), time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
    offence: '', customOffence: '', category: '', narrative: '', status: 'ACTIVE INVESTIGATION', suspectDetails: [], exhibitDetails: [], updateText: '',
    complainant_name: '', client_phone: '', client_email: '', send_client_receipt: true, notify_complainant_on_update: true
  });

  useEffect(() => {
    if (!deskHandoff || operation !== 'new') return;
    setFormData((prev) => ({
      ...prev,
      region: deskHandoff.region || prev.region,
      station: deskHandoff.station || prev.station,
    }));
  }, [deskHandoff, operation]);


  const handleToggleAgric = () => {
    const next = !showAgriculturalOnly;
    setShowAgriculturalOnly(next);
    setShowAccidentsOnly(false);
    setShowFiresOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'AGRIC_CRIME' : '' }));
  };

  const handleToggleAccidents = () => {
    const next = !showAccidentsOnly;
    setShowAccidentsOnly(next);
    setShowAgriculturalOnly(false);
    setShowFiresOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'ACCIDENT' : '' }));
  };

  const handleToggleFires = () => {
    const next = !showFiresOnly;
    setShowFiresOnly(next);
    setShowAgriculturalOnly(false);
    setShowAccidentsOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'FIRE INCIDENTS' : '' }));
  };

  useEffect(() => {
    const fetchLockupData = async () => {
      if (!hasValidSession()) return;
      try {
        const response = await authFetch('/api/v1/lockup-matrix');
        if (response.ok) {
          const data = await response.json();
          setLockupData(data);
        }
      } catch (err) {
        console.error("Failed to load lockup matrix:", err);
      }
    };
    fetchLockupData();
  }, []);

  useEffect(() => {
    const handler = setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 500);
    return () => clearTimeout(handler);
  }, [searchQuery]);

  const fetchUniqueOffences = useCallback(async () => {
    if (!hasValidSession()) return;
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') {
        params.append('region', filterRegion);
      }
      if (filterStation && filterStation !== 'ALL STATIONS') {
        params.append('station', filterStation);
      }
      const response = await authFetch(`/api/v1/reports/offences?${params.toString()}`);
      if (response.ok) {
        const data = await response.json();
        setUniqueOffences(data);
      }
    } catch (err) {
      console.error("Failed to fetch unique offences:", err);
    }
  }, [filterRegion, filterStation]);

  useEffect(() => {
    fetchUniqueOffences();
  }, [fetchUniqueOffences]);

  const fetchFilteredDatabaseReports = useCallback(async () => {
    if (!hasValidSession()) return;

    // Abort any older in-flight fetch so post-submit & filter updates are NEVER silently dropped
    if (reportsAbortRef.current) {
      reportsAbortRef.current.abort();
    }
    const controller = new AbortController();
    reportsAbortRef.current = controller;

    setIsFetchingReports(true);
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') {
        params.append('region', filterRegion);
      }
      if (filterStation && filterStation !== 'ALL STATIONS') {
        params.append('station', filterStation);
      }
      if (filterOffence && filterOffence !== 'ALL OFFENCES') {
        params.append('offence', filterOffence);
      }
      if (showAgriculturalOnly) {
        params.append('agri_only', 'true');
      }
      if (showAccidentsOnly) {
        params.append('accidents_only', 'true');
      }
      if (showFiresOnly) {
        params.append('fires_only', 'true');
      }
      if (debouncedSearch) {
        params.append('search', debouncedSearch);
      }

      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);

      // No hard-coded 300-row limit — fetch all records in scope & read X-Total-Count header
      const response = await authFetch(`/api/v1/reports?${params.toString()}`, {
        signal: controller.signal
      });
      if (response.ok) {
        const totalHdr = response.headers.get('X-Total-Count');
        const data = await response.json();
        const safeList = Array.isArray(data) ? data : [];
        setServerReports(safeList);
        setServerTotalCount(totalHdr !== null ? Number(totalHdr) : safeList.length);
        if (setReportsRef.current) setReportsRef.current(safeList);

        const activeCase = selectedCaseRef.current;
        if (activeCase) {
          const updatedCase = safeList.find(r => (r.id || r.sn) === (activeCase.id || activeCase.sn));
          if (updatedCase && JSON.stringify(updatedCase) !== JSON.stringify(activeCase)) {
            setSelectedCase(updatedCase);
          }
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') {
        console.error("Failed to execute SQL fetch:", err);
      }
    } finally {
      if (reportsAbortRef.current === controller) {
        setIsFetchingReports(false);
      }
    }
  }, [filterRegion, filterStation, filterOffence, showAgriculturalOnly, showAccidentsOnly, showFiresOnly, dateFilter, debouncedSearch]);

  useEffect(() => {
    fetchFilteredDatabaseReports();
    return () => {
      if (reportsAbortRef.current) reportsAbortRef.current.abort();
    };
  }, [fetchFilteredDatabaseReports]);


  const fetchAutoNextReference = useCallback(async () => {
    if (!hasValidSession() || operation !== 'new' || refMode !== 'AUTO') return;
    const targetStn = stripHtmlTags(formData.station || currentUser?.station || '').trim();
    if (!targetStn) return;

    setIsLoadingNextRef(true);
    try {
      const params = new URLSearchParams({
        station: targetStn,
        ref_type: formData.ref_type || 'SD Ref:',
        date: formData.date || getTodayString(),
      });
      const res = await authFetch(`/api/v1/reports/next-reference?${params.toString()}`);
      if (res.ok) {
        const data = await res.json();
        if (data?.ref_number) {
          setFormData((prev) => ({
            ...prev,
            ref_number: data.ref_number,
            sd_ref: data.full_ref,
          }));
        }
      }
    } catch (err) {
      console.error('Failed to fetch next auto reference:', err);
    } finally {
      setIsLoadingNextRef(false);
    }
  }, [operation, refMode, formData.station, formData.ref_type, formData.date, currentUser?.station]);

  useEffect(() => {
    fetchAutoNextReference();
  }, [fetchAutoNextReference]);
     
  useEffect(() => {
    if (operation !== 'new' || !hasValidSession()) return;

    const activeStation = normalizeSuspectName(formData.station || '');
    const activeRef = resolveActiveCaseRef(operation, formData);

    if (!activeStation || !hasValidSuspectRef(activeRef)) return;

    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const params = new URLSearchParams({
          station: activeStation,
          reference: activeRef,
        });
        const res = await authFetch(`/api/v1/suspect-register/by-reference?${params.toString()}`);
        if (!res.ok || cancelled) return;

        const matches = await res.json();
        if (!Array.isArray(matches) || matches.length === 0 || cancelled) return;

        setFormData((prev) => {
          const existingKeys = new Set(
            (prev.suspectDetails || []).map((s) =>
              buildSuspectCompositeKey(
                s.station || activeStation,
                s.sd_ref || s.reference || activeRef,
                s.name
              )
            )
          );

          const additions = [];
          for (const m of matches) {
            const mStation = normalizeSuspectName(m.station || activeStation);
            if (!isStationEquivalent(mStation, activeStation)) continue;

            const mRef = normalizeSuspectRef(m.reference || m.sd_ref || activeRef);
            if (canonicalSuspectRef(mRef) !== canonicalSuspectRef(activeRef) || !hasValidSuspectRef(mRef)) continue;

            const mName = normalizeSuspectName(m.name || m.suspect_name);
            if (!mName) continue;

            const key = buildSuspectCompositeKey(mStation, mRef, mName);
            if (existingKeys.has(key)) continue;
            existingKeys.add(key);

            additions.push({
              id: m.id || `reg-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
              name: mName,
              sex: m.sex || 'MALE',
              age: m.age !== undefined && m.age !== null ? String(m.age) : '',
              tribe: m.tribe || '',
              nationality: m.nationality || '',
              residence: m.residence || '',
              contact: m.contact || '',
              mental_health_status: m.mental_health_status || 'NORMAL',
              photo_url: m.photo_url || '',
              sd_ref: mRef,
              reference: mRef,
              station: mStation,
              source: 'SUSPECT_REGISTER',
              composite_key: key,
              app: m.app || null,
            });
          }

          if (additions.length === 0) return prev;

          setTimeout(() => {
            if (!cancelled) {
              setNotification(
                `✅ Auto-populated ${additions.length} suspect(s) from ${activeStation} matching ${activeRef}.`
              );
            }
          }, 0);

          return {
            ...prev,
            suspectDetails: [...(prev.suspectDetails || []), ...additions],
          };
        });
      } catch (err) {
        console.error('Failed to auto-populate suspects by station and reference:', err);
      }
    }, 350);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [operation, formData.station, formData.ref_type, formData.ref_number]);

  // 🟢 KMP-WIDE CROSS-CASE SUSPECT IDENTITY MATCHER
  useEffect(() => {
    if (!showLockup || !hasValidSession()) return;
    const cleanName = normalizeSuspectName(newSuspect.name);
    if (cleanName.split(' ').filter(w => w.length >= 2).length < 2) {
      setIdentityMatches([]);
      return;
    }

    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const res = await authFetch('/api/v1/suspect-register/match-identity', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: cleanName,
            sex: newSuspect.sex,
            age: newSuspect.age,
            tribe: newSuspect.tribe,
            nationality: newSuspect.nationality,
            residence: newSuspect.residence,
            contact: newSuspect.contact,
            current_reference: resolveActiveCaseRef(operation, formData),
            current_station: formData.station || currentUser?.station || '',
            current_offence: formData.offence === 'Other' ? formData.customOffence : formData.offence,
          }),
        });
        if (!res.ok || cancelled) return;
        const data = await res.json();
        const filtered = (data?.matches || []).filter(
          (m) => !dismissedMatchIds.includes(m.suspect_register_id)
        );
        if (!cancelled) setIdentityMatches(filtered);
      } catch (err) {
        console.error('Cross-case identity match check failed:', err);
      }
    }, 450);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [
    showLockup,
    newSuspect.name,
    newSuspect.sex,
    newSuspect.age,
    newSuspect.tribe,
    newSuspect.nationality,
    newSuspect.residence,
    newSuspect.contact,
    formData.station,
    formData.offence,
    formData.customOffence,
    formData.ref_type,
    formData.ref_number,
    operation,
    dismissedMatchIds,
    currentUser?.station,
  ]);

  const resetFormToBlank = (targetMode = null) => {
    const effectiveMode = isChargeOfficeDesk ? 'AUTO' : (targetMode || refMode);
    const nextRegion = canViewGlobalActive ? (formData.region || 'KMP SOUTH') : userRegClean;
    const nextStation = canViewGlobalActive
      ? (formData.station || REGIONAL_HIERARCHY[nextRegion]?.[0] || '')
      : stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || '');

    setRefMode(effectiveMode);
    setFormData({
      sn: null, sd_ref: '', ref_type: 'SD Ref:', ref_number: '',
      region: nextRegion, station: nextStation,
      date: getTodayString(),
      time: effectiveMode === 'AUTO'
        ? new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs'
        : '',
      offence: '', customOffence: '', category: '', narrative: '', status: 'ACTIVE INVESTIGATION',
      suspectDetails: [], exhibitDetails: [], updateText: '',
      complainant_name: '', client_phone: '', client_email: '', send_client_receipt: true, notify_complainant_on_update: true
    });
    setUpdateSearch('');
  };

  const handleOperationToggle = (mode) => {
    setOperation(mode);
    setNotification(null);
    if (mode === 'new') resetFormToBlank();
  };

  const populateUpdateCrimeForm = (caseData) => {
    setFormData({ 
      ...caseData, 
      sn: caseData.sn || caseData.id, 
      sd_ref: stripHtmlTags(caseData.sdRef || caseData.sd_ref), 
      offence: stripHtmlTags(caseData.offence || 'Other'),
      category: caseData.category || '',
      customOffence: '',
      court_hearing_date: stripHtmlTags(caseData.court_hearing_date || ''),
      notify_complainant_on_update: true,
      suspectDetails: caseData.suspectDetails || [], 
      exhibitDetails: [],
      updateText: '' 
    });
  };

  const finalFilteredReports = useMemo(() => {
    if (!Array.isArray(serverReports)) return [];
    return serverReports.filter(report => {
      const repStn = stripHtmlTags(report.station || '').trim().toUpperCase();
      const repReg = getOfficialRegionForStation(repStn, report.region);

      if (filterRegion && filterRegion !== 'ALL REGIONS') {
        if (repReg !== filterRegion.toUpperCase()) return false;
      }

      if (filterStation && filterStation !== 'ALL STATIONS') {
        if (!isStationEquivalent(repStn, filterStation)) return false;
      }

      return true;
    }).sort((a, b) => (b.sn || b.id || 0) - (a.sn || a.id || 0));
  }, [serverReports, filterRegion, filterStation]);

  const availableUpdateCases = useMemo(() => {
    return finalFilteredReports.filter(r => {
      const stn = stripHtmlTags(r.station || '').trim().toUpperCase();
      const reg = getOfficialRegionForStation(stn, r.region);

      if (!canViewGlobalActive) {
        const belongsToRegion = reg === userRegClean ||  
                            (REGIONAL_HIERARCHY[userRegClean] && REGIONAL_HIERARCHY[userRegClean].some(s => isStationEquivalent(s, stn)));
        if (!belongsToRegion) return false;
      }

      if (updateSearch) {
        const query = stripHtmlTags(updateSearch).toLowerCase();
        return stripHtmlTags(r.sdRef || r.sd_ref || '').toLowerCase().includes(query) || (r.id || r.sn || '').toString().includes(query) || extractPlainText(r.narrative).toLowerCase().includes(query);
      }
      return true;
    });
  }, [finalFilteredReports, updateSearch, canViewGlobalActive, userRegClean]);

  const metrics = useMemo(() => {
    const todayStr = getTodayString(); 
    const todaysLockupEntries = lockupData.filter(l => l.date === todayStr);

    const masterLog = todaysLockupEntries.find(row => {
        const stn = stripHtmlTags(row.station || '').trim().toUpperCase();
        return stn === 'HEADQUARTERS GENERAL TOTAL' || stn === 'KMP HEADQUARTERS';
    });
    const kmpGeneralTotal = masterLog ? Number(masterLog.suspects || 0) : 'Pending';

    let localJurisdictionTotal = 0;
    const computedEntries = todaysLockupEntries.filter(row => {
        const stn = stripHtmlTags(row.station || '').trim().toUpperCase();
        return stn !== 'HEADQUARTERS GENERAL TOTAL' && stn !== 'KMP HEADQUARTERS';
    });

    if (filterStation && filterStation !== 'ALL STATIONS') {
      localJurisdictionTotal = computedEntries
        .filter(stn => isStationEquivalent(stn.station, filterStation))
        .reduce((sum, stn) => sum + Number(stn.suspects || 0), 0);
    } else if (filterRegion && filterRegion !== 'ALL REGIONS') {
      const regionStations = REGIONAL_HIERARCHY[filterRegion] || [];
      localJurisdictionTotal = computedEntries
        .filter(stn => regionStations.some(rs => isStationEquivalent(stn.station, rs)))
        .reduce((sum, stat) => sum + Number(stat.suspects || 0), 0);
    } else {
      localJurisdictionTotal = computedEntries.reduce((sum, pop) => sum + Number(pop.suspects || 0), 0);
    }

    const totalCaseSuspects = finalFilteredReports.reduce((sum, r) => sum + (r.suspectDetails || r.suspect_details || []).length, 0);

    return {
      localLockup: localJurisdictionTotal > 0 ? localJurisdictionTotal : "0",
      kmpGeneralLockup: kmpGeneralTotal,
      newCases: finalFilteredReports.length,
      active: finalFilteredReports.filter(r => stripHtmlTags(r.status) === 'ACTIVE INVESTIGATION').length,
      sanctioned: finalFilteredReports.filter(r => ['FORWARDED TO DPP/RSA', 'FILE SANCTIONED', 'SUSPECT(S) APPEARED'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      closed: finalFilteredReports.filter(r => ['CLOSED', 'CONVICTED', 'FILE PUT AWAY', 'COMPLAINANT WITHDREW INTEREST', 'ACQUITTED'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      adr: finalFilteredReports.filter(r => ['ADR', 'PARTIES SOUGHT ADR'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      totalSuspects: totalCaseSuspects
    };
  }, [finalFilteredReports, lockupData, filterRegion, filterStation]);

  const handleInputChange = (e) => {
    const { name, value, type } = e.target;
    const cleanValue = stripHtmlTags(value);
    
    if (name === 'region') {
      setFormData(prev => ({ ...prev, region: cleanValue, station: REGIONAL_HIERARCHY[cleanValue]?.[0] || '' }));
    } else if (name === 'category') {
      const val = cleanValue.toUpperCase();
      if (val === 'AGRIC_CRIME') {
        setShowAgriculturalOnly(true);
        setShowAccidentsOnly(false);
        setShowFiresOnly(false);
      } else if (val === 'ACCIDENT') {
        setShowAccidentsOnly(true);
        setShowAgriculturalOnly(false);
        setShowFiresOnly(false);
      } else if (val === 'FIRE INCIDENTS' || val === 'FIRE') {
        setShowFiresOnly(true);
        setShowAgriculturalOnly(false);
        setShowAccidentsOnly(false);
      } else {
        setShowAgriculturalOnly(false);
        setShowAccidentsOnly(false);
        setShowFiresOnly(false);
      }
      setFormData(prev => ({ ...prev, category: val }));
    } else if (['customOffence'].includes(name)) {
      setFormData(prev => ({ ...prev, [name]: cleanValue.toUpperCase() }));

    } else {
      setFormData(prev => ({ ...prev, [name]: type === 'number' ? parseInt(cleanValue) || 0 : cleanValue }));
    }
  };


const handleAddSuspect = () => {
  const cleanName = normalizeSuspectName(newSuspect.name);
  if (!cleanName) return alert("Suspect name is required.");

  const resolvedRef = normalizeSuspectRef(
    newSuspect.sd_ref ||
      newSuspect.reference ||
      resolveActiveCaseRef(operation, formData)
  );


  // Hard Reference Gate: reject any suspect without a valid SD/book reference
  if (!hasValidSuspectRef(resolvedRef)) {
    return alert("Rejected: Every suspect must have a valid SD reference or book entry reference.");
  }

  const activeStation = normalizeSuspectName(formData.station || currentUser?.station || '');
  const compKey = buildSuspectCompositeKey(activeStation, resolvedRef, cleanName);

  const sanitizedSuspect = {
    ...newSuspect,
    name: cleanName,
    sd_ref: resolvedRef,
    reference: resolvedRef,
    station: activeStation,
    tribe: stripHtmlTags(newSuspect.tribe),
    nationality: stripHtmlTags(newSuspect.nationality),
    residence: stripHtmlTags(newSuspect.residence),
    contact: stripHtmlTags(newSuspect.contact),
    id: editingSuspectId || Date.now(),
    composite_key: compKey,
  };

  if (editingSuspectId !== null) {
    setFormData((prev) => ({
      ...prev,
      suspectDetails: prev.suspectDetails.map((s) => (s.id === editingSuspectId ? sanitizedSuspect : s)),
    }));
    setEditingSuspectId(null);
  } else {
    const duplicateExists = (formData.suspectDetails || []).some(
      (s) =>
        buildSuspectCompositeKey(
          s.station || activeStation,
          s.sd_ref || s.reference || resolvedRef,
          s.name
        ) === compKey
    );
    if (duplicateExists) {
      return alert(`Suspect ${cleanName} under ${resolvedRef} at ${activeStation} is already listed.`);
    }
    setFormData((prev) => ({
      ...prev,
      suspectDetails: [...(prev.suspectDetails || []), sanitizedSuspect],
    }));
  }

  setNewSuspect({
    name: '',
    sex: 'MALE',
    age: '',
    tribe: '',
    nationality: '',
    residence: '',
    contact: '',
    mental_health_status: 'NORMAL',
    photo_url: '',
    sd_ref: '',
    app: null,
    linked_custody_match: null,
  });
  setIdentityMatches([]);
  setDismissedMatchIds([]);
};

  const handleRemoveSuspect = (id) => {
    setFormData({ ...formData, suspectDetails: formData.suspectDetails.filter(s => s.id !== id) });
    if (editingSuspectId === id) setEditingSuspectId(null);
  };

  const handleSuspectPhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification("⏳ Uploading suspect mugshot...");
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("category", "suspect_mugshot");
      uploadData.append("case_id", stripHtmlTags(formData.sd_ref || "NEW_CASE"));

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
          setNewSuspect({ 
              ...newSuspect, 
              photo_url: stripHtmlTags(data.url || data.full_s3_url || `https://kmp-tracker-system-tu-16-06-26.s3.eu-central-1.amazonaws.com/${data.cloud_storage_path}`) 
          });
          setNotification("✅ Mugshot uploaded securely!");
        } else {
            throw new Error("Invalid response");
        }
      } catch (error) {
        console.error("Upload error:", error);
        setNewSuspect({ ...newSuspect, photo_url: URL.createObjectURL(file) });
        setNotification("⚠️ API unreachable. Using temporary local preview.");
      }
    }
  };

  const handleExhibitPhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification("⏳ Uploading exhibit photo...");
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("category", "exhibit_photo");
      uploadData.append("case_id", stripHtmlTags(formData.ref_number || "NEW_EXHIBIT"));

      try {
        const token = localStorage.getItem('kmp_authToken') || sessionStorage.getItem('kmp_authToken');
        const API_URL = import.meta.env?.VITE_API_URL || "https://kmp-tracker-system-centralised-security.onrender.com";
        const response = await fetch(`${API_URL}/api/v1/investigation/upload`, { 
            method: "POST", headers: { "Authorization": `Bearer ${token}` }, body: uploadData 
        });
        if (!response.ok) throw new Error("Upload failed");
        const data = await response.json();
        
        if (data.full_s3_url || data.cloud_storage_path || data.url) {
          setNewExhibit({ ...newExhibit, photo_url: stripHtmlTags(data.url || data.full_s3_url || `https://kmp-tracker-system-tu-16-06-26.s3.eu-central-1.amazonaws.com/${data.cloud_storage_path}`) });
          setNotification("✅ Exhibit photo securely uploaded!");
        }
      } catch (error) {
        setNewExhibit({ ...newExhibit, photo_url: URL.createObjectURL(file) });
        setNotification("⚠️ API unreachable. Using local preview.");
      }
    }
  };

  const handleAddExhibit = () => {
    if (!newExhibit.type_make.trim() || !newExhibit.reason.trim()) return alert("Item Description and Reason are required.");
    
    setFormData(prev => ({
      ...prev,
      exhibitDetails: [...(prev.exhibitDetails || []), { ...newExhibit, linked_suspect_id: currentExhibitSuspectId, id: Date.now() }]
    }));
    
    setNewExhibit({ category: 'GENERAL PROPERTY', type_make: '', colour: '', assorted_items: 'NIL', reason: '', status: 'UNDER INVESTIGATION', photo_url: '' });
    setShowExhibitModal(false);
  };

  const handleRemoveExhibit = (id) => {
    setFormData(prev => ({
      ...prev,
      exhibitDetails: prev.exhibitDetails.filter(e => e.id !== id)
    }));
  };

  const handleHqGrandTotalSubmit = async (e) => {
    e.preventDefault();
    if (!hqGrandTotalInput && hqGrandTotalInput !== 0) return alert("Please enter a valid Grand Total.");
          
    setNotification("⏳ Submitting HQ General Grand Total to Independent Matrix...");
    const hqRef = `HQ-GRAND-${Date.now().toString().slice(-6)}`;

    const apiPayload = {
      sd_ref: hqRef, 
      region: "KMP HEADQUARTERS", 
      station: "HEADQUARTERS GENERAL TOTAL",
      date: getTodayString(),
      time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
      suspects: parseInt(hqGrandTotalInput) || 0,
      male_count: 0,
      male_juvenile_count: 0,
      female_count: 0,
      female_juvenile_count: 0,
      detention_1day: 0,
      detention_2days: 0,
      detention_3days_over: 0,
      last_updated_by: resolvedActorLabel,
    };

    try {
      const response = await authFetch(`/api/v1/lockup-matrix`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(apiPayload)
      });
      const resData = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Database rejected HQ total.");

      const newLockup = resData;
      setLockupData([newLockup, ...lockupData]);
      setNotification(`✅ HQ General Total (${hqGrandTotalInput}) successfully posted!`);
      setShowHqGrandModal(false);
      setHqGrandTotalInput('');
      setTimeout(() => setNotification(null), 5000);
    } catch (err) {
      setNotification(`❌ Action Failed: ${stripHtmlTags(err.message)}`);
    }
  };

  const handleFormSubmit = async (e) => {
    e.preventDefault();

if (isReadOnlyObserver) {
  return setNotification("⚠️ Read-Only Observer accounts cannot submit or modify records.");
}
          
    if (!formData.category || formData.category.trim() === "") {
      return setNotification("⚠️ Error: Operation Category selection is mandatory. Please select a valid category.");
    }

    let formattedTime = stripHtmlTags(formData.time || '');
    if (formattedTime && !/hrs$/i.test(formattedTime.trim())) formattedTime = `${formattedTime.trim()}Hrs`;

    const plainNarrative = formData.narrative;
    const plainTextForDuplicate = extractPlainText(formData.narrative);

    if (operation === 'new') {
      const activeMode = isChargeOfficeDesk ? 'AUTO' : refMode;
      const cleanRefType = stripHtmlTags(formData.ref_type);
      const cleanRefNumber = stripHtmlTags(formData.ref_number).toUpperCase().trim();
      const final_reference = resolveActiveCaseRef('new', formData);

      if (!final_reference || !hasValidSuspectRef(final_reference)) {
        return setNotification("⚠️ Please enter a valid Reference Number (e.g. SD Ref, CRB, GEF, DEF, TAR, CRR, CID, or custom reference).");
      }

      if (activeMode === 'AUTO') {
        if (cleanRefType === 'SD Ref:') {
          if (!/^\d{1,4}\/\d{2}\/\d{2}\/\d{4}$/.test(cleanRefNumber)) {
            return setNotification("⚠️ Invalid SD Ref format! Must follow 01/01/01/2026.");
          }
        } else if (['CRB:', 'CRR:', 'DEF:', 'GEF:', 'CID:'].includes(cleanRefType)) {
          if (!/^\d{1,4}\/\d{4}$/.test(cleanRefNumber)) {
            return setNotification(`⚠️ Invalid ${cleanRefType} format! Must follow 001/2026.`);
          }
        } else if (cleanRefType === 'TAR:') {
          if (!/^(\d{1,4}\/\d{4}|\d{1,4}\/\d{2}\/\d{2}\/\d{4})$/.test(cleanRefNumber)) {
            return setNotification("⚠️ Invalid TAR format! Must follow 001/2026 or 01/01/01/2026.");
          }
        }
      }

      if (formData.status === 'FILE SANCTIONED' && !String(formData.court_hearing_date || '').trim()) {
        return setNotification("⚠️ Error: Please select the Date of First Court Hearing when marking a file as FILE SANCTIONED.");
      }

      const isDuplicate = serverReports.some(r =>
        isStationEquivalent(r.station, formData.station) && (
          canonicalSuspectRef(r.sdRef || r.sd_ref) === canonicalSuspectRef(final_reference) ||
          (plainTextForDuplicate.trim().length > 0 && extractPlainText(r.narrative || '').trim().toLowerCase() === plainTextForDuplicate.trim().toLowerCase())
        )
      );
      if (isDuplicate) return setNotification(`Error: Reference '${final_reference}' or an identical narrative already exists for ${formData.station}.`);


      const activeSubmissionRegion = canViewGlobalActive
        ? getOfficialRegionForStation(formData.station, filterRegion !== 'ALL REGIONS' ? filterRegion : formData.region)
        : getOfficialRegionForStation(formData.station, formData.region);

      const activeStation = normalizeSuspectName(formData.station || '');
const normalizedSuspects = [];
const seenSubmissionKeys = new Set();

for (const s of (formData.suspectDetails || [])) {
  const sName = normalizeSuspectName(s?.name || s?.suspect_name);
  const sRef = normalizeSuspectRef(s?.sd_ref || s?.reference || final_reference);

  if (!sName || !hasValidSuspectRef(sRef)) {
    return setNotification(
      `⚠️ Rejected: Suspect '${sName || 'UNNAMED'}' lacks a valid SD or book entry reference.`
    );
  }

  const sStation = normalizeSuspectName(s?.station || activeStation);
  const compKey = buildSuspectCompositeKey(sStation, sRef, sName);
  if (seenSubmissionKeys.has(compKey)) continue;
  seenSubmissionKeys.add(compKey);

  normalizedSuspects.push({
    ...s,
    name: sName,
    sd_ref: sRef,
    reference: sRef,
    station: sStation,
    composite_key: compKey,
  });
}

      const apiPayload = {
        sd_ref: final_reference,
        ref_mode: isChargeOfficeDesk ? 'AUTO' : refMode,
        ref_type: cleanRefType,
        region: activeSubmissionRegion,
        station: stripHtmlTags(formData.station),
        date: stripHtmlTags(formData.date),
        time: formattedTime,
        offence: formData.offence === 'Other' ? stripHtmlTags(formData.customOffence).toUpperCase() : stripHtmlTags(formData.offence),
        category: formData.category,
        narrative: plainNarrative,
        status: stripHtmlTags(formData.status),
        suspects: normalizedSuspects.length,
        last_updated_by: resolvedActorLabel,
        suspectDetails: normalizedSuspects,
        exhibitDetails: formData.exhibitDetails,
        daily_lock_up: 0,
        complainant_name: stripHtmlTags(formData.complainant_name || '').trim() || 'COMPLAINANT',
        client_phone: stripHtmlTags(formData.client_phone || '').trim() || null,
        client_email: stripHtmlTags(formData.client_email || '').trim() || null,
        send_client_receipt: Boolean(formData.send_client_receipt)
      };

              
      try {
        const response = await authFetch(`/api/v1/reports`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(apiPayload) });
        const resData = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Database rejected the entry.");
              
        // If a historical MANUAL date falls outside the active date filter window, switch to ALL TIME so the count increments visibly
        const { start: activeStart, end: activeEnd } = getDateRangeParams(dateFilter);
        const savedDate = resData.date || apiPayload.date;
        if (dateFilter !== 'ALL TIME' && savedDate && ((activeStart && savedDate < activeStart) || (activeEnd && savedDate > activeEnd))) {
          setDateFilter('ALL TIME');
        } else {
          await fetchFilteredDatabaseReports();
        }
        fetchUniqueOffences();

        const embedCount = Number(resData.cross_case_embeds || 0);
        const embedNote = embedCount > 0 ? ` — ${embedCount} earlier KMP case(s) updated` : '';
        setNotification(`✅ Case SN ${resData.sn} (Ref: ${resData.sd_ref || apiPayload.sd_ref}, Mode: ${resData.ref_mode || activeMode})${embedNote} successfully registered!`);
        resetFormToBlank(activeMode);
        if (activeMode === 'AUTO') fetchAutoNextReference();
        setTimeout(() => setNotification(null), 5000);
      } catch (err) { 
 
        setNotification(`❌ Action Failed: ${stripHtmlTags(err.message || "Could not register the case.")}`); 
      }

    } else if (operation === 'update') {
      if (!formData.sn) return setNotification("Error: Please select a case first.");

      if (formData.status === 'FILE SANCTIONED' && !String(formData.court_hearing_date || '').trim()) {
        return setNotification("⚠️ Error: Please select the Date of First Court Hearing when marking a file as FILE SANCTIONED.");
      }

      const plainUpdateText = extractPlainText(formData.updateText || '').trim();
      let updatedNarrative = formData.narrative;
      if (plainUpdateText) {
        updatedNarrative = `${formData.narrative}<p><br></p><p><strong style="color: #2563eb;">[UPDATE ${new Date().toLocaleString()}]:</strong></p>${formData.updateText}`;
      }

      const finalOffenceValue = formData.offence === 'Other' ? stripHtmlTags(formData.customOffence).toUpperCase() : stripHtmlTags(formData.offence);

      const updatedRecord = {
        ...formData,
        region: getOfficialRegionForStation(formData.station, formData.region),
        time: formattedTime,
        narrative: updatedNarrative,
        offence: finalOffenceValue,
        category: formData.category,
        status: formData.status,
        court_hearing_date: formData.status === 'FILE SANCTIONED' ? stripHtmlTags(formData.court_hearing_date || '').trim() : null,
        client_phone: stripHtmlTags(formData.client_phone || '').trim() || null,
        client_email: stripHtmlTags(formData.client_email || '').trim() || null,
        notify_complainant_on_update: Boolean(formData.notify_complainant_on_update),
        suspects: formData.suspectDetails.length,
        last_updated_by: `${stripHtmlTags(currentUser?.name)} (${stripHtmlTags(currentUser?.fnum)})`,
        daily_lock_up: 0
      };

      delete updatedRecord.updateText;
      delete updatedRecord.ref_type;
      delete updatedRecord.ref_number;
      delete updatedRecord.customOffence;

      try {
        const response = await authFetch(`/api/v1/reports/${formData.sn}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(updatedRecord) });
        const resData = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Failed to update record in database.");

        fetchFilteredDatabaseReports();
        setNotification(`✅ Case SN ${formData.sn} successfully updated!`);
        handleOperationToggle('new');
        setTimeout(() => setNotification(null), 5000);
      } catch (err) {
        setNotification(`❌ Action Failed: ${stripHtmlTags(err.message || "Could not update the record.")}`);
      }
    }
  };

  const handleExportFilteredData = async () => {
    if (!serverReports.length) {
      alert("No records available to export for the selected filters.");
      return;
    }
    
    setNotification("⏳ Generating AES-256 secure encrypted spreadsheet archive. Please wait...");
    
    try {
      const params = new URLSearchParams();
      if (filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
      if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
      if (filterOffence && filterOffence !== 'ALL OFFENCES') params.append('offence', filterOffence);
      if (showAgriculturalOnly) params.append('agri_only', 'true');
      if (showAccidentsOnly) params.append('accidents_only', 'true');
      if (showFiresOnly) params.append('fires_only', 'true');
      if (debouncedSearch) params.append('search', debouncedSearch);
      
      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);

      const response = await authFetch(`/api/v1/reports/export?${params.toString()}`);
      if (!response.ok) throw new Error("Secure export failed on server.");
      
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      
      const disposition = response.headers.get('Content-Disposition');
      let filename = 'KMP_REGISTRY_SECURE_EXPORT.zip';
      if (disposition && disposition.indexOf('filename=') !== -1) {
          filename = disposition.split('filename=')[1].replace(/["']/g, '');
      } else {
          const timestamp = new Date().toISOString().split('T')[0];
          filename = `KMP_REGISTRY_SECURE_EXPORT_${timestamp}.zip`;
      }

      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      setNotification("✅ Secure AES-256 archive downloaded successfully! Use your Force Number to unlock.");
      setTimeout(() => setNotification(null), 6000);
    } catch (err) {
      console.error("Export error:", err);
      setNotification("❌ Failed to generate secure export archive.");
    }
  };
   
  return (
    <div className="p-4 max-w-[1600px] mx-auto space-y-4 relative z-10 font-sans">
        
      {/* ========================================== */}
      {/* 🟢 MODAL REGISTRY */}
      {/* ========================================== */}

      {showHqGrandModal && (
        <div className="fixed inset-0 bg-slate-950/80 z-[150] flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xl max-w-md w-full overflow-hidden border border-amber-300 dark:border-amber-800 animate-in zoom-in-95">
            <div className="bg-amber-600 dark:bg-amber-700 text-white px-4 py-3 flex justify-between items-center">
              <h3 className="font-extrabold uppercase text-xs tracking-wider flex items-center"><Shield className="mr-1.5" size={16} /> Command Fallback: General Grand Total</h3>
              <button onClick={() => setShowHqGrandModal(false)} className="hover:bg-amber-700 dark:hover:bg-amber-800 p-1 rounded transition"><X size={16}/></button>
            </div>
            <div className="p-5 space-y-3">
              <p className="text-[11px] text-slate-600 dark:text-slate-300 leading-relaxed font-medium">Use this to log the combined national/regional general grand total if stations fail to submit their cell populations before the deadline.</p>
              <div>
                <label className="block text-[11px] font-bold text-slate-700 dark:text-slate-300 mb-1">Enter Master Grand Total Suspects *</label>
                <input type="number" min="0" value={hqGrandTotalInput} onChange={(e) => setHqGrandTotalInput(stripHtmlTags(e.target.value))} placeholder="e.g. 450" className="w-full text-base font-black text-slate-900 dark:text-slate-100 bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded-lg p-2.5 outline-none focus:border-amber-600" />
              </div>
              <div className="flex justify-end space-x-2 pt-1">
                <button type="button" onClick={() => setShowHqGrandModal(false)} className="px-3 py-1.5 bg-slate-200 dark:bg-slate-700 hover:bg-slate-300 dark:hover:bg-slate-600 text-slate-800 dark:text-slate-200 rounded-lg font-bold text-[11px]">Cancel</button>
                <button type="button" onClick={handleHqGrandTotalSubmit} className="px-4 py-1.5 bg-amber-600 hover:bg-amber-700 text-white rounded-lg font-bold text-[11px] uppercase shadow">Post Grand Total</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showExhibitModal && (
        <div className="fixed inset-0 bg-slate-900/90 z-[200] flex justify-center items-center p-4 animate-in fade-in">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl w-full max-w-lg border border-amber-500 overflow-hidden">
            <div className="bg-amber-600 dark:bg-amber-700 text-white px-5 py-3 flex justify-between items-center">
              <h3 className="font-extrabold flex items-center text-xs tracking-wider uppercase"><Camera size={16} className="mr-2"/> Log Recovered Exhibit</h3>
              <button onClick={() => setShowExhibitModal(false)} className="hover:bg-amber-800 p-1 rounded transition"><X size={16}/></button>
            </div>
            
            <div className="p-5 space-y-3 bg-slate-50 dark:bg-slate-800">
              <div className="grid grid-cols-2 gap-3">
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Exhibit Category</label>
                  <select value={newExhibit.category} onChange={e => setNewExhibit({...newExhibit, category: e.target.value})} className="w-full text-xs border rounded p-1.5 font-bold text-amber-700 bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-amber-400">
                    {EXHIBIT_CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
                  </select>
                </div>
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Description (Make/Type) *</label>
                  <input type="text" value={newExhibit.type_make} onChange={e => setNewExhibit({...newExhibit, type_make: e.target.value.toUpperCase()})} placeholder="e.g. DELL LAPTOP / 50K NOTES" className="w-full text-xs border rounded p-1.5 uppercase font-bold bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div>
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Colour / Features</label>
                  <input type="text" value={newExhibit.colour} onChange={e => setNewExhibit({...newExhibit, colour: e.target.value.toUpperCase()})} placeholder="e.g. SILVER / RED" className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div>
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Assorted Items</label>
                  <input type="text" value={newExhibit.assorted_items} onChange={e => setNewExhibit({...newExhibit, assorted_items: e.target.value.toUpperCase()})} placeholder="e.g. CHARGER" className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Reason / Offence Context *</label>
                  <input type="text" value={newExhibit.reason} onChange={e => setNewExhibit({...newExhibit, reason: e.target.value.toUpperCase()})} placeholder="e.g. ROBBERY EVIDENCE" className="w-full text-xs border rounded p-1.5 uppercase font-bold bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
              </div>

              <div className="bg-amber-50 dark:bg-slate-900/60 p-3 rounded-lg border border-amber-200 dark:border-amber-900/50 flex items-center space-x-3 mt-2">
                {newExhibit.photo_url ? ( <img src={newExhibit.photo_url} alt="Exhibit" className="w-12 h-12 rounded object-cover border-2 border-amber-400 shadow-sm" /> ) : ( <div className="w-12 h-12 rounded bg-amber-100 dark:bg-amber-950 flex flex-col items-center justify-center text-amber-500 border border-dashed border-amber-300 text-center p-1 text-[8px] uppercase font-bold"><Camera size={14}/>No Photo</div> )}
                <div className="flex-1">
                  <label className="block text-[10px] font-bold text-amber-700 dark:text-amber-500 mb-1">Upload Photo (Optional)</label>
                  <input type="file" accept="image/*" onChange={handleExhibitPhotoUpload} className="text-[10px] file:mr-2 file:py-1 file:px-2 file:rounded file:border-0 file:text-[10px] file:font-bold file:bg-amber-600 file:text-white hover:file:bg-amber-700 w-full cursor-pointer dark:text-slate-300" />
                </div>
              </div>
            </div>

            <div className="bg-white dark:bg-slate-900 p-3 border-t dark:border-slate-700 flex justify-end space-x-2">
              <button onClick={() => setShowExhibitModal(false)} className="px-3 py-1.5 bg-slate-200 hover:bg-slate-300 text-slate-800 rounded font-bold text-xs cursor-pointer">Cancel</button>
              <button onClick={handleAddExhibit} className="px-4 py-1.5 bg-amber-600 hover:bg-amber-700 text-white rounded font-bold text-xs uppercase shadow cursor-pointer">Attach Exhibit</button>
            </div>
          </div>
        </div>
      )}

      <PrisonerPropertyAppModal
       isOpen={showAppModal}
       onClose={() => setShowAppModal(false)}
       appDraft={appDraft}
       setAppDraft={setAppDraft}
       appCustomTag={appCustomTag}
       setAppCustomTag={setAppCustomTag}
       onToggleTag={handleToggleAppTag}
       onAddCustomTag={handleAddCustomAppTag}
       onSave={handleSaveAppModal}
       isSaving={isSavingApp}
       defaultOfficerSig={defaultOfficerSig}
       station={appModalTarget.report?.station || formData.station || currentUser?.station}
       region={appModalTarget.report?.region || formData.region || currentUser?.region}
/>


      {showLockup && (
        <div className="fixed inset-0 bg-slate-900/80 z-[100] flex justify-center items-center p-4 animate-in fade-in">

          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl w-full max-w-2xl overflow-hidden flex flex-col max-h-[85vh] border border-red-200 dark:border-red-900">
            <div className="bg-red-700 dark:bg-red-800 text-white px-5 py-3 flex justify-between items-center shrink-0">
              <h3 className="font-extrabold flex items-center text-xs tracking-wider"><Users className="mr-2" size={16}/> SUSPECT LOCKUP REGISTER</h3>
              <button onClick={() => setShowLockup(false)} className="hover:bg-red-600 dark:hover:bg-red-700 p-1 rounded transition"><X size={16}/></button>
            </div>
            <div className="p-5 overflow-y-auto bg-slate-50 dark:bg-slate-800 space-y-4 flex-1 custom-scrollbar">
              <div className="bg-white dark:bg-slate-900 p-3.5 rounded-lg shadow-sm border border-gray-200 dark:border-slate-700">
                <div className="flex justify-between items-center mb-2">
                  <h4 className="text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                    {editingSuspectId !== null ? '✏️ Editing Selected Suspect' : 'Add Suspect Details'}
                  </h4>
                  {editingSuspectId !== null && (
                    <button type="button" onClick={() => { setEditingSuspectId(null); setNewSuspect({ name: '', sex: 'MALE', age: '', tribe: '', nationality: '', residence: '', contact: '', mental_health_status: 'NORMAL', photo_url: '' }); }} className="text-[10px] text-blue-600 font-bold hover:underline">Cancel Edit</button>
                  )}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-2.5">
                  <div className="md:col-span-2">
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Full Name *</label>
                    <input type="text" value={newSuspect.name} onChange={e => setNewSuspect({...newSuspect, name: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. OPIO JOHN"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Sex</label>
                    <select value={newSuspect.sex} onChange={e => setNewSuspect({...newSuspect, sex: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                      <option>MALE</option><option>FEMALE</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Age</label>
                    <input type="number" value={newSuspect.age} onChange={e => setNewSuspect({...newSuspect, age: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. 24"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Tribe</label>
                    <input type="text" value={newSuspect.tribe} onChange={e => setNewSuspect({...newSuspect, tribe: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. ACHOLI"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Nationality</label>
                    <input type="text" value={newSuspect.nationality} onChange={e => setNewSuspect({...newSuspect, nationality: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. UGANDAN"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Contact/Phone</label>
                    <input type="text" value={newSuspect.contact} onChange={e => setNewSuspect({...newSuspect, contact: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"/>
                  </div>
                  <div className="md:col-span-2">
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Residence/Location</label>
                    <input type="text" value={newSuspect.residence} onChange={e => setNewSuspect({...newSuspect, residence: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. Bwaise Zone 2"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Mental Health Status</label>
                    <select value={newSuspect.mental_health_status} onChange={e => setNewSuspect({...newSuspect, mental_health_status: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 font-bold text-slate-800 dark:text-slate-100">
                      <option value="NORMAL">NORMAL</option><option value="SUSPECTED PSYCHOLOGICAL CONDITION">SUSPECTED PSYCHOLOGICAL CONDITION</option><option value="UNSTABLE">UNSTABLE</option><option value="UNDER OBSERVATION">UNDER OBSERVATION</option>
                    </select>
                  </div>
                </div>
                {identityMatches.length > 0 && !newSuspect.linked_custody_match && (
                  <div className="mt-3 p-3 rounded-xl border-2 border-red-500 bg-red-50 dark:bg-red-950/60 space-y-2.5 animate-in fade-in">
                    <div className="flex items-center justify-between gap-2">
                      <div className="text-[11px] font-black text-red-800 dark:text-red-300 uppercase flex items-center">
                        <AlertTriangle size={14} className="mr-1.5 shrink-0" />
                        KMP Suspect Register Match Detected ({identityMatches.length})
                      </div>
                    </div>
                    {identityMatches.map((m) => {
                      const isEscaped = m.status === 'ESCAPED';
                      const isCustody = m.status === 'IN CUSTODY';
                      const badgeStyle = isEscaped
                        ? 'bg-red-700 text-white animate-pulse'
                        : isCustody
                          ? 'bg-amber-600 text-white'
                          : m.status === 'TRANSFERRED'
                            ? 'bg-purple-700 text-white'
                            : 'bg-blue-700 text-white';

                      return (
                        <div key={m.suspect_register_id} className="bg-white dark:bg-slate-900 border border-red-200 dark:border-red-800 rounded-lg p-2.5 space-y-1.5 text-[11px]">
                          <div className="flex flex-wrap justify-between items-center gap-1.5">
                            <span className="font-black text-slate-900 dark:text-slate-100 uppercase">
                              {m.name} — {m.reference} ({m.station})
                            </span>
                            <span className={`px-2 py-0.5 rounded text-[9px] font-black uppercase ${badgeStyle}`}>
                              {isEscaped ? '🚨 WANTED / ESCAPED' : m.status}
                            </span>
                          </div>
                          <div className="text-[10px] text-slate-600 dark:text-slate-300 font-semibold">
                            Detained: <span className="font-mono">{m.date_in || 'N/A'}</span> • Offence: <strong className="text-red-700 dark:text-red-400">{m.reason_for_detention || 'N/A'}</strong>
                          </div>
                          <div className="text-[10px] text-slate-500 dark:text-slate-400">
                            Matched Particulars: <strong className="text-slate-800 dark:text-slate-200">{(m.matched_fields || []).join(', ')}</strong> ({m.match_score}%) • Res: {m.residence || 'N/A'} • Tribe: {m.tribe || 'N/A'} • NOK: {m.next_of_kin || 'N/A'}
                          </div>
                          <div className="text-[10px] font-bold text-amber-800 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800 rounded px-2 py-1">
                            ⚖️ {m.transfer_recommendation}
                          </div>
                          <div className="flex flex-wrap gap-2 pt-1">
                            <button
                              type="button"
                              onClick={() => {
                                setNewSuspect((prev) => ({ ...prev, linked_custody_match: m }));
                                setIdentityMatches([]);
                              }}
                              className="px-2.5 py-1 bg-red-700 hover:bg-red-800 text-white rounded text-[10px] font-black uppercase cursor-pointer"
                            >
                              ✓ Confirm Same Suspect (Link & Embed Update)
                            </button>
                            <button
                              type="button"
                              onClick={() => setDismissedMatchIds((prev) => [...prev, m.suspect_register_id])}
                              className="px-2.5 py-1 bg-slate-200 dark:bg-slate-800 hover:bg-slate-300 text-slate-800 dark:text-slate-200 rounded text-[10px] font-bold cursor-pointer"
                            >
                              Different Person
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {newSuspect.linked_custody_match && (
                  <div className="mt-2 p-2.5 rounded-lg bg-emerald-50 dark:bg-emerald-950/50 border border-emerald-300 dark:border-emerald-800 flex justify-between items-center gap-2 text-[10px]">
                    <span className="font-bold text-emerald-900 dark:text-emerald-300">
                      🔗 Linked to earlier KMP record: <strong>{newSuspect.linked_custody_match.reference}</strong> @ {newSuspect.linked_custody_match.station} ({newSuspect.linked_custody_match.status}) — will embed as update on submit.
                    </span>
                    <button
                      type="button"
                      onClick={() => setNewSuspect((prev) => ({ ...prev, linked_custody_match: null }))}
                      className="text-red-600 font-black hover:underline shrink-0 cursor-pointer"
                    >
                      Unlink
                    </button>
                  </div>
                )}

                <div className="md:col-span-3 bg-red-50 dark:bg-red-950/40 p-2.5 rounded-lg border border-red-100 dark:border-red-900 mt-2">
                  <label className="block text-[10px] font-bold text-red-800 dark:text-red-400 mb-1.5 flex items-center"><Camera size={12} className="mr-1"/> Suspect Mugshot (Optional)</label>
                  <div className="flex items-center space-x-3">
                    {newSuspect.photo_url ? ( <img src={newSuspect.photo_url} alt="Mugshot" className="w-10 h-10 rounded object-cover border-2 border-red-300 dark:border-red-800 shadow-sm" /> ) : ( <div className="w-10 h-10 rounded bg-red-100 dark:bg-red-950 flex items-center justify-center text-red-300 border border-dashed border-red-200 dark:border-red-900 text-center p-1 text-[9px]">No Photo</div> )}
                    <input type="file" accept="image/*" onChange={handleSuspectPhotoUpload} className="text-[11px] file:mr-3 file:py-1 file:px-3 file:rounded file:border-0 file:text-[11px] file:font-bold file:bg-red-600 file:text-white hover:file:bg-red-700 w-full cursor-pointer text-slate-700 dark:text-slate-300" />
                  </div>
                </div>

                {/* 🟢 APP BUTTON IMMEDIATELY AFTER SUSPECT PHOTO */}
                <div className="flex flex-wrap items-center justify-between gap-2 mt-3 pt-2 border-t border-slate-100 dark:border-slate-800">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => openAppModal(newSuspect, 'draft', null)}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white font-bold py-1.5 px-3 rounded text-xs transition-colors flex items-center cursor-pointer shadow-sm"
                    >
                      <Box size={14} className="mr-1.5" />
                      {newSuspect.app ? 'Edit APP (Property Logged ✓)' : 'APP (Prisoner Property)'}
                    </button>
                    {newSuspect.app && (
                      <button
                        type="button"
                        onClick={() => printAppReceipt(newSuspect.app, formData.station || currentUser?.station, formData.region || currentUser?.region)}
                        className="bg-slate-900 hover:bg-slate-800 text-white font-bold py-1.5 px-2.5 rounded text-xs flex items-center cursor-pointer shadow-sm"
                        title="Print Tiny APP Receipt"
                      >
                        <Printer size={13} className="mr-1" /> Print Receipt
                      </button>
                    )}
                  </div>

                  <button type="button" onClick={handleAddSuspect} className={`font-bold py-1.5 px-3 rounded text-xs transition-colors flex items-center cursor-pointer ${editingSuspectId !== null ? 'bg-blue-600 hover:bg-blue-700 text-white' : 'bg-red-600 hover:bg-red-700 text-white'}`}>
                    <PlusCircle size={14} className="mr-1"/> {editingSuspectId !== null ? 'Update Suspect Details' : 'Add to Register'}
                  </button>
                </div>
              </div>
              <div>
                <h4 className="text-xs font-bold text-slate-700 dark:text-slate-300 mb-2 border-b dark:border-slate-700 pb-1.5 flex justify-between items-center">
                  <span>Currently Logged Suspects ({formData.suspectDetails.length})</span>
                  <span className="text-[10px] text-blue-600 dark:text-blue-400 font-medium">💡 Click any entry to edit</span>
                </h4>
                {formData.suspectDetails.length === 0 ? (
                  <div className="text-center p-4 bg-white dark:bg-slate-900 border border-dashed border-gray-300 dark:border-slate-700 rounded-lg text-gray-400 dark:text-slate-500 text-xs font-medium">No suspects added to this report yet.</div>
                ) : (
                  <div className="space-y-2">
                    {formData.suspectDetails.map((suspect, index) => (
                      <div 
                        key={suspect.id} 
                        onClick={() => handleSelectSuspectToEdit(suspect)}
                        className={`bg-white dark:bg-slate-900 border rounded-lg p-3 flex flex-col gap-2 shadow-sm cursor-pointer transition-all ${
                          editingSuspectId === suspect.id ? 'border-blue-600 ring-2 ring-blue-500/20 bg-blue-50/50 dark:bg-slate-800' : 'border-red-100 dark:border-red-950 hover:border-blue-400'
                        }`}
                      >
                        <div className="flex justify-between items-center">
                          <div>
                            <div className="font-bold text-slate-800 dark:text-slate-100 text-xs uppercase flex items-center">
                              {index + 1}. {stripHtmlTags(suspect.name)}
                              {editingSuspectId === suspect.id && <span className="ml-2 text-[9px] bg-blue-600 text-white px-1.5 py-0.5 rounded font-black">Editing</span>}
                            </div>
                            <div className="text-[11px] text-slate-500 dark:text-slate-400 font-medium mt-0.5">
                              {stripHtmlTags(suspect.sex)} • {suspect.age ? `${stripHtmlTags(String(suspect.age))}yrs` : 'Age Unknown'} • Tribe: {stripHtmlTags(suspect.tribe || 'N/A')} • Nat: {stripHtmlTags(suspect.nationality || 'N/A')} | Res: {stripHtmlTags(suspect.residence || 'N/A')} | Tel: {stripHtmlTags(suspect.contact || 'N/A')}
                            </div>
                          </div>
                          <button 
                            type="button" 
                            onClick={(e) => { e.stopPropagation(); handleRemoveSuspect(suspect.id); }} 
                            className="text-red-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-950/50 p-1.5 rounded transition cursor-pointer"
                          >
                            <X size={16}/>
                          </button>
                        </div>

                        {formData.exhibitDetails && formData.exhibitDetails.filter(e => e.linked_suspect_id === suspect.id).length > 0 && (
                          <div className="flex flex-wrap gap-1 mt-1 pt-2 border-t dark:border-slate-800">
                            {formData.exhibitDetails.filter(e => e.linked_suspect_id === suspect.id).map(ex => (
                              <div key={ex.id} className="text-[9px] bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-400 px-2 py-0.5 rounded border border-amber-200 dark:border-amber-900 inline-flex items-center font-bold">
                                📦 {ex.category} - {ex.type_make}
                                <button type="button" onClick={(e) => { e.stopPropagation(); handleRemoveExhibit(ex.id); }} className="ml-1 text-amber-500 hover:text-red-600">×</button>
                              </div>
                            ))}
                          </div>
                        )}

                        <div className="mt-1 flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setCurrentExhibitSuspectId(suspect.id);
                              setShowExhibitModal(true);
                            }}
                            className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-1 px-2.5 rounded text-[9px] uppercase shadow-sm transition cursor-pointer"
                          >
                            <Camera size={10} className="mr-1" /> Add Exhibit
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openAppModal(suspect, 'list', null);
                            }}
                            className="inline-flex items-center justify-center bg-indigo-600 hover:bg-indigo-700 text-white font-bold py-1 px-2.5 rounded text-[9px] uppercase shadow-sm transition cursor-pointer"
                          >
                            <Box size={10} className="mr-1" /> {suspect.app ? 'APP Logged ✓' : 'Log APP'}
                          </button>
                          {suspect.app && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                printAppReceipt(suspect.app, formData.station || currentUser?.station, formData.region || currentUser?.region);
                              }}
                              className="inline-flex items-center justify-center bg-slate-900 hover:bg-slate-800 text-white font-bold py-1 px-2.5 rounded text-[9px] uppercase shadow-sm transition cursor-pointer"
                            >
                              <Printer size={10} className="mr-1" /> Print Receipt
                            </button>
                          )}
                        </div>


                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <div className="bg-white dark:bg-slate-900 p-3 border-t border-gray-200 dark:border-slate-800 flex justify-end shrink-0">
              <button type="button" onClick={() => setShowLockup(false)} className="bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 dark:hover:bg-slate-700 text-white font-bold py-1.5 px-4 rounded text-xs transition cursor-pointer">Confirm & Return to Report</button>
            </div>
          </div>
        </div>
      )}

      {showLockupMatrixModal && (
        <Suspense fallback={null}>
          <LockupMatrixLedger 
            lockupEntries={lockupData} 
            allTimeLockupTotal={null} 
            onClose={() => setShowLockupMatrixModal(false)} 
            selectedRegion={filterRegion}
            selectedStation={filterStation}
          />
        </Suspense>
      )}

      {/* 🟢 MODAL: OFFICIAL CRIME DOSSIER */}
      {selectedCase && (
        <div className="fixed inset-0 bg-slate-950/80 z-[9999] flex items-center justify-center p-4 sm:p-6 animate-in fade-in zoom-in-95 duration-200">
          <div className="bg-white dark:bg-slate-900 shadow-2xl max-w-3xl w-full flex flex-col max-h-[90vh] rounded-xl overflow-hidden border border-slate-300 dark:border-slate-700">
            <div className="bg-slate-900 dark:bg-slate-950 text-white px-5 py-3 flex justify-between items-center shrink-0 shadow-md z-10">
              <h3 className="font-bold flex items-center text-xs uppercase tracking-wider"><Shield className="text-blue-400 mr-2" size={16} /> OFFICIAL CRIME DOSSIER — REF: {stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref)}</h3>
              <button onClick={() => setSelectedCase(null)} className="text-slate-400 hover:text-white hover:bg-slate-700 p-1 rounded transition-colors cursor-pointer"><X size={18} /></button>
            </div>
            
            <div className="p-6 overflow-y-auto space-y-6 flex-1 custom-scrollbar bg-slate-50 dark:bg-slate-900 text-xs" style={{ backgroundImage: 'radial-gradient(#e5e7eb 1px, transparent 1px)', backgroundSize: '20px 20px' }}>
              <div className="flex flex-col items-center justify-center text-center border-b-2 border-slate-800 dark:border-slate-700 pb-4">
                  <img src="/upf_badge.png" alt="UPF Logo" className="w-12 h-12 mb-1.5 object-contain grayscale contrast-200 brightness-50" onError={(e) => { e.target.style.display = 'none'; }} />
                  <h2 className="text-base font-extrabold text-slate-900 dark:text-slate-100 tracking-widest uppercase">Uganda Police Force</h2>
                  <h3 className="text-xs font-bold text-slate-600 dark:text-slate-400 uppercase mt-0.5 tracking-wider">Crime Incident Matrix Profile</h3>
                 </div>
              
              {/* 🟢 ACTION BAR: Statement Recorder & Escalation Tool */}
              <div className="flex justify-end gap-2 mb-[-10px] flex-wrap">
                  <button 
                      onClick={() => { populateUpdateCrimeForm(selectedCase); setSelectedCase(null); setOperation('update'); setUpdateSearch(stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref || '')); }} 
                      className="inline-flex items-center justify-center bg-blue-600 hover:bg-blue-700 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <Edit size={12} className="mr-1.5" /> Modify Ledger
                  </button>
                  <button 
                      onClick={() => setShowStatementRecorder(true)} 
                      className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <FileText size={12} className="mr-1.5" /> Record Statement
                  </button>
                  <button 
                      onClick={() => setShowReferenceEscalator(true)} 
                      className="inline-flex items-center justify-center bg-slate-700 hover:bg-slate-800 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <ArrowUpRight size={12} className="mr-1.5" /> Escalate Reference
                  </button>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 bg-white dark:bg-slate-800 p-4 border border-slate-200 dark:border-slate-700 shadow-sm rounded-lg">
                <div className="border-l-4 border-blue-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Database SN (ID)</div><div className="text-xs font-black text-slate-900 dark:text-slate-100">{selectedCase.id || selectedCase.sn}</div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Time & Date Logged</div><div className="text-xs font-bold text-slate-900 dark:text-slate-100">{stripHtmlTags(selectedCase.date)} <span className="text-slate-500 dark:text-slate-400 font-medium">@ {stripHtmlTags(selectedCase.time)}</span></div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Command Jurisdiction</div><div className="text-xs font-bold text-slate-900 dark:text-slate-100">{stripHtmlTags(selectedCase.station)}</div><div className="text-[11px] text-slate-500 dark:text-slate-400 font-medium">{getOfficialRegionForStation(selectedCase.station, selectedCase.region)}</div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Investigation Status</div><div className="text-xs font-extrabold text-blue-700 dark:text-blue-400 uppercase">{stripHtmlTags(selectedCase.status)}</div></div>
              </div>
              
              <div className="bg-white dark:bg-slate-800 p-5 border border-slate-200 dark:border-slate-700 shadow-sm rounded-lg">
                <div className="mb-4">
                  <div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest border-b border-slate-100 dark:border-slate-700 pb-1.5 mb-2">Primary Offence Matrix</div>
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="text-sm font-black text-red-600 dark:text-red-400 uppercase">{stripHtmlTags(selectedCase.offence || 'UNSPECIFIED OFFENCE')}</div>
                    <div className="text-xs font-bold text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-900 px-2.5 py-1 rounded border border-slate-200 dark:border-slate-700 shadow-sm">REF: {stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref)}</div>
                  </div>
                </div>
                <div>
                  <div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest border-b border-slate-100 dark:border-slate-700 pb-1.5 mb-2">Official Incident Narrative</div>
                  <div className="text-xs text-slate-800 dark:text-slate-200 leading-normal ql-editor !whitespace-normal [word-break:normal] [overflow-wrap:break-word] text-justify w-full max-w-full p-0 min-h-[100px]" dangerouslySetInnerHTML={{ __html: String(selectedCase.narrative || '').replace(/&nbsp;|\u00A0/g, ' ') }} />
                </div>
              </div>

              {/* 🟢 UI BLOCK: Rendering Chronological Case History (Statements & Escalations) */}
              {selectedCase.caseHistory && selectedCase.caseHistory.length > 0 && (
                <div className="bg-amber-50/50 dark:bg-slate-800/50 p-4 border border-amber-200 dark:border-slate-700 shadow-sm rounded-lg mt-4">
                  <div className="text-[10px] font-extrabold text-amber-800 dark:text-amber-500 uppercase tracking-widest border-b border-amber-200 dark:border-slate-700 pb-2 mb-4 flex items-center">
                    <FileText size={14} className="mr-1.5"/> Case Diary: Associated Statements & File Activity ({selectedCase.caseHistory.length})
                  </div>
                  
                  <div className="space-y-4">
                      {selectedCase.caseHistory.map((historyItem, idx) => {
                          const isUpgrade = historyItem.statement_category === 'REFERENCE_UPGRADE';
                          return (
                              <div key={idx} className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 p-4 rounded-lg shadow-sm">
                                  <div className="flex justify-between items-start border-b border-slate-100 dark:border-slate-800 pb-2 mb-3">
                                      <div>
                                          <div className={`text-[10px] font-black tracking-widest ${isUpgrade ? 'text-blue-600' : 'text-slate-800 dark:text-slate-200'}`}>
                                              {isUpgrade ? historyItem.content.split('\n')[0] : `STATEMENT OF ${historyItem.statement_category}: ${historyItem.person_name}`}
                                          </div>
                                          <div className="text-[9px] text-slate-500 font-bold mt-1">Logged on: {historyItem.date_recorded} @ {historyItem.time_recorded}</div>
                                      </div>
                                      {!isUpgrade && (
    <button
      type="button"
      onClick={async (e) => {
        e.stopPropagation();
        try {
          const response = await authFetch(`/api/v1/reports/statements/${historyItem.id}/export`);
          if (!response.ok) {
            const errData = await response.json().catch(() => ({}));
            throw new Error(errData.detail || "Failed to download statement.");
          }
          const blob = await response.blob();
          const url = URL.createObjectURL(blob);
          const disposition = response.headers.get('Content-Disposition');
          let filename = `SECURE_STATEMENT_${String(historyItem.sd_ref || historyItem.id).replace(/[^A-Za-z0-9]+/g, '_')}.zip`;
          if (disposition && disposition.indexOf('filename=') !== -1) {
            filename = disposition.split('filename=')[1].replace(/["']/g, '').trim();
          }
          const link = document.createElement('a');
          link.href = url;
          link.setAttribute('download', filename);
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          URL.revokeObjectURL(url);
        } catch (err) {
          alert(`Download Failed: ${err.message}`);
        }
      }}
      className="bg-amber-100 text-amber-800 hover:bg-amber-200 border border-amber-300 px-2 py-1 rounded text-[9px] font-bold uppercase transition flex items-center shadow-sm cursor-pointer"
      title="Download Encrypted Statement Archive"
    >
        <Download size={12} className="mr-1"/> Fetch Sheet
    </button>
)}
                                  </div>
                                  <div className="text-xs text-slate-700 dark:text-slate-300 leading-relaxed font-medium whitespace-pre-wrap">
                                      {isUpgrade ? historyItem.content.replace(historyItem.content.split('\n')[0] + '\n', '') : historyItem.content}
                                  </div>
                                  <div className="mt-3 pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-between items-center">
                                      <div className="text-[9px] text-slate-400 font-bold">Ref Locked: {historyItem.sd_ref}</div>
                                      <div className="text-[9px] text-slate-500 uppercase tracking-widest font-black">Officer: {historyItem.recorded_by}</div>
                                  </div>
                              </div>
                          );
                      })}
                  </div>
                </div>
              )}

              {selectedCase.suspectDetails && selectedCase.suspectDetails.length > 0 && (
                <div className="bg-white dark:bg-slate-800 p-4 border border-red-200 dark:border-red-900 shadow-sm rounded-lg">
                  <div className="text-[10px] font-extrabold text-red-800 dark:text-red-400 uppercase tracking-widest border-b border-red-100 dark:border-red-900 pb-2 mb-3 flex items-center">
                    <Lock size={14} className="mr-1.5"/> Suspects Registered in Custody ({selectedCase.suspectDetails.length})
                  </div>
                    
                  <div className="flex flex-col gap-4 w-full">
                    {selectedCase.suspectDetails.map((s, idx) => {
                      const isValidPhoto = s.photo_url && !s.photo_url.startsWith('blob:');

                      return (
                        <div key={idx} className="bg-red-50 dark:bg-red-950/40 p-4 rounded-xl border border-red-200 dark:border-red-900 flex flex-row items-start gap-5 shadow-sm w-full">
                            
                          <div className="shrink-0">
                            {isValidPhoto ? ( 
                              <img src={s.photo_url} alt={s.name} className="w-28 h-28 rounded-lg object-cover border-4 border-red-300 dark:border-red-800 shadow-md bg-white" onError={(e) => { e.target.style.display = 'none'; }} /> 
                            ) : ( 
                              <div className="w-28 h-28 rounded-lg bg-red-100 dark:bg-red-900 text-red-400 dark:text-red-300 flex flex-col items-center justify-center font-bold text-[10px] border-2 border-dashed border-red-300 dark:border-red-800 text-center p-2 uppercase leading-tight shadow-inner">
                                <Camera size={24} className="mb-2 opacity-60"/>
                                No Photo
                              </div> 
                            )}
                          </div>
                            
                          <div className="flex-1 min-w-0 py-1">
                            <div className="font-extrabold uppercase text-slate-900 dark:text-slate-100 text-sm mb-1">{idx + 1}. {stripHtmlTags(s.name)}</div>
                            <div className="text-xs text-red-900 dark:text-red-300 font-bold mb-1.5">{stripHtmlTags(s.sex)} • {s.age ? `${stripHtmlTags(String(s.age))} Yrs` : 'Age Unk'} • Tribe: {stripHtmlTags(s.tribe || 'N/A')} • Nat: {stripHtmlTags(s.nationality || 'N/A')}</div>
                            <div className="text-xs text-slate-700 dark:text-slate-300 mb-2"><span className="font-black text-slate-900 dark:text-slate-100">Res:</span> {stripHtmlTags(s.residence || 'N/A')} &nbsp;|&nbsp; <span className="font-black text-slate-900 dark:text-slate-100">Tel:</span> {stripHtmlTags(s.contact || 'N/A')}</div>
                                
                            {s.mental_health_status && s.mental_health_status !== 'NORMAL' && ( 
                              <div className="inline-flex mt-1 text-[10px] bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300 border border-amber-300 dark:border-amber-800 font-black px-2.5 py-1 rounded shadow-sm uppercase tracking-wider w-max">
                                Status: {stripHtmlTags(s.mental_health_status)}
                              </div> 
                            )}
                          </div>
                          
                          <div className="mt-3 w-full sm:w-auto shrink-0 self-end sm:self-center flex flex-col gap-1.5">
                            <a 
                              href={`/exhibits?incident_ref=${encodeURIComponent(stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref))}&suspect_id=${encodeURIComponent(s.id)}`}
                              className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-2 px-3 rounded-lg shadow border border-amber-500 text-[10px] uppercase transition cursor-pointer w-full"
                            >
                              <Camera size={14} className="mr-1.5" />
                              Log Exhibit
                            </a>
                            <button
                              type="button"
                              onClick={() => openAppModal(s, 'dossier', selectedCase)}
                              className="inline-flex items-center justify-center bg-indigo-600 hover:bg-indigo-700 text-white font-bold py-2 px-3 rounded-lg shadow border border-indigo-500 text-[10px] uppercase transition cursor-pointer w-full"
                            >
                              <Box size={14} className="mr-1.5" />
                              {s.app ? 'View / Edit APP' : 'Log APP'}
                            </button>
                            {s.app && (
                              <button
                                type="button"
                                onClick={() => printAppReceipt(s.app, selectedCase.station, selectedCase.region)}
                                className="inline-flex items-center justify-center bg-slate-900 hover:bg-slate-800 text-white font-bold py-1.5 px-3 rounded-lg shadow text-[10px] uppercase transition cursor-pointer w-full"
                              >
                                <Printer size={13} className="mr-1.5" />
                                Print APP Receipt
                              </button>
                            )}
                          </div>


                          </div>
                        );
                      })}
                  </div>
                </div>
              )}
              <div className="text-center pt-4 opacity-40"><p className="text-[9px] font-bold uppercase tracking-widest text-slate-500 dark:text-slate-400">End of Official Record Extract</p><p className="text-[8px] text-slate-400 dark:text-slate-500 mt-0.5">System Audit ID: {selectedCase.id || selectedCase.sn} • Printed: {new Date().toLocaleString()}</p></div>
            </div>
            
            <div className="bg-slate-100 dark:bg-slate-950 p-3 border-t border-slate-300 dark:border-slate-800 flex justify-end shrink-0 shadow-inner z-10">
              <button onClick={() => setSelectedCase(null)} className="bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 dark:hover:bg-slate-700 text-white font-bold py-2 px-4 rounded-lg text-xs transition-all shadow border border-slate-950 flex items-center cursor-pointer"><X size={14} className="mr-1.5"/> Close Dossier</button>
            </div>
            
          </div>
        </div>
      )}

      {/* 🟢 MODAL: STATEMENT RECORDER */}
      {showStatementRecorder && selectedCase && (
         <StatementRecorder 
             report={selectedCase} 
             currentUser={currentUser} 
             onClose={() => setShowStatementRecorder(false)} 
             onStatementSaved={() => {
                 fetchFilteredDatabaseReports();
                 setShowStatementRecorder(false);
             }}
         />
      )}

      {/* 🟢 MODAL: REFERENCE ESCALATOR */}
      {showReferenceEscalator && selectedCase && (
         <ReferenceEscalator 
             report={selectedCase} 
             onClose={() => setShowReferenceEscalator(false)} 
             onEscalationComplete={() => {
                 fetchFilteredDatabaseReports();
                 setShowReferenceEscalator(false);
             }}
         />
      )}


            {/* 🟢 MODAL: DIRECT STATEMENTS REPOSITORY */}
      {showStatementsDirectory && (
         <StatementsDirectoryModal
             filterRegion={filterRegion}
             filterStation={filterStation}
             onClose={() => setShowStatementsDirectory(false)}
         />
      )}


      {/* --- MAIN UI SECTION --- */}
      <div className="relative text-center mb-3 flex flex-col items-center">
        {typeof setCurrentPage === 'function' && (
          <div className="w-full flex justify-between items-center mb-2 gap-2">
            <button
              type="button"
              onClick={handleReturnDashboard}
              className="px-3 py-1.5 bg-slate-900 hover:bg-blue-700 text-white rounded-lg text-xs font-extrabold uppercase tracking-wider flex items-center gap-1.5 shadow-sm cursor-pointer transition-colors"
            >
              <Home size={14} className="text-amber-400" />
              {deskHandoff?.from_charge_office || isChargeOfficeDesk
                ? 'Charge Office Dashboard'
                : 'Home Dashboard'}
            </button>

            {activeDeskSignature && (
              <span className="bg-emerald-50 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-700 text-[10px] font-black px-2.5 py-1 rounded-full uppercase tracking-wider">
                Active Desk: {activeDeskSignature}
              </span>
            )}
          </div>
        )}
        <img src="/upf_badge.png" alt="UPF Logo" className="w-10 h-10 mb-1 object-contain contrast-200 brightness-75 drop-shadow-sm" onError={(e) => { e.target.style.display = 'none'; }} />
        <h1 className="text-xl text-red-500 mt-0.5 font-bold uppercase tracking-wider">Crime/Incident Registry</h1>
        <h2 className="inline-block text-[11px] text-amber-800 bg-amber-100 border border-amber-300 px-2.5 py-0.5 rounded-md mt-1 font-bold tracking-wide">Centralised Crime &amp; Incident Compilation</h2>
      </div>

      <div className="bg-white/80 dark:bg-slate-800/80 p-3.5 rounded-xl border border-slate-200 dark:border-slate-700 shadow-sm relative">
        <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center mb-3 gap-2">
          <h4 className="text-[11px] font-extrabold text-slate-400 dark:text-slate-400 uppercase tracking-wider">
            📋 {filterRegion === 'ALL REGIONS' && filterStation === 'ALL STATIONS' ? 'Global Command Metrics' : filterStation === 'ALL STATIONS' ? `${filterRegion} Lock-up` : `${filterStation} Metrics`}
          </h4>
          <select 
              value={dateFilter} 
              onChange={(e) => setDateFilter(e.target.value)} 
              className="border border-blue-500 dark:border-blue-600 text-blue-700 dark:text-blue-400 font-bold rounded-lg px-2.5 py-1 text-xs shadow-sm bg-white dark:bg-slate-800 outline-none w-full sm:w-auto cursor-pointer"
            >
              <option value="ALL TIME">ALL TIME</option>
              <option value="TODAY">TODAY ONLY</option>
              <option value="LAST 7 DAYS">LAST 7 DAYS</option>
              <option value="LAST 14 DAYS">LAST 14 DAYS</option>
              <option value="LAST 21 DAYS">LAST 21 DAYS</option>
              <option value="LAST 30 DAYS">LAST 30 DAYS</option>
              <option value="LAST 60 DAYS">LAST 60 DAYS</option>
              <option value="LAST 90 DAYS">LAST 90 DAYS</option>
              <option value="LAST 120 DAYS">LAST 120 DAYS</option>
              <option value="LAST 180 DAYS">LAST 180 DAYS</option>
            </select>
        </div>
          
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-2">
          <MetricCard title={filterRegion === 'ALL REGIONS' && filterStation === 'ALL STATIONS' ? "Computed Sum (All)" : filterStation === 'ALL STATIONS' ? `${filterRegion} Lock-up` : `${filterStation} Lock-up`} value={metrics.localLockup} colorClass="text-slate-800 dark:text-slate-100" />
          <MetricCard title="KMP Master Lock-up" value={metrics.kmpGeneralLockup} colorClass="text-amber-600 dark:text-amber-400" />
          <MetricCard title="Total Cases" value={metrics.newCases} colorClass="text-blue-700 dark:text-blue-400" />
          <MetricCard title="Suspects (Arrested in Case)" value={metrics.totalSuspects} colorClass="text-red-600 dark:text-red-400" />
          <MetricCard title="Active" value={metrics.active} colorClass="text-yellow-600 dark:text-yellow-400" />
          <MetricCard title="Sanctioned" value={metrics.sanctioned} colorClass="text-purple-600 dark:text-purple-400" />
          <MetricCard title="Closed" value={metrics.closed} colorClass="text-green-600 dark:text-green-400" />
          <MetricCard title="ADR Cases" value={metrics.adr} colorClass="text-orange-600 dark:text-orange-400" />
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 space-y-4">
          <div className="bg-white dark:bg-slate-800 rounded-xl shadow-sm border border-gray-200 dark:border-slate-700 overflow-hidden">
            <div className="bg-slate-900 dark:bg-slate-950 px-3.5 py-2.5 border-b border-gray-200 dark:border-slate-800 flex justify-between items-center">
              <h3 className="text-white font-semibold text-xs flex items-center"><Shield className="w-4 h-4 mr-1.5 text-blue-400" /> ⚙️ File Controls</h3>
            </div>
              
            <div className="p-4 space-y-4">
              <div className="flex space-x-1.5 bg-gray-100 dark:bg-slate-900 p-0.5 rounded-lg">
                <button type="button" onClick={() => handleOperationToggle('new')} className={`flex-1 py-1.5 text-xs font-medium rounded transition-all cursor-pointer ${operation === 'new' ? 'bg-white dark:bg-slate-800 shadow text-blue-700 dark:text-blue-400 font-bold' : 'text-gray-600 dark:text-slate-400 hover:text-gray-900 dark:hover:text-slate-200'}`}><PlusCircle className="w-3.5 h-3.5 inline mr-1" /> Register New</button>
                <button type="button" onClick={() => handleOperationToggle('update')} className={`flex-1 py-1.5 text-xs font-medium rounded transition-all cursor-pointer ${operation === 'update' ? 'bg-white dark:bg-slate-800 shadow text-blue-700 dark:text-blue-400 font-bold' : 'text-gray-600 dark:text-slate-400 hover:text-gray-900 dark:hover:text-slate-200'}`}><Edit className="w-3.5 h-3.5 inline mr-1" /> Update Existing</button>
              </div>

              {notification && (
                <div className={`border px-3 py-2 rounded-lg flex items-center mb-3 text-xs ${notification.includes('Error') || notification.includes('❌') ? 'bg-red-50 border-red-200 text-red-800' : 'bg-green-50 border-green-200 text-green-800'}`}>
                  {notification.includes('Error') || notification.includes('❌') ? <AlertTriangle className="w-4 h-4 mr-2 text-red-500 shrink-0" /> : <CheckCircle className="w-4 h-4 mr-2 text-green-500 shrink-0" />}
                  <span className="font-medium">{stripHtmlTags(notification)}</span>
                </div>
              )}

              {operation === 'update' && (
                <div className="bg-blue-50 dark:bg-slate-900 border border-blue-200 dark:border-slate-700 rounded-lg p-2.5">
                  <label className="block text-[11px] font-bold text-blue-800 dark:text-blue-400 mb-1.5">🔍 Search & Select Case to Update</label>
                  <input type="text" placeholder="Search by Reference, SN, or Narrative..." value={updateSearch} onChange={e => setUpdateSearch(stripHtmlTags(e.target.value))} className="w-full text-xs p-1.5 mb-2 border border-blue-200 dark:border-slate-700 rounded outline-none focus:ring-1 focus:ring-blue-400 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  <div className="max-h-36 overflow-y-auto bg-white dark:bg-slate-800 border border-blue-100 dark:border-slate-700 rounded custom-scrollbar">
                    {availableUpdateCases.length === 0 ? (
                      <div className="p-2.5 text-[11px] text-gray-500 dark:text-slate-400 text-center">No cases found matching your search.</div>
                    ) : (
                      availableUpdateCases.map(c => (
                        <div key={c.id || c.sn} onClick={() => { populateUpdateCrimeForm(c); setUpdateSearch(stripHtmlTags(c.sdRef || c.sd_ref || '')); }} className={`p-1.5 text-[11px] border-b dark:border-slate-700 cursor-pointer transition-colors ${formData.sn === (c.id || c.sn) ? 'bg-blue-600 text-white font-bold' : 'hover:bg-blue-50 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200'}`}>
                          <span className={formData.sn === (c.id || c.sn) ? 'text-blue-200' : 'text-gray-400 dark:text-slate-400'}>DB-ID: {c.id || c.sn}</span> | <span className={formData.sn === (c.id || c.sn) ? 'text-white' : 'font-bold text-blue-700 dark:text-blue-400'}>{stripHtmlTags(c.sdRef || c.sd_ref)}</span> | {stripHtmlTags(c.station)}
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}

              <form onSubmit={handleFormSubmit} className="space-y-3 text-xs">
                {operation === 'update' && formData.sn && <div className="bg-slate-800 text-white text-[11px] font-bold px-2.5 py-1.5 rounded">Currently Editing DB-ID: {formData.sn}</div>}
                 
                <div>
                  <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-1">Operation Category / Focus *</label>
                  <select name="category" value={formData.category} onChange={handleInputChange} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded-md shadow-sm bg-white dark:bg-slate-800 dark:text-slate-100 border p-2 cursor-pointer font-bold text-amber-600 dark:text-amber-400">
                    <option value="" disabled>-- Select Mandatory Category --</option>
                    <option value="GENERAL CRIMES">GENERAL CRIMES</option>
                    <option value="AGRIC_CRIME">🌾 AGRICULTURAL CRIMES / LIVESTOCK & FARM SECURITY</option>
                    <option value="ACCIDENT">🚗 TRAFFIC ACCIDENTS / CRASHES</option>
                    <option value="FIRE INCIDENTS">🔥 FIRE & RESCUE INCIDENTS</option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="col-span-2 space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300">
                        File Reference Prefix & Number *
                      </label>

                      {operation === 'new' && !isChargeOfficeDesk && (
                        <div className="inline-flex rounded-md bg-slate-100 dark:bg-slate-900 p-0.5 border border-slate-300 dark:border-slate-700">
                          <button
                            type="button"
                            onClick={() => {
                              setRefMode('MANUAL');
                              setFormData((prev) => ({ ...prev, ref_number: '', sd_ref: '', time: '' }));
                            }}
                            className={`px-2 py-0.5 text-[10px] font-extrabold uppercase rounded transition cursor-pointer ${
                              refMode === 'MANUAL'
                                ? 'bg-amber-600 text-white shadow-xs'
                                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900'
                            }`}
                          >
                            Manual
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setRefMode('AUTO');
                              setFormData((prev) => ({
                                ...prev,
                                ref_type: prev.ref_type === 'OTHER' ? 'SD Ref:' : (prev.ref_type || 'SD Ref:'),
                                date: getTodayString(),
                                time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
                              }));
                            }}
                            className={`px-2 py-0.5 text-[10px] font-extrabold uppercase rounded transition cursor-pointer ${
                              refMode === 'AUTO'
                                ? 'bg-blue-600 text-white shadow-xs'
                                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900'
                            }`}
                          >
                            Auto
                          </button>
                        </div>
                      )}
                    </div>

                    {operation === 'update' ? (
                      <input type="text" name="sd_ref" value={stripHtmlTags(formData.sd_ref)} disabled required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 font-bold text-blue-700 dark:text-blue-400 bg-gray-100 dark:bg-slate-900 disabled:text-gray-500" />
                    ) : (
                      <>
                        <div className="flex shadow-sm rounded w-full">
                          <select name="ref_type" value={formData.ref_type || 'SD Ref:'} onChange={handleInputChange} className="bg-gray-100 dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-800 dark:text-slate-200 text-xs rounded-l px-2.5 py-1.5 font-bold focus:ring-blue-500 outline-none cursor-pointer">
                            <option value="SD Ref:">SD Ref:</option>
                            <option value="CRB:">CRB:</option>
                            <option value="CRR:">CRR:</option>
                            <option value="DEF:">DEF:</option>
                            <option value="GEF:">GEF:</option>
                            <option value="TAR:">TAR:</option>
                            <option value="CID:">CID:</option>
                            {refMode === 'MANUAL' && !isChargeOfficeDesk && (
                              <option value="OTHER">Other / Custom</option>
                            )}
                          </select>

                          <input
                            type="text"
                            name="ref_number"
                            value={isLoadingNextRef && refMode === 'AUTO' ? 'SYNCING...' : stripHtmlTags(formData.ref_number || '')}
                            onChange={handleInputChange}
                            readOnly={refMode === 'AUTO' || isChargeOfficeDesk}
                            required
                            className={`flex-1 text-xs border-gray-300 dark:border-slate-700 border-y border-r rounded-r p-1.5 font-bold uppercase outline-none ${
                              refMode === 'AUTO' || isChargeOfficeDesk
                                ? 'bg-blue-50/70 dark:bg-slate-900 text-blue-800 dark:text-blue-300 cursor-not-allowed'
                                : 'bg-white dark:bg-slate-800 text-blue-700 dark:text-blue-400 focus:ring-blue-500'
                            }`}
                            placeholder={refMode === 'AUTO' ? 'Auto-synced with station sequence' : 'e.g. 01/01/01/2026 or 001/2026'}
                          />
                        </div>
                        <div className="text-[10px] font-semibold text-slate-500 dark:text-slate-400">
                          {refMode === 'AUTO' || isChargeOfficeDesk
                            ? `Auto-continuing ${formData.station || 'station'} sequence in sync with Charge Office.`
                            : 'Manual entry active — enter historical/backlog reference number and date.'}
                        </div>
                      </>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Select Region *</label>
                    <select name="region" value={formData.region} onChange={handleInputChange} disabled={!canViewGlobalActive || operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                      {canViewGlobalActive ? Object.keys(REGIONAL_HIERARCHY).map(reg => <option key={reg} value={reg}>{reg}</option>) : <option value={userRegClean}>{stripHtmlTags(userRegClean)}</option>}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Station *</label>
                    <select name="station" value={formData.station} onChange={handleInputChange} disabled={!(canViewGlobalActive || isRegionalCommand) || operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                      {operation === 'update' ? <option value={formData.station}>{stripHtmlTags(formData.station)}</option> : (canViewGlobalActive || isRegionalCommand) ? (REGIONAL_HIERARCHY[formData.region] || []).map(stat => <option key={stat} value={stat}>{stat}</option>) : <option value={currentUser?.station}>{stripHtmlTags(currentUser?.station)}</option>}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Date Recorded</label>
                    <input type="date" name="date" value={formData.date} onChange={handleInputChange} disabled={operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Time of Record</label>
                    <input type="text" name="time" value={formData.time} onChange={handleInputChange} disabled={operation === 'update'} placeholder="0830Hrs" className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  </div>
                </div>

                <div>
                  <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Offence / Incident Type *</label>
                  <select name="offence" value={formData.offence} onChange={handleInputChange} required disabled={operation === 'update'} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                    <option value="" disabled>-- Select Official Offence Category --</option>
                    {STANDARD_OFFENCES.map(off => (
                      <option key={off} value={off}>{off}</option>
                    ))}
                      
                    {formData.offence && formData.offence !== 'Other' && !STANDARD_OFFENCES.some(o => o.toUpperCase() === formData.offence.toUpperCase()) && (
                      <option value={formData.offence}>{formData.offence}</option>
                    )}
                      
                    <option value="Other">Other (Specify Below)</option>
                  </select>
                    
                  {formData.offence === 'Other' && operation === 'new' && (
                    <input type="text" name="customOffence" required value={stripHtmlTags(formData.customOffence || '')} onChange={handleInputChange} placeholder="Type the specific offence here..." className="mt-1.5 w-full text-xs border-blue-400 dark:border-slate-700 rounded shadow-sm border p-1.5 focus:ring-blue-500 bg-blue-50 dark:bg-slate-900 text-slate-800 dark:text-slate-100 uppercase" />
                  )}
                </div>

                {operation === 'new' ? (
                  <div className="pb-5"> 
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">
                      Incident Narrative *
                    </label>
                    <ReactQuill 
                      theme="snow" 
                      value={formData.narrative} 
                      onChange={(content) => setFormData(prev => ({ ...prev, narrative: content }))} 
                      onBlur={(prevSelection, source, editor) => setFormData(prev => ({ ...prev, narrative: autoCapitalize(editor.getHTML()) }))}
                      className="bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 rounded [&_.ql-editor]:min-h-[80px]"
                      modules={{ toolbar: [['bold', 'italic', 'underline'], [{ 'list': 'ordered'}, { 'list': 'bullet' }], ['clean']] }} 
                    />
                  </div>
                ) : (
                  <div className="pb-5"> 
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">
                      Original Incident Narrative (Read-Only)
                    </label>
                    <div 
                      className="bg-gray-100 dark:bg-slate-900/50 text-slate-700 dark:text-slate-300 p-3 rounded border border-gray-300 dark:border-slate-700 ql-editor min-h-[80px] max-h-[150px] overflow-y-auto cursor-not-allowed text-xs"
                      dangerouslySetInnerHTML={{ __html: formData.narrative }} 
                    />
                  </div>
                )}

                {operation === 'update' && (
                  <div className="pb-5 mt-2"> 
                    <label className="block text-[11px] font-bold text-blue-700 dark:text-blue-400 mb-0.5">Append New Update / Action Taken *</label>
                    <ReactQuill 
                      theme="snow" 
                      value={formData.updateText || ''} 
                      onChange={(content) => setFormData(prev => ({ ...prev, updateText: content }))} 
                      onBlur={(prevSelection, source, editor) => setFormData(prev => ({ ...prev, updateText: autoCapitalize(editor.getHTML()) }))}
                      className="bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 rounded [&_.ql-editor]:min-h-[80px] ring-1 ring-blue-200 dark:ring-blue-900"
                      modules={{ toolbar: [['bold', 'italic', 'underline'], [{ 'list': 'ordered'}, { 'list': 'bullet' }], ['clean']] }} 
                    />
                  </div>
                )}

                {operation === 'new' && (
                  <div className="bg-amber-50/70 dark:bg-slate-900/80 border border-amber-200 dark:border-amber-900/60 rounded-lg p-3 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-extrabold text-amber-800 dark:text-amber-400 uppercase tracking-wider">
                        📲 Complainant Reference Notification (Optional)
                      </span>
                      <label className="inline-flex items-center gap-1.5 text-[10px] font-bold text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={Boolean(formData.send_client_receipt)}
                          onChange={(e) => setFormData(prev => ({ ...prev, send_client_receipt: e.target.checked }))}
                          className="accent-amber-600 cursor-pointer"
                        />
                        Auto-Send Ref
                      </label>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Complainant Name</label>
                        <input
                          type="text"
                          name="complainant_name"
                          value={formData.complainant_name || ''}
                          onChange={handleInputChange}
                          placeholder="e.g. NAMUKASA JANE"
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Phone (Local / Intl)</label>
                        <input
                          type="tel"
                          name="client_phone"
                          value={formData.client_phone || ''}
                          onChange={handleInputChange}
                          placeholder="+25677... / +254..."
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Complainant Email</label>
                        <input
                          type="email"
                          name="client_email"
                          value={formData.client_email || ''}
                          onChange={handleInputChange}
                          placeholder="client@email.com"
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Status *</label>
                    <select name="status" value={formData.status} onChange={handleInputChange} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 cursor-pointer font-bold">
                      <option value="ACTIVE INVESTIGATION">ACTIVE INVESTIGATION</option>
                      <option value="FILE SANCTIONED">FILE SANCTIONED</option>
                      <option value="FORWARDED TO DPP/RSA">FORWARDED TO DPP/RSA</option>
                      <option value="SUSPECT(S) APPEARED">SUSPECT(S) APPEARED</option>
                      <option value="BAIL">BAIL</option>
                      <option value="ACQUITTED">ACQUITTED</option>
                      <option value="CLOSED">CLOSED</option>
                      <option value="CONVICTED">CONVICTED</option>
                      <option value="COURT RECOMMENDED ADR">COURT RECOMMENDED ADR</option>
                      <option value="PARTIES SOUGHT ADR">PARTIES SOUGHT ADR</option>
                      <option value="FILE PUT AWAY">FILE PUT AWAY</option>
                      <option value="COMPLAINANT WITHDREW INTEREST">COMPLAINANT WITHDREW INTEREST</option>
                    </select>
                  </div>
                  <div>
                    <div className="block text-[11px] font-bold text-red-600 dark:text-red-400 mb-0.5 flex items-center">
                      <Lock size={10} className="mr-1"/> Suspects in Custody
                    </div>
                    <div className="flex space-x-1.5">
                      <div className="w-10 bg-red-100 dark:bg-red-950 border border-red-200 dark:border-red-900 text-red-800 dark:text-red-200 font-extrabold rounded flex items-center justify-center text-xs shadow-inner">
                        {operation === 'update' ? formData.suspects : formData.suspectDetails.length}
                      </div>
                      <button type="button" onClick={() => setShowLockup(true)} className="flex-1 bg-red-600 hover:bg-red-700 text-white font-bold py-1.5 px-2 rounded shadow text-[11px] transition flex items-center justify-center cursor-pointer">
                        <Users size={12} className="mr-1"/> Add Suspects
                      </button>
                    </div>
                  </div>
                </div>

                {formData.status === 'FILE SANCTIONED' && (
                  <div className="bg-purple-50 dark:bg-purple-950/30 border border-purple-300 dark:border-purple-800 rounded-lg p-3 space-y-1.5">
                    <label className="block text-[11px] font-extrabold text-purple-900 dark:text-purple-300 uppercase">
                      ⚖️ Date of First Court Hearing (Sent to Complainant via SMS) *
                    </label>
                    <input
                      type="date"
                      name="court_hearing_date"
                      value={formData.court_hearing_date || ''}
                      onChange={handleInputChange}
                      required
                      className="w-full text-xs border border-purple-300 dark:border-purple-700 rounded p-1.5 font-bold bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    />
                  </div>
                )}

                {operation === 'update' && (
                  <div className="bg-blue-50/70 dark:bg-slate-900/80 border border-blue-200 dark:border-blue-900/60 rounded-lg p-2.5 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[10px] font-extrabold text-blue-800 dark:text-blue-400 uppercase tracking-wider">
                        📲 Complainant Status Notification
                      </span>
                      <label className="inline-flex items-center gap-1.5 text-[10px] font-bold text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={formData.notify_complainant_on_update !== false}
                          onChange={(e) => setFormData(prev => ({ ...prev, notify_complainant_on_update: e.target.checked }))}
                          className="accent-blue-600 cursor-pointer"
                        />
                        Notify Reporter via SMS/Email
                      </label>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="tel"
                        name="client_phone"
                        value={formData.client_phone || ''}
                        onChange={handleInputChange}
                        placeholder="Complainant Phone (+256...)"
                        className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                      />
                      <input
                        type="email"
                        name="client_email"
                        value={formData.client_email || ''}
                        onChange={handleInputChange}
                        placeholder="Complainant Email"
                        className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                      />
                    </div>
                  </div>
                )}

                <button type="submit" className="w-full bg-blue-700 hover:bg-blue-800 text-white font-bold py-2.5 px-3 rounded-lg shadow transition-colors flex justify-center items-center mt-3 text-xs cursor-pointer">
                  {operation === 'new' ? '🚨 Submit New Case / Report' : '💾 Save Case Updates'}
                </button>
              </form>
            </div>
          </div>
        </div>

        <div className="lg:col-span-7 space-y-4">
          <div className="flex flex-col sm:flex-row gap-2.5 items-center flex-wrap">
             <div className="relative flex-1 w-full min-w-[250px]"> 
               <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400 w-3.5 h-3.5" />
               <input type="text" placeholder="Search Reference, narrative, station or offence..." value={searchQuery} onChange={(e) => setSearchQuery(stripHtmlTags(e.target.value))} className="w-full pl-8 pr-3 py-1.5 border dark:border-slate-700 rounded-lg text-xs shadow-sm outline-none focus:border-blue-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
             </div>

             <button
               type="button"
               onClick={handleToggleAgric}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showAgriculturalOnly 
                   ? 'bg-emerald-700 text-white border-emerald-800 ring-2 ring-emerald-500/20' 
                   : 'bg-white dark:bg-slate-800 text-emerald-800 dark:text-emerald-300 border-emerald-300 dark:border-slate-700 hover:bg-emerald-50 dark:hover:bg-slate-700'
               }`}
             >
               <Sprout className="w-3.5 h-3.5 mr-1" />
               {showAgriculturalOnly ? 'Agri-Crimes: ON' : 'Filter Agri-Crimes'}
             </button>

             <button
               type="button"
               onClick={handleToggleAccidents}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showAccidentsOnly 
                   ? 'bg-red-700 text-white border-red-800 ring-2 ring-red-500/20' 
                   : 'bg-white dark:bg-slate-800 text-red-800 dark:text-red-300 border-red-300 dark:border-slate-700 hover:bg-red-50 dark:hover:bg-slate-700'
               }`}
             >
               <Car className="w-3.5 h-3.5 mr-1" />
               {showAccidentsOnly ? 'Accidents: ON' : 'Filter Accidents'}
             </button>

             <button
               type="button"
               onClick={handleToggleFires}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showFiresOnly 
                   ? 'bg-amber-600 text-white border-amber-700 ring-2 ring-amber-500/20' 
                   : 'bg-white dark:bg-slate-800 text-amber-700 dark:text-amber-300 border-amber-300 dark:border-slate-700 hover:bg-amber-50 dark:hover:bg-slate-700'
               }`}
             >
               <Flame className="w-3.5 h-3.5 mr-1" />
               {showFiresOnly ? 'Fires: ON' : 'Filter Fires'}
             </button>

            <select 
              value={filterRegion} 
              onChange={(e) => { 
                setFilterRegion(stripHtmlTags(e.target.value)); 
                setFilterStation('ALL STATIONS'); 
              }} 
              disabled={!canViewGlobalActive} 
              className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer"
            >
              {canViewGlobalActive ? (
                <>
                  <option value="ALL REGIONS">ALL REGIONS</option>
                  {Object.keys(REGIONAL_HIERARCHY).map(reg => (
                    <option key={reg} value={reg}>{reg}</option>
                  ))}
                </>
              ) : (
                <option value={userRegClean}>{stripHtmlTags(userRegClean)}</option>
              )}
            </select>
              
            <select 
              value={filterStation} 
              onChange={(e) => setFilterStation(stripHtmlTags(e.target.value))} 
              disabled={!(canViewGlobalActive || isRegionalCommand)} 
              className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer"
            >
              {(canViewGlobalActive || isRegionalCommand) ? (
                <>
                  <option value="ALL STATIONS">ALL STATIONS</option>
                  {filterRegion === 'ALL REGIONS' 
                    ? Object.values(REGIONAL_HIERARCHY).flat().map(stat => (
                        <option key={stat} value={stat}>{stat}</option>
                      ))
                    : (REGIONAL_HIERARCHY[filterRegion] || []).map(stat => (
                        <option key={stat} value={stat}>{stat}</option>
                      ))
                  }
                </>
              ) : (
                <option value={currentUser?.station}>{stripHtmlTags(currentUser?.station)}</option>
              )}
            </select>

            <select value={filterOffence} onChange={(e) => setFilterOffence(e.target.value)} className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer max-w-[200px] truncate">
              <option value="ALL OFFENCES">ALL OFFENCES</option>
              {uniqueOffences.map((off, idx) => (
                <option key={idx} value={off}>{off}</option>
              ))}
            </select>

            <button type="button" onClick={handleExportFilteredData} className="px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer bg-emerald-700 text-white border-emerald-800 hover:bg-emerald-800 ring-2 ring-emerald-500/20">
              <HardDrive className="w-3.5 h-3.5 mr-1" />
              Export Secure Excel (.zip)
            </button>

            <button
              type="button"
              onClick={() => setShowStatementsDirectory(true)}
              className="px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer bg-amber-600 text-white border-amber-700 hover:bg-amber-700 ring-2 ring-amber-500/20"
            >
              <FileText className="w-3.5 h-3.5 mr-1" />
              View Statements
            </button>
          </div>

          <ExpandableTableCard
            title={`Crime/Incident Registry Ledger (${finalFilteredReports.length}${serverTotalCount !== null && serverTotalCount > finalFilteredReports.length ? ` of ${serverTotalCount}` : ''} Records)`}
            onToggle={(expanded) => { if (typeof setSidebarOpen === 'function') setSidebarOpen(!expanded); }}
          >
            <div className="overflow-x-auto overflow-y-auto w-full max-h-[65vh] custom-scrollbar">
              <table className="min-w-[1100px] w-full divide-y divide-gray-200 dark:divide-slate-700">
                <thead className="bg-gray-50 dark:bg-slate-900 sticky top-0 z-10 shadow-sm">
                  <tr>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-16">SN</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-40">REFERENCE</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-32">Date & Time</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Region/Post</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider min-w-[320px]">Incident Narrative</th>
                    <th className="px-3.5 py-2.5 text-center text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-24">Suspects</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-40">Status</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Complainant</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-36">Client Phone</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Client Email</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider min-w-[260px]">Initial Notification Sent</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-slate-800 divide-y divide-gray-200 dark:divide-slate-700 text-xs">
                  {isFetchingReports ? (
                    <tr><td colSpan="11" className="text-center py-6 text-gray-500 dark:text-slate-400 font-medium text-xs border-b-0"><Loader2 className="w-5 h-5 mx-auto animate-spin mb-2" /> Syncing database records...</td></tr>
                  ) : finalFilteredReports.map((report, index) => {
                    const rRegion = getOfficialRegionForStation(report.station, report.region);
                    const isAgriMatch = (report.category || '').toUpperCase() === 'AGRIC_CRIME';
                    const isAccidentMatch = ['ACCIDENT', 'ACCIDENTS', 'ACCIDENT_REPORT'].includes((report.category || '').toUpperCase());
                    const isFireMatch = ['FIRE_INCIDENT', 'FIRE INCIDENTS', 'FIRE'].includes((report.category || '').toUpperCase());
                    const statusClean = stripHtmlTags(report.status || '');

                    return (
                      <tr key={report.id || report.sn || index} className="even:bg-slate-50 dark:even:bg-slate-900/50 hover:bg-blue-50 dark:hover:bg-slate-700 transition-colors cursor-pointer group" onClick={() => { if (operation === 'update') { populateUpdateCrimeForm(report); } else { setSelectedCase(report); } }}>
                        <td className="px-3.5 py-3 whitespace-nowrap text-xs font-black text-gray-900 dark:text-slate-100 align-top group-hover:text-blue-700 dark:group-hover:text-blue-400 transition-colors">
                          {finalFilteredReports.length - index}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-extrabold text-blue-700 dark:text-blue-400 align-top break-words">{stripHtmlTags(report.sdRef || report.sd_ref)}</td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400 align-top">{stripHtmlTags(report.date)}<br/><span className="text-[9px] text-gray-400 dark:text-slate-500">{stripHtmlTags(report.time)}</span></td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-gray-700 dark:text-slate-300 align-top font-bold">{stripHtmlTags(report.station)} <br/><span className="text-[9px] text-gray-400 dark:text-slate-500 font-medium">{rRegion}</span></td>
                        <td className="px-3.5 py-3 text-[11px] text-gray-700 dark:text-slate-300 align-top whitespace-normal break-words overflow-wrap-anywhere">
                          <div className="flex items-center space-x-2 mb-0.5 flex-wrap gap-y-1">
                            {report.offence && <div className="font-extrabold text-red-600 dark:text-red-400 uppercase">{stripHtmlTags(report.offence)}</div>}
                            {isAgriMatch && (
                              <span className="bg-emerald-100 dark:bg-emerald-950/80 text-emerald-800 dark:text-emerald-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-emerald-300 dark:border-emerald-800">🌾 AGRI-CRIME</span>
                            )}
                            {isAccidentMatch && (
                              <span className="bg-red-100 dark:bg-red-950/80 text-red-800 dark:text-red-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-red-300 dark:border-red-800">🚗 ACCIDENT</span>
                            )}
                            {isFireMatch && (
                              <span className="bg-amber-100 dark:bg-amber-950/80 text-amber-800 dark:text-amber-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-amber-300 dark:border-amber-800">🔥 FIRE INCIDENT</span>
                            )}
                          </div>
                          <div className="ql-editor p-0 line-clamp-3 text-slate-600 dark:text-slate-300 [&_*]:!text-[11px] [&_*]:!bg-transparent whitespace-normal break-words" dangerouslySetInnerHTML={{ __html: report.narrative }} />
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-extrabold text-red-600 dark:text-red-400 text-center align-top">{(report.suspectDetails || report.suspect_details || []).length}</td>
                        <td className="px-3.5 py-3 whitespace-normal break-words align-top">
                          <span className={`px-2 py-0.5 inline-flex text-[9px] font-bold rounded-full ${
                            statusClean.includes('ACTIVE') ? 'bg-yellow-100 text-yellow-800 dark:bg-yellow-950 dark:text-yellow-300 border border-yellow-200 dark:border-yellow-900' : ''
                          } ${
                            (statusClean.includes('COURT') || statusClean.includes('SANCTIONED') || statusClean.includes('APPEARED')) ? 'bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300 border border-purple-200 dark:border-purple-900' : ''
                          } ${
                            statusClean.includes('BAIL') ? 'bg-cyan-100 text-cyan-800 dark:bg-cyan-950 dark:text-cyan-300 border border-cyan-200 dark:border-cyan-900' : ''
                          } ${
                            statusClean.includes('ACQUITTED') ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800' : ''
                          } ${
                            (statusClean.includes('CLOSED') || statusClean.includes('PUT AWAY') || statusClean.includes('WITHDREW')) ? 'bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300 border border-green-200 dark:border-green-900' : ''
                          } ${
                            statusClean.includes('ADR') ? 'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-300 border border-orange-200 dark:border-orange-900' : ''
                          }`}>{statusClean}</span>
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-bold text-slate-800 dark:text-slate-200 align-top uppercase">
                          {stripHtmlTags(report.complainant_name || '—')}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-mono text-slate-700 dark:text-slate-300 align-top">
                          {stripHtmlTags(report.client_phone || '—')}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-blue-700 dark:text-blue-400 align-top">
                          {stripHtmlTags(report.client_email || '—')}
                        </td>
                        <td className="px-3.5 py-3 text-[10px] text-slate-600 dark:text-slate-300 align-top whitespace-pre-line max-w-[280px]">
                          {report.initial_notification_text ? (
                            <div className="line-clamp-3 bg-amber-50/70 dark:bg-slate-900/70 border border-amber-200 dark:border-slate-700 rounded p-1.5 font-mono text-[9.5px]" title={report.initial_notification_text}>
                              {report.initial_notification_text}
                            </div>
                          ) : (
                            <span className="text-slate-400 italic">Not dispatched</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {finalFilteredReports.length === 0 && !isFetchingReports && <tr><td colSpan="11" className="text-center py-6 text-gray-500 dark:text-slate-400 font-medium text-xs border-b-0">No records found for this jurisdiction.</td></tr>}
                </tbody>
              </table>
            </div>
          </ExpandableTableCard>
        </div>
      </div>

    </div>  
  );
}

export default CrimeIncidentRegistry;