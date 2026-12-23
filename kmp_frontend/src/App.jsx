import React, { useState, useMemo, useEffect, useRef } from 'react';
import { 
  LayoutDashboard, BarChart3, Trophy, UserPlus, LogOut, Menu, 
  Search, PlusCircle, Edit, Download, Shield, CheckCircle, 
  Award, Maximize2, Minimize2, Activity, User, Lock, 
  AlertTriangle, RadioReceiver, Eye, X, Building, Image, 
  Camera, Users, Home, Unlock, Send, Archive, PieChart,
  Bell, MessageSquare, Upload, ArrowLeft, ArrowRight, Globe, WifiOff, Wifi, FileText, Sparkles,
  Truck, HelpCircle, Siren, Dog // 🟢 Add Truck here
} from 'lucide-react';
import * as XLSX from 'xlsx';
import ReactQuill from 'react-quill-new';
import 'react-quill-new/dist/quill.snow.css';
import CommandLedger from './CommandLedger';
import ConsolidatedLedger from './ConsolidatedLedger';
import HrEstablishmentsLedger from './HrEstablishmentsLedger';
import Admin_Communication from './Admin_Communication';
import BulkNominalRollUpload from './BulkNominalRollUpload';
import { syncOfflineQueue, getOfflineQueueCount } from './utils/offlineSync';
import AnalyticsDashboard from './AnalyticsDashboard';
import OfficerDossierModal from './OfficerDossierModal';
import WordReportUpload from './WordReportUpload';
import './index.css';
import SessionExpiredModal from './SessionExpiredModal';
import AdminApprovals from "./AdminApprovals";
import CrimeIncidentRegistry from './CrimeIncidentRegistry';
import Statistics from './Statistics';
import Nominal_Roll from './Nominal_Roll';
import Establishments from './Establishments';
import SuccessStories from './SuccessStories';
import SystemAssistant from './SystemAssistant';
import AICommandConsole from "./AICommandConsole";
import { authFetch, hasValidSession, getAuthToken, setAuthSession, clearAuthSession } from './api';
import { FullUserPolicyText } from './policyContent';
import ExhibitsRegistry from './ExhibitsRegistry';
import LockupMatrixLedger from './LockupMatrixLedger';
import ErrorBoundary from './ErrorBoundary';
import LoginScreen from './Login';
import ChargeOfficeHandover from './ChargeOfficeHandover';
import DeskConfirmationGate from './DeskConfirmationGate';
import Eru999 from './Eru999';
import InteropGateway from './components/InteropCasePanel';
import InteropHubPage from './components/InteropHubPage';
import EventsManagement from './components/EventsManagement';
import CanineOperationsTab from './components/CanineOperationsTab';

import { isStationEquivalent, checkClearance, isChargeOfficeAccount, calculateGrandTotals, stripHtmlTags, canViewGlobalJurisdiction, formatEATDateTime } from './helpers';

// ====================================================================
// 1. CONSTANTS & CONFIGURATION
// ====================================================================
const API_URL = import.meta.env.VITE_API_URL || "https://kmp-ops-data.onrender.com";

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

const POSITIONS = {
  ADMIN: [
    "System Manager", "IGP", "DIGP", "Director OPS", "Director CT", "Director CI", 
    "Director CID", "Director HRM & A", "Director logistics & engineering", 
    "KMP Commander", "Deputy KMP Commander",
    "KMP CID Commander", "KMP CI Commander", "KMP Operations Commander", 
    "KMP Traffic & Road Safety Commander", "KMP SOCO", "KMP 999 eru commander", 
    "999 ERU Data Officer", "Regional HR Officer", "KMP SFC Coordinator",
    "Departmental Data Officer", "Regional Data officer", "Divisional Data Officer", "Station Data Officer", "Regional Data Assistant Officer", "Division Data Assistant Officer", "Station Data Assistant Officer", "Regional Traffic Officer", "Divisional Traffic Officer", "Divisional CID Officer", "Divisional CI Officer", "Regional CFPU Officer", "Divisional CFPU Officer", "Regional Fire Officer", "Divisional Fire Officer", "Regional Logistics Officer", "Divisional Logistics Officer", "Station SOCO", "Divisional SOCO", "Regional SOCO"
  ],
  RPC: [
    "KMP South Commander", "KMP North Commander", "KMP East Commander", "Deputy Commander KMP south", "Deputy Commander KMP North", "Deputy Commander KMP East"
  ]
};

// ====================================================================
// 3. CUSTOM HOOKS
// ====================================================================
export function usePersistentState(key, initialValue) {
  const [state, setState] = useState(() => {
    const saved = typeof window !== 'undefined' ? sessionStorage.getItem(key) : null;
    if (saved) {
      try { return JSON.parse(saved); } catch (e) { return initialValue; }
    }
    return initialValue;
  });

  const setPersistentState = (newValue) => {
    setState(prev => {
      const valToSave = typeof newValue === 'function' ? newValue(prev) : newValue;
      sessionStorage.setItem(key, JSON.stringify(valToSave));
      return valToSave;
    });
  };

  return [state, setPersistentState];
}

// ====================================================================
// 4. SHARED UI COMPONENTS
// ====================================================================
const NetworkStatusBadge = () => {
  const [queueCount, setQueueCount] = useState(0);
  const [isOnline, setIsOnline] = useState(navigator.onLine);

  useEffect(() => {
    const updateStatus = () => {
      setIsOnline(navigator.onLine);
      setQueueCount(getOfflineQueueCount());
    };

    updateStatus();

    window.addEventListener('online', updateStatus);
    window.addEventListener('offline', updateStatus);
    
    const interval = setInterval(updateStatus, 5000);

    return () => {
      window.removeEventListener('online', updateStatus);
      window.removeEventListener('offline', updateStatus);
      clearInterval(interval);
    };
  }, []);

  return (
    <div className="flex items-center space-x-2 px-3 py-1 rounded-full text-xs font-bold border shadow-sm">
      {isOnline ? (
        <span className="flex items-center text-green-600 bg-green-50 border-green-200 px-2.5 py-1 rounded-full">
          <Wifi size={14} className="mr-1.5" /> Live Sync Active
        </span>
      ) : (
        <span className="flex items-center text-amber-600 bg-amber-50 border-amber-200 px-2.5 py-1 rounded-full animate-pulse">
          <WifiOff size={14} className="mr-1.5" /> Offline Mode
        </span>
      )}

      {queueCount > 0 && (
        <span className="bg-red-600 text-white px-2 py-0.5 rounded-full text-[10px] shadow">
          {queueCount} Queued
        </span>
      )}
    </div>
  );
};

const MetricCard = ({ title, value, colorClass = "text-slate-800 dark:text-slate-100" }) => (
  <div className="bg-white dark:bg-slate-900 p-4 rounded-xl shadow-sm border border-gray-200 dark:border-slate-700 flex flex-col justify-center items-center text-center transition-transform hover:scale-105">
    <span className="text-xs text-gray-500 dark:text-slate-400 font-bold mb-1 uppercase tracking-wide">{title}</span>
    <span className={`text-3xl font-extrabold ${colorClass}`}>{value}</span>
  </div>
);

const ExpandableTableCard = ({ title, children, onToggle }) => {
  const [isExpanded, setIsExpanded] = useState(false);

  const openFullScreen = () => {
    setIsExpanded(true);
    if (typeof onToggle === 'function') onToggle(true);
  };

  const closeFullScreen = () => {
    setIsExpanded(false);
    if (typeof onToggle === 'function') onToggle(false);
  };

  return (
    <>
      {isExpanded ? (
        <div className="fixed inset-0 z-[100] bg-gray-100 dark:bg-slate-950 flex flex-col p-4 sm:p-8 animate-in fade-in zoom-in duration-200">
          <div className="bg-slate-900 text-white p-4 rounded-t-xl flex justify-between items-center shadow-lg">
            <h3 className="font-bold text-lg flex items-center">
               <Maximize2 className="mr-2 w-5 h-5 text-blue-400"/> {title} (Full Screen Mode)
            </h3>
            <button onClick={closeFullScreen} className="hover:bg-slate-700 p-2 rounded-lg transition-colors flex items-center bg-slate-800 border border-slate-600">
              <Minimize2 size={18} className="mr-2"/> Close Expansion
            </button>
          </div>
          <div className="bg-white dark:bg-slate-900 flex-1 overflow-auto rounded-b-xl shadow-2xl p-4 border border-gray-300 dark:border-slate-700 custom-scrollbar">
            {children}
          </div>
        </div>
      ) : (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden flex flex-col h-full relative z-10">
          <div className="bg-slate-50 dark:bg-slate-800 px-4 py-3 border-b border-gray-200 dark:border-slate-700 flex justify-between items-center">
             <h3 className="text-gray-800 dark:text-slate-200 font-bold text-sm uppercase tracking-wider">{title}</h3>
             <button onClick={openFullScreen} className="text-gray-500 dark:text-slate-400 hover:text-blue-700 hover:bg-blue-50 dark:hover:bg-slate-700 p-1.5 rounded transition-colors" title="Expand to Full Screen">
                <Maximize2 size={18}/>
             </button>
          </div>
          <div className="p-0 overflow-auto max-h-[500px] custom-scrollbar w-full text-slate-900 dark:text-slate-100">
             {children}
          </div>
        </div>
      )}
    </>
  );
};

