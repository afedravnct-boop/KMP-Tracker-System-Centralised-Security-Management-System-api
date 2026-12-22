// src/components/AdminApprovals.jsx
import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { 
  Shield, CheckCircle, AlertTriangle, X, Lock, Unlock, 
  Users, RefreshCw, KeyRound, UserCheck, FileText, Globe, CheckSquare, Square, Loader2, 
  Eye, XCircle, UserPlus, Camera, Filter, ArrowRight, Power, Search, Award, Trash2, Clock, Send, History, Activity, Archive
} from 'lucide-react';
import { stripHtmlTags } from "./helpers";
import { authFetch, hasValidSession } from './api';

import AuditLogDossierModal from './AuditLogDossierModal';
import AccountActivityHistoryTab from './AccountActivityHistoryTab';
import ExportIntegrityVerifier from './components/ExportIntegrityVerifier';
import ColdArchiveVault from './components/ColdArchiveVault';

import { 
  HRModificationModal, LockdownMatrixModal, RevocationModal, ToggleSwitch 
} from './AdminModals';

import { 
  TOP_TIER_ROLES, getRoleWeight, canModifyUser, 
  grantExpressAccess, CLEARANCE_MATRIX_COLS, formatOfficerHeader,
  canManageInteropAccess, isChargeOfficeAccount, buildRevokedInteropPermissions 
} from './adminUtils';

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "FLYING SQUAD", "CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU"]
};

const isStationEquivalent = (statA, statB) => {
  const a = stripHtmlTags(statA || '').trim().toUpperCase();
  const b = stripHtmlTags(statB || '').trim().toUpperCase();
  if (!a || !b) return false;
  if (a === b) return true;
  const cleanA = a.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');
  const cleanB = b.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');
  return cleanA === cleanB && cleanA.length > 0;
};

const hasDefaultEru999Access = (user) => {
  if (!user) return false;
  const role = stripHtmlTags(user.role || '').trim().toUpperCase();
  const pos = stripHtmlTags(user.position || '').trim().toUpperCase();
  const stn = stripHtmlTags(user.station || '').trim().toUpperCase();
  const fnum = stripHtmlTags(user.fnum || '').trim().toUpperCase();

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

const canGrantEru999Clearance = (actor) => {
  if (!actor) return false;
  const role = stripHtmlTags(actor.role || '').trim().toUpperCase();
  const pos = stripHtmlTags(actor.position || '').trim().toUpperCase();
  const fnum = stripHtmlTags(actor.fnum || '').trim().toUpperCase();
  return (
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'RPC', 'DEPUTY_RPC', 'D_RPC', 'DEPUTY COMMANDER'].includes(role) ||
    fnum.includes('A/2408') ||
    pos.includes('KMP COMMANDER') ||
    pos.includes('DEPUTY KMP COMMANDER') ||
    pos.includes('KMP ADMIN') ||
    pos.includes('RPC') ||
    pos.includes('ERU') ||
    pos.includes('999')
  );
};

const canAccessExportForensics = (user) => {
  if (!user || isChargeOfficeAccount(user)) return false;
  const role = stripHtmlTags(user.role || '').trim().toUpperCase();
  const pos = stripHtmlTags(user.position || '').trim().toUpperCase();
  const fnum = stripHtmlTags(user.fnum || '').trim().toUpperCase();

  if (fnum === 'A/2408' || ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'IGP', 'DIGP'].includes(role)) return true;
  if (
    ['RPC', 'DEPUTY_RPC', 'D_RPC', 'DEPUTY COMMANDER'].includes(role) ||
    pos.includes('RPC') ||
    pos.includes('REGIONAL COMMANDER') ||
    pos.includes('DEPUTY COMMANDER')
  ) return true;
  if (
    pos.includes('KMP COMMANDER') ||
    pos.includes('DEPUTY KMP COMMANDER') ||
    pos.includes('KMP ADMIN') ||
    pos.includes('DIRECTOR')
  ) return true;

  return false;
};

const isColdArchiveLockedBySuperAdmin = (user) => {
  if (!user) return false;
  const p = user.permissions || {};
  if (p.cold_archive_revoked_by_super_admin === true) return true;
  const lockInfo = p._clearance_locks?.acc_cold_archive;
  if (!lockInfo) return false;
  const revokerRole = stripHtmlTags(lockInfo.revoked_by_role || '').trim().toUpperCase();
  const revokerFnum = stripHtmlTags(lockInfo.revoked_by_fnum || '').trim().toUpperCase();
  return revokerRole === 'SUPER_ADMIN' || revokerFnum.includes('A/2408');
};

const canAccessColdArchive = (user) => {
  if (!user || isChargeOfficeAccount(user)) return false;
  const role = stripHtmlTags(user.role || '').trim().toUpperCase();
  const pos = stripHtmlTags(user.position || '').trim().toUpperCase();
  const fnum = stripHtmlTags(user.fnum || '').trim().toUpperCase();
  const p = user.permissions || {};

  const isSA = role === 'SUPER_ADMIN' || pos.includes('SUPER ADMIN') || fnum.includes('A/2408');
  if (isColdArchiveLockedBySuperAdmin(user) && !isSA) return false;
  if (isSA || role === 'ASSISTANT_SUPER_ADMIN' || pos.includes('ASSISTANT SUPER ADMIN')) return true;

  const topTierRoles = [
    'REGIONAL_ADMIN', 'RPC', 'DEPUTY_RPC', 'ADMIN_KMP',
    'KMP_ADMIN', 'KMP_COMMANDER', 'DEPUTY_KMP_COMMANDER'
  ];
  const topTierMarkers = [
    'REGIONAL ADMIN', 'RPC', 'DEPUTY RPC', 'KMP ADMIN', 'ADMIN KMP',
    'DEPUTY KMP COMMANDER', 'DRP KMP COMDR', 'KMP COMDR', 'KMP COMD',
    'KMP COMMANDER', 'KMP CID', 'DATA OFFICER KMP CID'
  ];

  if (topTierRoles.includes(role) || topTierMarkers.some((m) => pos.includes(m))) {
    return p.acc_cold_archive !== false;
  }

  return p.acc_cold_archive === true;
};

const SignupDossierModal = ({ user, onClose, isProcessingAction, handleRejectUser, handleApproveUser, handleRegrantAccess, handlePermanentDelete, isSuperAdmin, isReadOnlyObserver }) => {
  if (!user) return null;
  const isRevoked = user.role === 'REVOKED' || user.is_approved === false;

  return (
    <div className="fixed inset-0 bg-black/80 z-[99999] flex items-center justify-center p-4 animate-in fade-in">
      <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-2xl overflow-hidden shadow-2xl text-white">
        <div className="bg-slate-950 px-6 py-4 flex justify-between items-center border-b border-slate-800">
          <h3 className="font-extrabold text-sm uppercase tracking-wider flex items-center">
            📋 Officer Dossier — {formatOfficerHeader(user)}
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer"><X size={18}/></button>
        </div>
        
        <div className="p-6 space-y-4 max-h-[75vh] overflow-y-auto custom-scrollbar text-xs">
          <div className="flex items-center space-x-4 bg-slate-800/80 p-4 rounded-xl border border-slate-700">
            {user.profile_photo_path ? (
              <img src={user.profile_photo_path} alt="Mugshot" className="w-16 h-16 rounded-full object-cover border-2 border-blue-500 shadow-md shrink-0" />
            ) : (
              <div className="w-16 h-16 bg-blue-600 rounded-full flex items-center justify-center font-bold text-2xl shrink-0">{user.name?.charAt(0) || 'U'}</div>
            )}
            <div>
              <h4 className="text-sm font-extrabold uppercase">{user.rank} {user.name}</h4>
              <p className="text-blue-400 font-mono text-xs mt-0.5">F/NO: {user.fnum} | IPPS: {user.ipps || 'N/A'}</p>
              <p className="text-slate-400 text-[11px] mt-0.5">Role Tier: <span className="text-yellow-400 font-bold uppercase">{user.role}</span></p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4 bg-slate-800/40 p-4 rounded-xl border border-slate-700">
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">NIN</span><span className="font-mono font-bold">{user.nin || 'N/A'}</span></div>
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Gender</span><span className="font-bold">{user.sex || 'MALE'}</span></div>
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Station / Region</span><span className="font-bold text-blue-300">{user.station} / {user.region}</span></div>
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Position</span><span className="font-bold">{user.position || 'N/A'}</span></div>
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Email</span><span className="font-bold">{user.email || 'N/A'}</span></div>
            <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Contact Phone</span><span className="font-bold">{user.phone || 'N/A'}</span></div>
          </div>
        </div>

        <div className="bg-slate-950 px-6 py-4 border-t border-slate-800 flex justify-end space-x-3">
          <button onClick={onClose} className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl font-bold text-xs cursor-pointer">Close Dossier</button>
          {!isReadOnlyObserver && (
            isRevoked ? (
              <>
                <button onClick={() => { handleRegrantAccess(user.fnum, user.name); onClose(); }} className="px-4 py-2 bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl font-bold text-xs cursor-pointer flex items-center">
                  <Unlock size={14} className="mr-1.5"/> Restore Access
                </button>
                {isSuperAdmin && (
                  <button onClick={() => { handlePermanentDelete(user.fnum, user.name); onClose(); }} className="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-xl font-bold text-xs cursor-pointer flex items-center">
                    <Trash2 size={14} className="mr-1.5"/> Purge Record
                  </button>
                )}
              </>
            ) : (
              user.is_approved === false ? (
                <>
                  <button onClick={() => handleRejectUser(user)} disabled={isProcessingAction} className="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-xl font-bold text-xs cursor-pointer">Reject</button>
                  <button onClick={() => handleApproveUser(user)} disabled={isProcessingAction} className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-bold text-xs cursor-pointer">Approve Authorization</button>
                </>
              ) : null
            )
          )}
        </div>
      </div>
    </div>
  );
};