const hasDefaultEru999Access = (user) => {
  if (!user) return false;
  const role = String(user.role || '').trim().toUpperCase();
  const pos = String(user.position || '').trim().toUpperCase();
  const stn = String(user.station || '').trim().toUpperCase();
  const fnum = String(user.fnum || '').trim().toUpperCase();

  if (['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role)) return true;
  if (
    ['RPC', 'DEPUTY_RPC', 'D_RPC', 'DEPUTY COMMANDER'].includes(role) ||
    pos.includes('RPC') ||
    pos.includes('REGIONAL COMMANDER') ||
    pos.includes('DEPUTY COMMANDER')
  ) return true;
  if (
    pos.includes('KMP COMMANDER') ||
    pos.includes('DEPUTY KMP COMMANDER') ||
    pos.includes('COMD KMP') ||
    pos.includes('KMP ADMIN') ||
    pos.includes('ADMIN KMP') ||
    pos.includes('KMP OPERATIONS') ||
    pos.includes('OPERATIONS KMP') ||
    pos.includes('KMP OPS') ||
    pos.includes('DIRECTOR OPS') ||
    pos.includes('DIRECTOR OPERATIONS')
  ) return true;
  if ([role, pos, stn, fnum].some((f) => f.includes('999') || f.includes('ERU'))) return true;

  return false;
};


const canAccessChargeOfficeHandover = (user) => {
  if (!user) return false;
  const role = String(user.role || '').trim().toUpperCase();
  const pos = String(user.position || '').trim().toUpperCase();
  const fnum = String(user.fnum || '').trim().toUpperCase();
  const station = String(user.station || '').trim().toUpperCase();

  // 1. Super Admin & Assistant Super Admin (God Mode)
  if (['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role)) return true;

  // 2. Regional Command (RPC & Deputy RPC)
  if (
    ['RPC', 'DEPUTY_RPC', 'D_RPC'].includes(role) ||
    pos.includes('RPC') ||
    pos.includes('D/RPC') ||
    pos.includes('DEP RPC') ||
    pos.includes('DEPUTY RPC') ||
    pos.includes('REGIONAL COMMANDER')
  ) {
    return true;
  }

  // 3. Division Commanders & Station OCs
  if (
    ['STATION_ADMIN', 'DIVISION_ADMIN', 'DPC'].includes(role) ||
    pos.includes('OC STATION') ||
    pos.includes('OC STN') ||
    pos.includes('OC DIV') ||
    pos.includes('DIVISION COMMANDER') ||
    pos.includes('DIV COMDR') ||
    pos.includes('DPC')
  ) {
    return true;
  }

  // 4. Dedicated Charge Office Desk Accounts
  if (
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(role) ||
    pos.includes('CHARGE OFFICE') ||
    fnum.startsWith('CO-')
  ) {
    return true;
  }

  // 5. Station-level operational users (excluding HQ/Regional staff)
  const isHqUnit =
    !station ||
    station === 'HQ' ||
    station.includes('HEADQUARTERS') ||
    ['KMP CID', 'KMP TRAFFIC', 'KMP ICT', 'KMP FLYING SQUAD', 'KMP CRIME INTELLIGENCE', 'NAGURU'].includes(station);

  if (role === 'USER' && !isHqUnit) {
    return true;
  }

  return false;
};

const normalizeStationKey = (val) =>
  String(val || '')
    .replace(/<[^>]*>/g, '')
    .trim()
    .toUpperCase()
    .replace(/\b(POLICE POST|POST|PP|OUTPOST|STATION|DIVISION|DIV|HQ)\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

const matchesStationOrSubPost = (msgStation, userStation) => {
  if (!msgStation || !userStation) return false;
  if (isStationEquivalent(msgStation, userStation)) return true;

  const a = normalizeStationKey(msgStation);
  const b = normalizeStationKey(userStation);
  if (!a || !b) return false;
  return a === b || a.includes(b) || b.includes(a);
};

const canAccessInterop = (user) => {
  if (!user || isChargeOfficeAccount(user)) return false;
  if (user?.permissions?.interop_revoked === true) return false;
  return checkClearance(
    user,
    'acc_interop',
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(String(user?.role || '').toUpperCase())
  );
};

const canAccessEvents = (user) => {
  if (!user || isChargeOfficeAccount(user)) return false;
  const role = String(user?.role || '').toUpperCase();
  const pos = String(user?.position || '').toUpperCase();
  const isSenior =
    user?.fnum === 'A/2408' ||
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'RPC', 'DEPUTY_RPC', 'D_RPC', 'REGIONAL_ADMIN', 'DIVISION_ADMIN', 'DPC'].includes(role) ||
    ['DIRECTOR OPS', 'DIRECTOR OPERATIONS', 'KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN', 'RPC', 'DEPUTY RPC', 'REGIONAL ADMIN', 'DPC', 'DIVISION COMMANDER', 'EVENT CLEARANCE'].some((m) => pos.includes(m));
  return checkClearance(user, 'acc_events_management', isSenior);
};

const canAccessCanine = (user) => {
  if (!user) return false;
  return checkClearance(user, 'acc_canine', true);
};

const CHARGE_OFFICE_ALLOWED_PAGES = new Set([
  'charge_office_handover',
  'Admin_Communication',
  'reports',
  'lockup-matrix',
  'statistics',
  'exhibits',
  'canine',
]);

const HomeDashboard = ({ currentUser, setCurrentPage, reports = [], stats = [], onMasterExport, onViewConsolidated, adminCommsData, onAcknowledgeComm, onOpenInbox }) => {
  const isAdmin = ['ADMIN', 'SUPER_ADMIN'].includes(currentUser?.role);
  const isRPC = ['ADMIN', 'SUPER_ADMIN', 'RPC', 'Deputy Commander'].includes(currentUser?.role);

  const rawComms = adminCommsData || [];
  const safeComms = Array.isArray(rawComms) ? rawComms : (rawComms.data || rawComms.items || []);

  const canViewCrime = checkClearance(currentUser, 'acc_crime', true);
  const canViewOps = checkClearance(currentUser, 'acc_ops', true);
  const canViewStories = checkClearance(currentUser, 'acc_stories', true);
  const canViewEst = checkClearance(currentUser, 'acc_est', true);
  const canViewAnalytics = checkClearance(currentUser, 'acc_analytics', true);
  const canViewHR = checkClearance(currentUser, 'acc_hr', true);
  const canViewExhibits = checkClearance(currentUser, 'acc_exhibits', true);
  
  // 🟢 Clearance check for Daily Lock-up Matrix module
  const canViewLockup = checkClearance(currentUser, 'acc_lockup', true);
  
  const canViewApprovals = checkClearance(currentUser, 'acc_approvals', isAdmin || ['RPC', 'ASSISTANT_SUPER_ADMIN'].includes(currentUser?.role));
  const canViewConsolidated = checkClearance(currentUser, 'acc_consolidated', isAdmin || currentUser?.permissions?.consolidated);
  const canExportData = checkClearance(currentUser, 'export_data', isRPC || currentUser?.permissions?.export_data);

  const canViewChargeOffice = canAccessChargeOfficeHandover(currentUser);
  const canViewEru999 = checkClearance(currentUser, 'acc_eru_999', true);


  const hasUnread = adminCommsData?.hasUnread === true;

  return (
    <div className="px-3 py-2 md:px-4 md:py-2.5 max-w-[1400px] mx-auto space-y-2.5 relative z-10 animate-in fade-in duration-300">
      
      {/* Compact Header & Badge */}
      <div className="text-center flex flex-col items-center">
        <img src="/upf_badge.png" alt="UPF Logo" className="w-11 h-11 mb-0.5 object-contain drop-shadow-md contrast-200 brightness-75 dark:contrast-100" />
        <h1 className="text-lg font-extrabold text-gray-900 dark:text-white tracking-wide leading-tight">UGANDA POLICE FORCE</h1>
        <h2 className="text-xs font-bold text-slate-600 dark:text-slate-400 uppercase tracking-wide leading-tight">KAMPALA METROPOLITAN POLICE HEADQUARTERS</h2>
        <h3 className="text-[10px] font-bold text-blue-600 dark:text-blue-400 mt-1 uppercase tracking-wider bg-blue-50 dark:bg-blue-900/30 px-2.5 py-0.5 rounded-full border border-blue-200 dark:border-blue-800">
          Centralised Security Data Management System
        </h3>
      </div>

      {/* Compact Welcome Strip */}
      <div className="w-full">
        <h3 className="text-center text-[11px] font-bold text-slate-600 dark:text-slate-300 bg-white dark:bg-slate-900 py-1.5 px-3 rounded-lg border border-slate-200 dark:border-slate-700 shadow-sm">
          Welcome, <span className="text-blue-700 dark:text-blue-400">{currentUser.rank} {currentUser.name}</span>. Select an operational module.
        </h3>   
      </div>

      {/* Compact Command Dispatches & Alerts Banner */}
      <div onClick={onOpenInbox} className={`rounded-xl px-3 py-2 flex items-center cursor-pointer transition-all group relative overflow-hidden ${
        hasUnread 
          ? "bg-blue-50 dark:bg-blue-900/40 border border-blue-400 dark:border-blue-500 shadow-[0_0_15px_rgba(59,130,246,0.3)] animate-pulse ring-1 ring-blue-400" 
          : "bg-white dark:bg-slate-900 shadow-sm border border-slate-200 dark:border-slate-700 hover:shadow-md hover:-translate-y-0.5 hover:border-green-400 dark:hover:border-green-500"
      }`}>
        {hasUnread && (
          <>
            <div className="absolute top-2 right-2 w-2.5 h-2.5 bg-blue-500 rounded-full shadow-[0_0_10px_#3b82f6] animate-ping"></div>
            <div className="absolute top-2 right-2 w-2.5 h-2.5 bg-blue-500 rounded-full border border-white dark:border-slate-900"></div>
          </>
        )}
        <div className={`w-8 h-8 rounded-full flex items-center justify-center mr-2.5 transition-colors shrink-0 ${
          hasUnread 
            ? "bg-blue-100 dark:bg-blue-800 text-blue-600 dark:text-blue-300" 
            : "bg-slate-900 dark:bg-slate-800 text-white group-hover:bg-slate-800 dark:group-hover:bg-slate-700"
        }`}>
          <RadioReceiver size={15} className={hasUnread ? "animate-bounce" : ""} />
        </div>
        <div className="flex-1 min-w-0">
          <h3 className={`text-xs leading-tight ${hasUnread ? "font-black text-blue-900 dark:text-blue-300" : "font-extrabold text-slate-900 dark:text-white"}`}>
            Command Dispatches & Alerts
          </h3>
          <p className="text-[10px] font-medium mt-0.5 truncate transition-colors duration-300">
            {hasUnread ? (
              <span className="text-blue-700 dark:text-blue-400 font-bold">Priority: Unread Correspondences pending your review.</span>
            ) : (
              <span className="text-slate-500 dark:text-slate-400">Secure directives, network alerts, and command communications.</span>
            )}
          </p>
        </div>
      </div>

      {/* Compact Module Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 w-full">
        {canViewCrime && (
          <div onClick={() => setCurrentPage('reports')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-blue-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-blue-300 dark:hover:border-blue-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-blue-50 dark:bg-blue-500/20 text-blue-600 dark:text-blue-400 flex items-center justify-center mr-2.5 group-hover:bg-blue-600 group-hover:text-white dark:group-hover:bg-blue-500 transition-all shrink-0">
              <LayoutDashboard size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Crime Registry</h3>
              <p className="text-[10px] text-slate-500 dark:text-blue-200/70 font-medium mt-0.5 leading-snug truncate">Log and track daily incidents.</p>
            </div>
          </div>
        )}

        {canViewEru999 && (
          <div onClick={() => setCurrentPage('eru_999')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-red-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-red-400 dark:hover:border-red-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-red-50 dark:bg-red-500/20 text-red-600 dark:text-red-400 flex items-center justify-center mr-2.5 group-hover:bg-red-600 group-hover:text-white dark:group-hover:bg-red-500 transition-all shrink-0">
              <Siren size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">999 ERU</h3>
              <p className="text-[10px] text-slate-500 dark:text-red-200/70 font-medium mt-0.5 leading-snug truncate">Emergency calls &amp; patrol response.</p>
            </div>
          </div>
        )}

        {canViewLockup && (
          <div onClick={() => setCurrentPage('lockup-matrix')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-amber-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-amber-400 dark:hover:border-amber-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400 flex items-center justify-center mr-2.5 group-hover:bg-amber-500 group-hover:text-white transition-all shrink-0">
              <Lock size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Daily Lock-up Matrix</h3>
              <p className="text-[10px] text-slate-500 dark:text-amber-200/70 font-medium mt-0.5 leading-snug truncate">Cell census &amp; detention durations.</p>
            </div>
          </div>
        )}
        
        {canViewOps && (
          <div onClick={() => setCurrentPage('statistics')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-indigo-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-indigo-300 dark:hover:border-indigo-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-indigo-50 dark:bg-indigo-500/20 text-indigo-600 dark:text-indigo-400 flex items-center justify-center mr-2.5 group-hover:bg-indigo-600 group-hover:text-white dark:group-hover:bg-indigo-500 transition-all shrink-0">
              <BarChart3 size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">OPS Statistics</h3>
              <p className="text-[10px] text-slate-500 dark:text-indigo-200/70 font-medium mt-0.5 leading-snug truncate">Weekly numerical aggregates.</p>
            </div>
          </div>
        )}

        {canViewStories && (
          <div onClick={() => setCurrentPage('success')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-amber-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-amber-400 dark:hover:border-amber-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400 flex items-center justify-center mr-2.5 group-hover:bg-amber-500 group-hover:text-white transition-all shrink-0">
              <Trophy size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Success Stories</h3>
              <p className="text-[10px] text-slate-500 dark:text-amber-200/70 font-medium mt-0.5 leading-snug truncate">Document tactical milestones.</p>
            </div>
          </div>
        )}

        {canViewEst && (
          <div onClick={() => setCurrentPage('establishments')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-emerald-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-emerald-300 dark:hover:border-emerald-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-emerald-50 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-400 flex items-center justify-center mr-2.5 group-hover:bg-emerald-600 group-hover:text-white dark:group-hover:bg-emerald-500 transition-all shrink-0">
              <Building size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Establishments</h3>
              <p className="text-[10px] text-slate-500 dark:text-emerald-200/70 font-medium mt-0.5 leading-snug truncate">Map divisions, stations, posts.</p>
            </div>
          </div>
        )}

        {canViewExhibits && (
          <div onClick={() => setCurrentPage('exhibits')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-teal-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-teal-400 dark:hover:border-teal-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-teal-50 dark:bg-teal-500/20 text-teal-600 dark:text-teal-400 flex items-center justify-center mr-2.5 group-hover:bg-teal-600 group-hover:text-white dark:group-hover:bg-teal-500 transition-all shrink-0">
              <Truck size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Impounded Exhibits</h3>
              <p className="text-[10px] text-slate-500 dark:text-teal-200/70 font-medium mt-0.5 leading-snug truncate">Fleet &amp; property registry.</p>
            </div>
          </div>
        )}

        {canViewAnalytics && (
          <div onClick={() => setCurrentPage('analytics')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-cyan-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-cyan-400 dark:hover:border-cyan-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-cyan-50 dark:bg-cyan-500/20 text-cyan-600 dark:text-cyan-400 flex items-center justify-center mr-2.5 group-hover:bg-cyan-600 group-hover:text-white dark:group-hover:bg-cyan-500 transition-all shrink-0">
              <PieChart size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Analytics Dashboard</h3>
              <p className="text-[10px] text-slate-500 dark:text-cyan-200/70 font-medium mt-0.5 leading-snug truncate">Graphs, cross-tabs &amp; reports.</p>
            </div>
          </div>
        )}

        {canViewHR && (
          <div onClick={() => setCurrentPage('nominal-roll')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-purple-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-purple-300 dark:hover:border-purple-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-purple-50 dark:bg-purple-500/20 text-purple-600 dark:text-purple-400 flex items-center justify-center mr-2.5 group-hover:bg-purple-600 group-hover:text-white dark:group-hover:bg-purple-500 transition-all shrink-0">
              <Users size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Nominal Roll</h3>
              <p className="text-[10px] text-slate-500 dark:text-purple-200/70 font-medium mt-0.5 leading-snug truncate">Personnel deployment registry.</p>
            </div>
          </div>
        )}

        {checkClearance(currentUser, 'acc_documents', true) && (
          <div onClick={() => setCurrentPage('reports_hub')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-blue-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-blue-400 dark:hover:border-blue-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-blue-50 dark:bg-blue-500/20 text-blue-600 dark:text-blue-400 flex items-center justify-center mr-2.5 group-hover:bg-blue-600 group-hover:text-white dark:group-hover:bg-blue-500 transition-all shrink-0">
              <FileText size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Documents &amp; Reports</h3>
              <p className="text-[10px] text-slate-500 dark:text-blue-200/70 font-medium mt-0.5 leading-snug truncate">Universal file intake hub.</p>
            </div>
          </div>
        )}

        {checkClearance(currentUser, 'acc_ai', true) && (
          <div onClick={() => setCurrentPage('ai_console')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-amber-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-amber-400 dark:hover:border-amber-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400 flex items-center justify-center mr-2.5 group-hover:bg-amber-500 group-hover:text-white transition-all shrink-0">
              <Sparkles size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">AI Command Console</h3>
              <p className="text-[10px] text-slate-500 dark:text-amber-200/70 font-medium mt-0.5 leading-snug truncate">Natural language intelligence queries.</p>
            </div>
          </div>
        )}

        {canViewChargeOffice && (
          <div onClick={() => setCurrentPage('charge_office_handover')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-amber-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-amber-400 dark:hover:border-amber-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400 flex items-center justify-center mr-2.5 group-hover:bg-amber-600 group-hover:text-white transition-all shrink-0">
              <Shield size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Charge Office Handover</h3>
              <p className="text-[10px] text-slate-500 dark:text-amber-200/70 font-medium mt-0.5 leading-snug truncate">SD shift handover &amp; takeover log.</p>
            </div>
          </div>
        )}

        {canAccessInterop(currentUser) && (
          <div onClick={() => setCurrentPage('interop')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-sky-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-sky-400 dark:hover:border-sky-500 dark:hover:bg-slate-800 group">
            <div className="w-8 h-8 rounded-full bg-sky-50 dark:bg-sky-500/20 text-sky-600 dark:text-sky-400 flex items-center justify-center mr-2.5 group-hover:bg-sky-600 group-hover:text-white transition-all shrink-0">
              <Globe size={12} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Interoperability</h3>
              <p className="text-[10px] text-slate-500 dark:text-sky-200/70 font-medium mt-0.5 leading-snug truncate">CRMS, CID, ODPP &amp; ECCMIS routing.</p>
            </div>
          </div>
        )}

{canAccessEvents(currentUser) && (
  <div onClick={() => setCurrentPage('events_management')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-amber-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-amber-400 dark:hover:border-amber-500 dark:hover:bg-slate-800 group">
    <div className="w-8 h-8 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400 flex items-center justify-center mr-2.5 group-hover:bg-amber-600 group-hover:text-white transition-all shrink-0">
      <Shield size={15} />
    </div>
    <div className="min-w-0">
      <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Events Management</h3>
      <p className="text-[10px] text-slate-500 dark:text-amber-200/70 font-medium mt-0.5 leading-snug truncate">Clearance desk &amp; AOR remarks.</p>
    </div>
  </div>
)}

{canAccessCanine(currentUser) && (
  <div onClick={() => setCurrentPage('canine')} className="bg-white dark:bg-slate-900/80 rounded-xl shadow-sm border border-slate-200 dark:border-indigo-900/50 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-indigo-400 dark:hover:border-indigo-500 dark:hover:bg-slate-800 group">
    <div className="w-8 h-8 rounded-full bg-indigo-50 dark:bg-indigo-500/20 text-indigo-600 dark:text-indigo-400 flex items-center justify-center mr-2.5 group-hover:bg-indigo-600 group-hover:text-white transition-all shrink-0">
      <Dog size={15} />
    </div>
    <div className="min-w-0">
      <h3 className="text-xs font-extrabold text-slate-900 dark:text-slate-100 leading-tight truncate">Canine Operations</h3>
      <p className="text-[10px] text-slate-500 dark:text-indigo-200/70 font-medium mt-0.5 leading-snug truncate">K9 book out, book back &amp; outcomes.</p>
    </div>
  </div>
)}

        {canViewApprovals && (
          <div onClick={() => setCurrentPage('approvals')} className="bg-slate-900 dark:bg-slate-950 rounded-xl shadow-sm border border-slate-700 dark:border-slate-800 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-slate-500 dark:hover:border-slate-600 group lg:col-span-2">
            <div className="w-8 h-8 rounded-full bg-slate-800 text-slate-300 flex items-center justify-center mr-2.5 group-hover:bg-slate-700 group-hover:text-white transition-colors shrink-0">
              <UserPlus size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-white leading-tight truncate">Access Approvals</h3>
              <p className="text-[10px] text-slate-400 font-medium mt-0.5 leading-snug truncate">Review system logs and pending signups.</p>
            </div>
          </div>
        )}

        {canViewConsolidated && (
          <div onClick={onViewConsolidated} className="bg-slate-900 dark:bg-slate-950 rounded-xl shadow-sm border border-slate-700 dark:border-slate-800 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-slate-500 dark:hover:border-slate-600 group lg:col-span-2">
            <div className="w-8 h-8 rounded-full bg-slate-800 text-slate-300 flex items-center justify-center mr-2.5 group-hover:bg-slate-700 group-hover:text-white transition-colors shrink-0">
              <Eye size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-white leading-tight truncate">Consolidated Entries</h3>
              <p className="text-[10px] text-slate-400 font-medium mt-0.5 leading-snug truncate">Cross-domain master visualization.</p>
            </div>
          </div>
        )}

        {canExportData && (
          <div onClick={() => onMasterExport('all', 'all')} className="bg-blue-900 dark:bg-blue-950 rounded-xl shadow-sm border border-blue-800 dark:border-blue-900 p-2.5 flex items-center cursor-pointer transition-all hover:shadow-md hover:-translate-y-0.5 hover:border-blue-400 dark:hover:border-blue-700 group lg:col-span-4">
            <div className="w-8 h-8 rounded-full bg-blue-800 dark:bg-blue-900 text-blue-200 flex items-center justify-center mr-2.5 group-hover:bg-blue-700 group-hover:text-white transition-colors shrink-0">
              <Download size={15} />
            </div>
            <div className="min-w-0">
              <h3 className="text-xs font-extrabold text-white leading-tight truncate">Download Master Database</h3>
              <p className="text-[10px] text-blue-200 dark:text-blue-300/70 font-medium mt-0.5 leading-snug truncate">Export full encrypted .xlsx ledger.</p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

const RANK_SENIORITY = {
  "IGP": 1,
  "DIGP": 2,
  "AIGP": 3,
  "SCP": 4,
  "CP": 5,
  "ACP": 6,
  "SSP": 7,
  "SP": 8,
  "SASP": 9,
  "ASP": 10,
  "IP": 11,
  "AIP": 12,
  "HCM": 13,
  "HC": 14,
  "S/SGT": 15,
  "SSGT": 15,
  "SGT": 16,
  "CPL": 17,
  "L/CPL": 18,
  "LCPL": 18,
  "PC": 19,
  "PPC": 20, 
  "SPC": 21
};

const getRankWeight = (rankStr) => {
  if (!rankStr) return 99;
  let cleanRank = rankStr.trim().toUpperCase();
  if (cleanRank.startsWith('D/')) cleanRank = cleanRank.substring(2);
  return RANK_SENIORITY[cleanRank] !== undefined ? RANK_SENIORITY[cleanRank] : 50;
};

const parseEducationLevel = (rawVal) => {
  if (!rawVal) return "UNEDUCATED / NOT SPECIFIED";
  const str = rawVal.toString().trim().toUpperCase();
  
  if (!str || str === 'NONE' || str === 'N/A' || str === 'NIL' || str === 'NO' || str === 'UNEDUCATED') {
    return "UNEDUCATED";
  }

  if (
    str.includes("BACHELOR") || str.includes("DEGREE") || str.includes("B.A") || 
    str.includes("B.SC") || str.includes("BSC") || str.includes("BED") || 
    str.includes("LLB") || str.includes("BIT") || str.includes("BBA")
  ) {
    let course = str
      .replace(/BACHELOR['’]?S?(\s+OF|\s+IN)?/g, '')
      .replace(/DEGREE(\s+IN)?/g, '')
      .replace(/B\.?SC\.?/g, 'SCIENCE')
      .replace(/B\.?A\.?/g, 'ARTS')
      .replace(/B\.?COM\.?/g, 'COMMERCE')
      .replace(/B\.?I\.?T\.?/g, 'INFORMATION TECHNOLOGY')
      .replace(/B\.?B\.?A\.?/g, 'BUSINESS ADMINISTRATION')
      .replace(/L\.?L\.?B\.?/g, 'LAW')
      .trim();

    return course && course !== 'SCIENCE' && course !== 'ARTS'
      ? `BACHELORS - ${course}`
      : `BACHELORS (${str})`;
  }

  if (str.includes("DIPLOMA") || str.includes("DIP.")) {
    let course = str
      .replace(/DIPLOMA(\s+IN)?/g, '')
      .replace(/DIP\.?/g, '')
      .trim();

    return course ? `DIPLOMA - ${course}` : `DIPLOMA (${str})`;
  }

  if (str.includes("CERTIFICATE") || str.includes("CERT.")) {
    let course = str
      .replace(/CERTIFICATE(\s+IN)?/g, '')
      .replace(/CERT\.?/g, '')
      .trim();

    return course ? `CERTIFICATE - ${course}` : `CERTIFICATE (${str})`;
  }

  if (str.includes("UBTEB") || str.includes("VOCATIONAL") || str.includes("TECHNICAL")) return "UBTEB / TECHNICAL";
  if (str.includes("UACE") || str.includes("A LEVEL") || str.includes("A-LEVEL") || str.includes("S.6") || str.includes("S6") || str.includes("SENIOR 6")) return "UACE (A-LEVEL)";
  if (str.includes("UCE") || str.includes("O LEVEL") || str.includes("O-LEVEL") || str.includes("S.4") || str.includes("S4") || str.includes("SENIOR 4")) return "UCE (O-LEVEL)";
  
  if (str.includes("S.3") || str.includes("S3") || str.includes("SENIOR 3")) return "S.3";
  if (str.includes("S.2") || str.includes("S2") || str.includes("SENIOR 2")) return "S.2";
  if (str.includes("S.1") || str.includes("S1") || str.includes("SENIOR 1")) return "S.1";

  if (str.includes("P.7") || str.includes("P7") || str.includes("PLE") || str.includes("PRIMARY 7")) return "P.7 (PLE)";
  if (str.includes("P.6") || str.includes("P6") || str.includes("PRIMARY 6")) return "P.6";
  if (str.includes("P.5") || str.includes("P5") || str.includes("PRIMARY 5")) return "P.5";
  if (str.includes("P.4") || str.includes("P4") || str.includes("PRIMARY 4")) return "P.4";
  if (str.includes("P.3") || str.includes("P3") || str.includes("PRIMARY 3")) return "P.3";
  if (str.includes("P.2") || str.includes("P2") || str.includes("PRIMARY 2")) return "P.2";
  if (str.includes("P.1") || str.includes("P1") || str.includes("PRIMARY 1")) return "P.1";

  return str;
};

const AdminProfile = ({ currentUser, setCurrentUser, setCurrentPage, onLogout }) => {
  const [isEditing, setIsEditing] = useState(false);
  const [isRequestMode, setIsRequestMode] = useState(false);
  const [notification, setNotification] = useState(null);
  const [viewingImage, setViewingImage] = useState(null);
  
  const [passwordData, setPasswordData] = useState({ old_password: '', new_password: '' });
  
  const handlePasswordChange = async (e) => {
    e.preventDefault();
    setNotification("⏳ Updating security key...");
    try {
      const response = await authFetch(`/api/v1/users/change-password`, {
        method: "PUT", 
        headers: { "Content-Type": "application/json" }, 
        body: JSON.stringify(passwordData)
      });
      
      const data = await response.json().catch(() => ({}));
      
      if (!response.ok) {
        // 🟢 FIX: Handle FastAPI's Array of Objects (422 Validation Errors)
        let errorMsg = "Failed to update password.";
        if (Array.isArray(data.detail)) {
            errorMsg = data.detail.map(err => `${err.msg}`).join(', ');
        } else if (data.detail) {
            errorMsg = typeof data.detail === 'object' ? JSON.stringify(data.detail) : data.detail;
        }
        throw new Error(errorMsg);
      }
      
      setNotification(`✅ ${data.message || 'Password successfully updated'}`);
      setPasswordData({ old_password: '', new_password: '' });
    } catch (err) { 
      setNotification(`❌ Error: ${err.message}`); 
    }
  };

  const canAutoApprove = ['SUPER_ADMIN', 'ADMIN'].includes(currentUser?.role);
  const OFFICER_RANKS = ['AIP', 'IP', 'ASP', 'SP', 'SASP', 'SSP', 'ACP', 'CP', 'SCP', 'AIGP', 'DIGP', 'IGP'];

  const [formData, setFormData] = useState({
    fnum: currentUser?.fnum || '', name: currentUser?.name || '', rank: currentUser?.rank || '',
    sex: currentUser?.sex || 'MALE',
    region: currentUser?.region || '', station: currentUser?.station || '', email: currentUser?.email || '',
    phone: currentUser?.phone || '', profile_photo_path: currentUser?.profile_photo_path || ''
  });

  const isOfficerRank = OFFICER_RANKS.includes(formData.rank?.toUpperCase().trim());
  const wasNCO = !OFFICER_RANKS.includes(currentUser?.rank?.toUpperCase().trim());
  const canEditFnum = canAutoApprove || (isOfficerRank && wasNCO);

  const handleInputChange = (e) => setFormData({ ...formData, [e.target.name]: e.target.value });

  const handlePhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification("⏳ Uploading and saving new profile photo...");
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("fnum", currentUser.fnum);
      uploadData.append("category", "user_profile");

      try {
        const response = await authFetch('/api/v1/users/upload-profile', { 
          method: "POST", 
          body: uploadData 
        });
        
        if (!response.ok) {
          const errData = await response.json().catch(() => ({}));
          throw new Error(errData.detail || "Upload failed on server.");
        }

        const data = await response.json();
        const s3Url = data.full_s3_url || data.cloud_storage_path;

        const securePayload = { ...formData, profile_photo_path: s3Url };
        const updateRes = await authFetch('/api/v1/users/profile/update', {
          method: "PUT", 
          headers: { "Content-Type": "application/json" }, 
          body: JSON.stringify(securePayload)
        });

        if (!updateRes.ok) {
          const errData = await updateRes.json().catch(() => ({}));
          throw new Error(errData.detail || "Failed to link photo to profile in database.");
        }

        setFormData(prev => ({ ...prev, profile_photo_path: s3Url }));
        setCurrentUser(prev => ({ ...prev, profile_photo_path: s3Url }));
        setNotification("✅ Photo uploaded and permanently saved successfully!");
        setTimeout(() => setNotification(null), 4000);
      } catch (error) { 
        setNotification(`❌ Error: ${error.message}`); 
      }
    }
  };

  const handleRequestSubmit = async (e) => {
    if (e) e.preventDefault();
    setNotification("⏳ Sending official request to Command...");
    try {
      const response = await authFetch('/api/v1/requests', {
        method: "POST", 
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fnum: currentUser.fnum, requested_fnum: formData.fnum !== currentUser.fnum ? formData.fnum : null,
          requested_name: formData.name !== currentUser.name ? formData.name : null, requested_rank: formData.rank !== currentUser.rank ? formData.rank : null,
          requested_sex: formData.sex !== currentUser.sex ? formData.sex : null,
          requested_region: formData.region !== currentUser.region ? formData.region : null, requested_station: formData.station !== currentUser.station ? formData.station : null,
        })
      });

      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || "Failed to send request.");
      }
      
      setNotification("✅ Request successfully logged for Command review.");
      setIsRequestMode(false);
      setFormData({ ...formData, fnum: currentUser.fnum, name: currentUser.name, rank: currentUser.rank, region: currentUser.region, station: currentUser.station, sex: currentUser.sex });
      setTimeout(() => setNotification(null), 5000);
    } catch (err) { 
      setNotification(`❌ Error: ${err.message}`); 
    }
  };

  const handleSubmit = async (e) => {
    if (e) e.preventDefault();
    setNotification("⏳ Verifying profile data with HR Nominal Roll...");
    try {
      const response = await authFetch(`/api/v1/users/profile/update`, {
        method: "PUT", 
        headers: { "Content-Type": "application/json" }, 
        body: JSON.stringify(formData)
      });
      const data = await response.json();

      if (!response.ok) throw new Error(data.detail || "Failed to update database.");
      if (data.new_token) setAuthSession(data.new_token, formData.fnum);

      setCurrentUser({ ...currentUser, ...formData });
      setNotification("✅ Profile verified and successfully updated!");
      setIsEditing(false); 
      setIsRequestMode(false);
      setTimeout(() => setNotification(null), 4000);
    } catch (err) { 
      setNotification(`❌ ${err.message}`); 
    }
  };

  const handleContactSubmit = async (e) => {
    if (e) e.preventDefault();
    setNotification("⏳ Saving contact details...");
    try {
      const securePayload = { ...currentUser, email: formData.email, phone: formData.phone, profile_photo_path: formData.profile_photo_path };

      const response = await authFetch(`/api/v1/users/profile/update`, {
        method: "PUT", 
        headers: { "Content-Type": "application/json" }, 
        body: JSON.stringify(securePayload)
      });

      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Failed to update database.");

      setCurrentUser({ ...currentUser, email: formData.email, phone: formData.phone, profile_photo_path: formData.profile_photo_path });
      setNotification("✅ Contact info and photo successfully updated!");
      setTimeout(() => setNotification(null), 4000);
    } catch (err) { 
      setNotification(`❌ ${err.message}`); 
    }
  };

  const handleProfileSave = (e) => {
    e.preventDefault();
    if (canAutoApprove || formData.fnum !== currentUser.fnum) handleSubmit(e);
    else handleRequestSubmit(e);
  };

  const handlePermanentAccountDeletion = async () => {
    if (!window.confirm(`⚠️ CRITICAL WARNING: You are about to permanently delete your account (${currentUser.fnum}) from the database. This action CANNOT be undone. Proceed?`)) {
      return;
    }
    try {
      const res = await authFetch(`/api/v1/users/${encodeURIComponent(currentUser.fnum)}/permanent-delete`, {
        method: 'DELETE'
      });
      if (!res.ok) throw new Error(await res.text());
      alert("Account successfully deleted.");
      if (onLogout) onLogout();
    } catch (err) {
      alert(`Deletion Failed: ${err.message}`);
    }
  };

  return (
    <div className="p-6 max-w-4xl mx-auto space-y-6 mt-10 relative z-10 animate-in fade-in duration-300">
      <button onClick={() => setCurrentPage && setCurrentPage('home')} className="flex items-center text-xs font-bold text-slate-500 hover:text-blue-700 transition-colors bg-white hover:bg-blue-50 px-4 py-2 rounded-lg shadow-xs border border-slate-200 w-fit cursor-pointer">
        <Home size={16} className="mr-2" /> Return to Master Dashboard
      </button>

      <div className="bg-white rounded-xl shadow-lg border border-slate-200 overflow-hidden">
        <div className="bg-slate-900 px-6 py-8 border-b border-slate-800 flex justify-between items-center relative">
          <div className="flex items-center z-10">
            <div className="relative group">
              {formData.profile_photo_path ? (
                <img src={formData.profile_photo_path} alt="" className={`w-24 h-24 rounded-full object-cover shadow-2xl border-4 border-slate-700 bg-white transition-transform ${isEditing ? 'opacity-80' : 'cursor-pointer hover:scale-105'}`} onClick={() => !isEditing && setViewingImage(formData.profile_photo_path)} onError={(e) => { e.target.style.display='none'; }} />
              ) : (
                <div className="w-24 h-24 bg-blue-600 rounded-full flex items-center justify-center text-white font-extrabold text-4xl shadow-2xl border-4 border-slate-700">{currentUser?.name?.charAt(0) || 'A'}</div>
              )}
              {isEditing && (
                <label className="absolute bottom-0 right-0 bg-blue-600 hover:bg-blue-500 text-white p-2 rounded-full cursor-pointer shadow-lg border-2 border-slate-800 transition-colors transform hover:scale-110">
                  <Camera size={16} /> <input type="file" accept="image/*" className="hidden" onChange={handlePhotoUpload} />
                </label>
              )}
            </div>
            <div className="ml-6 text-white">
              <h2 className="text-2xl font-extrabold tracking-tight">{currentUser?.name}</h2>
              <p className="text-blue-300 font-medium tracking-wide mt-1 uppercase text-xs">{currentUser?.rank} • {currentUser?.station} • {currentUser?.region}</p>
            </div>
          </div>
          <button onClick={() => { setIsEditing(!isEditing); setIsRequestMode(false); }} className={`z-10 flex items-center px-4 py-2 rounded-lg text-xs font-bold transition-colors shadow-xs cursor-pointer ${isEditing ? 'bg-slate-700 text-white border border-slate-600' : 'bg-blue-600 text-white hover:bg-blue-500'}`}>
            {isEditing ? <><X size={16} className="mr-2"/> Cancel Edit</> : <><Edit size={16} className="mr-2"/> Update Profile</>}
          </button>
        </div>

        <div className="p-8">
          {notification && (
            <div className={`p-4 rounded-lg mb-6 font-medium text-xs flex items-center shadow-xs ${notification.includes('Error') || notification.includes('❌') ? 'bg-red-50 text-red-700 border border-red-200' : notification.includes('⏳') ? 'bg-amber-50 text-amber-800 border border-amber-200' : 'bg-emerald-50 text-emerald-700 border border-emerald-200'}`}>
               {notification}
            </div>
          )}

          {isEditing ? (
            <div className="space-y-6">
              <div className={`p-6 rounded-xl border transition-colors duration-300 ${canAutoApprove ? 'bg-blue-50 border-blue-200' : isRequestMode ? 'bg-amber-50 border-amber-300' : 'bg-slate-100 border-slate-200'}`}>
                <div className="flex justify-between items-center mb-4 border-b pb-2 border-slate-200/50">
                  <div className={`flex items-center text-xs font-extrabold uppercase tracking-wider ${canAutoApprove ? 'text-blue-700' : isRequestMode ? 'text-amber-700' : 'text-slate-500'}`}>
                    {canAutoApprove ? <Unlock size={14} className="mr-2" /> : isRequestMode ? <Edit size={14} className="mr-2" /> : <Lock size={14} className="mr-2" />} 
                    Official Deployment Records {canAutoApprove ? "(Admin Override Active)" : isRequestMode ? "(Drafting Request)" : "(Restricted)"}
                  </div>
                  {!canAutoApprove && !isRequestMode && (
                    <button type="button" onClick={() => setIsRequestMode(true)} className="text-xs bg-slate-800 hover:bg-slate-700 text-white px-3 py-1.5 rounded font-bold transition flex items-center shadow-xs cursor-pointer"><Shield size={12} className="mr-1"/> Request Modification</button>
                  )}
                  {!canAutoApprove && isRequestMode && (
                    <button type="button" onClick={handleProfileSave} className="text-xs bg-amber-600 hover:bg-amber-500 text-white px-3 py-1.5 rounded font-bold transition flex items-center shadow-xs cursor-pointer"><Send size={12} className="mr-1"/> Send Official Request</button>
                  )}
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">Full Name</label>
                    <input type="text" name="name" value={formData.name} onChange={handleInputChange} disabled={!canAutoApprove && !isRequestMode} className={`w-full p-2.5 rounded-lg text-xs font-bold border ${canAutoApprove || isRequestMode ? 'bg-white border-blue-300 text-slate-900 focus:ring-2 focus:ring-blue-500' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`} />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">
                      Sex / Gender {!canAutoApprove && "(Requires Request & Clearance)"}
                    </label>
                    <select 
                      name="sex" 
                      value={formData.sex} 
                      onChange={handleInputChange} 
                      disabled={!canAutoApprove && !isRequestMode} 
                      className={`w-full p-2.5 rounded-lg text-xs font-bold border ${canAutoApprove || isRequestMode ? 'bg-white border-blue-300 text-slate-900 focus:ring-2 focus:ring-blue-500' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`}
                    >
                      <option value="MALE">MALE</option>
                      <option value="FEMALE">FEMALE</option>
                    </select>
                  </div>
                  <div className="flex gap-4 col-span-2">
                    <div className="w-1/2">
                      <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">Force / File Number</label>
                      <input type="text" name="fnum" value={formData.fnum} onChange={(e) => setFormData({...formData, fnum: e.target.value.toUpperCase()})} disabled={!canEditFnum} className={`w-full p-2.5 border rounded-lg text-xs font-bold transition-all ${canEditFnum ? 'bg-amber-50 border-amber-400 text-slate-900 focus:ring-2 focus:ring-amber-500 shadow-inner' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`} />
                      {canEditFnum && <p className="text-[9px] text-blue-600 mt-1 font-bold animate-pulse">Unlocked for Promotion Verification</p>}
                    </div>
                    <div className="w-1/2">
                      <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">Rank</label>
                      <input type="text" name="rank" value={formData.rank} onChange={(e) => setFormData({...formData, rank: e.target.value.toUpperCase()})} disabled={!canAutoApprove && !isRequestMode && !wasNCO} className={`w-full p-2.5 rounded-lg text-xs font-bold border ${(canAutoApprove || isRequestMode || wasNCO) ? 'bg-white border-blue-300 text-slate-900 focus:ring-2 focus:ring-blue-500' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`} />
                    </div>
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">Command Region</label>
                    <input type="text" name="region" value={formData.region} onChange={handleInputChange} disabled={!canAutoApprove && !isRequestMode} className={`w-full p-2.5 rounded-lg text-xs font-bold border ${canAutoApprove || isRequestMode ? 'bg-white border-blue-300 text-slate-900 focus:ring-2 focus:ring-blue-500' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`} />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-1">Assigned Station</label>
                    <input type="text" name="station" value={formData.station} onChange={handleInputChange} disabled={!canAutoApprove && !isRequestMode} className={`w-full p-2.5 rounded-lg text-xs font-bold border ${canAutoApprove || isRequestMode ? 'bg-white border-blue-300 text-slate-900 focus:ring-2 focus:ring-blue-500' : 'bg-slate-200 border-slate-300 text-slate-600 cursor-not-allowed'}`} />
                  </div>
                </div>
              </div>

              <form onSubmit={handleContactSubmit} className="bg-white p-6 rounded-xl border border-slate-200 shadow-xs space-y-4">
                <div className="flex items-center text-xs font-extrabold text-slate-700 uppercase tracking-wider mb-4 border-b border-slate-100 pb-2">
                  <Edit size={14} className="mr-2" /> Editable Contact Data
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">Official Email</label>
                    <input type="email" name="email" value={formData.email} onChange={handleInputChange} className="w-full p-2.5 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 text-xs font-medium text-slate-900" />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">Contact Number</label>
                    <input type="tel" name="phone" value={formData.phone} onChange={handleInputChange} className="w-full p-2.5 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 text-xs font-medium text-slate-900" />
                  </div>
                </div>
                <div className="flex justify-end pt-4 mt-2 border-t border-slate-100">
                  <button type="submit" className="bg-blue-700 hover:bg-blue-800 text-white font-bold py-2 px-6 rounded-lg shadow-xs transition-colors flex items-center text-xs cursor-pointer">💾 Save Profile Changes</button>
                </div>
              </form>

              <form onSubmit={handlePasswordChange} className="bg-white p-6 rounded-xl border border-slate-200 shadow-xs space-y-4">
                <div className="flex items-center text-xs font-extrabold text-slate-700 uppercase tracking-wider mb-4 border-b border-slate-100 pb-2">
                  <Lock size={14} className="mr-2 text-red-500" /> Security: Change Password
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">Current Password</label>
                    <input type="password" required value={passwordData.old_password} onChange={(e) => setPasswordData({...passwordData, old_password: e.target.value})} className="w-full p-2.5 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 text-xs" />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">New Password (Min 8 Chars, Upper, Lower, Number, Symbol)</label>
                    <input type="password" required value={passwordData.new_password} onChange={(e) => setPasswordData({...passwordData, new_password: e.target.value})} placeholder="8+ chars with A-Z, a-z, 0-9, symbol" className="w-full p-2.5 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 text-xs" />
                  </div>
                </div>
                <div className="flex justify-end pt-4 mt-2 border-t border-slate-100">
                  <button type="submit" className="bg-red-600 hover:bg-red-700 text-white font-bold py-2 px-6 rounded-lg shadow-xs transition-colors text-xs cursor-pointer">Update Security Key</button>
                </div>
              </form>

              {currentUser?.role === 'SUPER_ADMIN' && (
                <div className="bg-red-50 p-6 rounded-xl border border-red-200 shadow-xs space-y-3">
                  <h4 className="text-xs font-bold text-red-800 uppercase tracking-wider border-b border-red-200 pb-2 flex items-center">
                    <AlertTriangle size={14} className="mr-2 text-red-600" /> Danger Zone: Permanent Account Purge
                  </h4>
                  <p className="text-xs text-red-700">Permanently erase this account and all associated access credentials from the central database.</p>
                  <button type="button" onClick={handlePermanentAccountDeletion} className="bg-red-700 hover:bg-red-800 text-white font-bold py-2 px-4 rounded-lg text-xs transition cursor-pointer shadow-xs">
                    Purge Account Permanently
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-6">
              <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider border-b pb-2 flex items-center">
                <Shield size={14} className="mr-2 text-slate-400" /> Comprehensive Officer Profile
              </h4>
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-6 bg-slate-50 p-6 rounded-xl border border-slate-200 shadow-inner">
                <div>
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Force/File Number</label>
                  <div className="text-xs font-extrabold text-slate-900">{currentUser?.fnum}</div>
                </div>
                <div>
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">IPPS Number</label>
                  <div className="text-xs font-bold text-slate-800">{currentUser?.ipps || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Sex</label>
                  <div className="text-xs font-bold text-slate-800">{currentUser?.sex || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">System Role</label>
                  <div className={`text-xs font-extrabold ${canAutoApprove ? 'text-emerald-600' : 'text-blue-600'}`}>{currentUser?.role || 'USER'}</div>
                </div>
                <div className="col-span-2">
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Official Title / Position</label>
                  <div className="text-xs font-bold text-slate-800">{currentUser?.position || 'N/A'}</div>
                </div>
                <div className="col-span-2">
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Command Chain (Region / Station)</label>
                  <div className="text-xs font-bold text-slate-800">{currentUser?.region || 'N/A'} / {currentUser?.station || 'N/A'}</div>
                </div>
                <div className="col-span-2">
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Official Email</label>
                  <div className="text-xs font-bold text-slate-800 truncate">{currentUser?.email || 'N/A'}</div>
                </div>
                <div className="col-span-2">
                  <label className="text-xs font-bold text-slate-400 uppercase mb-1 block">Contact Number</label>
                  <div className="text-xs font-bold text-slate-800">{currentUser?.phone || 'N/A'}</div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {viewingImage && (
        <div className="fixed inset-0 bg-black/90 z-[300] flex justify-center items-center p-4 animate-in fade-in" onClick={() => setViewingImage(null)}>
          <button className="absolute top-6 right-6 text-white hover:text-red-500 transition-colors bg-white/10 p-2 rounded-full shadow-lg cursor-pointer">
            <X size={24}/>
          </button>
          <img 
            src={viewingImage} 
            alt="Full Profile" 
            className="max-w-full max-h-[90vh] object-contain rounded-xl shadow-2xl border-2 border-slate-700" 
            onClick={(e) => e.stopPropagation()} 
          />
        </div>
      )}
    </div>
  );
};



const GrandTotalBreakdownModal = ({ isOpen, onClose, allSubmissions, grandTotals }) => {
  if (!isOpen) return null;

  const breakdownTree = {};
  
  (Array.isArray(allSubmissions) ? allSubmissions : []).forEach(entry => {
    if (entry.is_hq_grand_total || (entry.station || '').includes('HEADQUARTERS GENERAL TOTAL')) return;
    
    const region = (entry.region || 'UNKNOWN REGION').trim().toUpperCase();
    const station = (entry.station || 'UNKNOWN STATION').trim().toUpperCase();
    const val = Number(entry.total_value || entry.count || entry.amount || entry.daily_lock_up) || 0;

    if (!breakdownTree[region]) {
      breakdownTree[region] = { total: 0, stations: {} };
    }
    if (!breakdownTree[region].stations[station]) {
      breakdownTree[region].stations[station] = 0;
    }
    
    breakdownTree[region].stations[station] += val;
    breakdownTree[region].total += val;
  });

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[200] flex items-center justify-center p-4">
      <div className="bg-white rounded-2xl shadow-2xl max-w-2xl w-full overflow-hidden border border-slate-300 animate-in zoom-in-95 flex flex-col max-h-[85vh]">
        <div className="bg-slate-900 text-white px-6 py-4 flex justify-between items-center shrink-0">
          <div>
            <h3 className="font-extrabold uppercase text-sm tracking-wider flex items-center">
              <BarChart3 className="mr-2 text-blue-400" size={18} /> Grand Total Jurisdiction Breakdown
            </h3>
            <p className="text-[11px] text-slate-400 mt-0.5">Hierarchical aggregation of regional and station entries.</p>
          </div>
          <button onClick={onClose} className="hover:bg-slate-800 p-1.5 rounded transition cursor-pointer"><X size={18}/></button>
        </div>

        <div className="bg-blue-50 border-b border-blue-100 p-4 px-6 flex justify-between items-center shrink-0">
          <div>
            <span className="text-xs font-bold text-blue-600 uppercase tracking-wider">Active Master Lockup</span>
            <h2 className="text-2xl font-black text-slate-900">{grandTotals.displayTotal.toLocaleString()}</h2>
          </div>
          <div className="text-right">
            <span className="text-xs font-bold text-slate-500 uppercase tracking-wider">Stations Sum</span>
            <div className="text-lg font-extrabold text-slate-800">{grandTotals.stationSum.toLocaleString()}</div>
          </div>
        </div>

        <div className="p-6 overflow-y-auto space-y-6 flex-1 custom-scrollbar bg-slate-50">
          {Object.keys(breakdownTree).length === 0 ? (
            <p className="text-center text-xs text-slate-500 py-8">No station submissions found to aggregate.</p>
          ) : (
            Object.entries(breakdownTree).map(([regionName, regionData]) => (
              <div key={regionName} className="bg-white rounded-xl border border-slate-200 overflow-hidden shadow-xs">
                <div className="bg-slate-100 px-4 py-2.5 border-b border-slate-200 flex justify-between items-center">
                  <span className="text-xs font-black text-slate-900 tracking-wider uppercase">{regionName}</span>
                  <span className="text-xs font-extrabold text-blue-700 bg-blue-50 px-2.5 py-0.5 rounded-full border border-blue-200">
                    {regionData.total.toLocaleString()} Total
                  </span>
                </div>
                <div className="divide-y divide-slate-100">
                  {Object.entries(regionData.stations).map(([stationName, stationVal]) => (
                    <div key={stationName} className="px-6 py-2.5 flex justify-between items-center text-xs hover:bg-slate-50 transition-colors">
                      <span className="font-semibold text-slate-700 uppercase">{stationName}</span>
                      <span className="font-bold text-slate-900">{stationVal.toLocaleString()}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>

        <div className="bg-white p-4 border-t border-slate-200 flex justify-end shrink-0">
          <button onClick={onClose} className="px-5 py-2 bg-slate-900 hover:bg-slate-800 text-white rounded-xl font-bold text-xs uppercase tracking-wider shadow cursor-pointer">
            Close Breakdown
          </button>
        </div>
      </div>
    </div>
  );
};

const WorkspaceSecurityCurtain = ({ currentUser, onSessionContinued }) => {
  const [isWorkspaceIdle, setIsWorkspaceIdle] = useState(false);
  const [isReadingMode, setIsReadingMode] = useState(false);
  const [isExpanded, setIsExpanded] = useState(false);
  
  const [showIdleWarning, setShowIdleWarning] = useState(false);
  const [idleCountdown, setIdleCountdown] = useState(60);
  const [isTimedOut, setIsTimedOut] = useState(false);

  const activityRef = useRef(Date.now());

  useEffect(() => {
    const handleActivity = () => {
      if (showIdleWarning || isTimedOut) return;

      activityRef.current = Date.now();
      if (isWorkspaceIdle) {
        setIsWorkspaceIdle(false);
      }
    };

    const events = ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll', 'click'];
    events.forEach(event => window.addEventListener(event, handleActivity, { capture: true, passive: true }));

    return () => {
      events.forEach(event => window.removeEventListener(event, handleActivity, { capture: true, passive: true }));
    };
  }, [showIdleWarning, isTimedOut, isWorkspaceIdle]);
 

  useEffect(() => {
    if (isReadingMode || isTimedOut) return;

    const checkInterval = setInterval(() => {
      const idleTimeMs = Date.now() - activityRef.current;

      if (idleTimeMs >= 1740000 && !showIdleWarning) {
        setShowIdleWarning(true);
        setIsWorkspaceIdle(true);
      }
      else if (idleTimeMs >= 60000 && idleTimeMs < 1740000 && !showIdleWarning && !isWorkspaceIdle) {
        setIsWorkspaceIdle(true);
      }
      else if (idleTimeMs < 60000 && isWorkspaceIdle && !showIdleWarning) {
        setIsWorkspaceIdle(false);
      }
    }, 1000);

    return () => clearInterval(checkInterval);
  }, [isReadingMode, isTimedOut, showIdleWarning, isWorkspaceIdle]);

  useEffect(() => {
    if (isTimedOut || !showIdleWarning) return;

    const countdownInterval = setInterval(() => {
      setIdleCountdown((prev) => {
        if (prev <= 1) {
          clearInterval(countdownInterval);
          setShowIdleWarning(false);
          setIsTimedOut(true); 
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(countdownInterval);
  }, [showIdleWarning, isTimedOut]);

  useEffect(() => {
    const onExternalExpire = (e) => {
      if (e?.detail?.reason === 'REVOKED') return;
      setShowIdleWarning(false);
      setIsWorkspaceIdle(true);
      setIsTimedOut(true);
    };
    window.addEventListener('industrial-auth-expired', onExternalExpire);
    window.addEventListener('auth-expired', onExternalExpire);
    return () => {
      window.removeEventListener('industrial-auth-expired', onExternalExpire);
      window.removeEventListener('auth-expired', onExternalExpire);
    };
  }, []);

  const handleForceLogout = async () => {
    try {
      await authFetch('/api/v1/auth/log-timeout', { method: 'POST' });
    } catch (e) {}

    clearAuthSession();
    window.location.replace('/');
  };



  if (!isWorkspaceIdle && !showIdleWarning && !isTimedOut) {
    return (
      <div className="fixed bottom-6 right-6 z-[99990]">
        <div
          onMouseEnter={() => setIsExpanded(true)}
          onMouseLeave={() => setIsExpanded(false)}
          onClick={() => {
            setIsReadingMode(!isReadingMode);
            setIsWorkspaceIdle(false);
          }}
          className={`flex items-center transition-all duration-300 ease-in-out cursor-pointer shadow-2xl rounded-full border ${
            isExpanded ? 'px-4 py-2' : 'p-2'
          } ${
            isReadingMode 
              ? 'bg-amber-500 text-slate-950 border-amber-300 shadow-[0_0_15px_rgba(245,158,11,0.5)]' 
              : 'bg-slate-900/90 text-slate-200 border-slate-700 hover:bg-slate-800'
          }`}
        >
          <span className={`relative flex h-3 w-3 ${isExpanded ? 'mr-2.5' : ''}`}>
            <span className={`absolute inline-flex h-full w-full rounded-full opacity-75 ${isReadingMode ? 'bg-slate-950 animate-ping' : 'bg-green-400 animate-ping'}`}></span>
            <span className={`relative inline-flex rounded-full h-3 w-3 ${isReadingMode ? 'bg-slate-950' : 'bg-green-500'}`}></span>
          </span>
          {isExpanded && (
            <span className="font-bold text-xs uppercase tracking-wider whitespace-nowrap">
              {isReadingMode ? 'Click to stop curtain' : '🛡️ Standard Idle Guard'}
            </span>
          )}
        </div>
      </div>
    );
  }

  const orbitText = "KAMPALA METROPOLITAN POLICE • INFORMATION SYSTEM • ".split('');

  return (
    <div 
      className="fixed inset-0 flex flex-col items-center justify-center overflow-hidden"
      style={{
        position: 'fixed',
        top: 0, left: 0, right: 0, bottom: 0,
        zIndex: 2147483646,
        pointerEvents: 'auto',
        isolation: 'isolate'
      }}
    >
      <style>{`
        @keyframes spin-orbit-y {
          0% { transform: rotateY(0deg); }
          100% { transform: rotateY(360deg); }
        }
        @keyframes continuous-globe-spin {
          0% { background-position-x: 0px; }
          100% { background-position-x: -800px; }
        }
      `}</style>

      <div className="absolute inset-0 bg-slate-950/90 backdrop-blur-md flex flex-col items-center justify-center pointer-events-none">
        <div className="absolute inset-0 opacity-20 pointer-events-none flex flex-col justify-between z-0">
          <div className="h-1/3 w-full bg-black"></div>
          <div className="h-1/3 w-full bg-[#FCD116]"></div>
          <div className="h-1/3 w-full bg-[#D91B23]"></div>
        </div>

        <div 
          className="relative z-10 flex items-center justify-center w-72 h-72 rounded-full overflow-visible pointer-events-none"
          style={{ perspective: '1200px', transformStyle: 'preserve-3d' }}
        >
          <div 
            className="w-56 h-56 rounded-full shadow-[inset_-25px_-20px_45px_rgba(0,0,0,0.95),0_0_50px_rgba(0,0,0,0.85)] border-2 border-slate-700/60 overflow-hidden flex items-center justify-center bg-slate-900"
            style={{ 
              backgroundImage: `url('/upf_kmp_map.png')`,
              backgroundSize: '200px 100%',
              backgroundRepeat: 'repeat-x',
              animation: 'continuous-globe-spin 28s linear infinite'
            }}
          />
          
          <div 
            className="absolute inset-0 flex items-center justify-center pointer-events-none"
            style={{ 
              transformStyle: 'preserve-3d', 
              animation: 'spin-orbit-y 20s linear infinite' 
            }}
          >
            {orbitText.map((char, i, arr) => (
              <span 
                key={i} 
                className="absolute text-sky-400 font-extrabold text-[11px] uppercase tracking-widest drop-shadow-[0_0_6px_rgba(56,189,248,0.9)]"
                style={{ 
                  transform: `rotateY(${i * (360 / arr.length)}deg) translateZ(160px)` 
                }}
              >
                {char === ' ' ? '\u00A0' : char}
              </span>
            ))}
          </div>
        </div>
      </div>

      {(showIdleWarning || isTimedOut) && (
        <div 
          onClick={(e) => e.stopPropagation()}
          className="relative z-[2147483647] bg-white rounded-2xl p-6 sm:p-8 max-w-md w-full mx-4 shadow-2xl border border-slate-200 text-center animate-in zoom-in-95 duration-200 pointer-events-auto"
        >
          {isTimedOut ? (
            <>
              <div className="w-16 h-16 bg-red-50 rounded-full flex items-center justify-center mx-auto mb-4 border border-red-100 shadow-inner">
                <AlertTriangle className="w-8 h-8 text-red-600" />
              </div>
              <h4 className="text-xl font-extrabold text-slate-900 mb-2">
                Session Expired Due to Inactivity
              </h4>
              <p className="text-xs sm:text-sm text-slate-600 leading-relaxed font-medium mb-6">
                Your security session has expired because the system was left unattended. You have been securely logged out.
              </p>
              <button 
                type="button"
                onClick={handleForceLogout}
                className="w-full py-3.5 bg-red-600 hover:bg-red-700 active:bg-red-800 text-white font-extrabold text-xs uppercase tracking-wider rounded-xl shadow-md cursor-pointer transition-colors"
              >
                Acknowledge & Return to Login
              </button>
            </>
          ) : (
            <>
              <div className="w-16 h-16 bg-amber-50 rounded-full flex items-center justify-center mx-auto mb-4 border border-amber-200 shadow-inner">
                <AlertTriangle className="w-8 h-8 text-amber-600" />
              </div>
              <h4 className="text-xl font-extrabold text-slate-900 mb-2">
                Session Timeout Warning
              </h4>
              <p className="text-xs sm:text-sm text-slate-600 leading-relaxed font-medium mb-6">
                Your session will expire in <span className="font-bold text-red-600">{idleCountdown}s</span> due to inactivity. Click below to continue working.
              </p>
              <button
                type="button"
                onClick={async (e) => {
                  e.preventDefault();
                  e.stopPropagation();

                  try {
                    const res = await authFetch('/api/v1/users/heartbeat', {
                      method: 'POST',
                      body: JSON.stringify({
                        fnum: currentUser?.fnum,
                        user_active: true
                      })
                    });

                    if (!res.ok) {
                      setShowIdleWarning(false);
                      setIsTimedOut(true);
                      return;
                    }

                    const data = await res.json().catch(() => ({}));
                    const renewedToken = data.new_token || data.access_token;
                    if (!renewedToken || !currentUser?.fnum) {
                      setShowIdleWarning(false);
                      setIsTimedOut(true);
                      return;
                    }

                    setAuthSession(renewedToken, currentUser.fnum);
                    activityRef.current = Date.now();
                    setIdleCountdown(60);
                    setIsTimedOut(false);
                    setShowIdleWarning(false);
                    setIsWorkspaceIdle(false);

                    if (typeof onSessionContinued === 'function') {
                      onSessionContinued();
                    }
                  } catch (err) {
                    console.warn('Session renewal ping failed:', err);
                    setShowIdleWarning(false);
                    setIsTimedOut(true);
                  }
                }}
                className="w-full py-3.5 bg-slate-900 hover:bg-slate-800 text-white font-extrabold text-xs uppercase tracking-wider rounded-xl shadow-md transition cursor-pointer"
              >
                Continue Session
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
};

const DashboardLayout = ({ 
  currentUser, 
  currentPage, 
  setCurrentPage, 
  children, 
  onLogout, 
  onGenerateOpsReport, 
  onViewOpsReport,     
  onGenerateHRReport, 
  onViewHRReport,
  onViewConsolidated, 
  users, 
  onRevokeUser, 
  onUpdateUserRole, 
  adminCommsData,
  lastActivityRef
}) => {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [showOnline, setShowOnline] = useState(false);
  const [selectedUserDetail, setSelectedUserDetail] = useState(null);
  const [viewingProfileImage, setViewingProfileImage] = useState(null);
  const [newForcePassword, setNewForcePassword] = useState('');
  const [isFullScreen, setIsFullScreen] = useState(false);
  const [isAnimating, setIsAnimating] = useState(true);
  const [isMotionExpanded, setIsMotionExpanded] = useState(false);

  const [realOnlineUsers, setRealOnlineUsers] = useState([]);
  const backoffUntilRef = useRef(0);
  const heartbeatInFlightRef = useRef(false);

  useEffect(() => {
    if (!hasValidSession()) return;

    const syncHeartbeat = async () => {
      if (document.hidden || heartbeatInFlightRef.current || Date.now() < backoffUntilRef.current) return;
      heartbeatInFlightRef.current = true;
      try {
        const isRecentlyActive = !lastActivityRef
          ? true
          : (Date.now() - lastActivityRef.current) < 90000;

        const hb = await authFetch('/api/v1/users/heartbeat', {
          method: 'POST',
          body: JSON.stringify({
            fnum: currentUser?.fnum,
            user_active: isRecentlyActive
          })
        });

        if (hb.status === 401) {
          window.dispatchEvent(new CustomEvent('industrial-auth-expired', { detail: { reason: 'EXPIRED' } }));
          return;
        }

        if (hb.status === 403) {
          const errData = await hb.json().catch(() => ({}));
          const detail = String(errData?.detail || '').toUpperCase();
          if (detail.includes('REVOKED') || detail.includes('BLOCKED')) {
            clearAuthSession();
            window.dispatchEvent(new CustomEvent('industrial-auth-expired', { detail: { reason: 'REVOKED' } }));
          }
          return;
        }

        if (hb.status === 429 || hb.status >= 500) {
          backoffUntilRef.current = Date.now() + 60000;
          return;
        }

        if (hb.ok) {
          const hbData = await hb.json().catch(() => ({}));
          const freshToken = hbData.new_token || hbData.access_token;
          if (freshToken && currentUser?.fnum) {
            setAuthSession(freshToken, currentUser.fnum);
          }
        }

        // Skip presence roster fetch while the user is idle to reduce NeonDB load
        if (!isRecentlyActive) return;

        const response = await authFetch('/api/v1/users/online');
        if (response.status === 429 || response.status >= 500) {
          backoffUntilRef.current = Date.now() + 60000;
          return;
        }
        if (response.ok) {
          setRealOnlineUsers(await response.json());
        }
      } catch (err) {
        backoffUntilRef.current = Date.now() + 60000;
        console.warn("Heartbeat sync paused...");
      } finally {
        heartbeatInFlightRef.current = false;
      }
    };

    syncHeartbeat();
    const heartbeatInterval = setInterval(syncHeartbeat, 45000);
    return () => clearInterval(heartbeatInterval);
  }, [currentUser?.fnum, lastActivityRef]);


  const lastLoggedRef = useRef({ page: null, time: 0 });

  useEffect(() => {
    if (!currentUser?.fnum || !currentPage || !hasValidSession()) return;
    const now = Date.now();
    if (lastLoggedRef.current.page === currentPage && (now - lastLoggedRef.current.time) < 30000) {
      return;
    }
    lastLoggedRef.current = { page: currentPage, time: now };

    authFetch('/api/v1/activity-logs', {
      method: 'POST',
      body: JSON.stringify({
        fnum: currentUser.fnum,
        action: 'PAGE_ACCESS',
        module: currentPage,
        details: `User accessed ${currentPage}`
      })
    }).catch(err => console.error("Activity log error:", err));
  }, [currentPage, currentUser?.fnum]);

  const isCOUser = isChargeOfficeAccount(currentUser);
  const safeSidebarComms = Array.isArray(adminCommsData) ? adminCommsData : (adminCommsData?.data || adminCommsData?.items || []);
  const relevantComms = safeSidebarComms.filter((c) => {
    if (currentUser?.role === 'SUPER_ADMIN') return true;

    const audience = String(c.target_audience || c.audience || 'ALL_USERS').trim().toUpperCase();
    const region = c.target_region || c.region;
    const msgStation = c.target_station || c.station;
    const category = String(c.category || c.type || c.module || '').trim().toUpperCase();

    if (audience === 'ALL_USERS' || audience === 'ALL') return true;
    if (audience === 'ADMINS_ONLY' && ['ADMIN', 'SUPER_ADMIN'].includes(currentUser?.role)) return true;
    if (audience === 'RPC_ONLY' && ['ADMIN', 'SUPER_ADMIN', 'RPC', 'DEPUTY COMMANDER'].includes(currentUser?.role)) return true;

    if (isCOUser) {
      if (msgStation && matchesStationOrSubPost(msgStation, currentUser?.station)) return true;
      if (['CHARGE_OFFICE', 'CO_DESK', 'STATION_PERSONNEL', 'STATION_OPS', 'ALL_STATIONS'].includes(audience)) {
        if (!msgStation && (!region || isStationEquivalent(region, currentUser?.region))) return true;
      }
      if (category.includes('LOCKUP') || category.includes('COMPLIANCE')) {
        if (!msgStation && (!region || isStationEquivalent(region, currentUser?.region))) return true;
      }
    }

    if (audience === 'SPECIFIC_STATION' && matchesStationOrSubPost(msgStation, currentUser?.station)) return true;
    if (audience === 'SPECIFIC_REGION' && isStationEquivalent(region, currentUser?.region)) return true;
    if (audience === 'SPECIFIC_USER' && c.target_fnum === currentUser?.fnum) return true;

    return false;
  });


  const hasUnreadComms = adminCommsData?.hasUnread === true;

  const sameStationDesksOnline = useMemo(() => {
    const myStation = stripHtmlTags(currentUser?.station || '').trim().toUpperCase();
    return (Array.isArray(realOnlineUsers) ? realOnlineUsers : []).filter((u) => {
      const uStation = stripHtmlTags(u?.station || '').trim().toUpperCase();
      return isStationEquivalent(uStation, myStation) && isChargeOfficeAccount(u);
    });
  }, [realOnlineUsers, currentUser?.station]);

  const navItems = [
    !isCOUser && checkClearance(currentUser, 'acc_home', true) ? { 
      name: 'Home Dashboard', 
      id: 'home', 
      icon: <Home size={20} />
    } : null,

    checkClearance(currentUser, 'acc_comms', true) ? { 
      name: 'Command Communications', 
      id: 'Admin_Communication', 
      icon: (
        <div className="relative flex items-center justify-center">
          <Bell size={20} className={hasUnreadComms ? "text-green-400 animate-bounce" : ""} />
          {hasUnreadComms && <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-green-500 rounded-full shadow-[0_0_8px_#22c55e] animate-ping" />}
          {hasUnreadComms && <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-green-500 rounded-full" />}
        </div>
      )
    } : null,
    checkClearance(currentUser, 'acc_crime', true) ? { name: 'Crime/Incident Registry', id: 'reports', icon: <LayoutDashboard size={20} /> } : null,
    
    !isCOUser && checkClearance(currentUser, 'acc_eru_999', true) ? {
      name: '999 ERU',
      id: 'eru_999',
      icon: <Siren size={20} className="text-red-400" />
    } : null,

    checkClearance(currentUser, 'acc_lockup', true) ? { 
      name: 'Daily Lock-up Matrix', 
      id: 'lockup-matrix', 
      icon: <Lock size={20} className="text-amber-400" /> 
    } : null, 

    checkClearance(currentUser, 'acc_ops', true) ? { name: 'Disruptive OPS Statistics', id: 'statistics', icon: <BarChart3 size={20} /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_stories', true) ? { name: 'Success Stories', id: 'success', icon: <Trophy size={20} /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_est', true) ? { name: 'Establishments', id: 'establishments', icon: <Building size={20} /> } : null,
    checkClearance(currentUser, 'acc_exhibits', true) ? { name: 'Impounded Exhibits', id: 'exhibits', icon: <Truck size={20} className="text-emerald-400" /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_analytics', true) ? { name: 'Analytics & Reports', id: 'analytics', icon: <PieChart size={20} /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_hr', true) ? { name: 'Nominal Roll', id: 'nominal-roll', icon: <Users size={20} /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_documents', true) ? { name: 'Documents & Reports', id: 'reports_hub', icon: <FileText size={20} /> } : null,
    !isCOUser && checkClearance(currentUser, 'acc_ai', false) ? { 
      name: 'AI Command Console', 
      id: 'ai_console', 
      icon: <Sparkles size={20} className="text-amber-400" /> 
    } : null,
    canAccessChargeOfficeHandover(currentUser) ? {
      name: 'Charge Office Handover',
      id: 'charge_office_handover',
      icon: <Shield size={20} className="text-amber-400" />
    } : null,
    !isCOUser && canAccessEvents(currentUser) ? {
      name: 'Events Management',
      id: 'events_management',
      icon: <Shield size={20} className="text-amber-400" />
    } : null,
    canAccessCanine(currentUser) ? {
      name: 'Canine Operations',
      id: 'canine',
      icon: <Dog size={20} className="text-indigo-400" />
    } : null,
    !isCOUser && canAccessInterop(currentUser) ? {
      name: 'Interoperability',
      id: 'interop',
      icon: <Globe size={20} className="text-sky-400" />
    } : null
  ].filter(Boolean).filter((item) => !isCOUser || CHARGE_OFFICE_ALLOWED_PAGES.has(item.id));

  const handleExportLogs = async () => {
    try {
      const response = await authFetch('/api/v1/audit-logs/export', {
        method: 'GET'
      });

      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || "Security Clearance Denied or Export Failed");
      }

      const blob = await response.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.style.display = 'none';
      link.href = downloadUrl;

      const today = new Date().toISOString().split('T')[0];
      link.download = `SECURE_AUDIT_LOGS_${today}.zip`;

      document.body.appendChild(link);
      link.click();

      setTimeout(() => {
        document.body.removeChild(link);
        window.URL.revokeObjectURL(downloadUrl);
      }, 2000);
    } catch (error) {
      console.error("Export failed:", error);
      alert(`Failed to export Audit Logs: ${error.message}`);
    }
  };

  const canOpenProfile = checkClearance(currentUser, 'acc_profile', true);

  return (
    <>
      <div className="flex h-screen bg-gray-50 font-sans overflow-hidden">
        
        <div className={`transition-all duration-300 flex flex-col bg-slate-900 border-r border-slate-700 flex-shrink-0 overflow-hidden isolate ${
          isFullScreen 
            ? 'hidden w-0' 
            : (sidebarOpen ? 'w-72 md:w-80' : 'w-16')
        }`}>
          <div className={`px-3 py-2.5 flex items-center border-b border-slate-700 bg-slate-900 sticky top-0 z-50 transition-all ${sidebarOpen ? 'justify-between' : 'justify-center'}`}>
            {sidebarOpen && (
              <div className="flex items-center min-w-max">
                <div className="rounded-full bg-cover bg-repeat-x shrink-0 mr-2 border border-slate-700/50" style={{ width: '20px', height: '20px', backgroundImage: "url('/UPF Flag Emblem.png')", animation: "spinFauxGlobe 28s linear infinite", boxShadow: "inset -3px -3px 5px rgba(0, 0, 0, 0.8), inset 1px 1px 2px rgba(255, 255, 255, 0.5), 0 0 3px rgba(255, 255, 255, 0.2)" }}></div>
                <span className="font-bold text-[10px] tracking-wider text-white">KMP TRACKER SYSTEM</span>
              </div>
            )}
            <button onClick={() => setSidebarOpen(!sidebarOpen)} className="p-2.5 bg-slate-800 hover:bg-slate-700 active:bg-slate-600 rounded-lg text-slate-100 transition-colors shrink-0 shadow-md border border-slate-600 cursor-pointer flex items-center justify-center" aria-label="Toggle Sidebar">
              {sidebarOpen ? <X size={22} className="text-yellow-400 animate-in spin-in-90 duration-200" /> : <Menu size={22} className="text-yellow-400 animate-in spin-in-[-90deg] duration-200" />}
            </button>
          </div>
              
          <div className="flex-1 overflow-y-auto py-2 custom-scrollbar overflow-x-hidden">
            {sidebarOpen && <div className="px-6 mb-2 text-xs font-bold text-orange-500 uppercase tracking-wider min-w-max">📋 Select Domain Category</div>}
            
            <nav className="space-y-0.5 mb-3">
              {navItems.map((item) => (
                <button 
                  key={item.id} 
                  onClick={() => setCurrentPage(item.id)}
                  className={`w-full flex items-center py-1.5 transition-all duration-200 text-left ${sidebarOpen ? 'px-4' : 'px-0 justify-center'} ${
                    item.id === 'Admin_Communication' && hasUnreadComms && currentPage !== item.id
                      ? 'bg-blue-900/60 border-l-4 border-green-500 text-green-400 animate-pulse shadow-[inset_0_0_15px_rgba(34,197,94,0.15)]'
                      : currentPage === item.id 
                        ? 'bg-blue-600 border-l-4 border-yellow-400 text-white' 
                        : 'text-slate-300 hover:bg-slate-800 hover:text-white border-l-4 border-transparent'
                  }`}
                >
                  <div className="min-w-[20px] flex justify-center shrink-0">{item.icon}</div>
                  {sidebarOpen && (
                    <span className={`ml-2.5 font-medium text-xs flex items-center justify-between flex-1 min-w-max ${
                      item.id === 'Admin_Communication' && hasUnreadComms ? 'text-green-300 font-extrabold tracking-wide' : ''
                    }`}>
                      {item.name}
                      {item.id === 'Admin_Communication' && hasUnreadComms && (
                        <span className="text-[9px] bg-green-500/20 text-green-300 border border-green-400/50 px-1.5 py-0.5 rounded uppercase tracking-wider ml-2">
                          New Dispatch
                        </span>
                      )}
                    </span>
                  )}
                </button>
              ))}
            </nav>

{sidebarOpen &&
  checkClearance(
    currentUser,
    'acc_approvals',
    ['ADMIN', 'SUPER_ADMIN', 'RPC', 'ASSISTANT_SUPER_ADMIN'].includes(currentUser?.role) ||
      currentUser?.permissions?.system_admin
  ) && (
    <div className="px-4 space-y-3 min-w-max">
      <div
        className={`rounded-lg p-3 transition-colors space-y-2 ${
          currentPage === 'approvals'
            ? 'bg-slate-700 border border-slate-600'
            : 'bg-slate-800'
        }`}
      >
        <div className="text-sm font-bold mb-2 flex items-center">
          <UserPlus size={16} className="mr-2" /> Access &amp; Approvals
        </div>
        <button
          onClick={() => setCurrentPage('approvals')}
          className={`w-full text-xs py-3 rounded transition font-medium cursor-pointer ${
            currentPage === 'approvals'
              ? 'bg-green-600 text-white'
              : 'bg-slate-300 hover:bg-slate-600 text-slate-900 hover:text-white'
          }`}
        >
          All Access Approvals &amp; Logs
        </button>
      </div>
    </div>
  )}


            {sidebarOpen && checkClearance(currentUser, 'acc_online', true) && (
              <div className="rounded-lg p-4 bg-slate-800 mx-4 mt-3">
                <button
                  type="button"
                  onClick={() => setShowOnline(!showOnline)}
                  className="w-full flex justify-between items-center text-sm font-bold text-green-400 cursor-pointer"
                >
                  <span className="flex items-center">
                    <RadioReceiver size={16} className="mr-3" />
                    {isCOUser
                      ? `🟢 Active Desks (${sameStationDesksOnline.length})`
                      : `🟢 Active Online (${realOnlineUsers?.length || 0})`}
                  </span>
                </button>
                {showOnline && (
                  <div className="mt-4 space-y-2 border-t border-slate-700 pt-4 max-h-40 overflow-y-auto custom-scrollbar pr-1">
                    {(isCOUser ? sameStationDesksOnline : realOnlineUsers).map((user) => (
                      <div
                        key={user.fnum}
                        onClick={() => {
                          if (!isCOUser) {
                            setSelectedUserDetail({ ...user, isSystemUser: true, isReadOnly: true });
                            setNewForcePassword('');
                          }
                        }}
                        className={`text-xs bg-slate-800 p-2 rounded-lg border border-transparent flex items-center justify-between ${
                          isCOUser ? '' : 'hover:bg-slate-950 hover:border-green-500 cursor-pointer transition-all group'
                        }`}
                      >
                        <div className="flex items-center space-x-3">
                          {user.profile_photo_path ? (
                            <img
                              src={user.profile_photo_path}
                              alt=""
                              className="w-7 h-7 rounded-full border border-green-400 object-cover shadow-sm"
                              onError={(e) => {
                                e.target.style.display = 'none';
                              }}
                            />
                          ) : (
                            <div className="w-7 h-7 bg-green-600 rounded-full flex items-center justify-center text-white font-bold shadow-sm">
                              {user.name?.charAt(0) || 'U'}
                            </div>
                          )}
                          <div>
                            <span className="font-bold text-white block truncate w-32">
                              {user.charge_office?.desk_label ? `${user.charge_office.desk_label} • ` : ''}
                              {user.name} {user.fnum === currentUser.fnum ? '(You)' : ''}
                            </span>
                            <span className="text-slate-400 text-[9px] uppercase tracking-wider">
                              {user.charge_office?.officer_signature || user.role || 'CHARGE OFFICE'} • {user.station}
                            </span>
                          </div>
                        </div>
                        <div className="w-2 h-2 rounded-full bg-green-500 shadow-[0_0_5px_#22c55e] animate-pulse" />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}


            {sidebarOpen && !isCOUser && checkClearance(currentUser, 'acc_ledgers', true) && (
              <div className="px-4 mt-4 space-y-3 min-w-max pb-4">
                <div className="bg-slate-800 rounded-lg p-3 border border-yellow-600/30">
                  <div className="text-sm font-bold text-yellow-500 mb-3 flex items-center"><Shield size={16} className="mr-2"/> ⚙️ Reports & Ledgers</div>
                  <div className="space-y-4">
                    <div>
                      <span className="text-xs text-gray-400 font-bold uppercase tracking-wider mb-1 block">HR & Establishments</span>
                      <div className="flex space-x-2">
                        <button 
                          type="button"
                          onClick={(e) => { e.preventDefault(); e.stopPropagation(); onViewHRReport(); }} 
                          className="flex-1 bg-blue-600 hover:bg-blue-500 text-white text-xs py-2 rounded transition flex items-center justify-center cursor-pointer shadow"
                        >
                          <Eye size={14} className="mr-1"/> View
                        </button>
                        {checkClearance(currentUser, 'export_data', true) && (
                          <button 
                            type="button"
                            onClick={(e) => { e.preventDefault(); e.stopPropagation(); onGenerateHRReport(); }} 
                            className="flex-1 flex items-center justify-center text-xs font-bold text-slate-300 hover:text-white bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded px-3 py-1.5 transition-colors cursor-pointer shadow"
                          >
                            <Download className="w-3 h-3 mr-2" /> Export
                          </button>
                        )}
                      </div>
                    </div>
                    {checkClearance(currentUser, 'acc_consolidated', true) && (
                      <button 
                        type="button"
                        onClick={(e) => { e.preventDefault(); e.stopPropagation(); onViewConsolidated(); }} 
                        className="w-full text-xs py-2.5 rounded transition flex items-center justify-center font-bold mt-3 bg-slate-900 hover:bg-slate-950 text-blue-400 border border-blue-900 cursor-pointer shadow"
                      >
                        <Eye size={14} className="mr-2"/> Consolidated Entries
                      </button>
                    )}
                    {checkClearance(currentUser, 'export_logs', ['SUPER_ADMIN'].includes(currentUser?.role)) && (
                      <button 
                        type="button"
                        onClick={(e) => { e.preventDefault(); e.stopPropagation(); handleExportLogs(); }} 
                        className="w-full mt-2 text-xs py-2.5 rounded transition font-bold bg-slate-900 hover:bg-slate-950 text-slate-300 border border-slate-700 flex items-center justify-center cursor-pointer shadow"
                      >
                        <Download size={14} className="mr-2 text-blue-400"/> Export Audit Logs
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>


          <div className={`p-2.5 border-t border-slate-700 bg-slate-950 shrink-0 flex flex-col transition-all ${sidebarOpen ? '' : 'items-center'}`}>
            <div
              className={`flex items-center rounded transition-colors ${canOpenProfile ? 'cursor-pointer hover:bg-slate-800' : 'cursor-default'} ${sidebarOpen ? 'mb-1.5 px-2 py-1.5' : 'justify-center p-1.5 mb-1.5'}`}
              onClick={() => { if (canOpenProfile) setCurrentPage('profile'); }}
            >
               <div className="w-7 h-7 bg-blue-600 rounded-full flex items-center justify-center text-white font-bold text-xs shadow overflow-hidden shrink-0">
                 {currentUser?.profile_photo_path ? (
                   <img src={currentUser.profile_photo_path} alt="" className="w-full h-full object-cover" onError={(e) => { e.target.style.display='none'; }} />
                 ) : (currentUser?.name?.charAt(0) || 'A')}
               </div>
               {sidebarOpen && (
                 <div className="ml-2.5 flex-1 overflow-hidden min-w-max">
                   <div className="text-xs font-bold text-white leading-tight truncate">{currentUser?.name || 'Guest'}</div>
                   <div className="text-[10px] font-bold text-green-400 uppercase truncate">{currentUser?.role || 'N/A'} • {currentUser?.station || 'N/A'}</div>
                 </div>
               )}
            </div>
            <button onClick={onLogout} className={`flex items-center w-full py-1.5 text-red-400 hover:bg-slate-800 rounded-lg transition-colors border border-transparent hover:border-red-900 cursor-pointer ${sidebarOpen ? 'px-3 justify-start' : 'px-0 justify-center'}`}>
               <LogOut size={16} />
               {sidebarOpen && <span className="ml-2.5 font-medium text-xs min-w-max">Secure Logout</span>}
            </button>
          </div>
        </div>

        <main className="flex-1 min-w-0 overflow-y-auto bg-gray-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 relative flex flex-col isolate transition-colors duration-500">
          
          <div className="absolute top-4 right-6 z-50 flex items-center space-x-2">
            <button 
              onMouseEnter={() => setIsMotionExpanded(true)}
              onMouseLeave={() => setIsMotionExpanded(false)}
              onClick={() => setIsAnimating(!isAnimating)}
              className={`transition-all duration-300 ease-in-out rounded-full shadow-md flex items-center justify-center border font-bold text-xs cursor-pointer ${isMotionExpanded ? 'px-3.5 py-1.5 gap-2' : 'p-2'} ${isAnimating ? 'bg-amber-600 hover:bg-amber-700 text-white border-amber-500' : 'bg-slate-700 hover:bg-slate-800 text-slate-200 border-slate-600'}`}
              title={isAnimating ? "Pause Background Motion" : "Play Background Motion"}
            >
              <span className="text-sm">{isAnimating ? '⏸' : '▶'}</span>
              {isMotionExpanded && <span className="whitespace-nowrap animate-in fade-in duration-200 font-bold">{isAnimating ? 'Pause Motion' : 'Play Motion'}</span>}
            </button>

            <button onClick={() => setIsFullScreen(!isFullScreen)} className="bg-blue-400 hover:bg-blue-500 text-white px-3 py-1.5 rounded text-xs font-bold shadow-md transition-colors flex items-center gap-2 border border-blue-400 cursor-pointer">
              {isFullScreen ? '🗗' : '⛶'}
            </button>
          </div>

          <div className="absolute inset-0 pointer-events-none z-0 uganda-flag-wave-diagonal opacity-[0.10]" style={{ animationPlayState: isAnimating ? 'running' : 'paused' }}></div>
          <div className="fixed inset-0 pointer-events-none z-0 flex items-center justify-center opacity-[0.08]">
            <img src="/upf_badge.png" alt="watermark" className="w-1/2 max-w-2xl grayscale object-contain contrast-200 brightness-75 drop-shadow-sm" onError={(e) => { e.target.style.display = 'none'; }} />
          </div>
          
          {children}
        </main>
      </div>

      {selectedUserDetail && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-sm z-[200] flex items-center justify-center p-4 animate-in fade-in">
          <div className="bg-white rounded-xl shadow-2xl max-w-lg w-full overflow-y-auto max-h-[95vh] custom-scrollbar flex flex-col">
            <div className="bg-slate-900 text-white p-4 flex justify-between items-center shrink-0">
              <h3 className="font-bold flex items-center text-sm uppercase tracking-wider"><Shield size={18} className="text-blue-400 mr-2" /> Access Clearance Matrix — Officer Profile</h3>
              <button onClick={() => setSelectedUserDetail(null)} className="text-slate-400 hover:text-white transition-colors cursor-pointer"><X size={20} /></button>
            </div>
            
            <div className="p-6 space-y-6">
              {/* Officer Identity & Command Hierarchy Badge */}
              <div className="flex items-center space-x-4 bg-slate-50 p-4 rounded-xl border border-slate-200">
                <div className="w-16 h-16 bg-blue-100 text-blue-700 rounded-full flex items-center justify-center font-extrabold text-2xl overflow-hidden shadow-sm border-2 border-blue-500 shrink-0">
                  {selectedUserDetail.profile_photo_path ? (
                     <img src={selectedUserDetail.profile_photo_path} alt="Profile" className="w-full h-full object-cover cursor-pointer hover:scale-110 transition-transform" onClick={() => setViewingProfileImage(selectedUserDetail.profile_photo_path)} />
                  ) : (selectedUserDetail.name?.charAt(0) || 'U')}
                </div>
                <div>
                  <h4 className="text-base font-extrabold text-slate-900 uppercase">
                    {selectedUserDetail.rank} {selectedUserDetail.name}
                  </h4>
                  <p className="text-xs font-mono text-blue-600 font-bold">FNUM: {selectedUserDetail.fnum}</p>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Command Tier: <span className="font-semibold text-slate-700">
                      {selectedUserDetail.role === 'SUPER_ADMIN' && selectedUserDetail.fnum !== currentUser?.fnum 
                        ? 'Subordinate Super Admin (Authorized by Central Command)' 
                        : selectedUserDetail.role === 'SUPER_ADMIN' 
                        ? 'Principal System Super Admin' 
                        : 'Authorized Operational Officer'}
                    </span>
                  </p>
                </div>
              </div>

              {/* Comprehensive Profile Details */}
              <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider">Comprehensive Profile</h4>
              <div className="grid grid-cols-2 gap-4 bg-slate-50 p-4 rounded-lg border border-slate-200 shadow-inner text-xs">
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">IPPS Number</label>
                  <div className="font-bold text-slate-800 text-sm">{selectedUserDetail.ipps || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">Official Title / Position</label>
                  <div className="font-bold text-slate-800 text-sm">{selectedUserDetail.position || 'N/A'}</div>
                </div>
                <div className="col-span-2">
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">Command Chain (Region / Division / Station)</label>
                  <div className="font-bold text-slate-800 text-sm">
                    {selectedUserDetail.region || 'N/A'} / {selectedUserDetail.division || 'HQ'} / {selectedUserDetail.station || 'N/A'}
                  </div>
                </div>
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">Email Contact</label>
                  <div className="font-bold text-slate-800 text-sm break-words">{selectedUserDetail.email || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">Phone Number</label>
                  <div className="font-bold text-slate-800 text-sm">{selectedUserDetail.phone || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">Gender / Sex</label>
                  <div className="font-bold text-slate-800 text-sm">{selectedUserDetail.sex || 'N/A'}</div>
                </div>
                <div>
                  <label className="text-[9px] font-bold text-slate-400 uppercase block">System Role Tier</label>
                  <div className="font-extrabold text-blue-700 text-sm">{selectedUserDetail.role || 'USER'}</div>
                </div>
              </div>

              {selectedUserDetail.isSystemUser && !selectedUserDetail.isReadOnly && (
                currentUser?.role === 'SUPER_ADMIN' || (currentUser?.role?.includes('ADMIN') && selectedUserDetail.role !== 'SUPER_ADMIN' && currentUser?.region === selectedUserDetail.region)
              ) && (
                <>
                  <h4 className="font-extrabold text-sm text-gray-900 border-b pb-2 flex items-center mb-4 mt-6"><Shield size={16} className="mr-2 text-red-600"/> Component Admin Clearances</h4>
                  <div className="space-y-3 bg-white p-4 rounded-lg border border-red-100 shadow-sm text-xs">
                     <label className="flex items-center space-x-3 cursor-pointer group">
                      <input type="checkbox" className="w-4 h-4 text-blue-500 rounded border-gray-300 focus:ring-blue-500" defaultChecked={String(selectedUserDetail.role || '').includes('ADMIN')} onChange={(e) => { const newRole = e.target.checked ? 'ADMIN' : 'USER'; onUpdateUserRole(selectedUserDetail.fnum, newRole, selectedUserDetail.permissions || {}); }} />
                      <div className="flex-1"><div className="font-bold text-slate-800 group-hover:text-blue-700 transition-colors">System Administrator</div><div className="text-[10px] text-slate-500 font-medium">Grants access to Approvals, User Roster, and Audit Logs.</div></div>
                    </label>
                    <label className="flex items-center space-x-3 cursor-pointer group">
                      <input type="checkbox" className="w-4 h-4 text-blue-500 rounded border-gray-300 focus:ring-blue-500" checked={Boolean(selectedUserDetail.permissions?.view_nominal_roll) || String(selectedUserDetail.role || '').includes('ADMIN')} disabled={String(selectedUserDetail.role || '').includes('ADMIN')} onChange={(e) => { const newPerms = { ...(selectedUserDetail.permissions || {}), view_nominal_roll: e.target.checked }; setSelectedUserDetail({ ...selectedUserDetail, permissions: newPerms }); onUpdateUserRole(selectedUserDetail.fnum, selectedUserDetail.role, newPerms); }} />
                      <div className="flex-1"><div className="font-bold text-slate-800 group-hover:text-blue-700 transition-colors">Nominal Roll Access</div><div className="text-[10px] text-slate-500 font-medium">Grants standard users clearance to view the personnel registry.</div></div>
                    </label>
                    <label className="flex items-center space-x-3 cursor-pointer group">
                      <input type="checkbox" className="w-4 h-4 text-emerald-600 rounded border-gray-300 focus:ring-emerald-500" checked={Boolean(selectedUserDetail.permissions?.consolidated) || String(selectedUserDetail.role || '').includes('ADMIN')} disabled={String(selectedUserDetail.role || '').includes('ADMIN')} onChange={(e) => { const newPerms = { ...(selectedUserDetail.permissions || {}), consolidated: e.target.checked }; setSelectedUserDetail({ ...selectedUserDetail, permissions: newPerms }); onUpdateUserRole(selectedUserDetail.fnum, selectedUserDetail.role, newPerms); }} />
                      <div className="flex-1"><div className="font-bold text-slate-800 group-hover:text-emerald-700 transition-colors">Consolidated Ledger Access</div><div className="text-[10px] text-slate-500 font-medium">Allows viewing the cross-domain master Excel overlays.</div></div>
                    </label>
                    <label className="flex items-center space-x-3 cursor-pointer group">
                      <input type="checkbox" className="w-4 h-4 text-purple-600 rounded border-gray-300 focus:ring-purple-500" checked={Boolean(selectedUserDetail.permissions?.export_data) || ['RPC', 'Deputy Commander'].includes(selectedUserDetail.role) || String(selectedUserDetail.role || '').includes('ADMIN')} disabled={['RPC', 'Deputy Commander'].includes(selectedUserDetail.role) || String(selectedUserDetail.role || '').includes('ADMIN')} onChange={(e) => { const newPerms = { ...(selectedUserDetail.permissions || {}), export_data: e.target.checked }; setSelectedUserDetail({ ...selectedUserDetail, permissions: newPerms }); onUpdateUserRole(selectedUserDetail.fnum, selectedUserDetail.role, newPerms); }} />
                      <div className="flex-1"><div className="font-bold text-slate-800 group-hover:text-purple-700 transition-colors">Database Export Privilege</div><div className="text-[10px] text-slate-500 font-medium">Allows downloading raw .xlsx database files to local device.</div></div>
                    </label>
                    <label className="flex items-center space-x-3 cursor-pointer group">
                      <input type="checkbox" className="w-4 h-4 text-orange-600 rounded border-gray-300 focus:ring-orange-500" checked={Boolean(selectedUserDetail.permissions?.view_global_roster) || ['SUPER_ADMIN'].includes(selectedUserDetail.role) || ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(selectedUserDetail.region)} disabled={['SUPER_ADMIN'].includes(selectedUserDetail.role) || ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(selectedUserDetail.region)} onChange={(e) => { const newPerms = { ...(selectedUserDetail.permissions || {}), view_global_roster: e.target.checked }; setSelectedUserDetail({ ...selectedUserDetail, permissions: newPerms }); onUpdateUserRole(selectedUserDetail.fnum, selectedUserDetail.role, newPerms); }} />
                      <div className="flex-1"><div className="font-bold text-slate-800 group-hover:text-orange-700 transition-colors">Global Roster Visibility</div><div className="text-[10px] text-slate-500 font-medium">Allows viewing personnel from ALL regions in the System Roster.</div></div>
                    </label>
                  </div>

                  {currentUser?.role === 'SUPER_ADMIN' && (
                    <div className="mt-6 bg-red-50 p-4 rounded-lg border border-red-200 shadow-sm">
                      <h4 className="font-extrabold text-xs text-red-800 border-b border-red-200 pb-2 mb-3 flex items-center">
                        <Lock size={14} className="mr-2" /> Super Admin: Issue New Password
                      </h4>
                      <div className="flex space-x-2">
                        <input type="text" placeholder="Type new password (min 6 chars)" value={newForcePassword} onChange={(e) => setNewForcePassword(e.target.value)} className="flex-1 text-xs border-red-300 rounded shadow-sm p-2 outline-none focus:ring-2 focus:ring-red-500 font-mono" />
                        <button onClick={async () => {
                            if (newForcePassword.length < 6) return alert('Password must be at least 6 characters.');
                            try {
                              const res = await authFetch(`/api/v1/admin/users/${selectedUserDetail.fnum}/force-password`, {
                                method: 'PUT',
                                body: JSON.stringify({ new_password: newForcePassword })
                              });
                              if (!res.ok) throw new Error(await res.text());
                              alert(`Password successfully changed for ${selectedUserDetail.name}.`);
                              setNewForcePassword('');
                            } catch (err) { alert('Error: ' + err.message); }
                          }}
                          className="bg-red-600 hover:bg-red-700 text-white font-bold px-4 py-2 rounded text-xs transition border border-red-800 shrink-0 cursor-pointer"
                        >
                          Set Password
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>

            <div className="bg-slate-100 p-4 border-t border-gray-200 flex justify-between items-center rounded-b-xl shrink-0">
              <button onClick={() => setSelectedUserDetail(null)} className="bg-gray-200 hover:bg-gray-300 text-gray-800 font-bold text-xs py-2 px-4 rounded-lg shadow-sm transition-colors flex items-center border border-gray-300 cursor-pointer">
                <X size={14} className="mr-1"/> Close Profile
              </button>
              
              {/* 🟢 HIDE REVOKE BUTTON ENTIRELY FOR PRINCIPAL SUPER ADMIN (A/2408) */}
              {selectedUserDetail.isSystemUser && 
               selectedUserDetail.fnum !== 'A/2408' && (
                currentUser?.role === 'SUPER_ADMIN' || (currentUser?.role?.includes('ADMIN') && selectedUserDetail.role !== 'SUPER_ADMIN' && currentUser?.region === selectedUserDetail.region)
              ) && (
                <button onClick={() => { if (window.confirm(`Are you absolutely sure you want to revoke all system access for ${selectedUserDetail.name}?`)) { onRevokeUser(selectedUserDetail.fnum); setSelectedUserDetail(null); } }} className="text-xs font-bold text-red-600 hover:text-white hover:bg-red-600 py-2 px-4 rounded-lg transition-colors border border-red-200 shadow-sm cursor-pointer">
                  Revoke Access
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {viewingProfileImage && (
        <div className="fixed inset-0 bg-black/90 z-[300] flex justify-center items-center p-4 animate-in fade-in" onClick={() => setViewingProfileImage(null)}>
          <button className="absolute top-6 right-6 text-white hover:text-red-500 transition-colors bg-white/10 p-2 rounded-full shadow-lg cursor-pointer"><X size={24}/></button>
          <img src={viewingProfileImage} alt="Full Profile" className="max-w-full max-h-[90vh] object-contain rounded-xl shadow-2xl border-2 border-slate-700" onClick={(e) => e.stopPropagation()} />
        </div>
      )}
    </>
  );
};

// ====================================================================
// --- MAIN APP COMPONENT ---
// ====================================================================
const App = () => {
  const [activeComponent, setActiveComponent] = useState('DASHBOARD');
  const [targetCommTab, setTargetCommTab] = useState('INBOX');
  const [commDefaultTab, setCommDefaultTab] = useState('INBOX');

  const [currentUser, setCurrentUser] = usePersistentState('kmp_currentUser', null);
  const [currentPage, setCurrentPage] = usePersistentState('kmp_currentPage', 'home');
  const [isInitializing, setIsInitializing] = useState(true);
  const [targetRegion, setTargetRegion] = useState('KMP HEADQUARTERS');
  const [targetStation, setTargetStation] = useState('KMP HEADQUARTERS');
  const [overrideRegion, setOverrideRegion] = useState(currentUser?.region || 'KMP HEADQUARTERS');
  const [overrideStation, setOverrideStation] = useState(currentUser?.station || 'KMP HEADQUARTERS');

  const [reports, setReports] = useState([]);
  const [generalDocs, setGeneralDocs] = useState([]);
  const [stats, setStats] = useState([]);
  const [stories, setStories] = useState([]);
  const [establishments, setEstablishments] = useState([]);
  const [Nominal_Rolls, setNominal_Rolls] = useState([]);
  const [Nominal_Roll_archives, setNominal_Roll_archives] = useState([]);
  const [users, setUsers] = useState([]);
  const [pendingUsers, setPendingUsers] = useState([]);

  const [hrLedgerData, setHrLedgerData] = useState(null);
  const [isViewingHR, setIsViewingHR] = useState(false);
  const [isViewingConsolidated, setIsViewingConsolidated] = useState(false);
  const [consolidatedData, setConsolidatedData] = useState(null);
  const [adminCommsData, setAdminCommsData] = useState([]);  
  const [sessionReloadTick, setSessionReloadTick] = useState(0);
  const [sessionExpiredLock, setSessionExpiredLock] = useState(false);
  const [canineHandoff, setCanineHandoff] = useState(null);

  const [filterRegion, setFilterRegion] = useState('ALL REGIONS');
  const [filterStation, setFilterStation] = useState('ALL STATIONS');

  const lastActivityRef = useRef(Date.now());
  const fetchInFlightRef = useRef(false);
  const fetchBackoffUntilRef = useRef(0);

  const grandTotals = useMemo(() => {
    return calculateGrandTotals(reports, currentUser, filterRegion, filterStation);
  }, [reports, currentUser, filterRegion, filterStation]);

  const isReadOnlyObserver = useMemo(() => {
    if (!currentUser) return false;
    const role = String(currentUser.role || '').trim().toUpperCase();
    let perms = currentUser.permissions || {};
    if (typeof perms === 'string') {
      try { perms = JSON.parse(perms); } catch { perms = {}; }
    }
    return perms.global_observer === true && perms.global_open !== true && role !== 'SUPER_ADMIN';
  }, [currentUser]);

  // 🟢 ROUTE GUARD FOR CHARGE OFFICE DESK ACCOUNTS
  useEffect(() => {
    if (!currentUser || !isChargeOfficeAccount(currentUser)) return;
    if (!CHARGE_OFFICE_ALLOWED_PAGES.has(currentPage)) {
      setCurrentPage('charge_office_handover');
    }
  }, [currentUser, currentPage, setCurrentPage]);


  // 🟢 UNIVERSAL READ-ONLY GLOBAL OBSERVER LOCK (DOM + Event Level)
  useEffect(() => {
    if (!isReadOnlyObserver) {
      document.body.classList.remove('readonly-observer-mode');
      return;
    }

    document.body.classList.add('readonly-observer-mode');

    const isSearchOrFilterControl = (el) => {
      if (!el) return false;
      const type = (el.getAttribute?.('type') || '').toLowerCase();
      const placeholder = (el.getAttribute?.('placeholder') || '').toLowerCase();
      const ariaLabel = (el.getAttribute?.('aria-label') || '').toLowerCase();
      return (
        type === 'search' ||
        placeholder.includes('search') ||
        placeholder.includes('filter') ||
        ariaLabel.includes('search')
      );
    };

    const enforceReadOnlyDOM = () => {
      if (currentPage === 'ai_console') return;

      const mainEl = document.querySelector('main');
      if (!mainEl) return;

      mainEl.querySelectorAll('.ql-editor').forEach((editor) => {
        editor.setAttribute('contenteditable', 'false');
        editor.setAttribute('data-ro-locked', 'true');
      });
      mainEl.querySelectorAll('.ql-toolbar button, .ql-toolbar select, .ql-toolbar .ql-picker').forEach((tb) => {
        tb.setAttribute('disabled', 'true');
        tb.setAttribute('data-ro-locked', 'true');
      });

      mainEl.querySelectorAll('textarea, input[type="file"]').forEach((el) => {
        if (isSearchOrFilterControl(el)) return;
        el.readOnly = true;
        el.disabled = true;
        el.setAttribute('data-ro-locked', 'true');
      });

      mainEl.querySelectorAll('form input, form select, form textarea, form button[type="submit"]').forEach((el) => {
        if (isSearchOrFilterControl(el)) return;
        if ('readOnly' in el) el.readOnly = true;
        el.disabled = true;
        el.setAttribute('data-ro-locked', 'true');
      });
    };

    const blockMutationEvents = (e) => {
      if (currentPage === 'ai_console') return;
      const target = e.target;
      if (!target || !target.closest?.('main')) return;
      if (isSearchOrFilterControl(target)) return;

      const isLockedTarget =
        target.getAttribute?.('data-ro-locked') === 'true' ||
        target.closest?.('[data-ro-locked="true"]') ||
        target.closest?.('.ql-editor') ||
        target.closest?.('.ql-toolbar') ||
        target.closest?.('form') ||
        target.tagName === 'TEXTAREA';

      if (isLockedTarget) {
        if (e.type === 'keydown' && ['Tab', 'Escape'].includes(e.key)) return;
        e.preventDefault();
        e.stopPropagation();
      }
    };

    enforceReadOnlyDOM();
    const observer = new MutationObserver(enforceReadOnlyDOM);
    observer.observe(document.body, { childList: true, subtree: true });

    document.addEventListener('keydown', blockMutationEvents, true);
    document.addEventListener('beforeinput', blockMutationEvents, true);
    document.addEventListener('paste', blockMutationEvents, true);
    document.addEventListener('drop', blockMutationEvents, true);
    document.addEventListener('submit', blockMutationEvents, true);

    return () => {
      observer.disconnect();
      document.body.classList.remove('readonly-observer-mode');
      document.removeEventListener('keydown', blockMutationEvents, true);
      document.removeEventListener('beforeinput', blockMutationEvents, true);
      document.removeEventListener('paste', blockMutationEvents, true);
      document.removeEventListener('drop', blockMutationEvents, true);
      document.removeEventListener('submit', blockMutationEvents, true);
    };
  }, [isReadOnlyObserver, currentPage]);

  useEffect(() => {
    const fixFormInputs = () => {
      const inputs = document.querySelectorAll('input, select, textarea');
      inputs.forEach((el, index) => {
        if (!el.id) {
          el.id = `auto-gen-field-${el.name || el.type || 'input'}-${index}`;
        }
        if (!el.name) {
          el.name = el.id;
        }
        if (!el.hasAttribute('autocomplete')) {
          if (el.type === 'password') {
            el.setAttribute('autocomplete', 'current-password');
          } else if (el.type === 'email') {
            el.setAttribute('autocomplete', 'email');
          } else if (el.type === 'tel') {
            el.setAttribute('autocomplete', 'tel');
          } else {
            el.setAttribute('autocomplete', 'off');
          }
        }
      });

      const labels = document.querySelectorAll('label');
      labels.forEach((label, index) => {
        const hasFor = label.hasAttribute('for') || label.hasAttribute('htmlFor');
        const hasNestedField = label.querySelector('input, select, textarea');
        
        if (!hasFor && !hasNestedField) {
          let targetField = 
            label.nextElementSibling?.querySelector('input, select, textarea') ||
            label.nextElementSibling?.matches('input, select, textarea') && label.nextElementSibling ||
            label.previousElementSibling?.querySelector('input, select, textarea') ||
            label.previousElementSibling?.matches('input, select, textarea') && label.previousElementSibling;

          if (!targetField) {
            const parent = label.closest('div, form, section, span, tr, li') || document.body;
            targetField = parent.querySelector('input, select, textarea');
          }

          if (targetField) {
            if (!targetField.id) {
              targetField.id = `auto-field-target-${index}-${Math.random().toString(36).substring(2, 7)}`;
            }
            label.setAttribute('for', targetField.id);
          } else {
            label.setAttribute('aria-hidden', 'true');
          }
        }
      });
    };

    let debounceTimer = null;
    fixFormInputs();
    const observer = new MutationObserver(() => {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(fixFormInputs, 250);
    });

    observer.observe(document.body, { childList: true, subtree: true });

    return () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');

    const applySystemTheme = (isDark) => {
      document.documentElement.classList.toggle('dark', isDark);
    };

    applySystemTheme(mediaQuery.matches);

    const handleChange = (e) => applySystemTheme(e.matches);
    mediaQuery.addEventListener('change', handleChange);

    return () => mediaQuery.removeEventListener('change', handleChange);
  }, []);


  useEffect(() => {
    const handleOnlineStatus = async () => {
      if (navigator.onLine) {
        const token = getAuthToken();
        if (token) {
          const currentQueueCount = getOfflineQueueCount();
          if (currentQueueCount === 0) return; 

          const remaining = await syncOfflineQueue(token);
          if (remaining === 0 && getOfflineQueueCount() === 0) {
            console.log('All offline queue records successfully synced with central database.');
          }
        }
      }
    };

    window.addEventListener('online', handleOnlineStatus);
    
    const syncInterval = setInterval(() => {
      if (navigator.onLine) {
        handleOnlineStatus();
      }
    }, 30000); 

    return () => {
      window.removeEventListener('online', handleOnlineStatus);
      clearInterval(syncInterval);
    };
  }, []);

  useEffect(() => {
    // 🟢 SYSTEM-WIDE MOBILE VIEWPORT & LANDSCAPE FIX
    let viewportMeta = document.querySelector('meta[name="viewport"]');
    if (!viewportMeta) {
      viewportMeta = document.createElement('meta');
      viewportMeta.name = "viewport";
      document.head.appendChild(viewportMeta);
    }
    viewportMeta.content = "width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes";
  }, []);

  useEffect(() => {
    const initApp = () => {
      const token = getAuthToken();
      const params = new URLSearchParams(window.location.search);

      if (params.get('session_expired') === 'true' || !token || !currentUser) {
        clearAuthSession();
        setCurrentUser(null);
        if (params.get('session_expired') === 'true') {
          window.history.replaceState({}, document.title, window.location.pathname);
        }
        setIsInitializing(false);
        return;
      }

      setIsInitializing(false);
    };

    initApp();
  }, [setCurrentUser]);

  useEffect(() => {
    const handleSessionExpired = (e) => {
      if (e?.detail?.reason === 'REVOKED') {
        clearAuthSession();
        setCurrentUser(null);
        return;
      }
      setSessionExpiredLock(true);
    };

    window.addEventListener('industrial-auth-expired', handleSessionExpired);
    window.addEventListener('auth-expired', handleSessionExpired);

    return () => {
      window.removeEventListener('industrial-auth-expired', handleSessionExpired);
      window.removeEventListener('auth-expired', handleSessionExpired);
    };
  }, [setCurrentUser]);


  useEffect(() => {
    const markActive = () => {
      lastActivityRef.current = Date.now();
    };

    const events = ['mousedown', 'keydown', 'touchstart', 'scroll', 'mousemove'];
    events.forEach(e => window.addEventListener(e, markActive, { passive: true }));

    return () => {
      events.forEach(e => window.removeEventListener(e, markActive));
    };
  }, []);

  useEffect(() => {
    if (isInitializing || !currentUser?.fnum || !hasValidSession()) return;
    if (isChargeOfficeAccount(currentUser) && !currentUser?.is_desk_verified) return;
    const controller = new AbortController();

    const fetchAllData = async () => {
      if (document.hidden || !hasValidSession()) return;
      if (fetchInFlightRef.current || Date.now() < fetchBackoffUntilRef.current) return;

const forceReload = sessionReloadTick > 0;
const isUserIdle = !forceReload && (Date.now() - lastActivityRef.current) > 60000;
if (isUserIdle) return;
if (forceReload) {
  fetchBackoffUntilRef.current = 0;
}

      fetchInFlightRef.current = true;
      try {
        const isCO = isChargeOfficeAccount(currentUser);
        const needsNominalRoll = !isCO && ['nominal-roll', 'analytics'].includes(currentPage);
        const needsStories = !isCO && ['success', 'stories', 'analytics'].includes(currentPage);
        const needsEstablishments = !isCO && currentPage === 'establishments';
        const needsDocs = !isCO && currentPage === 'reports_hub';
        const needsStats = ['statistics', 'analytics'].includes(currentPage);

        const [resUsers, resStats, resStories, resEst, resNom, resArc, resCommsPing, resDocs] = await Promise.all([
          authFetch('/api/v1/users', { signal: controller.signal }).catch(() => null),
          needsStats ? authFetch('/api/v1/stats', { signal: controller.signal }).catch(() => null) : Promise.resolve(null),
          needsStories ? authFetch('/api/v1/stories', { signal: controller.signal }).catch(() => null) : Promise.resolve(null),
          needsEstablishments ? authFetch('/api/v1/establishments', { signal: controller.signal }).catch(() => null) : Promise.resolve(null),
          needsNominalRoll ? authFetch('/api/v1/nominal-roll', { signal: controller.signal }).catch(() => null) : Promise.resolve(null),
          needsNominalRoll ? authFetch('/api/v1/nominal-roll-archive', { signal: controller.signal }).catch(() => null) : Promise.resolve(null),
          authFetch('/api/v1/communications/ping-unread', { signal: controller.signal }).catch(() => null),
          needsDocs ? authFetch('/api/v1/general-documents', { signal: controller.signal }).catch(() => null) : Promise.resolve(null)
        ]);


        const allResponses = [resUsers, resStats, resStories, resEst, resNom, resArc, resCommsPing, resDocs];

        // 🟢 Halt cleanly and trigger session-expired flow on any 401
        if (allResponses.some(r => r && r.status === 401)) {
          window.dispatchEvent(new Event('auth-expired'));
          return;
        }

        // 🟢 Back off 60s if backend is rate-limited or under heavy load
        if (allResponses.some(r => r && (r.status === 429 || r.status >= 500))) {
          fetchBackoffUntilRef.current = Date.now() + 60000;
        }

        if (resStats && resStats.ok) setStats(await resStats.json());
        if (resStories && resStories.ok) setStories(await resStories.json());
        if (resEst && resEst.ok) setEstablishments(await resEst.json());
        if (resNom && resNom.ok) setNominal_Rolls(await resNom.json());
        if (resArc && resArc.ok) setNominal_Roll_archives(await resArc.json());
        if (resDocs && resDocs.ok) setGeneralDocs(await resDocs.json());

        if (resCommsPing && resCommsPing.ok) setAdminCommsData(await resCommsPing.json());

        if (resUsers && resUsers.ok) {
          const allUsers = await resUsers.json();
          setUsers(allUsers);

          const myFnum = currentUser?.fnum;
          const me = allUsers.find(u => u.fnum === myFnum);

          if (me) {
            let serverPerms = me.permissions;
            if (typeof serverPerms === 'string') {
              try { serverPerms = JSON.parse(serverPerms); } catch (e) { serverPerms = {}; }
            }
            serverPerms = serverPerms || {};

            setCurrentUser(prev => {
              if (!prev) return prev;

              let prevPerms = prev.permissions;
              if (typeof prevPerms === 'string') {
                try { prevPerms = JSON.parse(prevPerms); } catch (e) { prevPerms = {}; }
              }
              prevPerms = prevPerms || {};

              const isSuperAdmin = prev.role === 'SUPER_ADMIN' || me.role === 'SUPER_ADMIN';
              const hasGlobalRoster = isSuperAdmin || serverPerms.view_global_roster === true || prevPerms.view_global_roster === true;
              const hasGlobalObserver = isSuperAdmin || serverPerms.global_observer === true || prevPerms.global_observer === true;

              const mergedPermissions = {
                ...prevPerms,
                ...serverPerms,
                view_global_roster: hasGlobalRoster,
                global_observer: hasGlobalObserver
              };

              const resolvedRole = isSuperAdmin ? 'SUPER_ADMIN' : (me.role || prev.role);

              // 🟢 SYNC HR TRANSFERS AND ELEVATIONS SEAMLESSLY
              const resolvedPosition = me.position || prev.position;
              const resolvedRegion = me.region || prev.region;
              const resolvedStation = me.station || prev.station;
              const resolvedRank = me.rank || prev.rank;

              const permissionsUnchanged = JSON.stringify(mergedPermissions) === JSON.stringify(prevPerms);
              const roleUnchanged = resolvedRole === prev.role;
              const positionUnchanged = resolvedPosition === prev.position;
              const regionUnchanged = resolvedRegion === prev.region;
              const stationUnchanged = resolvedStation === prev.station;
              const rankUnchanged = resolvedRank === prev.rank;

              // Abort update only if literally nothing changed
              if (permissionsUnchanged && roleUnchanged && positionUnchanged && regionUnchanged && stationUnchanged && rankUnchanged) {
                return prev;
              }

              return {
                ...prev,
                permissions: mergedPermissions,
                role: resolvedRole,
                position: resolvedPosition,
                region: resolvedRegion,
                station: resolvedStation,
                rank: resolvedRank
              };
            });
          }
        }
      } catch (error) {
        fetchBackoffUntilRef.current = Date.now() + 60000;
        if (error.name !== 'AbortError' && error.message !== 'UNAUTHORIZED') {
          console.warn("Network congestion or temporary blip intercepted. Holding execution:", error.message);
        }
      } finally {
        fetchInFlightRef.current = false;
      }
    };

    fetchAllData();
    const pollingInterval = setInterval(fetchAllData, 120000);

    const handleVisibilityChange = () => {
      if (!document.hidden && hasValidSession()) {
        lastActivityRef.current = Date.now();
        fetchAllData();
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      controller.abort();
      clearInterval(pollingInterval);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [currentUser?.fnum, currentUser?.is_desk_verified, isInitializing, sessionReloadTick, currentPage]);

  const handleSecureLogout = async () => {
    try {
      await authFetch('/api/v1/auth/log-logout', { method: 'POST' });
    } catch (e) {}

    clearAuthSession();
    setCurrentUser(null);
    window.location.reload();
  };

  const downloadWithAuth = async (url, fallbackFilename) => {
    try {
      const response = await authFetch(url, { method: 'GET' });
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || `Export failed (HTTP ${response.status})`);
      }

      const disposition = response.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const filename = match?.[1]?.trim() || fallbackFilename;

      const blob = await response.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.style.display = 'none';
      link.href = downloadUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();

      setTimeout(() => {
        document.body.removeChild(link);
        window.URL.revokeObjectURL(downloadUrl);
      }, 2000);
    } catch (error) {
      console.error("Master export failed:", error);
      alert(`Master Export Failed: ${error.message}`);
    }
  };

  const handleMasterExport = async (scope, value) => {
    let url = `/api/v1/export-master`;
    if (scope && value && scope !== 'all') {
      url = `/api/v1/reports/export?timeframe=all&scope=${scope}&value=${encodeURIComponent(value)}`;
    }

    const todayStr = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().split('T')[0];
    await downloadWithAuth(url, `SECURE_MASTER_DATABASE_${todayStr}.zip`);
  };

  const handleAcknowledgeComm = (commId) => {
    setAdminCommsData(prevData => {
      if (Array.isArray(prevData)) {
        return prevData.map(c => c.id === commId ? { ...c, acknowledged: true } : c);
      } else if (prevData && typeof prevData === 'object') {
        const listKey = Array.isArray(prevData.data) ? 'data' : Array.isArray(prevData.items) ? 'items' : null;
        if (listKey) {
          return {
            ...prevData,
            [listKey]: prevData[listKey].map(c => c.id === commId ? { ...c, acknowledged: true } : c)
          };
        }
      }
      return prevData;
    });
  };

  const handleClearAllPings = () => {
    setAdminCommsData({ hasUnread: false });
  };

  const defaultHomePage = isChargeOfficeAccount(currentUser) ? 'charge_office_handover' : 'home';

  const handlePageChange = (pageId, pushHistory = true) => {
    const resolvedPage =
      isChargeOfficeAccount(currentUser) && pageId === 'home'
        ? 'charge_office_handover'
        : pageId;

    setCurrentPage(resolvedPage);
    setIsViewingConsolidated(false);
    setIsViewingHR(false);
    if (pushHistory && typeof window !== 'undefined') {
      try {
        window.history.pushState({ page: resolvedPage }, '', window.location.pathname);
      } catch (e) {}
    }
  };

  // 🟢 MOBILE HARDWARE/BROWSER BACK-BUTTON GUARD
  useEffect(() => {
    if (!currentUser) return;

    try {
      window.history.replaceState({ page: currentPage }, '', window.location.pathname);
    } catch (e) {}

    const handlePopState = (event) => {
      if (isViewingConsolidated || isViewingHR) {
        setIsViewingConsolidated(false);
        setIsViewingHR(false);
        try {
          window.history.pushState({ page: currentPage }, '', window.location.pathname);
        } catch (e) {}
        return;
      }

      const targetPage = event.state?.page || defaultHomePage;
      if (currentPage !== defaultHomePage) {
        handlePageChange(targetPage === currentPage ? defaultHomePage : targetPage, false);
        return;
      }

      try {
        window.history.pushState({ page: defaultHomePage }, '', window.location.pathname);
      } catch (e) {}
    };

    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [currentUser, currentPage, defaultHomePage, isViewingConsolidated, isViewingHR]);


  const renderPage = () => {
    if (isChargeOfficeAccount(currentUser) && !CHARGE_OFFICE_ALLOWED_PAGES.has(currentPage)) {
      return (
        <ErrorBoundary>
          <ChargeOfficeHandover
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            isReadOnlyObserver={isReadOnlyObserver}
            onOpenCanine={(handoff = null) => {
              setCanineHandoff(handoff);
              handlePageChange('canine');
            }}
          />
        </ErrorBoundary>
      );
    }

    const canViewGlobal = canViewGlobalJurisdiction(currentUser);

    switch (currentPage) {
      case 'home':  
        return checkClearance(currentUser, 'acc_home', true) ? (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        ) : null;

      case 'reports':  
        return checkClearance(currentUser, 'acc_crime', true) ? (
          <ErrorBoundary>
            <CrimeIncidentRegistry 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal}
              isReadOnlyObserver={isReadOnlyObserver}
              setCurrentPage={handlePageChange}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'statistics':  
        return checkClearance(currentUser, 'acc_ops', true) ? (
          <ErrorBoundary>
            <Statistics 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal} 
              stats={stats} 
              setStats={setStats}
              isReadOnlyObserver={isReadOnlyObserver}
              setCurrentPage={handlePageChange}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'success':
      case 'stories':  
        return checkClearance(currentUser, 'acc_stories', true) ? (
          <ErrorBoundary>
            <SuccessStories 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal} 
              stories={stories} 
              setStories={setStories}
              isReadOnlyObserver={isReadOnlyObserver}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'establishments':  
        return checkClearance(currentUser, 'acc_est', true) ? (
          <ErrorBoundary>
            <Establishments 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal} 
              establishments={establishments} 
              setEstablishments={setEstablishments}
              isReadOnlyObserver={isReadOnlyObserver}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'analytics':  
        return checkClearance(currentUser, 'acc_analytics', true) ? (
          <ErrorBoundary>
            <AnalyticsDashboard 
              nominalRolls={Nominal_Rolls} 
              crimeRegistry={reports} 
              successStories={stories} 
              operationalStats={stats} 
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'nominal-roll':  
        return checkClearance(currentUser, 'acc_hr', true) ? (
          <ErrorBoundary>
            <Nominal_Roll 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal} 
              Nominal_Rolls={Nominal_Rolls} 
              setNominal_Rolls={setNominal_Rolls} 
              Nominal_Roll_archives={Nominal_Roll_archives} 
              setNominal_Roll_archives={setNominal_Roll_archives} 
              isReadOnlyObserver={isReadOnlyObserver}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'reports_hub':  
        return checkClearance(currentUser, 'acc_documents', true) ? (
          <ErrorBoundary>
            <WordReportUpload 
              currentUser={currentUser} 
              generalDocs={generalDocs}
              setGeneralDocs={setGeneralDocs}
              isReadOnlyObserver={isReadOnlyObserver}
              setCurrentPage={handlePageChange}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        ); 

      case 'lockup-matrix':
        return checkClearance(currentUser, 'acc_lockup', true) ? (
          <ErrorBoundary>
            <div className="p-4 md:p-6 max-w-[1600px] mx-auto">
              <LockupMatrixLedger
                lockupEntries={reports}
                allTimeLockupTotal={grandTotals.displayTotal}
                onClose={() =>
                  handlePageChange(
                    isChargeOfficeAccount(currentUser) ? 'charge_office_handover' : 'home'
                  )
                }
                selectedRegion={currentUser?.region || 'ALL REGIONS'}
                selectedStation={currentUser?.station || 'ALL STATIONS'}
                currentUser={currentUser}
                onRefreshData={() => window.location.reload()}
              />
            </div>
          </ErrorBoundary>
        ) : (
          <HomeDashboard currentUser={currentUser} setCurrentPage={handlePageChange} />
        );

      case 'ai_console':
        return checkClearance(currentUser, 'acc_ai', false) ? (
          <ErrorBoundary>
            <AICommandConsole 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal}
              onBack={() => handlePageChange('home')}
              onNavigate={handlePageChange}
            />

          </ErrorBoundary>
        ) : (
          <HomeDashboard currentUser={currentUser} setCurrentPage={handlePageChange} />
        );

      case 'approvals':  
        return checkClearance(currentUser, 'acc_approvals', ['ADMIN', 'SUPER_ADMIN', 'RPC', 'Deputy Commander', 'ASSISTANT_SUPER_ADMIN'].includes(currentUser.role)) ? (
          <ErrorBoundary>
            <AdminApprovals 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal}
              canViewGlobalActive={canViewGlobal}
              setCurrentPage={handlePageChange}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        ); 


      case 'profile':  
        return checkClearance(currentUser, 'acc_profile', true) ? (
          <ErrorBoundary>
            <AdminProfile 
              currentUser={currentUser} 
              setCurrentUser={setCurrentUser} 
              setCurrentPage={handlePageChange}
              onLogout={handleSecureLogout}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'Admin_Communication':  
        return checkClearance(currentUser, 'acc_comms', true) ? (
          <ErrorBoundary>
            <Admin_Communication 
              currentUser={currentUser} 
              users={users} 
              setCurrentPage={handlePageChange} 
              onAcknowledgeComm={handleAcknowledgeComm}
              onMarkAllRead={handleClearAllPings} 
              initialTab={commDefaultTab} 
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'exhibits':  
        return checkClearance(currentUser, 'acc_exhibits', true) ? (
          <ErrorBoundary>
            <ExhibitsRegistry 
              currentUser={currentUser} 
              canViewGlobal={canViewGlobal}
              isReadOnlyObserver={isReadOnlyObserver}
              setCurrentPage={handlePageChange} 
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );

      case 'charge_office_handover':
        return canAccessChargeOfficeHandover(currentUser) ? (
          <ErrorBoundary>
          <ChargeOfficeHandover
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            isReadOnlyObserver={isReadOnlyObserver}
            onOpenCanine={(handoff = null) => {
              setCanineHandoff(handoff);
              handlePageChange('canine');
            }}
          />
          </ErrorBoundary>
        ) : (
          <HomeDashboard
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            onMasterExport={handleMasterExport}
            onViewConsolidated={handleViewConsolidated}
            adminCommsData={adminCommsData}
            onAcknowledgeComm={handleAcknowledgeComm}
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }}
          />
        );

      case 'eru_999':
        return checkClearance(currentUser, 'acc_eru_999', true) ? (
          <ErrorBoundary>
            <Eru999
              currentUser={currentUser}
              canViewGlobal={canViewGlobal}
              isReadOnlyObserver={isReadOnlyObserver}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            onMasterExport={handleMasterExport}
            onViewConsolidated={handleViewConsolidated}
            adminCommsData={adminCommsData}
            onAcknowledgeComm={handleAcknowledgeComm}
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }}
          />
        );

      case 'interop':
        return canAccessInterop(currentUser) ? (
          <ErrorBoundary>
            <InteropHubPage
              currentUser={currentUser}
              canViewGlobal={canViewGlobal}
              isReadOnlyObserver={isReadOnlyObserver}
              setCurrentPage={handlePageChange}
            />
          </ErrorBoundary>
        ) : (
          <HomeDashboard
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            onMasterExport={handleMasterExport}
            onViewConsolidated={handleViewConsolidated}
            adminCommsData={adminCommsData}
            onAcknowledgeComm={handleAcknowledgeComm}
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }}
          />
        );

      case 'events_management':
        return canAccessEvents(currentUser) ? (
          <ErrorBoundary>
            <EventsManagement currentUser={currentUser} />
          </ErrorBoundary>
        ) : (
          <HomeDashboard
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            onMasterExport={handleMasterExport}
            onViewConsolidated={handleViewConsolidated}
            adminCommsData={adminCommsData}
            onAcknowledgeComm={handleAcknowledgeComm}
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }}
          />
        );

      case 'canine':
        return canAccessCanine(currentUser) ? (
          <ErrorBoundary>
            <div className="p-4 md:p-6 max-w-[1600px] mx-auto">
              <CanineOperationsTab
                currentUser={currentUser}
                canCreate={!isReadOnlyObserver}
                setCurrentPage={handlePageChange}
                chargeOfficeHandoff={canineHandoff}
                onClearHandoff={() => setCanineHandoff(null)}
              />
            </div>
          </ErrorBoundary>
        ) : (
          <HomeDashboard
            currentUser={currentUser}
            setCurrentPage={handlePageChange}
            onMasterExport={handleMasterExport}
            onViewConsolidated={handleViewConsolidated}
            adminCommsData={adminCommsData}
            onAcknowledgeComm={handleAcknowledgeComm}
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }}
          />
        );

      default:  
        return (
          <HomeDashboard 
            currentUser={currentUser} 
            setCurrentPage={handlePageChange} 
            onMasterExport={handleMasterExport} 
            onViewConsolidated={handleViewConsolidated} 
            adminCommsData={adminCommsData} 
            onAcknowledgeComm={handleAcknowledgeComm} 
            onOpenInbox={() => { setCommDefaultTab('INBOX'); handlePageChange('Admin_Communication'); }} 
          />
        );
    }
  };  

  const handleViewHRReport = async () => {
    try {
      const res = await authFetch('/api/v1/reports/establishments-json');
      if (!res.ok) throw new Error("Security clearance rejected or server error.");
      const data = await res.json(); 
      setHrLedgerData(data); 
      setIsViewingHR(true);
    } catch (err) { 
      alert("Cannot load HR ledger data. Ensure your session is active and you have network connectivity."); 
    }
  };

  const handleViewConsolidated = async () => {
    setIsViewingHR(false);
    const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().split('T')[0];
    const lastWeek = new Date(); 
    lastWeek.setDate(lastWeek.getDate() - 30);
    const start = lastWeek.toISOString().split('T')[0];

    try {
      const response = await authFetch(`/api/v1/reports/consolidated-ledger?start_date=${start}&end_date=${today}`);
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || `Server status ${response.status}`);
      }
      const result = await response.json(); 
      
      setConsolidatedData(result.data || {});
      setIsViewingConsolidated(true);
    } catch (err) { 
      console.error("Consolidated Ledger load error:", err);
      alert(`Failed to load Consolidated Ledger: ${err.message}`); 
    }
  };

  if (isInitializing) return <h2 style={{ textAlign: 'center', marginTop: '20vh' }}>Verifying Officer Clearance...</h2>;

  if (currentUser && !currentUser.region) {
    clearAuthSession();
    setCurrentUser(null);
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-slate-50">
        <h2 className="text-2xl font-bold text-red-600 mb-2">Ghost Session Detected</h2>
        <p className="text-slate-600 mb-6">Corrupted session state detected. Click below to restart safely.</p>
        <button onClick={() => window.location.reload()} className="px-6 py-3 bg-blue-700 text-white font-bold rounded-lg shadow-md hover:bg-blue-800 cursor-pointer">Force Clear & Restart App</button>
      </div>
    );
  }

  if ((!currentUser || !hasValidSession()) && !sessionExpiredLock) {
    return (
      <LoginScreen  
        onLogin={(user) => {
          setCurrentPage(isChargeOfficeAccount(user) ? 'charge_office_handover' : 'home');
          setCurrentUser(user);
          authFetch('/api/v1/system/log-session', { 
            method: 'POST', 
            body: JSON.stringify({ fnum: user.fnum }) 
          }).catch(e => console.error(e));
        }} 
        onForgot={() => {}} 
        onSignup={(u) => setPendingUsers([...pendingUsers, u])} 
        pendingUsers={pendingUsers} 
        activeUsers={users} 
      />
    );
  }

  if (isChargeOfficeAccount(currentUser) && !currentUser?.is_desk_verified) {
    return (
      <DeskConfirmationGate
        currentUser={currentUser}
        onLogout={handleSecureLogout}
        onVerified={(verifiedSession) => {
          setCurrentUser((prev) => ({
            ...prev,
            is_desk_verified: true,
            desk_verification_required: false,
            charge_office: verifiedSession,
          }));
          setCurrentPage('charge_office_handover');
        }}
      />
    );
  }

  const handleGenerateHRReport = async () => {
    try {
      const response = await authFetch('/api/v1/hr/export-ledger'); 
      
      if (!response.ok) {
        throw new Error("Failed to securely generate the export.");
      }

      const blob = await response.blob();
      
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', 'SECURE_HR_LEDGER.zip'); 
      
      document.body.appendChild(link);
      link.click();
      link.parentNode.removeChild(link);
      window.URL.revokeObjectURL(url);
      
      alert("Export successful. Please use your exact Force Number to decrypt the ZIP file.");
      
    } catch (error) {
      console.error("Export Error:", error);
      alert("Command Error: Failed to download the HR Ledger.");
    }
  };

  const handleUpdateUserRole = async (fnum, newRole, newPermissions) => {
    setUsers(users.map(u => u.fnum === fnum ? { ...u, role: newRole, permissions: newPermissions } : u));
    try {
      await authFetch(`/api/v1/users/${fnum}/access`, { 
        method: "PUT", 
        body: JSON.stringify({ role: newRole, permissions: newPermissions }) 
      });
    } catch (err) { 
      console.error("Failed to save permissions to database:", err); 
    }
  };

  const handleRevokeUser = async (fnum) => {
    const reason = window.prompt(`Please state the official reason for revoking access for ${fnum}:`);
    if (reason === null) return; 
    if (reason.trim() === '') return alert("An official reason is mandatory to revoke a user's access.");

    try {
      await authFetch(`/api/v1/users/${encodeURIComponent(fnum)}/revoke?reason=${encodeURIComponent(reason)}`, {
        method: "DELETE"
      });
      setUsers(users.filter(u => u.fnum !== fnum));
      alert(`Access revoked for ${fnum}. Reason logged in Audit Trail.`);
    } catch (err) { 
      console.error("Failed to revoke user:", err); 
    }
  };

  return (
    <>
      <DashboardLayout 
        currentUser={currentUser} 
        currentPage={currentPage} 
        setCurrentPage={handlePageChange} 
        onLogout={handleSecureLogout}
        onUpdateUserRole={handleUpdateUserRole} 
        onRevokeUser={handleRevokeUser} 
        users={users} 
        adminCommsData={adminCommsData}
        onViewConsolidated={handleViewConsolidated} 
        onViewHRReport={handleViewHRReport} 
        onGenerateHRReport={handleGenerateHRReport}
        lastActivityRef={lastActivityRef}
      >

        {isViewingConsolidated && (
          <ConsolidatedLedger 
            data={consolidatedData} 
            reports={consolidatedData?.crimes || []} 
            stats={stats} 
            stories={stories} 
            currentUser={currentUser}
            onClose={() => setIsViewingConsolidated(false)} 
          />
        )}
        
        {isViewingHR && hrLedgerData && (
          <HrEstablishmentsLedger 
            data={hrLedgerData} 
            onClose={() => setIsViewingHR(false)} 
            currentUser={currentUser} 
            onUploadSuccess={() => window.location.reload()} 
          />
        )}
        
        <div className={(isViewingConsolidated || isViewingHR) ? 'hidden' : 'block w-full h-full'}>
          {isChargeOfficeAccount(currentUser) && currentPage !== 'charge_office_handover' && (
            <div className="sticky top-0 z-40 px-4 pt-3 pb-2 bg-gray-50/95 dark:bg-slate-950/95 backdrop-blur-sm border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
              <button
                type="button"
                onClick={() => handlePageChange('charge_office_handover')}
                className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-slate-900 hover:bg-blue-700 text-white text-xs font-extrabold uppercase tracking-wider shadow-sm cursor-pointer transition-colors"
              >
                <ArrowLeft size={15} className="text-amber-400" />
                Back to Charge Office Handover
              </button>
              <span className="text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase hidden sm:inline">
                {currentUser?.station} • Charge Office Terminal
              </span>
            </div>
          )}
          {renderPage()}
        </div>


        <SystemAssistant 
          currentUser={currentUser} 
          canViewGlobal={canViewGlobalJurisdiction(currentUser)} 
          onNavigate={handlePageChange}
          onClose={() => {}} 
        />

      </DashboardLayout>

      <WorkspaceSecurityCurtain
        currentUser={currentUser}
        onSessionContinued={() => {
          lastActivityRef.current = Date.now();
          fetchBackoffUntilRef.current = 0;
          fetchInFlightRef.current = false;
          setSessionReloadTick((t) => t + 1);
       }}
      />

    </>
  );
};

export default App;