const TransferDossierModal = ({ req, onClose, handleReviewRequest, isReadOnlyObserver }) => {
  if (!req) return null;
  return (
    <div className="fixed inset-0 bg-black/80 z-[99999] flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-2xl overflow-hidden shadow-2xl text-white">
        <div className="bg-slate-950 px-6 py-4 flex justify-between items-center border-b border-slate-800">
          <h3 className="font-extrabold text-sm uppercase tracking-wider flex items-center">
            🔄 HR Transfer & History Trail — {formatOfficerHeader({ fnum: req.fnum, rank: req.current_rank, name: req.current_name })}
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer"><X size={18}/></button>
        </div>
        <div className="p-6 space-y-5 max-h-[75vh] overflow-y-auto custom-scrollbar text-xs">
          <div className="bg-slate-950/80 p-3.5 rounded-xl border border-slate-800 flex flex-col sm:flex-row justify-between items-start sm:items-center gap-2 text-[11px]">
            <div className="flex items-center text-slate-300"><Clock size={14} className="mr-1.5 text-amber-400" /><span>Initiated On: <strong className="text-white font-mono">{req.created_at || 'N/A'}</strong></span></div>
            <div className="flex items-center text-slate-300"><Shield size={14} className="mr-1.5 text-blue-400" /><span>Review Status: <strong className="text-yellow-400 uppercase">{req.status || 'PENDING'}</strong></span></div>
            {req.reviewed_by && (
              <div className="w-full pt-2 sm:pt-0 sm:w-auto border-t sm:border-t-0 border-slate-800 text-slate-300"><span>Approved By: <strong className="text-emerald-400">{req.reviewed_by}</strong> ({req.reviewed_at || 'Recorded'})</span></div>
            )}
          </div>
          <div>
            <h4 className="text-[11px] font-extrabold text-slate-400 uppercase tracking-wider mb-2">Previous Baseline Deployment (Origin)</h4>
            <div className="grid grid-cols-2 gap-4 bg-slate-800/60 p-4 rounded-xl border border-slate-700">
              <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Force Number (F/No)</span><span className="font-mono font-bold text-sm text-blue-400">{req.fnum}</span></div>
              <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Officer Name</span><span className="font-bold text-sm">{req.current_name || 'N/A'}</span></div>
              <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Officer Rank</span><span className="font-bold text-sm">{req.current_rank || 'N/A'}</span></div>
              <div><span className="text-slate-400 block text-[10px] uppercase font-bold">Origin Station / Region</span><span className="font-bold">{req.current_station || 'N/A'} / {req.current_region || 'N/A'}</span></div>
            </div>
          </div>
          <div>
            <h4 className="text-[11px] font-extrabold text-amber-400 uppercase tracking-wider mb-2">Requested Deployment Changes (Destination)</h4>
            <div className="grid grid-cols-2 gap-4 bg-amber-950/20 p-4 rounded-xl border border-amber-600/30">
              <div><span className="text-amber-400/70 block text-[10px] uppercase font-bold">Target Force No.</span><span className="font-mono font-bold text-sm text-amber-300">{req.requested_fnum || req.fnum}</span></div>
              <div><span className="text-amber-400/70 block text-[10px] uppercase font-bold">Target Name</span><span className="font-bold text-sm">{req.requested_name || req.current_name || 'N/A'}</span></div>
              <div><span className="text-amber-400/70 block text-[10px] uppercase font-bold">Target Rank</span><span className="font-bold text-sm">{req.requested_rank || req.current_rank || 'N/A'}</span></div>
              <div><span className="text-amber-400/70 block text-[10px] uppercase font-bold">Target Station / Region</span><span className="font-bold text-amber-200">{req.requested_station || 'N/A'} / {req.requested_region || 'N/A'}</span></div>
            </div>
          </div>
        </div>
        <div className="bg-slate-950 px-6 py-4 border-t border-slate-800 flex justify-end space-x-3">
          <button onClick={onClose} className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl font-bold text-xs cursor-pointer">Close Dossier</button>
          {!isReadOnlyObserver && req.status !== 'APPROVED' && (
            <>
              <button onClick={() => { handleReviewRequest(req.id || req.sn, "REJECTED"); onClose(); }} className="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-xl font-bold text-xs cursor-pointer">Reject Transfer</button>
              <button onClick={() => { handleReviewRequest(req.id || req.sn, "APPROVED"); onClose(); }} className="px-4 py-2 bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl font-bold text-xs cursor-pointer">Approve Transfer</button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const BriefingPreviewModal = ({ isOpen, onClose, onDispatch, isDispatching }) => {
  const [briefType, setBriefType] = useState("ALL");
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-black/80 z-[99999] flex items-center justify-center p-4 animate-in fade-in duration-200">
      <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-lg overflow-hidden shadow-2xl text-white">
        <div className="bg-slate-950 px-6 py-4 border-b border-slate-800 flex justify-between items-center">
          <h3 className="font-extrabold uppercase flex items-center text-blue-400 tracking-wider">
            <Send className="w-4 h-4 mr-2" /> Dispatch Tactical Briefing
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white"><X size={18}/></button>
        </div>
        <div className="p-6 space-y-5">
          <p className="text-xs text-slate-300 leading-relaxed">
            This action will immediately compile and dispatch filtered Situation Reports (SITREPs) to all active commanders via email.
          </p>
          <div>
            <label className="block text-[10px] font-bold uppercase text-slate-400 mb-1.5">Select Briefing Focus</label>
            <select 
              value={briefType} 
              onChange={e => setBriefType(e.target.value)} 
              className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-sm font-bold text-white outline-none focus:border-blue-500 cursor-pointer"
            >
              <option value="ALL">General Matrix (All Crimes & Stats)</option>
              <option value="ROBBERIES">Robberies & Aggravated Offences Only</option>
              <option value="AGRIC_CRIMES">Agricultural Crimes Only</option>
              <option value="SUDDEN_DEATHS">Sudden Deaths & Homicides Only</option>
              <option value="ARRESTS">Lock-ups & Arrests Matrix Only</option>
            </select>
          </div>
          <div className="bg-slate-800/50 p-4 rounded-xl border border-slate-700 shadow-inner">
            <h4 className="text-[10px] uppercase font-black text-amber-400 mb-2 tracking-wider">Email Dispatch Preview</h4>
            <div className="text-xs text-slate-300 font-mono space-y-2">
              <p><strong className="text-white">Subject:</strong> {
                briefType === 'ALL' ? 'Weekly Command Briefing & Situation Report' : 
                briefType === 'ROBBERIES' ? 'TACTICAL ALERT: Robberies & Aggravated Offences Report' :
                briefType === 'AGRIC_CRIMES' ? 'TACTICAL ALERT: Agricultural Crimes Report' :
                briefType === 'SUDDEN_DEATHS' ? 'TACTICAL ALERT: Homicides & Sudden Deaths Report' :
                'TACTICAL ALERT: Lock-up & Arrests Summary'
              }</p>
              <hr className="border-slate-700 my-2" />
              <p className="text-emerald-400 leading-relaxed">
                DISPATCH ORIGIN: Manually triggered by YOU. (The automated Monday dispatch will remain distinct).
              </p>
            </div>
          </div>
        </div>
        <div className="bg-slate-950 px-6 py-4 flex justify-end space-x-3 border-t border-slate-800">
          <button onClick={onClose} disabled={isDispatching} className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl font-bold text-xs cursor-pointer transition-colors">Cancel</button>
          <button onClick={() => onDispatch(briefType)} disabled={isDispatching} className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-bold text-xs flex items-center cursor-pointer shadow-lg transition-colors">
            {isDispatching ? <Loader2 className="w-4 h-4 mr-2 animate-spin"/> : <Send className="w-4 h-4 mr-2"/>}
            Confirm & Dispatch
          </button>
        </div>
      </div>
    </div>
  );
};

const UserClearanceDossierModal = ({ user, onClose, currentUser, onUpdatePermissions, onRevokeInterop }) => {
  if (!user) return null;

  const userPerms = user.permissions || {};
  const auditHistory = userPerms._audit_history || [];
  const clearanceLocks = userPerms._clearance_locks || {};

  const actorFnum = (currentUser?.fnum || "").trim().toUpperCase();
  const isPrincipalSuperAdmin = actorFnum === "A/2408" || currentUser?.role === "SUPER_ADMIN";
  const actorRole = (currentUser?.role || "").trim().toUpperCase();
  const actorPos = (currentUser?.position || "").trim().toUpperCase();
  const isHighCommandAiController =
    isPrincipalSuperAdmin ||
    actorRole === "ASSISTANT_SUPER_ADMIN" ||
    actorPos.includes("KMP COMMANDER") ||
    actorPos.includes("DEPUTY KMP COMMANDER") ||
    actorPos.includes("KMP ADMIN");
  const canManageInterop = canManageInteropAccess(currentUser);
  const targetIsChargeOffice = isChargeOfficeAccount(user);
  const isInteropRevoked = Boolean(userPerms.interop_revoked);

  const handleToggleBox = (permKey, currentVal) => {
    const lockInfo = clearanceLocks[permKey];
    if (permKey === 'acc_cold_archive' && isColdArchiveLockedBySuperAdmin(user) && !isPrincipalSuperAdmin) {
      alert("Security Restriction: Cold Archive clearance was revoked by Super Admin. Only Super Admin can reinstate it.");
      return;
    }
    if (lockInfo && lockInfo.revoked_by_fnum?.includes("A/2408") && !isPrincipalSuperAdmin) {
      alert("Security Restriction: This clearance was revoked by Principal Super Admin A/2408. Only A/2408 can reinstate it.");
      return;
    }

    if (onUpdatePermissions) {
      onUpdatePermissions(user.fnum, permKey, !currentVal);
    }
  };

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-[300] flex items-center justify-center p-4 animate-in fade-in">
      <div className="bg-white rounded-2xl shadow-2xl max-w-5xl w-full overflow-hidden border border-slate-300 flex flex-col max-h-[92vh] animate-in zoom-in-95 duration-150 text-slate-900">
        <div className="bg-slate-900 text-white p-4 px-6 flex justify-between items-center shrink-0">
          <h3 className="font-extrabold text-xs uppercase tracking-wider flex items-center">
            <Shield size={16} className="text-emerald-400 mr-2"/> Officer Clearance Dossier & Administrative Audit Trail
          </h3>
          <button onClick={onClose} className="p-1 hover:bg-slate-800 rounded text-slate-400 hover:text-white cursor-pointer"><X size={18}/></button>
        </div>

        <div className="p-6 overflow-y-auto space-y-6 custom-scrollbar flex-1 bg-slate-50 text-xs">
          <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-2xs flex items-center justify-between">
            <div className="flex items-center space-x-4">
              <div className="w-14 h-14 rounded-full bg-slate-100 border-2 border-emerald-500 overflow-hidden shrink-0 flex items-center justify-center shadow-sm">
                {user.profile_photo_path ? (
                  <img src={user.profile_photo_path} alt="Officer" className="w-full h-full object-cover" />
                ) : (
                  <span className="font-black text-lg text-slate-600">{user.name?.charAt(0) || 'U'}</span>
                )}
              </div>
              <div>
                <h4 className="text-sm font-black text-slate-900 uppercase">
                  {user.fnum} {user.rank} {user.name}
                </h4>
                <p className="text-xs font-mono font-bold text-emerald-700">IPPS: {user.ipps || 'N/A'} {user.nin ? `| NIN: ${user.nin}` : ''}</p>
                <p className="text-[11px] text-slate-500 uppercase font-semibold">{user.station} ({user.region})</p>
              </div>
            </div>
            <div className="text-right">
              <span className="px-2.5 py-1 bg-emerald-100 text-emerald-800 font-extrabold rounded-lg text-[10px] uppercase">
                {user.role || 'USER'}
              </span>
            </div>
          </div>

          <div className="bg-white p-5 rounded-xl border border-slate-200 shadow-2xs space-y-3">
            <div className="flex items-center justify-between border-b pb-2">
              <h4 className="font-extrabold text-slate-800 uppercase tracking-wider flex items-center text-xs">
                <Lock size={14} className="mr-1.5 text-blue-600"/> Granular Access Clearances Matrix
              </h4>
              {canManageInterop && !targetIsChargeOffice && user.fnum !== currentUser?.fnum && (
                <button
                  type="button"
                  onClick={() => onRevokeInterop && onRevokeInterop(user)}
                  className={`px-3 py-1 rounded-lg text-[10px] font-extrabold uppercase cursor-pointer ${
                    isInteropRevoked
                      ? 'bg-slate-200 text-slate-700 border border-slate-300'
                      : 'bg-red-600 hover:bg-red-700 text-white'
                  }`}
                >
                  {isInteropRevoked ? 'Interop Turned Off' : 'Turn Off Interop'}
                </button>
              )}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 pt-1">
{CLEARANCE_MATRIX_COLS.filter((col) => !col.interopOnly || canManageInterop).map((col) => {
  const key = col.key;
  const label = col.label;
  const isEruCol = key === 'acc_eru_999';
  const isInteropCol = key === 'acc_interop' || key === 'interop_revoked';
  const hasDefaultEru = isEruCol && hasDefaultEru999Access(user);
  const canManageEru = canGrantEru999Clearance(currentUser);
  const isColdArchiveCol = key === 'acc_cold_archive';
  const isColdArchiveLocked = isColdArchiveCol && isColdArchiveLockedBySuperAdmin(user);

  const isChecked = isEruCol
    ? (hasDefaultEru || Boolean(userPerms[key]))
    : key === 'interop_revoked'
      ? Boolean(userPerms[key])
      : isColdArchiveCol
        ? canAccessColdArchive(user)
        : (userPerms[key] !== false ? (['SUPER_ADMIN', 'ADMIN'].includes(user.role) || Boolean(userPerms[key])) : false);


  const lockInfo = clearanceLocks[key];
  const isLockedByApex = (lockInfo && lockInfo.revoked_by_fnum?.includes("A/2408")) || isColdArchiveLocked;

  const isSelf = user.fnum === currentUser?.fnum;
  const isObserverCol = key === 'global_observer';
  const isOpenCol = key === 'global_open';
  const isAiHrCol = key === 'ai_hr_access' || key === 'ai_hr_confidential';
  const isMutuallyDisabled = (isObserverCol && Boolean(userPerms.global_open)) || (isOpenCol && Boolean(userPerms.global_observer));
  const isDisabled =
    isSelf ||
    isMutuallyDisabled ||
    hasDefaultEru ||
    (isOpenCol && !isPrincipalSuperAdmin) ||
    (isAiHrCol && !isHighCommandAiController) ||
    (isEruCol && !canManageEru) ||
    (isInteropCol && (!canManageInterop || targetIsChargeOffice)) ||
    (isColdArchiveLocked && !isPrincipalSuperAdmin) ||
    (isColdArchiveCol && targetIsChargeOffice);

                return (
                  <div 
                    key={key} 
                    onClick={() => { if (!isDisabled) handleToggleBox(key, isChecked); }}
                    className={`p-3 rounded-xl border flex flex-col justify-between transition-all ${
                      isDisabled 
                        ? 'opacity-60 bg-slate-100 border-slate-200 cursor-not-allowed' 
                        : 'cursor-pointer hover:border-slate-300'
                    } ${
                      isChecked && !isDisabled
                        ? 'bg-emerald-50 border-emerald-300 shadow-xs' 
                        : !isDisabled ? 'bg-slate-50 border-slate-200' : ''
                    }`}
                  >
                    <div className="flex justify-between items-start mb-2">
                      <span className="text-[10px] font-black text-slate-700 leading-tight">{label}</span>
                      <input 
                        type="checkbox" 
                        checked={isChecked} 
                        disabled={isDisabled}
                        onChange={() => {}} 
                        className={`rounded text-emerald-600 h-3.5 w-3.5 ${isDisabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer focus:ring-emerald-500'}`} 
                      />
                    </div>
                    <div className="flex items-center justify-between pt-1 border-t border-slate-200/60 text-[9px]">
                      <span className={isChecked ? 'text-emerald-700 font-bold' : 'text-slate-400 font-medium'}>
                        {hasDefaultEru ? 'EXPRESS DEFAULT' : isChecked ? 'GRANTED' : 'REVOKED'}
                      </span>
                      {isLockedByApex && (
                        <Lock
                          size={10}
                          className="text-red-600"
                          title={
                            isColdArchiveLocked
                              ? "Locked by Super Admin — only Super Admin can reinstate"
                              : "Locked by A/2408"
                          }
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="bg-white p-5 rounded-xl border border-slate-200 shadow-2xs space-y-3">
            <h4 className="font-extrabold text-slate-800 uppercase tracking-wider flex items-center text-xs border-b pb-2">
              <History size={14} className="mr-1.5 text-indigo-600"/> Administrative History & Audit Trail Timeline
            </h4>
            
            <div className="space-y-2.5 max-h-60 overflow-y-auto custom-scrollbar pr-2">
              {auditHistory.length === 0 ? (
                <div className="text-center py-6 text-slate-400 italic">No historical audit events logged for this officer yet.</div>
              ) : (
                auditHistory.map((event, idx) => (
                  <div key={idx} className="bg-slate-50 border border-slate-200 rounded-lg p-3 flex items-start justify-between">
                    <div className="space-y-0.5">
                      <div className="font-bold text-slate-900 uppercase flex items-center">
                        <Activity size={12} className="mr-1.5 text-blue-600" /> {event.action}
                      </div>
                      <div className="text-[11px] text-slate-600 font-medium">{event.details}</div>
                      <div className="text-[9px] text-slate-400 font-mono">Actor FNum: {event.actor}</div>
                    </div>
                    <span className="text-[10px] font-bold text-slate-500 bg-white px-2 py-1 rounded border border-slate-200 shrink-0">
                      {event.timestamp}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>

        </div>

        <div className="bg-white p-4 border-t border-slate-200 flex justify-end shrink-0">
          <button type="button" onClick={onClose} className="px-5 py-2 bg-slate-900 hover:bg-slate-800 text-white rounded-xl text-xs font-bold transition cursor-pointer">
            Close Dossier
          </button>
        </div>
      </div>
    </div>
  );
};

const CreateChargeOfficeModal = ({ isOpen, onClose, onCreated, currentUser }) => {
  const userRole = stripHtmlTags(currentUser?.role || '').trim().toUpperCase();
  const userPos = stripHtmlTags(currentUser?.position || '').trim().toUpperCase();
  const userRegion = stripHtmlTags(currentUser?.region || '').trim().toUpperCase();
  const userStation = stripHtmlTags(currentUser?.station || '').trim().toUpperCase();

  const isGlobalProvisioner =
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(userRole) ||
    (['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegion) &&
      (['ADMIN', 'SYSTEM_MANAGER'].includes(userRole) ||
        userPos.includes('KMP COMMANDER') ||
        userPos.includes('KMP ADMIN')));

  const isRegionalProvisioner =
    !isGlobalProvisioner &&
    (['RPC', 'DEPUTY_RPC', 'D_RPC', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN', 'REGIONAL_HR', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER'].includes(userRole) ||
      userPos.includes('RPC') ||
      userPos.includes('REGIONAL HR') ||
      userPos.includes('REGIONAL ADMIN'));

  const [stationsByRegion, setStationsByRegion] = useState({});
  const [availableRegions, setAvailableRegions] = useState([]);
  const [region, setRegion] = useState('');
  const [station, setStation] = useState('');
  const [division, setDivision] = useState('');
  const [password, setPassword] = useState('');
  const [loadingStations, setLoadingStations] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen) return;

    let cancelled = false;

    const applyFallbackScope = () => {
      const fallbackRegions = isGlobalProvisioner
        ? Object.keys(REGIONAL_HIERARCHY)
        : [userRegion].filter(Boolean);

      const fallbackMap = {};
      fallbackRegions.forEach((reg) => {
        const list = isGlobalProvisioner || isRegionalProvisioner
          ? (REGIONAL_HIERARCHY[reg] || [])
          : [userStation].filter(Boolean);
        fallbackMap[reg] = list.map((s) => ({
          station: s,
          division: s,
          has_charge_office: false,
          existing_fnum: null,
        }));
      });

      const initReg = fallbackRegions[0] || '';
      const initStnObj = fallbackMap[initReg]?.[0] || null;
      setAvailableRegions(fallbackRegions);
      setStationsByRegion(fallbackMap);
      setRegion(initReg);
      setStation(initStnObj?.station || '');
      setDivision(initStnObj?.division || initStnObj?.station || '');
    };

    const loadScopedStations = async () => {
      setLoadingStations(true);
      try {
        const res = await authFetch('/api/v1/admin/charge-office-stations');
        if (!res.ok) throw new Error('Fallback to local regional hierarchy');
        const data = await res.json();
        if (cancelled) return;

        let regs = Array.isArray(data.regions) ? data.regions : [];
        let map = data.stations_by_region || {};

        // Defense-in-depth: strictly lock non-global users to their own region
        if (!isGlobalProvisioner && userRegion) {
          regs = regs.filter((r) => r.trim().toUpperCase() === userRegion);
          if (regs.length === 0) regs = [userRegion];
          map = { [userRegion]: map[userRegion] || [] };
        }

        if (regs.length === 0 || (map[regs[0]] || []).length === 0) {
          applyFallbackScope();
          return;
        }

        const initReg = regs[0];
        const firstUnprovisioned =
          (map[initReg] || []).find((s) => !s.has_charge_office) || map[initReg]?.[0];

        setAvailableRegions(regs);
        setStationsByRegion(map);
        setRegion(initReg);
        setStation(firstUnprovisioned?.station || '');
        setDivision(firstUnprovisioned?.division || firstUnprovisioned?.station || '');
      } catch {
        if (!cancelled) applyFallbackScope();
      } finally {
        if (!cancelled) setLoadingStations(false);
      }
    };

    loadScopedStations();
    return () => {
      cancelled = true;
    };
  }, [isOpen, isGlobalProvisioner, isRegionalProvisioner, userRegion, userStation]);

  if (!isOpen) return null;

  const currentStationList = stationsByRegion[region] || [];
  const selectedStationMeta = currentStationList.find((s) => s.station === station);

  const shortStn = (station || '')
    .replace(/\b(POLICE\s+STATION|POLICE\s+POST|HEADQUARTERS|DIVISION|STATION|HQ|DIV)\b/gi, '')
    .trim();
  const slug = (shortStn || station || '')
    .replace(/[^A-Z0-9]+/gi, '-')
    .replace(/^-|-$/g, '')
    .toUpperCase()
    .slice(0, 14)
    .replace(/-$/g, '');
  const previewFnum = slug ? `CO-${slug}` : 'CO-...';

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!region || !station) return alert('Please select a valid region and station.');
    if (password.length < 8) return alert('Password must be at least 8 characters.');
    setSubmitting(true);
    try {
      const res = await authFetch('/api/v1/admin/create-charge-office', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ region, station, division: division || station, password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to create Charge Office account.');
      alert(`✅ ${data.message}`);
      setPassword('');
      onCreated();
      onClose();
    } catch (err) {
      alert(`❌ ${err.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/80 z-[999999] flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-md p-6 space-y-4 text-white shadow-2xl">
        <div className="flex justify-between items-center border-b border-slate-800 pb-3">
          <h3 className="text-sm font-extrabold uppercase flex items-center gap-2">
            <Shield className="w-4 h-4 text-amber-400" /> Provision Charge Office Desk
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer"><X size={18} /></button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3 text-xs">
          <div className="bg-slate-950 border border-amber-500/40 rounded-lg p-3">
            <span className="text-[10px] uppercase font-bold text-slate-400 block">Generated Desk Login ID</span>
            <span className="font-mono font-black text-sm text-amber-400">{previewFnum}</span>
          </div>

          <div>
            <label className="block text-[10px] font-bold uppercase text-slate-400 mb-1">Region *</label>
            <select
              value={region}
              disabled={!isGlobalProvisioner || loadingStations}
              onChange={(e) => {
                const nextReg = e.target.value;
                const nextList = stationsByRegion[nextReg] || [];
                const nextStn = nextList.find((s) => !s.has_charge_office) || nextList[0];
                setRegion(nextReg);
                setStation(nextStn?.station || '');
                setDivision(nextStn?.division || nextStn?.station || '');
              }}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2 font-bold text-white disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {availableRegions.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[10px] font-bold uppercase text-slate-400 mb-1">Station / Post *</label>
            <select
              value={station}
              disabled={loadingStations || currentStationList.length === 0}
              onChange={(e) => {
                const chosen = currentStationList.find((s) => s.station === e.target.value);
                setStation(e.target.value);
                setDivision(chosen?.division || e.target.value);
              }}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2 font-bold text-white disabled:opacity-60"
            >
              {loadingStations ? (
                <option value="">Loading authorized stations...</option>
              ) : (
                currentStationList.map((s) => (
                  <option key={s.station} value={s.station} disabled={s.has_charge_office}>
                    {s.station}{s.has_charge_office ? ` (Active: ${s.existing_fnum})` : ''}
                  </option>
                ))
              )}
            </select>
          </div>

          <div>
            <label className="block text-[10px] font-bold uppercase text-slate-400 mb-1">Desk Security Key (Password) *</label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Min. 8 characters"
              className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2 text-white"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={onClose} className="px-4 py-2 bg-slate-800 rounded-xl font-bold cursor-pointer">Cancel</button>
            <button
              type="submit"
              disabled={submitting || loadingStations || !station || selectedStationMeta?.has_charge_office}
              className="px-4 py-2 bg-amber-600 hover:bg-amber-500 disabled:opacity-50 rounded-xl font-extrabold uppercase cursor-pointer"
            >
              {submitting ? 'Creating...' : 'Create Desk Account'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};


const AdminApprovals = ({ currentUser, canViewGlobal = false, setCurrentPage, initialTab }) => {
  const [activeTab, setActiveTab] = useState(initialTab ? initialTab.toLowerCase() : null);
  const [matrixView, setMatrixView] = useState('ACTIVE');
   
  const [modRequests, setModRequests] = useState([]);
  const [loadingRequests, setLoadingRequests] = useState(false);
  const [auditLogs, setAuditLogs] = useState([]);
  const [loadingLogs, setLoadingLogs] = useState(false);
  const [realPendingUsers, setRealPendingUsers] = useState([]);
  const [loadingPending, setLoadingPending] = useState(false);
  const [resetRequests, setResetRequests] = useState([]);
  const [loadingResets, setLoadingResets] = useState(false);
  const [allSystemUsers, setAllSystemUsers] = useState([]);
  const [loadingUsers, setLoadingUsers] = useState(false);

  const [selectedPendingUser, setSelectedPendingUser] = useState(null);
  const [selectedClearanceUser, setSelectedClearanceUser] = useState(null);
  const [selectedModRequest, setSelectedModRequest] = useState(null);
  const [selectedAuditLog, setSelectedAuditLog] = useState(null);
  const [viewingPhotoModal, setViewingPhotoModal] = useState(null);
  const [isProcessingAction, setIsProcessingAction] = useState(false);
 
  const [isTriggeringBriefs, setIsTriggeringBriefs] = useState(false);
  const [showBriefingModal, setShowBriefingModal] = useState(false);
  const [showCreateChargeOfficeModal, setShowCreateChargeOfficeModal] = useState(false);

  const [dbQueryStatus, setDbQueryStatus] = useState({
    is_super_admin: false,
    can_toggle_universal: false,
    can_toggle_global: false,
    global_db_query_enabled: true,
    universal_kill_active: false
  });
  const [loadingKillSwitch, setLoadingKillSwitch] = useState(false);

  const [activeLockdownCount, setActiveLockdownCount] = useState(0);
  const [showLockdownModal, setShowLockdownModal] = useState(false);
  const [lockdownRegionFilter, setLockdownRegionFilter] = useState("KMP NORTH");
  const [lockdownData, setLockdownData] = useState({ system: false, regions: {}, stations: {} });
   
  const [searchTerm, setSearchTerm] = useState('');
  const [showDelegationModal, setShowDelegationModal] = useState(false);
  const [delegationSearchTerm, setDelegationSearchTerm] = useState('');
  const [revokePrompt, setRevokePrompt] = useState({ isOpen: false, fnum: null, actionType: null, targetValue: null, permissionKey: null, reason: '' });

  // 🟢 Reduced State to prevent lag. Using DOM IDs for inputs instead.
  const [activeDelegationId, setActiveDelegationId] = useState(null);
  const [isConfiguringBroadcast, setIsConfiguringBroadcast] = useState(false);

  useEffect(() => {
    if (initialTab) {
      setActiveTab(initialTab.toLowerCase());
    }
  }, [initialTab]);

  const activeLockdownSummary = useMemo(() => {
    let list = [];
    if (lockdownData.system) list.push("🚨 SYSTEM-WIDE FULL LOCKDOWN");
    Object.keys(lockdownData.regions).forEach(r => { if (lockdownData.regions[r]) list.push(`⚠️ REGION: ${r}`); });
    Object.keys(lockdownData.stations).forEach(s => { if (lockdownData.stations[s]) list.push(`🔒 STATION: ${s}`); });
    return list;
  }, [lockdownData]);

  const userRoleClean = stripHtmlTags(currentUser?.role || '').toUpperCase();
  const userPosClean = stripHtmlTags(currentUser?.position || '').toUpperCase();
  const userRegClean = stripHtmlTags(currentUser?.region || '').toUpperCase();
  const isSuperAdmin = userRoleClean === 'SUPER_ADMIN';

  const isReadOnlyObserver = currentUser?.permissions?.global_observer === true && !currentUser?.permissions?.global_open && !isSuperAdmin;

  const hasMasterOverride = useMemo(() => {
    const p = currentUser?.permissions || {};
    return isSuperAdmin || p.global_open === true || p.bypass_jurisdiction === true;
  }, [currentUser, isSuperAdmin]);

  const isGlobalTier = hasMasterOverride || isSuperAdmin || 
    userRoleClean === 'ASSISTANT_SUPER_ADMIN' ||
    ['KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN OFFICER'].includes(userPosClean) ||
    currentUser?.permissions?.view_global_roster === true;

  const isRPC = ['RPC', 'DEPUTY_RPC'].includes(userRoleClean) || 
    (userRoleClean === 'SYSTEM_MANAGER' && !isGlobalTier) ||
    userPosClean.includes('RPC') || 
    userPosClean.includes('REGIONAL POLICE COMMANDER');

  const isTopCommand = isGlobalTier || isRPC || 
    ['ASSISTANT_SYSTEM_MANAGER', 'REGIONAL_ADMIN'].includes(userRoleClean) || 
    userPosClean.includes('HR');

  const hasDelegatedApprovalPower = currentUser?.permissions?.can_approve === true || currentUser?.permissions?.system_admin === true;
  const canAccessApprovalsPage = isTopCommand || hasDelegatedApprovalPower || currentUser?.permissions?.acc_approvals === true || isReadOnlyObserver;
  const isPrincipalSuperAdmin =
    isSuperAdmin || stripHtmlTags(currentUser?.fnum || '').toUpperCase().includes('A/2408');

  const isHighCommandAiController =
    isPrincipalSuperAdmin ||
    userRoleClean === 'ASSISTANT_SUPER_ADMIN' ||
    userPosClean.includes('KMP COMMANDER') ||
    userPosClean.includes('DEPUTY KMP COMMANDER') ||
    userPosClean.includes('KMP ADMIN');

  const canToggleKillSwitch = isHighCommandAiController && !isReadOnlyObserver;

  const canViewGlobalActive = canViewGlobal || isGlobalTier || isReadOnlyObserver;
 
  const canTriggerBriefs = 
    ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER'].includes(userRoleClean) ||
    ['PRINCIPAL SUPER ADMIN', 'SUPER ADMIN', 'ASSISTANT SUPER ADMIN', 'SYSTEM MANAGER', 'ASSISTANT SYSTEM MANAGER', 'KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN OFFICER', 'KMP CID COMMANDER', 'KMP CI COMMANDER', 'CI COMMANDER (KMP)', 'CID COMMANDER (KMP)'].some(pos => userPosClean.includes(pos)) ||
    userPosClean.includes('KMP COMMANDER') || userPosClean.includes('KMP CI') || userPosClean.includes('KMP CID');

  const canViewForensicVerifier = useMemo(
    () => canAccessExportForensics(currentUser),
    [currentUser]
  );

  const canViewColdArchive = useMemo(
    () => canAccessColdArchive(currentUser),
    [currentUser]
  );

  const [filterRegion, setFilterRegion] = useState(canViewGlobalActive ? 'ALL REGIONS' : userRegClean);
  const [filterStation, setFilterStation] = useState('ALL STATIONS');

  useEffect(() => {
    if (canViewGlobalActive) setFilterRegion('ALL REGIONS');
    else if (isRPC || isTopCommand) setFilterRegion(userRegClean);
  }, [canViewGlobalActive, isRPC, isTopCommand, userRegClean]);

  const canControlTargetUser = useCallback((targetUser) => {
    if (isReadOnlyObserver || !targetUser) return false;
    if (hasMasterOverride) return true; 

    const targetRole = (targetUser.role || '').toUpperCase();
    if (targetRole === 'SUPER_ADMIN' && !isSuperAdmin) return false; 

    const tierWeight = {
      'SUPER_ADMIN': 100, 'ASSISTANT_SUPER_ADMIN': 90, 'SYSTEM_MANAGER': 80, 'ASSISTANT_SYSTEM_MANAGER': 70, 
      'REGIONAL_ADMIN': 60, 'ASSISTANT_REGIONAL_ADMIN': 50, 'ADMIN_USER': 45, 'DIVISION_ADMIN': 40, 
      'DIVISION_USER': 30, 'STATION_ADMIN': 20, 'STATION_USER': 10, 'USER': 5, 'REVOKED': 0
    };

    if ((tierWeight[userRoleClean] || 0) <= (tierWeight[targetRole] || 0)) return false; 

    const belongsToMyRegion = targetUser.region === currentUser?.region || 
      (REGIONAL_HIERARCHY[currentUser?.region] && REGIONAL_HIERARCHY[currentUser?.region].some(s => isStationEquivalent(s, targetUser.station)));

    if (!isGlobalTier && !belongsToMyRegion) return false;
    return true;
  }, [hasMasterOverride, isSuperAdmin, userRoleClean, isGlobalTier, currentUser, isReadOnlyObserver]);

  const handleManualBriefDispatch = async (briefType) => {
    if (isReadOnlyObserver || !canTriggerBriefs) {
      alert("SECURITY RESTRICTION: Clearance denied.");
      return;
    }
    
    setIsTriggeringBriefs(true);
    try {
      const response = await authFetch('/api/v1/admin/trigger-briefs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ briefType })
      });
      if (!response.ok) {
        const err = await response.json();
        throw new Error(err.detail || 'Failed to dispatch briefs.');
      }
      setShowBriefingModal(false);
      alert(`✅ Tactical Briefings (${briefType}) are compiling and dispatching in the background!`);
    } catch (error) {
      console.error('Dispatch Error:', error);
      alert(`❌ Error: ${error.message}`);
    } finally {
      setIsTriggeringBriefs(false);
    }
  };

  const fetchDbQueryStatus = useCallback(async () => {
    if (!hasValidSession() || !isHighCommandAiController) return;
    try {
      const res = await authFetch('/api/v1/ai/db-query-status');
      if (res && res.ok) {
        const data = await res.json();
        setDbQueryStatus(data);
      }
    } catch (err) {
      console.error(err);
    }
  }, [isHighCommandAiController]);

const [interopKillActive, setInteropKillActive] = useState(false);
const [loadingInteropKill, setLoadingInteropKill] = useState(false);

const canManageInterop = canManageInteropAccess(currentUser) && !isReadOnlyObserver;
const visibleMatrixCols = useMemo(
  () => CLEARANCE_MATRIX_COLS.filter(col => !col.interopOnly || canManageInterop),
  [canManageInterop]
);

const fetchInteropKillStatus = useCallback(async () => {
  if (!hasValidSession() || !canManageInterop) return;
  try {
    const res = await authFetch('/api/v1/interop/kill-switch/status');
    if (res && res.ok) {
      const data = await res.json();
      setInteropKillActive(Boolean(data.interop_kill_active));
    }
  } catch (err) {
    console.error(err);
  }
}, [canManageInterop]);

const handleInteropUniversalKill = async () => {
  if (!canManageInterop) return alert("SECURITY RESTRICTION: Only Super Admin, KMP Commander, or KMP CID can toggle the Interop Kill Switch.");
  setLoadingInteropKill(true);
  try {
    const res = await authFetch('/api/v1/interop/kill-switch/toggle', { method: 'POST' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Failed to toggle Interop Kill Switch.');
    setInteropKillActive(Boolean(data.interop_kill_active));
    alert(data.message || (data.interop_kill_active ? '🛑 Interoperability KILLED globally.' : '✅ Interoperability restored.'));
  } catch (err) {
    alert(`❌ ${err.message}`);
  } finally {
    setLoadingInteropKill(false);
  }
};


  const handleKillSwitchToggle = async (scope = 'GLOBAL') => {
    if (isReadOnlyObserver) return alert("SECURITY RESTRICTION: Read-only clearance does not permit toggling the AI database kill switch.");
    if (scope === 'UNIVERSAL' && !isPrincipalSuperAdmin) {
      return alert("SECURITY RESTRICTION: Only the Principal Super Admin can toggle the Universal AI DB Kill Switch.");
    }
    if (!isHighCommandAiController) {
      return alert("SECURITY RESTRICTION: Only High Command can toggle system-wide AI database querying.");
    }

    setLoadingKillSwitch(true);
    try {
      const res = await authFetch('/api/v1/ai/admin/toggle-db-query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope })
      });
      const data = await res.json().catch(() => ({}));
      if (res && res.ok) {
        await fetchDbQueryStatus();
        alert(data.message);
      } else {
        alert(`❌ ${data.detail || 'Failed to toggle AI database kill switch.'}`);
      }
    } catch (err) {
      alert("Error contacting the server.");
    } finally {
      setLoadingKillSwitch(false);
    }
  };


  const handleToggleLockdown = async (type, name, currentStatus) => {
    if (isReadOnlyObserver) return alert("SECURITY RESTRICTION: Read-only clearance does not permit managing system lockdowns.");
    const isLifting = currentStatus; 
    const actionWord = isLifting ? "LIFT" : "ACTIVATE";
    const rawReason = window.prompt(`State official reason to ${actionWord} lockdown on [${type}: ${name}]:`);
    if (rawReason === null) return;
    const reason = stripHtmlTags(rawReason || (isLifting ? "Command Lockdown Lifted" : "Command Maintenance"));

    try {
      const res = await authFetch('/api/v1/admin/toggle-maintenance', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lockdown_type: type, target_name: name, reason: reason })
      });
      if (res && res.ok) fetchLockdownStatus();
      else alert(`❌ Failed to execute command: ${(await res.json().catch(() => ({}))).detail || 'Server error'}`);
    } catch (err) { alert("❌ Error communicating with the command server."); }
  };

  const handleReviewRequest = async (reqId, actionStatus) => {
    if (isReadOnlyObserver) return alert("Read-only clearance restricts reviewing requests.");
    try {
      const res = await authFetch(`/api/v1/requests/${reqId}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: actionStatus })
      });
      if (!res.ok) throw new Error("Failed to process request on server.");
      setModRequests(prev => prev.filter(r => (r.id || r.sn) !== reqId));
      setSelectedModRequest(null); 
      alert(`Request ${actionStatus.toLowerCase()} successfully!`);
    } catch (err) { alert(`Error processing request: ${err.message}`); }
  };

  const handleApproveUser = async (userToApprove, customAssignedRole = 'STATION_ADMIN', customPermissions = {}) => {
    if (isReadOnlyObserver) return alert("Read-only clearance restricts approvals.");
    const cleanFnum = stripHtmlTags(typeof userToApprove === 'object' ? userToApprove.fnum : userToApprove).toUpperCase();
    const cleanIpps = stripHtmlTags(typeof userToApprove === 'object' ? userToApprove.ipps : '').toUpperCase();
    const cleanNin = stripHtmlTags(typeof userToApprove === 'object' ? userToApprove.nin : '').toUpperCase();

    const duplicateExists = allSystemUsers.some(u => {
      const uFnum = (u.fnum || '').toUpperCase();
      const uIpps = (u.ipps || '').toUpperCase();
      const uNin = (u.nin || '').toUpperCase();
      if (uFnum && cleanFnum && uFnum === cleanFnum) return true;
      if (uIpps && cleanIpps && uIpps === cleanIpps) return true;
      if (uNin && cleanNin && uNin === cleanNin) return true;
      return false;
    });

    if (duplicateExists) {
      alert(`⛔ APPROVAL BLOCKED: An existing or revoked account is already using this Force Number, IPPS, or NIN.`);
      return;
    }

    setIsProcessingAction(true);
    try {
      let assignedRole = customAssignedRole;
      const pos = stripHtmlTags(userToApprove.position || '').toUpperCase();
      
      if (pos.includes('KMP COMMANDER') || pos.includes('DEPUTY KMP COMMANDER') || pos === 'KMP ADMIN OFFICER') assignedRole = 'ASSISTANT_SUPER_ADMIN';
      else if (pos.includes('RPC') && !pos.includes('DEPUTY')) assignedRole = 'SYSTEM_MANAGER';
      else if (pos.includes('DEPUTY RPC')) assignedRole = 'ASSISTANT_SYSTEM_MANAGER';
      else if (pos.includes('REGIONAL HR') || pos.includes('REGIONAL ADMIN')) assignedRole = 'REGIONAL_ADMIN';
      else if (pos.includes('DPC') || pos.includes('DIVISION COMMANDER')) assignedRole = 'DIVISION_ADMIN';
      else if (pos.includes('OC STATION')) assignedRole = 'STATION_ADMIN';
      else if (pos.includes('OC CID')) assignedRole = 'ADMIN_USER';
      else if (pos.includes('KMP CID') || pos.includes('KMP CI') || pos.includes('KMP TRAFFIC') || pos.includes('KMP 999') || pos.includes('KMP FFU')) assignedRole = 'SYSTEM_MANAGER'; 

      const isGlobalAssign = ['ASSISTANT_SUPER_ADMIN'].includes(assignedRole) || (assignedRole === 'SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userToApprove.region?.toUpperCase()));

      const grantedPermissions = {
        view_nominal_roll: true, upload_hr: true, export_data: true, view_crime_registry: true, log_crime: true, view_lockup: true,
        log_lockup: true, log_daily_lockup: true, view_exhibits: true, log_exhibits: true, view_global_roster: isGlobalAssign, global_open: isGlobalAssign, ...customPermissions
      };

      await authFetch(`/api/v1/admin/users/${encodeURIComponent(cleanFnum.trim())}/access`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, 
        body: JSON.stringify({ role: assignedRole, is_approved: true, permissions: grantedPermissions, station: userToApprove.station, region: userToApprove.region })
      });

      alert(`✅ Success: Access approved for ${cleanFnum}. Tier allocated: ${assignedRole}`);
      setSelectedPendingUser(null);
      fetchPendingUsers();
      fetchAllSystemUsers();
    } catch (err) { alert(`Approval Error: ${err.message}`); } 
    finally { setIsProcessingAction(false); }
  };

  const handleRejectUser = async (userToReject) => {
    if (isReadOnlyObserver) return alert("Read-only clearance restricts rejection.");
    const fnum = typeof userToReject === 'object' ? userToReject.fnum : userToReject;
    const rawReason = window.prompt(`Enter official reason for REJECTING ${fnum}:`);
    if (rawReason === null) return;

    setIsProcessingAction(true);
    try {
      await authFetch(`/api/v1/users/${encodeURIComponent(stripHtmlTags(fnum).trim())}/revoke?reason=${encodeURIComponent(stripHtmlTags(rawReason))}`, { method: "DELETE" });
      alert(`⛔ Request Rejected.`);
      setSelectedPendingUser(null);
      fetchPendingUsers();
    } catch (err) { alert(`Rejection Error: ${err.message}`); } 
    finally { setIsProcessingAction(false); }
  };

const handleRevokeInterop = useCallback(async (targetUser) => {
  if (!targetUser) return;
  if (!canManageInteropAccess(currentUser) || isReadOnlyObserver) {
    return alert("SECURITY RESTRICTION: Only Super Admin, KMP Commander, or KMP CID can turn off Interoperability.");
  }
  if (isChargeOfficeAccount(targetUser)) {
    return alert("OPSEC NOTICE: Charge Office accounts are already locked out of Interoperability.");
  }

  const alreadyRevoked = Boolean(targetUser?.permissions?.interop_revoked);
  const nextPermissions = alreadyRevoked
    ? {
        ...(targetUser.permissions || {}),
        interop_revoked: false,
        super_admin_locks: Object.fromEntries(
          Object.entries((targetUser.permissions || {}).super_admin_locks || {}).filter(
            ([k]) => !['acc_interop', 'interop_access', 'interop_dispatch', 'interop_execute_disposal', 'interop_portfolio_all'].includes(k)
          )
        ),
      }
    : buildRevokedInteropPermissions(targetUser.permissions || {});

  setAllSystemUsers((prev) =>
    prev.map((u) => (u.fnum === targetUser.fnum ? { ...u, permissions: nextPermissions } : u))
  );
  setSelectedClearanceUser((prev) =>
    prev && prev.fnum === targetUser.fnum ? { ...prev, permissions: nextPermissions } : prev
  );

  try {
    const res = await authFetch(`/api/v1/admin/users/${encodeURIComponent(targetUser.fnum.trim())}/access`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: targetUser.role, permissions: nextPermissions }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || 'Failed to update Interoperability clearance.');
    }
    alert(
      alreadyRevoked
        ? `✅ Interoperability lock lifted for ${targetUser.fnum}.`
        : `🛑 Interoperability turned OFF for ${targetUser.fnum}.`
    );
  } catch (err) {
    alert(`Interop Update Failed: ${err.message}`);
    fetchAllSystemUsers();
  }
}, [currentUser, isReadOnlyObserver]);

  const handleRevokeAccessCompletely = async (fnum, name) => {
    if (fnum === 'A/2408') return alert("SECURITY ERROR: Principal Super Admin (A/2408) account cannot be revoked under any circumstances.");
    if (isReadOnlyObserver) return alert("Read-only clearance restricts revocation.");
    const targetUser = allSystemUsers.find(u => u.fnum === fnum);
    if (targetUser && !canControlTargetUser(targetUser)) return alert("SECURITY OVERRIDE DENIED: Cannot revoke higher or equivalent command tier.");

    const rawReason = window.prompt(`State mandatory official reason to COMPLETELY REVOKE access for ${name} (${fnum}):`);
    if (rawReason === null) return;
    const reason = stripHtmlTags(rawReason || "Administrative Access Revocation");

    if (!window.confirm(`⚠️ Are you sure you want to completely deny system access for ${name}?`)) return;

    try {
      const res = await authFetch(`/api/v1/users/${encodeURIComponent(fnum)}/revoke?reason=${encodeURIComponent(reason)}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(await res.text());
      alert(`✅ Access completely revoked for ${fnum}.`);
      fetchAllSystemUsers(); fetchPendingUsers(); fetchAuditLogs();
    } catch (err) { alert(`Revocation Failed: ${err.message}`); }
  };

  const handlePermanentDelete = async (fnum, name) => {
    if (!isSuperAdmin) return alert("SECURITY RESTRICTION: Only Super Admins can permanently delete accounts.");
    if (!window.confirm(`⚠️ CRITICAL: Permanently erase ${name} (${fnum}) from the master database?`)) return;

    try {
      const res = await authFetch(`/api/v1/users/${encodeURIComponent(fnum)}/permanent-delete`, { method: 'DELETE' });
      if (!res.ok) throw new Error(await res.text());
      alert(`✅ Account ${fnum} permanently purged.`);
      fetchPendingUsers(); fetchAllSystemUsers();
    } catch (err) { alert(`Deletion Failed: ${err.message}`); }
  };

  const handleRegrantAccess = async (fnum, name) => {
    if (isReadOnlyObserver) return alert("Read-only clearance restricts restoration.");
    if (!window.confirm(`⚠️ Are you sure you want to restore system access for ${name} (${fnum})?`)) return;

    setIsProcessingAction(true);
    try {
      const defaultRole = 'STATION_USER';
      const defaultPermissions = { view_nominal_roll: true, view_crime_registry: true, log_crime: true, view_lockup: true, log_lockup: true, log_daily_lockup: true, view_exhibits: true, log_exhibits: true };
      const res = await authFetch(`/api/v1/admin/users/${encodeURIComponent(fnum)}/access`, {
        method: 'PUT', headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: defaultRole, is_approved: true, permissions: defaultPermissions })
      });
      if (!res.ok) throw new Error(await res.text());
      alert(`✅ Access successfully restored for ${fnum}.`);
      fetchAllSystemUsers(); fetchPendingUsers(); fetchAuditLogs();
    } catch (err) { alert(`Restoration Failed: ${err.message}`); } 
    finally { setIsProcessingAction(false); }
  };

  const handleToggleDelegationPower = async (targetUser, givePower, startDate = null, endDate = null) => {
  if (isReadOnlyObserver) return alert("Read-only clearance restricts delegation.");
  if (!isTopCommand) return alert("SECURITY RESTRICTION: Only System Managers, RPCs, and Super Admins can delegate command powers.");
  if (!canControlTargetUser(targetUser)) return alert("SECURITY OVERRIDE DENIED: Insufficient clearance over this command tier.");

  let newPermissions = { 
    ...(targetUser.permissions || {}), 
    can_approve: givePower,
    delegation_start: startDate,
    delegation_end: endDate,
    acting_for_fnum: givePower ? currentUser?.fnum : null,
    global_open: givePower ? true : (targetUser.permissions?.global_open || false) 
  };

  if (givePower) {
    newPermissions._pre_delegation_snapshot = { ...(targetUser.permissions || {}) };
    const myPerms = currentUser?.permissions || {};
    CLEARANCE_MATRIX_COLS.forEach(col => {
      if (myPerms[col.key] === true) newPermissions[col.key] = true;
    });
  } else {
    const snapshot = newPermissions._pre_delegation_snapshot;
    if (snapshot) {
      CLEARANCE_MATRIX_COLS.forEach(col => {
        newPermissions[col.key] = snapshot[col.key] === true; 
      });
      delete newPermissions._pre_delegation_snapshot;
    }
  }

  targetUser.permissions = newPermissions;
  setAllSystemUsers([...allSystemUsers]);

  try {
    const res = await authFetch(`/api/v1/admin/users/${encodeURIComponent(targetUser.fnum)}/access`, {
      method: "PUT", 
      headers: { "Content-Type": "application/json" }, 
      body: JSON.stringify({ role: targetUser.role, permissions: newPermissions })
    });
    if (!res.ok) throw new Error("Failed to update delegation.");
      
    setActiveDelegationId(null);
  } catch (err) { 
    alert(`Delegation Error: ${err.message}`); 
    fetchAllSystemUsers(); 
  }
};

  const saveBroadcast = async (isAway, reasonSelect, delegatee, start, end) => {
    try {
      const payload = { 
          is_away: isAway, 
          absence_reason: reasonSelect,
          delegatee_fnum: delegatee,
          delegation_start: start,
          delegation_end: end
      };

      const res = await authFetch('/api/v1/admin/set-commander-status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        alert("✅ Command status broadcast updated successfully.");
        window.location.reload(); 
      } else {
        const errData = await res.json();
        alert(`❌ Failed to update status: ${errData.detail}`);
      }
    } catch (err) { alert("Failed to communicate with server."); }
  };

  const handleBulkMatrixAction = async (fnum, setAllToTrue) => {
    if (isReadOnlyObserver) return;
    const cleanFnum = stripHtmlTags(fnum);
    const targetUser = allSystemUsers.find(u => u.fnum === cleanFnum);
    if (!targetUser || !canControlTargetUser(targetUser)) return alert("SECURITY OVERRIDE DENIED: Insufficient clearance.");

    const newPermissions = { ...(targetUser.permissions || {}) };
    const canManageEru = canGrantEru999Clearance(currentUser);
    CLEARANCE_MATRIX_COLS.forEach(col => {
      if (col.key === 'acc_eru_999' && (!canManageEru || hasDefaultEru999Access(targetUser))) return;
      if (col.interopOnly || col.key === 'acc_cold_archive') return;
      newPermissions[col.key] = setAllToTrue;
    });


    setAllSystemUsers(prev => prev.map(u => u.fnum === cleanFnum ? { ...u, permissions: newPermissions } : u));

    try {
      await authFetch(`/api/v1/admin/users/${encodeURIComponent(cleanFnum.trim())}/access`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: targetUser.role, permissions: newPermissions })
      });
    } catch (err) { alert(`Bulk Update Failed: ${err.message}`); fetchAllSystemUsers(); }
  };

  const handleToggleEntireColumn = async (permissionKey, shouldEnable) => {
    if (isReadOnlyObserver) return;
    const isInteropKey = ['acc_interop', 'interop_revoked'].includes(permissionKey);
    if (isInteropKey && !canManageInterop) {
      return alert("SECURITY RESTRICTION: Only Super Admin, KMP Commander, or KMP CID can manage Interoperability.");
    }

    const isColdArchiveKey = permissionKey === 'acc_cold_archive';
    const eligibleFnums = allSystemUsers
      .filter((u) => {
        const uRole = (u.role || '').toUpperCase();
        if (uRole === 'SUPER_ADMIN' || uRole === 'ASSISTANT_SUPER_ADMIN') return false;
        if ((isInteropKey || isColdArchiveKey) && isChargeOfficeAccount(u)) return false;
        return true;
      })
      .map((u) => u.fnum);


    if (eligibleFnums.length === 0) return;

    try {
      const res = await authFetch('/api/v1/admin/users/bulk-access', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ perm_key: permissionKey, value: shouldEnable, fnums: eligibleFnums }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Bulk toggle failed.');
      await fetchAllSystemUsers();
      alert(`✅ Updated [${permissionKey}] for ${data.updated_count} officers (skipped: ${data.skipped_count}).`);
    } catch (err) {
      alert(`Column bulk toggle error: ${err.message}`);
      fetchAllSystemUsers();
    }
  };

  const handleGranularPermissionChange = async (fnum, permissionKey, value) => {
    if (isReadOnlyObserver) return;
    const cleanFnum = stripHtmlTags(fnum);
    const targetUser = allSystemUsers.find(u => u.fnum === cleanFnum);
    if (!targetUser || !canControlTargetUser(targetUser)) return;

    const updatedPermissions = { ...(targetUser.permissions || {}), [permissionKey]: value };

    setAllSystemUsers(prev =>
      prev.map(u => (u.fnum === cleanFnum ? { ...u, permissions: updatedPermissions } : u))
    );

    try {
      const res = await authFetch(`/api/v1/admin/users/${encodeURIComponent(cleanFnum.trim())}/access`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: targetUser.role, permissions: updatedPermissions })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

      if (data.permissions) {
        setAllSystemUsers(prev =>
          prev.map(u => (u.fnum === cleanFnum ? { ...u, permissions: data.permissions } : u))
        );
      }
    } catch (err) {
      alert(`Permission Update Failed: ${err.message}`);
      fetchAllSystemUsers();
    }
  };

  const handleRoleTierChange = async (fnum, newRole) => {
    if (isReadOnlyObserver) return;
    const cleanFnum = stripHtmlTags(fnum);
    const targetUser = allSystemUsers.find(u => u.fnum === cleanFnum);
    if (!targetUser || !canControlTargetUser(targetUser)) return alert("SECURITY OVERRIDE DENIED: Insufficient clearance to alter this tier.");

    const updatedPermissions = grantExpressAccess(newRole, targetUser.permissions || {});
    setAllSystemUsers(allSystemUsers.map(u => u.fnum === cleanFnum ? { ...u, role: newRole, permissions: updatedPermissions } : u));

    try {
      await authFetch(`/api/v1/admin/users/${encodeURIComponent(cleanFnum.trim())}/access`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: newRole, permissions: updatedPermissions })
      });
    } catch (err) { alert(`Role Update Failed: ${err.message}`); fetchAllSystemUsers(); }
  };

  const handleResetAction = async (reqId, actionStr) => {
    if (isReadOnlyObserver) return;
    try {
      const formData = new URLSearchParams(); formData.append('action', actionStr);
      const response = await authFetch(`/api/v1/admin/execute-reset/${reqId}`, { method: "POST", headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: formData });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail);
      setResetRequests(resetRequests.filter(r => r.id !== reqId));
      alert(actionStr === "APPROVE" ? `Password successfully reset! Temporary Key: ${data.temporary_password || data.new_password}` : "Request rejected.");
    } catch (err) { alert(`Error: ${err.message}`); }
  };

  const handleForcePassword = async (fnum, name) => {
    if (isReadOnlyObserver || !isSuperAdmin) return;
    const newPass = window.prompt(`[SUPER ADMIN OVERRIDE]\nEnter new 6+ character password for ${name} (${fnum}):`);
    if (!newPass || newPass.length < 6) return alert("Password must be at least 6 characters long.");

    setIsProcessingAction(true);
    try {
      const response = await authFetch(`/api/v1/admin/users/${encodeURIComponent(fnum.trim())}/force-password`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ new_password: newPass })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Failed to force password reset.");
      alert(`✅ ${data.message}`);
    } catch (err) { alert(`❌ Error: ${err.message}`); } 
    finally { setIsProcessingAction(false); }
  };

  const fetchLockdownStatus = useCallback(async () => {
    if (!hasValidSession()) return;
    try {
      const res = await authFetch('/api/v1/admin/lockdown/status');
      if (res && res.ok) {
        const data = await res.json();
        let count = 0; let newLockdownData = { system: false, regions: {}, stations: {} };
        if (data.system_lockdown) { count++; newLockdownData.system = true; }
        if (data.active_regions?.length > 0) { count += data.active_regions.length; data.active_regions.forEach(r => newLockdownData.regions[r] = true); }
        if (data.active_stations?.length > 0) { count += data.active_stations.length; data.active_stations.forEach(s => newLockdownData.stations[s] = true); }
        setActiveLockdownCount(count); setLockdownData(newLockdownData);
      }
    } catch (err) { console.error(err); }
  }, []);


  const fetchPendingUsers = useCallback(async () => {
    if (!hasValidSession()) return;
    setLoadingPending(true);
    try {
      const res = await authFetch("/api/v1/admin/pending-users");
      if (res && res.ok) {
        const data = await res.json();
        setRealPendingUsers(Array.isArray(data) ? data.filter(u => isSuperAdmin || u.role !== 'SUPER_ADMIN') : []);
      }
    } catch (err) { 
      setRealPendingUsers([]); 
    } finally { 
      setLoadingPending(false); 
    }
  }, [isSuperAdmin]);

  const fetchResets = useCallback(async () => {
    if (!hasValidSession()) return;
    setLoadingResets(true);
    try {
      const res = await authFetch("/api/v1/admin/reset-requests");
      if (res && res.ok) {
        const data = await res.json();
        setResetRequests(Array.isArray(data) ? data : []);
      }
    } catch (err) { 
      setResetRequests([]); 
    } finally { 
      setLoadingResets(false); 
    }
  }, []);

  const fetchAllSystemUsers = useCallback(async () => {
    if (!hasValidSession()) return;
    setLoadingUsers(true);
    try {
      const res = await authFetch("/api/v1/users"); // 🟢 Reverted to correct root URL
      if (res && res.ok) {
        const data = await res.json();
        setAllSystemUsers(Array.isArray(data) ? data.filter(u => u.fnum !== 'A/2408' && (isSuperAdmin || u.role !== 'SUPER_ADMIN')) : []);
      }
    } catch (err) { 
      setAllSystemUsers([]); 
    } finally { 
      setLoadingUsers(false); 
    }
  }, [isSuperAdmin]);

  const fetchModRequests = useCallback(async () => {
    if (!hasValidSession()) return;
    setLoadingRequests(true);
    try {
      const res = await authFetch("/api/v1/requests"); // 🟢 Reverted to correct root URL
      if (res && res.ok) {
        const data = await res.json();
        setModRequests(Array.isArray(data) ? data : []);
      }
    } catch (err) { 
      setModRequests([]); 
    } finally { 
      setLoadingRequests(false); 
    }
  }, []);

  const fetchAuditLogs = useCallback(async () => {
    if (!hasValidSession()) return;
    setLoadingLogs(true);
    try {
      const res = await authFetch("/api/v1/audit-logs"); // 🟢 Reverted to correct root URL
      if (res && res.ok) {
        const data = await res.json();
        setAuditLogs(Array.isArray(data) ? data : []);
      }
    } catch (err) { 
      setAuditLogs([]); 
    } finally { 
      setLoadingLogs(false); 
    }
  }, []);

  useEffect(() => {
    if (activeTab === 'approvals') fetchPendingUsers();
    else if (activeTab === 'matrix' || activeTab === 'roster') { fetchAllSystemUsers(); fetchAuditLogs(); }
    else if (activeTab === 'requests') fetchModRequests();
    else if (activeTab === 'logs') { fetchAuditLogs(); fetchAllSystemUsers(); }
    else if (activeTab === 'resets') fetchResets();
    fetchLockdownStatus();
    fetchDbQueryStatus();
    fetchInteropKillStatus();
  }, [
    activeTab, fetchPendingUsers, fetchAllSystemUsers, fetchModRequests,
    fetchAuditLogs, fetchResets, fetchLockdownStatus, fetchDbQueryStatus,
    fetchInteropKillStatus,
  ]);

  // 🟢 NEW GRAMMATICAL TAB VIEW TRACKER
  const prevTabRef = useRef(null);
  
  useEffect(() => {
    if (!activeTab || !currentUser?.fnum) return;
    if (prevTabRef.current === activeTab) return;
    
    prevTabRef.current = activeTab;
    
    const tabNames = {
      'approvals': 'Pending Authorizations Roster',
      'matrix': 'System Clearance Matrix',
      'roster': 'Command Directory Roster',
      'requests': 'HR Modification Requests',
      'logs': 'System Audit Logs',
      'account-activity': 'Individual Account Activity Trail',
      'forensics': 'Universal Document & Export Forensic Verifier',
      'cold-archive': 'Cold Archive & 5-Year Retrieval Vault',
      'resets': 'Password Reset Queue',
    };


    authFetch('/api/v1/activity-logs', {
      method: 'POST',
      body: JSON.stringify({
        fnum: currentUser.fnum,
        action: 'TAB VIEW',
        module: 'ADMIN_APPROVALS',
        details: `Accessed the ${tabNames[activeTab] || activeTab} tab.`
      })
    }).catch(() => {});
  }, [activeTab, currentUser?.fnum]);

  const matchesSearch = (item, fields) => {
    if (!searchTerm.trim()) return true;
    const term = searchTerm.toLowerCase();
    return fields.some(field => stripHtmlTags(String(item[field] || '')).toLowerCase().includes(term));
  };

  const filterByRegionStation = (items, itemRegionKey = 'region', itemStationKey = 'station', searchFields = []) => {
    const safeItems = Array.isArray(items) ? items : [];
    return safeItems.filter(item => {
      const itemRegion = stripHtmlTags(item[itemRegionKey] || '').trim().toUpperCase();
      const itemStation = stripHtmlTags(item[itemStationKey] || '').trim().toUpperCase();
      const activeReg = stripHtmlTags(filterRegion || '').trim().toUpperCase();
      const activeStat = stripHtmlTags(filterStation || '').trim().toUpperCase();

      if (canViewGlobalActive && activeReg === 'ALL REGIONS' && activeStat === 'ALL STATIONS') return matchesSearch(item, searchFields);

      const belongsToRegion = activeReg === 'ALL REGIONS' || itemRegion === activeReg || (REGIONAL_HIERARCHY[activeReg] && REGIONAL_HIERARCHY[activeReg].some(s => isStationEquivalent(s, itemStation)));
      if (!belongsToRegion) return false;
      if (activeStat && activeStat !== 'ALL STATIONS' && !isStationEquivalent(itemStation, activeStat)) return false;

      return matchesSearch(item, searchFields);
    });
  };

  const pendingAuthsList = useMemo(() => (Array.isArray(realPendingUsers) ? realPendingUsers : []).filter(u => u.role !== 'REVOKED'), [realPendingUsers]);
  const revokedUsersList = useMemo(() => (Array.isArray(realPendingUsers) ? realPendingUsers : []).filter(u => u.role === 'REVOKED'), [realPendingUsers]);

  const filteredPending = useMemo(() => filterByRegionStation(pendingAuthsList, 'region', 'station', ['fnum', 'name', 'rank', 'station', 'region', 'nin', 'ipps', 'phone', 'email']), [pendingAuthsList, filterRegion, filterStation, canViewGlobalActive, searchTerm]);
  const filteredRevoked = useMemo(() => filterByRegionStation(revokedUsersList, 'region', 'station', ['fnum', 'name', 'rank', 'station', 'region', 'nin', 'ipps', 'phone', 'email']), [revokedUsersList, filterRegion, filterStation, canViewGlobalActive, searchTerm]);
  const filteredRequests = useMemo(() => filterByRegionStation(modRequests, 'current_region', 'current_station', ['fnum', 'current_name', 'current_station', 'current_region', 'requested_station', 'requested_name']), [modRequests, filterRegion, filterStation, canViewGlobalActive, searchTerm]);
  const filteredResets = useMemo(() => filterByRegionStation(resetRequests, 'region', 'station', ['fnum', 'name', 'station', 'region']), [resetRequests, filterRegion, filterStation, canViewGlobalActive, searchTerm]);
  const filteredSystemUsers = useMemo(() => filterByRegionStation(allSystemUsers, 'region', 'station', ['fnum', 'name', 'rank', 'station', 'region', 'ipps', 'phone', 'email', 'role']), [allSystemUsers, filterRegion, filterStation, canViewGlobalActive, searchTerm]);

  const filteredLogs = useMemo(() => {
    const safeLogs = Array.isArray(auditLogs) ? auditLogs : [];
    return safeLogs.filter(log => {
      const detailsLower = String(log.details || '').toLowerCase();
      if (detailsLower.includes('/users/heartbeat') || detailsLower.includes('last_active_at:')) {
        return false;
      }

      const logUser = (Array.isArray(allSystemUsers) ? allSystemUsers : []).find(u => u.fnum === log.user_fnum);
      const logRegion = stripHtmlTags(log.region || logUser?.region || '').trim().toUpperCase();
      const logStation = stripHtmlTags(log.station || logUser?.station || '').trim().toUpperCase();
      const activeReg = stripHtmlTags(filterRegion || '').trim().toUpperCase();
      const activeStat = stripHtmlTags(filterStation || '').trim().toUpperCase();

      if (canViewGlobalActive && activeReg === 'ALL REGIONS' && activeStat === 'ALL STATIONS') return matchesSearch(log, ['user_fnum', 'event_type', 'target_user', 'details']);

      const belongsToRegion = activeReg === 'ALL REGIONS' || logRegion === activeReg || (REGIONAL_HIERARCHY[activeReg] && REGIONAL_HIERARCHY[activeReg].some(s => isStationEquivalent(s, logStation)));
      if (!belongsToRegion) return false;
      if (activeStat && activeStat !== 'ALL STATIONS' && !isStationEquivalent(logStation, activeStat)) return false;

      return matchesSearch(log, ['user_fnum', 'event_type', 'target_user', 'details']);
    });
  }, [auditLogs, allSystemUsers, filterRegion, filterStation, canViewGlobalActive, searchTerm]);

  const getRevocationReason = useCallback((fnum) => {
    const cleanF = String(fnum || '').trim().toUpperCase();
    const safeLogs = Array.isArray(auditLogs) ? auditLogs : [];
    const log = safeLogs.find(l => (l.event_type === 'REVOKE_USER_ACCESS' || l.event_type === 'REVOCATION') && (String(l.target_user || '').trim().toUpperCase() === cleanF || String(l.details || '').toUpperCase().includes(cleanF)));
    if (log && log.details) {
      const match = log.details.match(/Reason:\s*(.*)/i) || log.details.match(/Remarks:\s*(.*)/i);
      if (match && match[1]) return match[1].trim();
      return log.details;
    }
    return 'Administrative Revocation';
  }, [auditLogs]);

  return (
    <div className="dark p-4 max-w-[1800px] mx-auto space-y-6 relative z-10 animate-in fade-in duration-300 text-slate-100">
      
      <div className="bg-slate-900 dark:bg-slate-950 text-white px-6 py-5 rounded-2xl shadow-lg border border-slate-800 flex flex-col md:flex-row items-center justify-between gap-4">
        <div className="flex items-center space-x-4">
          <img src="/upf_badge.png" alt="UPF Logo" className="w-12 h-12 object-contain contrast-200 brightness-110 drop-shadow-md" onError={(e) => e.target.style.display = 'none'} />
          <div>
            <h1 className="text-xl font-black tracking-wide uppercase flex items-center">
              <Shield className="w-5 h-5 mr-2 text-blue-400" /> Access & Command Approvals {isReadOnlyObserver && <span className="ml-3 text-[10px] bg-amber-500/20 text-amber-300 px-2.5 py-0.5 rounded-full border border-amber-500/40">👁️ Global Observer (Read-Only)</span>}
            </h1>
            <p className="text-xs text-slate-400 mt-1 uppercase tracking-wider font-semibold">
              Review officer signups, jurisdictional clearances, tier matrices, and regional audit logs.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button 
            onClick={() => {
              if (typeof setCurrentPage === 'function') {
                setCurrentPage('home');
              } else {
                window.location.href = '/';
              }
            }}
            className="bg-slate-800 hover:bg-slate-700 text-slate-200 font-extrabold px-4 py-2 rounded-xl text-xs flex items-center shadow-md transition cursor-pointer border border-slate-700"
          >
            <ArrowRight size={14} className="mr-2 rotate-180" /> Return to Dashboard
          </button>

          {canTriggerBriefs && !isReadOnlyObserver && (
            <button 
              onClick={() => setShowBriefingModal(true)}
              disabled={isTriggeringBriefs}
              className="bg-emerald-600 hover:bg-emerald-700 disabled:bg-emerald-800 text-white font-extrabold px-4 py-2 rounded-xl text-xs flex items-center shadow-md transition cursor-pointer border border-emerald-500"
            >
              {isTriggeringBriefs ? <Loader2 size={14} className="mr-2 animate-spin" /> : <Send size={14} className="mr-2" />}
              Dispatch Tactical Briefs
            </button>
          )}

          {isTopCommand && !isReadOnlyObserver && (
            <button
              onClick={() => setShowCreateChargeOfficeModal(true)}
              className="bg-amber-600 hover:bg-amber-500 text-white font-extrabold px-4 py-2 rounded-xl text-xs flex items-center shadow-md transition cursor-pointer"
            >
              <Shield size={14} className="mr-2" /> Provision Charge Office Desk
            </button>
          )}

          {isTopCommand && !isReadOnlyObserver && (
            <button 
              onClick={() => { setDelegationSearchTerm(''); setShowDelegationModal(true); }}
              className="bg-indigo-600 hover:bg-indigo-700 text-white font-extrabold px-4 py-2 rounded-xl text-xs flex items-center shadow-md transition cursor-pointer"
            >
              <Award size={14} className="mr-2" /> Delegate Approval Powers
            </button>
          )}
        </div>
      </div>

      <div className="bg-white dark:bg-slate-900 px-3 py-2 rounded-xl shadow-sm border border-slate-200 dark:border-slate-800 flex flex-col lg:flex-row items-stretch lg:items-center justify-between gap-2 relative z-20">
        <div className="flex flex-wrap items-center gap-1.5 bg-slate-50 dark:bg-slate-800/80 px-2 py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-700 flex-1 min-w-0">
          <span className="text-[10px] font-extrabold text-blue-900 dark:text-blue-300 uppercase flex items-center tracking-wider mr-0.5 shrink-0">
            <Filter size={12} className="mr-1 text-blue-600 dark:text-blue-400" /> Scope:
          </span>

          <select
            value={filterRegion}
            onChange={(e) => { setFilterRegion(stripHtmlTags(e.target.value)); setFilterStation('ALL STATIONS'); }}
            disabled={!canViewGlobalActive}
            className="h-7 border border-slate-300 dark:border-slate-700 rounded-md px-2 py-0.5 text-[11px] bg-white dark:bg-slate-900 font-bold text-slate-700 dark:text-slate-200 outline-none cursor-pointer max-w-[165px] truncate"
          >
            {canViewGlobalActive ? (
              <>
                <option value="ALL REGIONS">ALL REGIONS (GLOBAL)</option>
                {Object.keys(REGIONAL_HIERARCHY || {}).map(reg => <option key={reg} value={reg}>{reg}</option>)}
              </>
            ) : (
              <option value={userRegClean}>{userRegClean}</option>
            )}
          </select>

          <select
            value={filterStation}
            onChange={(e) => setFilterStation(stripHtmlTags(e.target.value))}
            disabled={!canViewGlobalActive && !isRPC && !isTopCommand}
            className="h-7 border border-slate-300 dark:border-slate-700 rounded-md px-2 py-0.5 text-[11px] bg-white dark:bg-slate-900 font-bold text-slate-700 dark:text-slate-200 outline-none cursor-pointer max-w-[175px] truncate"
          >
            {canViewGlobalActive || isRPC || isTopCommand ? (
              <>
                <option value="ALL STATIONS">ALL STATIONS / DIVISIONS</option>
                {filterRegion !== 'ALL REGIONS' && REGIONAL_HIERARCHY?.[filterRegion]
                  ? REGIONAL_HIERARCHY[filterRegion].map(stat => (
                      <option key={stat} value={stat}>{stat}</option>
                    ))
                  : null}
              </>
            ) : (
              <option value={currentUser?.station}>{stripHtmlTags(currentUser?.station)}</option>
            )}
          </select>

          <div className="relative flex items-center flex-1 min-w-[165px] max-w-[230px]">
            <Search size={12} className="absolute left-2.5 text-slate-400 dark:text-slate-500 pointer-events-none" />
            <input
              type="text"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Search F/No, name, IPPS..."
              className="w-full h-7 pl-7 pr-6 py-0.5 border border-slate-300 dark:border-slate-700 rounded-md text-[11px] font-bold text-slate-800 dark:text-slate-200 outline-none focus:ring-1 focus:ring-blue-500 bg-white dark:bg-slate-950"
            />
            {searchTerm && (
              <button
                type="button"
                onClick={() => setSearchTerm('')}
                className="absolute right-2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300 text-xs font-bold cursor-pointer"
              >
                ×
              </button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={() => { fetchPendingUsers(); fetchAllSystemUsers(); fetchModRequests(); fetchAuditLogs(); fetchResets(); fetchLockdownStatus(); fetchDbQueryStatus(); }}
            className="h-7 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 border border-slate-300 dark:border-slate-700 font-bold px-2.5 py-1 rounded-md text-[11px] flex items-center transition cursor-pointer whitespace-nowrap"
          >
            <RefreshCw size={12} className="mr-1.5 text-blue-600 dark:text-blue-400" /> Sync Queue
          </button>

          {isSuperAdmin && (
            <button
              type="button"
              onClick={() => { fetchLockdownStatus(); setShowLockdownModal(true); }}
              className={`h-7 px-2.5 py-1 rounded-md text-[11px] font-bold flex items-center gap-1 transition-all cursor-pointer border whitespace-nowrap ${
                activeLockdownCount > 0
                  ? 'bg-red-950 border-red-500 text-red-200 animate-pulse'
                  : 'bg-amber-950/60 border-amber-600/50 text-amber-300'
              }`}
            >
              <span>🔒</span>
              <span>{activeLockdownCount > 0 ? `Lockdowns (${activeLockdownCount})` : 'Lockdowns'}</span>
            </button>
          )}

          {canToggleKillSwitch && (
            <button
              type="button"
              onClick={() => handleKillSwitchToggle('GLOBAL')}
              disabled={loadingKillSwitch}
              title="Toggle System-Wide AI DB Query (Super Admin remains exempt)"
              className={`h-7 font-bold px-2.5 py-1 rounded-md text-[11px] flex items-center transition cursor-pointer border whitespace-nowrap ${
                dbQueryStatus.global_db_query_enabled
                  ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-400 dark:border-emerald-600 text-emerald-800 dark:text-emerald-300'
                  : 'bg-red-50 dark:bg-red-950/40 border-red-400 dark:border-red-600 text-red-800 dark:text-red-300'
              }`}
            >
              {loadingKillSwitch ? (
                <Loader2 size={12} className="mr-1.5 animate-spin text-slate-500" />
              ) : (
                <AlertTriangle size={12} className={`mr-1.5 ${dbQueryStatus.global_db_query_enabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400'}`} />
              )}
              {dbQueryStatus.global_db_query_enabled ? 'AI DB: ON' : 'AI DB: KILLED'}
            </button>
          )}

{canManageInterop && (
  <button
    type="button"
    onClick={handleInteropUniversalKill}
    disabled={loadingInteropKill}
    title="Super Admin / KMP Commander / KMP CID: Kill or Restore Interoperability across all external systems"
    className={`h-7 font-extrabold px-2.5 py-1 rounded-md text-[11px] flex items-center transition cursor-pointer border whitespace-nowrap ${
      interopKillActive
        ? 'bg-amber-950 border-amber-500 text-amber-200 animate-pulse'
        : 'bg-red-950/60 border-red-500 text-red-200 hover:bg-red-900'
    }`}
  >
    <Power size={12} className="mr-1.5" />
    {interopKillActive ? 'Lift Interop Kill' : 'Universal Interop Kill'}
  </button>
)}

          {isPrincipalSuperAdmin && !isReadOnlyObserver && (
            <button
              type="button"
              onClick={() => handleKillSwitchToggle('UNIVERSAL')}
              disabled={loadingKillSwitch}
              title="Super Admin Master Override: Blocks AI DB Query for ALL other accounts including High Command"
              className={`h-7 font-extrabold px-2.5 py-1 rounded-md text-[11px] flex items-center transition cursor-pointer border whitespace-nowrap ${
                dbQueryStatus.universal_kill_active
                  ? 'bg-amber-950 border-amber-500 text-amber-200 animate-pulse'
                  : 'bg-rose-950/60 border-rose-500 text-rose-200 hover:bg-rose-900'
              }`}
            >
              <Shield size={12} className="mr-1.5" />
              {dbQueryStatus.universal_kill_active ? 'Lift Universal Kill' : 'Universal AI Kill'}
            </button>
          )}
        </div>
      </div>

      <div className="flex border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 rounded-t-xl shadow-sm overflow-x-auto custom-scrollbar">
        <button
          type="button"
          onClick={() => setActiveTab('approvals')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'approvals'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-blue-600 text-blue-700 dark:text-blue-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <UserPlus className="w-3.5 h-3.5 shrink-0" /> Authorizations ({loadingPending ? '...' : filteredPending.length})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('matrix')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'matrix'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-indigo-600 text-indigo-700 dark:text-indigo-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <Shield className="w-3.5 h-3.5 shrink-0" /> Clearance Matrix
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('roster')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'roster'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-cyan-600 text-cyan-700 dark:text-cyan-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <Users className="w-3.5 h-3.5 shrink-0" /> Directory ({filteredSystemUsers.length})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('requests')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'requests'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-amber-500 text-amber-700 dark:text-amber-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <RefreshCw className="w-3.5 h-3.5 shrink-0" /> HR Transfers ({filteredRequests.length})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('logs')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'logs'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-emerald-600 text-emerald-700 dark:text-emerald-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <FileText className="w-3.5 h-3.5 shrink-0" /> Audit Logs ({filteredLogs.length})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('account-activity')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'account-activity'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-cyan-500 text-cyan-700 dark:text-cyan-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <Activity className="w-3.5 h-3.5 shrink-0" /> Account History
        </button>

        {canViewForensicVerifier && (
          <button
            type="button"
            onClick={() => setActiveTab('forensics')}
            className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
              activeTab === 'forensics'
                ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-sky-500 text-sky-700 dark:text-sky-400 shadow-inner'
                : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
            }`}
          >
            <Shield className="w-3.5 h-3.5 shrink-0" /> Forensic Verifier
          </button>
        )}

        {canViewColdArchive && (
          <button
            type="button"
            onClick={() => setActiveTab('cold-archive')}
            className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
              activeTab === 'cold-archive'
                ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-amber-500 text-amber-700 dark:text-amber-400 shadow-inner'
                : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
            }`}
          >
            <Archive className="w-3.5 h-3.5 shrink-0" /> Cold Archive
          </button>
        )}

        <button
          type="button"
          onClick={() => setActiveTab('resets')}
          className={`flex-1 py-2.5 px-3 text-[11px] uppercase tracking-wide font-extrabold flex items-center justify-center gap-1.5 transition-all whitespace-nowrap cursor-pointer ${
            activeTab === 'resets'
              ? 'bg-slate-50 dark:bg-slate-800 border-b-[3px] border-red-600 text-red-700 dark:text-red-400 shadow-inner'
              : 'text-slate-500 dark:text-slate-400 hover:bg-slate-50/50 dark:hover:bg-slate-800/50'
          }`}
        >
          <KeyRound className="w-3.5 h-3.5 shrink-0" /> Password Resets ({filteredResets.length})
        </button>
      </div>


      {!activeTab && (
        <div className="bg-white dark:bg-slate-900 border border-dashed border-slate-300 dark:border-slate-800 rounded-xl p-16 text-center flex flex-col items-center justify-center min-h-[400px] shadow-sm">
          <Shield className="w-16 h-16 text-slate-200 dark:text-slate-800 mb-4" />
          <h3 className="text-lg font-black text-slate-400 dark:text-slate-500 uppercase tracking-widest"></h3>
          <p className="text-xs font-bold text-slate-400 dark:text-slate-600 mt-2">
            Please select an administrative module from the tabs above to securely fetch and load its data.
          </p>
        </div>
      )}

      {activeTab === 'approvals' && (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xs border border-slate-200 dark:border-slate-800 overflow-hidden w-full">
          {loadingPending ? (
            <div className="p-8 text-center text-slate-500 dark:text-slate-400 font-medium animate-pulse text-xs">Syncing with Command Database...</div>
          ) : filteredPending.length === 0 ? (
            <div className="p-8 text-center text-slate-500 dark:text-slate-400 font-medium text-xs">No active unapproved access requests pending.</div>
          ) : (
            <div className="w-full overflow-x-auto custom-scrollbar">
              <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs whitespace-nowrap">
                <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[11px] tracking-wider">
                  <tr><th className="px-4 py-3.5 text-left">Officer Details</th><th className="px-4 py-3.5 text-left">Jurisdiction (Station / Region)</th><th className="px-4 py-3.5 text-left">Derived Role Tier</th><th className="px-4 py-3.5 text-right">Action</th></tr>
                </thead>
                <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                  {filteredPending.map((user) => (
                    <tr key={user.fnum} onClick={() => setSelectedPendingUser(user)} className="hover:bg-blue-50/50 dark:hover:bg-slate-800 cursor-pointer transition-colors group">
                      <td className="px-4 py-3">
                        <div className="font-extrabold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                          <Eye size={14} className="text-blue-500 group-hover:scale-110 transition-transform"/>
                          {formatOfficerHeader(user)}
                        </div>
                      </td>
                      <td className="px-4 py-3"><div className="font-bold text-blue-700 dark:text-blue-400 uppercase">{stripHtmlTags(user.station)} / {stripHtmlTags(user.region)}</div></td>
                      <td className="px-4 py-3"><span className="px-2 py-0.5 inline-flex text-[10px] font-bold rounded-full border bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 border-slate-200 dark:border-slate-700">{user.role}</span></td>
                      <td className="px-4 py-3 text-right">
                        <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedPendingUser(user); }} className="bg-blue-600 hover:bg-blue-700 text-white font-bold py-1.5 px-3 rounded-md text-[11px] cursor-pointer shadow-sm">
                          Inspect Dossier
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {activeTab === 'matrix' && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-xs border border-slate-200 dark:border-slate-800 overflow-hidden w-full">
          <div className="bg-slate-900 dark:bg-slate-950 p-2.5 flex justify-between items-center border-b border-slate-800">
            <div className="flex space-x-2 bg-slate-800/80 p-1 rounded-lg">
              <button onClick={() => setMatrixView('ACTIVE')} className={`px-4 py-1.5 text-[10px] uppercase tracking-wider font-black rounded-md transition-colors ${matrixView === 'ACTIVE' ? 'bg-indigo-600 text-white shadow-sm' : 'text-slate-400 hover:text-white cursor-pointer'}`}>Active Matrix ({filteredSystemUsers.length})</button>
              <button onClick={() => setMatrixView('REVOKED')} className={`px-4 py-1.5 text-[10px] uppercase tracking-wider font-black rounded-md transition-colors ${matrixView === 'REVOKED' ? 'bg-red-600 text-white shadow-sm' : 'text-slate-400 hover:text-white cursor-pointer'}`}>Revoked Vault ({filteredRevoked.length})</button>
            </div>
            <span className="text-white text-[10px] font-extrabold uppercase tracking-widest hidden sm:block mr-2 opacity-80">System Clearance Module</span>
          </div>

          {loadingUsers ? (
            <div className="p-8 text-center text-slate-400 font-medium animate-pulse text-xs">Syncing user database...</div>
          ) : matrixView === 'ACTIVE' ? (
            <div className="w-full overflow-x-auto custom-scrollbar">
              <div className="min-w-[1200px]">
                <table className="w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs table-fixed">
                  <thead className="bg-slate-100 dark:bg-slate-950/50 text-slate-700 dark:text-slate-300 uppercase font-black text-[10px]">
                    <tr>
                      <th className="p-2.5 text-left md:sticky md:left-0 z-20 bg-slate-100 dark:bg-slate-950 text-blue-900 dark:text-blue-100 w-[240px] min-w-[240px]">Officer Details</th>
                      <th className="p-2.5 text-center md:sticky md:left-[240px] z-20 bg-slate-100 dark:bg-slate-950 text-blue-900 dark:text-blue-100 w-[120px] min-w-[120px]">Administrative Tier</th>
                      <th className="p-2.5 text-center md:sticky md:left-[360px] z-20 bg-slate-100 dark:bg-slate-950 text-blue-900 dark:text-blue-100 w-[130px] min-w-[130px]">Quick Actions</th>
                      {visibleMatrixCols.map((col, idx) => {
                        const allChecked = filteredSystemUsers.length > 0 && filteredSystemUsers.every(u => {
                          const r = (u.role || '').toUpperCase();
                          if (r === 'SUPER_ADMIN' || r === 'ASSISTANT_SUPER_ADMIN') return col.key !== 'interop_revoked';
                          const p = u.permissions || {};
                          if (col.key === 'acc_eru_999') return hasDefaultEru999Access(u) || Boolean(p[col.key]);
                          if (col.key === 'interop_revoked') return Boolean(p[col.key]);
                          if (col.key === 'acc_cold_archive') return canAccessColdArchive(u);
                          return p[col.key] !== false && (['SUPER_ADMIN', 'ADMIN'].includes(u.role) || Boolean(p[col.key]));
                        });

                        return (
                          <th key={idx} className="p-2 border-l border-slate-300 dark:border-slate-800 bg-slate-100 dark:bg-slate-950 w-20 min-w-[80px] align-middle">
                            <div className="flex flex-col items-center justify-center space-y-1">
                              <div className="w-20 min-w-[80px] text-[9px] text-blue-900 dark:text-blue-100 font-bold whitespace-normal break-words leading-tight text-center px-0.5" title={col.label}>
                                {col.label}
                              </div>
                              {isSuperAdmin && !isReadOnlyObserver && (
                                <input
                                  type="checkbox"
                                  checked={allChecked}
                                  title={`Toggle entire column [${col.label}] for all users`}
                                  onChange={(e) => handleToggleEntireColumn(col.key, e.target.checked)}
                                  className="w-3.5 h-3.5 cursor-pointer accent-blue-600 mt-1"
                                />
                              )}
                            </div>
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800 font-medium text-slate-700 dark:text-slate-300">
                    {filteredSystemUsers.map(u => {
                      const p = u.permissions || {};
                      const isSelf = u.fnum === currentUser?.fnum;
                      const canModifyThisUser = canControlTargetUser(u);

                      return (
                        <tr key={u.fnum} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                          <td className="p-2.5 md:sticky md:left-0 z-10 bg-white dark:bg-slate-900 font-extrabold text-[11px] text-slate-900 dark:text-slate-100 w-[240px] min-w-[240px] truncate">
                            <button
                              type="button"
                              onClick={() => setSelectedClearanceUser(u)}
                              className="text-left font-extrabold text-blue-600 dark:text-blue-400 hover:underline flex items-center gap-1.5 cursor-pointer truncate w-full bg-transparent border-none p-0"
                              title="Click to inspect officer clearance dossier"
                            >
                              <Eye size={12} className="shrink-0 text-blue-500" />
                              <span className="truncate">{formatOfficerHeader(u)}</span>
                            </button>
                          </td>
                          <td className="p-2.5 text-center md:sticky md:left-[240px] z-10 bg-white dark:bg-slate-900 w-[120px] min-w-[120px]">
                            <select value={u.role || 'USER'} onChange={(e) => handleRoleTierChange(u.fnum, e.target.value)} disabled={isSelf || !canModifyThisUser || isReadOnlyObserver} className="border border-slate-300 dark:border-slate-700 rounded-md px-1.5 py-1 font-bold outline-none uppercase text-[10px] w-full truncate bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-200 disabled:opacity-50">
                              <option value="USER">USER</option>
                              <option value="CHARGE_OFFICE">CHARGE OFFICE</option>
                              <option value="STATION_USER">STATION USER</option>
                              <option value="STATION_ADMIN">STN ADMIN</option>
                              <option value="DIVISION_USER">DIV USER</option>
                              <option value="DIVISION_ADMIN">DIV ADMIN</option>
                              <option value="REGIONAL_USER">REG USER</option>
                              <option value="ASSISTANT_REGIONAL_ADMIN">ASST REG ADMIN</option>
                              <option value="REGIONAL_ADMIN">REG ADMIN</option>
                              <option value="ADMIN_USER">ADMIN USER</option>
                              <option value="ASSISTANT_SYSTEM_MANAGER">ASST SYS MANAGER</option>
                              <option value="SYSTEM_MANAGER">SYSTEM MANAGER</option>
                              <option value="ASSISTANT_SUPER_ADMIN">ASST SUPER ADMIN</option>
                              <option value="SUPER_ADMIN">SUPER ADMIN</option>
                            </select>
                          </td>
                          <td className="p-2.5 text-center md:sticky md:left-[360px] z-10 bg-white dark:bg-slate-900 w-[130px] min-w-[130px]">
                            <div className="flex items-center justify-center space-x-1">
                              {canModifyThisUser && !isReadOnlyObserver && (
                                <>
                                  <button type="button" onClick={() => handleBulkMatrixAction(u.fnum, true)} title="Check All" className="p-1 rounded bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 cursor-pointer"><CheckSquare size={12} /></button>
                                  <button type="button" onClick={() => handleBulkMatrixAction(u.fnum, false)} title="Uncheck All" className="p-1 rounded bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300 border border-red-200 dark:border-red-800 cursor-pointer"><Square size={12} /></button>
                                  {u.fnum !== 'A/2408' && (
                                    <button type="button" onClick={() => handleRevokeAccessCompletely(u.fnum, u.name)} title="Revoke Access (Move to Vault)" className="p-1 rounded bg-rose-50 text-rose-700 border border-rose-300 cursor-pointer"><XCircle size={12} /></button>
                                  )}
                                </>
                              )}
                              {isSuperAdmin && !isReadOnlyObserver && (
                                <button type="button" onClick={() => handleForcePassword(u.fnum, u.name)} title="Force Password" className="p-1 rounded bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800 cursor-pointer"><KeyRound size={12} /></button>
                              )}
                              {canManageInterop && !isChargeOfficeAccount(u) && !isSelf && (
                                <button
                                  type="button"
                                  onClick={() => handleRevokeInterop(u)}
                                  title={p.interop_revoked ? "Lift Interop Lock" : "Turn Off Interop"}
                                  className={`p-1 rounded border cursor-pointer ${
                                    p.interop_revoked
                                      ? 'bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-400'
                                      : 'bg-red-600 text-white border-red-700 hover:bg-red-700'
                                  }`}
                                >
                                  <Power size={12} />
                                </button>
                              )}
                            </div>
                          </td>
                          {visibleMatrixCols.map((col, idx) => {
                            const isObserverCol = col.key === 'global_observer';
                            const isOpenCol = col.key === 'global_open';
                            const isAiHrCol = col.key === 'ai_hr_access' || col.key === 'ai_hr_confidential';
                            const isEruCol = col.key === 'acc_eru_999';
                            const isInteropCol = Boolean(col.interopOnly);
                            const isColdArchiveCol = col.key === 'acc_cold_archive';
                            const isColdArchiveLocked = isColdArchiveCol && isColdArchiveLockedBySuperAdmin(u);
                            const hasDefaultEru = isEruCol && hasDefaultEru999Access(u);
                            const canManageEru = canGrantEru999Clearance(currentUser);
                            const isMutuallyDisabled = (isObserverCol && Boolean(p.global_open)) || (isOpenCol && Boolean(p.global_observer));
                            const isDisabled =
                              isSelf ||
                              isMutuallyDisabled ||
                              !canModifyThisUser ||
                              isReadOnlyObserver ||
                              hasDefaultEru ||
                              (isOpenCol && !isSuperAdmin) ||
                              (isAiHrCol && !isHighCommandAiController) ||
                              (isEruCol && !canManageEru) ||
                              (isInteropCol && (!canManageInterop || isChargeOfficeAccount(u))) ||
                              (isColdArchiveLocked && !isPrincipalSuperAdmin) ||
                              (isColdArchiveCol && isChargeOfficeAccount(u));
                            const isColChecked = isEruCol
                              ? (hasDefaultEru || Boolean(p[col.key]))
                              : col.key === 'interop_revoked'
                                ? Boolean(p[col.key])
                                : isColdArchiveCol
                                  ? canAccessColdArchive(u)
                                  : (p[col.key] !== false ? (['SUPER_ADMIN', 'ADMIN'].includes(u.role) || Boolean(p[col.key])) : false);

                            return (
                              <td key={idx} className="p-2 text-center border-l border-slate-100 dark:border-slate-800 w-20 min-w-[80px]">
                                <input
                                  type="checkbox"
                                  checked={isColChecked}
                                  disabled={isDisabled}
                                  title={
                                    isColdArchiveLocked
                                      ? 'Locked by Super Admin — only Super Admin can reinstate'
                                      : hasDefaultEru
                                        ? 'Express Default 999 ERU Access'
                                        : col.label
                                  }
                                  onChange={e => handleGranularPermissionChange(u.fnum, col.key, e.target.checked)}
                                  className={`w-3.5 h-3.5 rounded ${isDisabled ? 'opacity-30 cursor-not-allowed' : 'cursor-pointer'} accent-blue-600`}
                                />
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="w-full overflow-x-auto custom-scrollbar">
              <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs whitespace-nowrap">
                <thead className="bg-red-950/30 text-red-900 dark:text-red-300 uppercase font-black text-[10px]">
                  <tr>
                    <th className="p-3 text-left">Officer Details</th>
                    <th className="p-3 text-left">Contact & Identifiers</th>
                    <th className="p-3 text-left">Revocation Reason</th>
                    <th className="p-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800 font-medium text-slate-700 dark:text-slate-300 bg-red-50/30 dark:bg-slate-900">
                  {filteredRevoked.map(u => (
                    <tr key={u.fnum} className="hover:bg-red-50 dark:hover:bg-slate-800/50">
                      <td className="p-3">
                        <div className="font-extrabold text-slate-900 dark:text-slate-100">{formatOfficerHeader(u)}</div>
                        <div className="text-[10px] text-slate-500 mt-0.5">{u.station} / {u.region}</div>
                      </td>
                      <td className="p-3">
                        <div>IPPS: <span className="font-bold">{u.ipps || 'N/A'}</span> | NIN: <span className="font-bold">{u.nin || 'N/A'}</span></div>
                        <div className="text-[10px] text-slate-500 mt-0.5">{u.email || 'No Email'} • {u.phone || 'No Phone'}</div>
                      </td>
                      <td className="p-3 whitespace-normal break-words max-w-xs">
                        <div className="text-red-700 dark:text-red-400 font-bold text-[11px] bg-red-100 dark:bg-red-900/30 px-2 py-1 rounded inline-block">
                          {getRevocationReason(u.fnum)}
                        </div>
                      </td>
                      <td className="p-3 text-right space-x-2">
                        <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedPendingUser(u); }} className="bg-blue-600 hover:bg-blue-700 text-white font-bold py-1.5 px-3 rounded-lg text-[10px] shadow-sm inline-flex items-center transition cursor-pointer">
                          <Eye size={12} className="mr-1.5"/> Inspect Dossier
                        </button>
                        
                        {!isReadOnlyObserver && (
                          <button type="button" onClick={() => handleRegrantAccess(u.fnum, u.name)} className="bg-emerald-600 hover:bg-emerald-700 text-white px-3 py-1.5 rounded-lg font-bold text-[10px] shadow-sm flex items-center inline-flex transition cursor-pointer">
                            <Unlock size={12} className="mr-1.5"/> Restore
                          </button>
                        )}
                        
                        {isSuperAdmin && !isReadOnlyObserver ? (
                          <button type="button" onClick={() => handlePermanentDelete(u.fnum, u.name)} className="bg-red-600 hover:bg-red-700 text-white px-3 py-1.5 rounded-lg font-bold text-[10px] shadow-sm flex items-center inline-flex transition cursor-pointer">
                            <Trash2 size={12} className="mr-1.5"/> Purge
                          </button>
                        ) : (
                          <span className="text-[10px] text-slate-400 italic">Restricted</span>
                        )}
                      </td>
                    </tr>
                  ))}
                  {filteredRevoked.length === 0 && (
                    <tr>
                      <td colSpan="4" className="p-8 text-center text-slate-500 font-bold text-xs">No revoked accounts currently logged in the vault.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {activeTab === 'roster' && (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xs border border-slate-200 dark:border-slate-800 overflow-hidden w-full">
          <div className="bg-slate-900 dark:bg-slate-950 px-4 py-2.5 border-b border-slate-800 text-white font-semibold text-xs uppercase">
            Command Directory & System Roster
          </div>
          {loadingUsers ? (
            <div className="p-8 text-center text-slate-500 dark:text-slate-400 font-medium animate-pulse text-xs">Compiling roster...</div>
          ) : (
            <div className="w-full overflow-x-auto custom-scrollbar">
              <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs whitespace-nowrap">
                <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[11px]">
                  <tr><th className="px-4 py-3.5 text-left">Officer Details</th><th className="px-4 py-3.5 text-left">Identifiers</th><th className="px-4 py-3.5 text-left">Contact Data</th><th className="px-4 py-3.5 text-right">Actions</th></tr>
                </thead>
                <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                  {filteredSystemUsers.map((user) => (
                    <tr key={user.fnum} className="hover:bg-cyan-50/50 dark:hover:bg-slate-800">
                      <td className="px-4 py-3"><div className="font-extrabold text-slate-900 dark:text-slate-100">{formatOfficerHeader(user)}</div></td>
                      <td className="px-4 py-3 text-slate-700 dark:text-slate-300">IPPS: {user.ipps || 'N/A'}</td>
                      <td className="px-4 py-3 text-slate-700 dark:text-slate-300">{user.phone || 'N/A'}</td>
                      <td className="px-4 py-3 text-right">
                        {isSuperAdmin && !isReadOnlyObserver && (
                          <button onClick={() => handleForcePassword(user.fnum, user.name)} className="px-3 py-1.5 rounded-lg bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 font-bold text-[10px] cursor-pointer"><KeyRound size={12} className="inline mr-1" /> Force Password</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {activeTab === 'requests' && (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xs border border-amber-200 dark:border-amber-900/50 overflow-hidden w-full">
          <div className="bg-slate-900 dark:bg-slate-950 px-4 py-2.5 text-white font-semibold text-xs uppercase flex justify-between items-center">
            <span>HR Modification & Transfer Requests</span>
            <span className="text-[10px] text-amber-400 font-normal">Click any entry to inspect full transfer history trail & approval metadata</span>
          </div>
          <div className="w-full overflow-x-auto custom-scrollbar">
            <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs whitespace-nowrap">
              <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[11px]">
                <tr>
                  <th className="px-4 py-3.5 text-left">Officer Details</th>
                  <th className="px-4 py-3.5 text-left">Current Station / Region</th>
                  <th className="px-4 py-3.5 text-left">Requested Station / Region</th>
                  <th className="px-4 py-3.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                {filteredRequests.map((req) => (
                  <tr key={req.id || req.sn} onClick={() => setSelectedModRequest(req)} className="hover:bg-amber-50/50 dark:hover:bg-slate-800 cursor-pointer transition-colors group">
                    <td className="px-4 py-3 text-slate-900 dark:text-slate-100 font-extrabold flex items-center gap-2">
                      <Eye size={14} className="text-amber-500 group-hover:scale-110 transition-transform"/>
                      {formatOfficerHeader({ fnum: req.fnum, rank: req.current_rank, name: req.current_name })}
                    </td>
                    <td className="px-4 py-3 text-slate-700 dark:text-slate-300 font-bold">{req.current_station || 'N/A'} / {req.current_region || 'N/A'}</td>
                    <td className="px-4 py-3 text-amber-600 dark:text-amber-400 font-black">{req.requested_station || 'N/A'} / {req.requested_region || 'N/A'}</td>
                    <td className="px-4 py-3 text-right space-x-2">
                      <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedModRequest(req); }} className="bg-amber-600 hover:bg-amber-700 text-white font-bold py-1.5 px-3 rounded-md text-[11px] cursor-pointer shadow-sm">
                        Inspect Transfer
                      </button>
                    </td>
                  </tr>
                ))}
                {filteredRequests.length === 0 && (
                  <tr>
                    <td colSpan="4" className="p-8 text-center text-slate-500 font-bold text-xs">No active HR modification or transfer requests pending.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {activeTab === 'logs' && (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xs border border-slate-200 dark:border-slate-800 overflow-hidden w-full flex flex-col">
          <div className="bg-slate-900 dark:bg-slate-950 px-4 py-2.5 text-white font-semibold text-xs uppercase shrink-0 flex items-center justify-between">
            <span>System Audit &amp; Authentication Logs</span>
            <span className="text-[10px] text-slate-400 font-normal normal-case">
              Click any row to open full forensic dossier
            </span>
          </div>

          <div className="w-full overflow-auto max-h-[65vh] custom-scrollbar">
            <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs">
              <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[10px] whitespace-nowrap sticky top-0 z-20 shadow-md">
                <tr>
                  <th className="px-4 py-3 text-left w-36">Timestamp</th>
                  <th className="px-4 py-3 text-left w-44">User</th>
                  <th className="px-4 py-3 text-left w-36">Event Type</th>
                  <th className="px-4 py-3 text-left">Details / Lifecycle Context</th>
                </tr>
              </thead>
              <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                {filteredLogs.map((log) => {
                  const evType = (log.event_type || '').toUpperCase();
                  let badgeColor = 'bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-300';
                  if (evType.includes('AUTH') || evType.includes('LOGIN') || evType.includes('SESSION')) {
                    badgeColor = 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300';
                  } else if (evType.includes('LOGOUT') || evType.includes('TIMEOUT') || evType.includes('REVOKE')) {
                    badgeColor = 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300';
                  } else if (evType.includes('SUBMIT') || evType.includes('CREATE') || evType.includes('REGISTER')) {
                    badgeColor = 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300';
                  }

                  return (
                    <tr
                      key={log.id}
                      onClick={() => setSelectedAuditLog(log)}
                      className="hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer transition-colors"
                    >
                      <td className="px-4 py-2.5 font-mono text-[10px] text-slate-500 dark:text-slate-400 whitespace-nowrap">
                        {log.created_at}
                      </td>

                      <td className="px-4 py-2.5 font-extrabold text-blue-700 dark:text-blue-400 whitespace-nowrap text-[11px]">
                        {log.user_fnum} {log.user_name ? `- ${log.user_name}` : ''}
                      </td>

                      <td className="px-4 py-2.5 uppercase font-extrabold text-[10px] whitespace-nowrap">
                        <span className={`px-2 py-0.5 rounded-full text-[9px] font-bold ${badgeColor}`}>
                          {log.event_type}
                        </span>
                      </td>

                      <td className="px-4 py-2.5 text-[11px] text-slate-700 dark:text-slate-300 font-medium max-w-xl">
                        <div className="line-clamp-2 break-words">
                          {log.details?.includes('Target: SYSTEM | Changes: | Remarks:')
                            ? 'Standard System Authentication / Active Session Lifecycle'
                            : log.details}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {activeTab === 'account-activity' && <AccountActivityHistoryTab />}

      {activeTab === 'forensics' && canViewForensicVerifier && (
        <ExportIntegrityVerifier
          currentUser={currentUser}
        />
      )}

      {activeTab === 'cold-archive' && canViewColdArchive && (
        <ColdArchiveVault currentUser={currentUser} />
      )}

      {activeTab === 'resets' && (
        <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xs border border-red-200 dark:border-red-900/50 overflow-hidden w-full">
          <div className="bg-slate-900 dark:bg-slate-950 px-4 py-2.5 text-white font-semibold text-xs uppercase">Authorized Password Recovery</div>
          <div className="w-full overflow-x-auto custom-scrollbar">
            <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-800 text-xs whitespace-nowrap">
              <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[11px]">
                <tr><th className="px-4 py-3.5 text-left">Date</th><th className="px-4 py-3.5 text-left">Officer</th><th className="px-4 py-3.5 text-right">Action</th></tr>
              </thead>
              <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                {filteredResets.map((req) => (
                  <tr key={req.id} className="hover:bg-red-50/50 dark:hover:bg-slate-800">
                    <td className="px-4 py-2.5 font-bold text-[10px] text-slate-500 dark:text-slate-400">{req.request_date}</td>
                    <td className="px-4 py-2.5 font-extrabold text-blue-700 dark:text-blue-400">{formatOfficerHeader({ fnum: req.fnum, rank: req.rank, name: req.name })}</td>
                    <td className="px-4 py-2.5 text-right space-x-2">
                      {!isReadOnlyObserver && (
                        <>
                          <button onClick={() => handleResetAction(req.id, "APPROVE")} className="bg-red-600 hover:bg-red-700 text-white font-bold py-1 px-2.5 rounded text-[11px] cursor-pointer">Authorize Reset</button>
                          <button onClick={() => handleResetAction(req.id, "REJECT")} className="bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 font-bold py-1 px-2.5 rounded text-[11px] cursor-pointer">Reject</button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {showDelegationModal && !isReadOnlyObserver && (
        <div className="fixed inset-0 bg-black/80 z-[999999] flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-4xl p-6 flex flex-col h-[90vh] shadow-2xl text-white">
            
            <div className="shrink-0 space-y-4">
              <div className="flex justify-between items-center border-b border-slate-800 pb-3">
                <h3 className="text-sm font-extrabold uppercase flex items-center">
                  <Award className="w-4 h-4 mr-2 text-yellow-400" /> Delegate Command Approval Powers & Absence Status
                </h3>
                <button onClick={() => setShowDelegationModal(false)} className="text-slate-400 hover:text-white cursor-pointer"><X size={18}/></button>
              </div>
                
              <p className="text-xs text-slate-400">Search and select an officer in your command jurisdiction to delegate acting approval privileges, or broadcast your official command absence status.</p>
                
              <div className="bg-slate-950 p-4 rounded-xl border border-slate-800 space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h4 className="text-xs font-black uppercase text-amber-400">Broadcast Commander Leave / Absence Status</h4>
                    <p className="text-[10px] text-slate-400">If you are away (e.g., on leave or course), select a reason below to notify command nodes.</p>
                  </div>
                  <ToggleSwitch 
                    checked={currentUser?.permissions?.manual_delegation || false} 
                    onChange={() => {
                      const nextAway = !(currentUser?.permissions?.manual_delegation);
                      if (nextAway) {
                        setIsConfiguringBroadcast(true); 
                      } else {
                        saveBroadcast(false, null, null, null, null);
                      }
                    }} 
                  />
                </div>

                {isConfiguringBroadcast && (
                  <div className="bg-slate-900 p-3 rounded-lg border border-amber-500/50 mt-3 animate-in slide-in-from-top-2">
                    <div className="text-[10px] text-amber-300 font-bold uppercase mb-2">Configure Absence Details</div>
                    <div className="flex flex-col space-y-3 mb-3">
                      
                      <div className="flex space-x-3 items-end">
                        <div className="flex-1">
                          <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">Absence Reason</label>
                          <select 
                            id="bc-absence-reason"
                            defaultValue="Annual Leave"
                            className="w-full bg-slate-950 border border-slate-700 rounded-lg p-1.5 text-xs font-bold text-white outline-none cursor-pointer"
                          >
                            <option value="Annual Leave">Annual Leave</option>
                            <option value="Pass Leave">Pass Leave</option>
                            <option value="Official Course / Training">Official Course / Training</option>
                            <option value="Duty Out / Mission Deployment">Duty Out / Mission Deployment</option>
                            <option value="Medical Leave/ Maternity Leave / Sick Sheet">Medical Leave/Maternity Leave / Sick Sheet</option>
                            <option value="Off Duty / Rest Days">Off Duty / Rest Days</option>
                          </select>
                        </div>
                        <div className="flex-1">
                          <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">Delegatee FNum</label>
                          <input 
                            id="bc-delegatee-fnum"
                            type="text" 
                            placeholder="Type or click 'Select' below..." 
                            className="w-full bg-slate-950 text-white text-xs p-1.5 rounded-lg border border-slate-700 outline-none" 
                          />
                        </div>
                      </div>

                      <div className="flex space-x-3">
                        <div className="flex-1 relative">
                          <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">Leave Start Date</label>
                          <input 
                            id="bc-start-date"
                            type="date" 
                            onClick={(e) => e.target.showPicker && e.target.showPicker()}
                            className="w-full bg-slate-950 text-white text-xs p-2 rounded-lg border border-slate-700 outline-none focus:border-amber-500 cursor-pointer [color-scheme:dark]" 
                          />
                        </div>
                        <div className="flex-1 relative">
                          <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">Leave End Date</label>
                          <input 
                            id="bc-end-date"
                            type="date" 
                            onClick={(e) => e.target.showPicker && e.target.showPicker()}
                            className="w-full bg-slate-950 text-white text-xs p-2 rounded-lg border border-slate-700 outline-none focus:border-amber-500 cursor-pointer [color-scheme:dark]" 
                          />
                        </div>
                      </div>
                    </div>

                    <div className="flex justify-end space-x-2">
                      <button onClick={() => setIsConfiguringBroadcast(false)} className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-white rounded font-bold text-[10px] cursor-pointer">Cancel</button>
                      <button onClick={() => {
                        const reason = document.getElementById('bc-absence-reason')?.value;
                        const delegateeFnum = document.getElementById('bc-delegatee-fnum')?.value;
                        const startDate = document.getElementById('bc-start-date')?.value;
                        const endDate = document.getElementById('bc-end-date')?.value;

                        if (!delegateeFnum || !startDate || !endDate) return alert("Please fill out the Delegatee FNum and select dates from the calendar.");
                        saveBroadcast(true, reason, delegateeFnum, startDate, endDate);
                        setIsConfiguringBroadcast(false);
                      }} className="px-3 py-1.5 bg-amber-600 hover:bg-amber-500 text-white rounded font-bold text-[10px] flex items-center cursor-pointer"><CheckCircle size={12} className="mr-1"/> Save & Broadcast Status</button>
                    </div>
                  </div>
                )}
              </div>

              <div className="relative flex items-center pt-2">
                <Search size={14} className="absolute left-3 text-slate-400" />
                <input 
                  type="text"
                  value={delegationSearchTerm}
                  onChange={(e) => setDelegationSearchTerm(e.target.value)}
                  placeholder="Search by name, F/No, or station..."
                  className="w-full pl-9 pr-3 py-2 bg-slate-800 border border-slate-700 rounded-xl text-xs font-bold text-white outline-none focus:border-indigo-500"
                />
                {delegationSearchTerm && <button onClick={() => setDelegationSearchTerm('')} className="absolute right-3 text-slate-400 hover:text-white text-xs font-bold">×</button>}
              </div>
            </div>

            <div className="flex-1 overflow-y-auto space-y-3 custom-scrollbar pr-2 mt-4 bg-slate-900 rounded-xl">
              {allSystemUsers
                .filter(u => {
                  if (u.role === 'SUPER_ADMIN' || !canControlTargetUser(u)) return false;
                  if (!delegationSearchTerm.trim()) return true;
                  const term = delegationSearchTerm.trim().toLowerCase();
                  return (u.name || "").toLowerCase().includes(term) || (u.fnum || "").toLowerCase().includes(term) || (u.station || "").toLowerCase().includes(term);
                })
                .map(u => {
                  const uPerms = u.permissions || {};
                  const isDelegated = uPerms.can_approve === true;

                  return (
                    <div key={u.fnum} className={`p-4 rounded-xl space-y-3 border transition-all duration-300 ${
                      isDelegated 
                        ? 'bg-slate-800 border-emerald-500 shadow-[0_0_15px_rgba(16,185,129,0.15)]' 
                        : 'bg-slate-800/90 border-slate-700 hover:border-indigo-500'
                    }`}>
                      <div className="flex items-center justify-between">
                        <div>
                          <div className="font-bold text-xs">{formatOfficerHeader(u)}</div>
                          <div className="text-[10px] text-slate-400 mt-0.5">{u.station} / {u.region} • <span className="text-yellow-400 font-semibold">{u.role}</span></div>
                        </div>
                        
                        <div className="flex flex-col items-end shrink-0 space-y-1.5">
                          {isConfiguringBroadcast && (
                            <button 
                              onClick={() => {
                                const input = document.getElementById('bc-delegatee-fnum');
                                if (input) input.value = u.fnum;
                              }}
                              className="px-3 py-1 mb-1 rounded text-[9px] font-black uppercase transition-all cursor-pointer border bg-slate-900 text-amber-500 border-amber-500/50 hover:bg-amber-500/20"
                            >
                              Select as Delegatee
                            </button>
                          )}

                          <div className="flex items-center space-x-2">
                            <span className={`text-[10px] font-black uppercase tracking-wider ${isDelegated ? 'text-emerald-400' : 'text-slate-500'}`}>
                              {isDelegated ? 'Acting Power: ON' : 'Acting Power: OFF'}
                            </span>
                            <ToggleSwitch 
                              checked={isDelegated} 
                              onChange={() => {
                                if (isDelegated) {
                                  handleToggleDelegationPower(u, false);
                                } else {
                                  setActiveDelegationId(u.fnum);
                                }
                              }} 
                            />
                          </div>
                          {isDelegated && (
                            <div className="text-[8px] bg-emerald-500/20 text-emerald-300 px-2 py-0.5 rounded border border-emerald-500/30 font-bold uppercase tracking-widest text-right">
                              Active Delegatee
                            </div>
                          )}
                        </div>
                      </div>

                      {activeDelegationId === u.fnum && !isDelegated && (
                        <div className="bg-slate-900 p-3 rounded-lg border border-indigo-500/50 mt-3 animate-in slide-in-from-top-2">
                          <div className="text-[10px] text-indigo-300 font-bold uppercase mb-2">Set Active Delegation Period</div>
                          <div className="flex space-x-3 mb-3">
                            <div className="flex-1 relative">
                              <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">Start Date</label>
                              <input 
                                id={`del-start-date-${u.fnum}`}
                                type="date" 
                                onClick={(e) => e.target.showPicker && e.target.showPicker()}
                                className="w-full bg-slate-950 text-white text-xs p-2 rounded-lg border border-slate-700 outline-none focus:border-emerald-500 cursor-pointer [color-scheme:dark]" 
                              />
                            </div>
                            <div className="flex-1 relative">
                              <label className="text-[9px] uppercase font-bold text-slate-400 mb-1 block">End Date</label>
                              <input 
                                id={`del-end-date-${u.fnum}`}
                                type="date" 
                                onClick={(e) => e.target.showPicker && e.target.showPicker()}
                                className="w-full bg-slate-950 text-white text-xs p-2 rounded-lg border border-slate-700 outline-none focus:border-emerald-500 cursor-pointer [color-scheme:dark]" 
                              />
                            </div>
                          </div>
                          <div className="flex justify-end space-x-2">
                            <button onClick={() => setActiveDelegationId(null)} className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-white rounded font-bold text-[10px] cursor-pointer">Cancel</button>
                            <button onClick={() => {
                              const sDate = document.getElementById(`del-start-date-${u.fnum}`)?.value;
                              const eDate = document.getElementById(`del-end-date-${u.fnum}`)?.value;
                              if (!sDate || !eDate) return alert("Please select both start and end dates from the calendar.");
                              handleToggleDelegationPower(u, true, sDate, eDate);
                            }} className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded font-bold text-[10px] flex items-center cursor-pointer"><CheckCircle size={12} className="mr-1"/> Confirm & Grant</button>
                          </div>
                        </div>
                      )}

                      <div className="bg-slate-950 p-2.5 rounded-lg border border-slate-800 space-y-1.5">
                        <span className="text-[9px] font-extrabold uppercase tracking-wider text-slate-400 block">Scoped Acting Powers Checklist:</span>
                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-[10px]">
                          {CLEARANCE_MATRIX_COLS.filter(col => !col.interopOnly).map(col => {
                            const isEruCol = col.key === 'acc_eru_999';
                            const hasDefaultEru = isEruCol && hasDefaultEru999Access(u);
                            const isEruLocked = isEruCol && (hasDefaultEru || !canGrantEru999Clearance(currentUser));
                            const isChecked = hasDefaultEru || uPerms[col.key] === true;
                            return (
                              <label key={col.key} className={`flex items-center space-x-1.5 text-slate-300 truncate ${isEruLocked ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer hover:text-white'}`}>
                                <input 
                                  type="checkbox"
                                  checked={isChecked}
                                  disabled={isEruLocked}

                                  onChange={async (e) => {
                                    const nextPerms = { ...uPerms, [col.key]: e.target.checked, can_approve: true };
                                    
                                    u.permissions = nextPerms;
                                    setAllSystemUsers([...allSystemUsers]);

                                    try {
                                      const res = await authFetch(`/api/v1/admin/users/${encodeURIComponent(u.fnum)}/access`, {
                                        method: "PUT",
                                        headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ role: u.role, permissions: nextPerms })
                                      });
                                      if (!res.ok) throw new Error("Failed to update.");
                                    } catch (err) {
                                      alert(`❌ Error: ${err.message}`);
                                      fetchAllSystemUsers(); 
                                    }
                                  }}
                                  className="w-3.5 h-3.5 accent-blue-600 rounded cursor-pointer shrink-0"
                                />
                                <span className="truncate" title={col.label}>{col.label}</span>
                              </label>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  );
                })}
            </div>
              
            <div className="flex justify-end pt-4 border-t border-slate-800 shrink-0 mt-2">
              <button onClick={() => setShowDelegationModal(false)} className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl font-bold text-xs cursor-pointer">Done</button>
            </div>
          </div>
        </div>
      )}

      <SignupDossierModal user={selectedPendingUser} onClose={() => setSelectedPendingUser(null)} setViewingPhotoModal={setViewingPhotoModal} currentUser={currentUser} isProcessingAction={isProcessingAction} handleRejectUser={handleRejectUser} handleApproveUser={handleApproveUser} handleRegrantAccess={handleRegrantAccess} handlePermanentDelete={handlePermanentDelete} isSuperAdmin={isSuperAdmin} canModifyUser={canControlTargetUser} isReadOnlyObserver={isReadOnlyObserver} />
      <UserClearanceDossierModal 
        user={allSystemUsers.find(u => u.fnum === selectedClearanceUser?.fnum) || selectedClearanceUser} 
        onClose={() => setSelectedClearanceUser(null)} 
        currentUser={currentUser} 
        onUpdatePermissions={handleGranularPermissionChange} 
        onRevokeInterop={handleRevokeInterop}
      />
      <TransferDossierModal req={selectedModRequest} onClose={() => setSelectedModRequest(null)} handleReviewRequest={handleReviewRequest} isReadOnlyObserver={isReadOnlyObserver} />
      <LockdownMatrixModal isOpen={showLockdownModal} onClose={() => setShowLockdownModal(false)} activeLockdownSummary={activeLockdownSummary} lockdownData={lockdownData} handleToggleLockdown={handleToggleLockdown} lockdownRegionFilter={lockdownRegionFilter} setLockdownRegionFilter={setLockdownRegionFilter} />
      <RevocationModal prompt={revokePrompt} setPrompt={setRevokePrompt} executeRoleChange={() => {}} executePermissionChange={() => {}} />
      <BriefingPreviewModal isOpen={showBriefingModal} onClose={() => setShowBriefingModal(false)} onDispatch={handleManualBriefDispatch} isDispatching={isTriggeringBriefs} />

      <CreateChargeOfficeModal
        isOpen={showCreateChargeOfficeModal}
        onClose={() => setShowCreateChargeOfficeModal(false)}
        currentUser={currentUser}  
        onCreated={() => {
          fetchAllSystemUsers();
          fetchAuditLogs();
        }}
      />

      <AuditLogDossierModal
        log={selectedAuditLog}
        onClose={() => setSelectedAuditLog(null)}
      />

      {viewingPhotoModal && (
        <div className="fixed inset-0 bg-black/90 z-[400] flex justify-center items-center p-4" onClick={() => setViewingPhotoModal(null)}>
          <button className="absolute top-6 right-6 text-white bg-white/10 p-2 rounded-full"><X size={24}/></button>
          <img src={viewingPhotoModal} alt="Enlarged" className="max-w-full max-h-[85vh] object-contain rounded-xl shadow-2xl" onClick={(e) => e.stopPropagation()} />
        </div>
      )}
    </div>  
  );
};

export default AdminApprovals;