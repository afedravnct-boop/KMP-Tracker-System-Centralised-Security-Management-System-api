// src/components/adminUtils.js

// 🟢 UTILITY MOVED HERE TO BREAK CIRCULAR DEPENDENCY
export const stripHtmlTags = (str) => {
  if (!str) return '';
  return str.toString().replace(/<[^>]*>?/gm, '');
};

export const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "FLYING SQUAD", "CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU"]
};

export const TOP_TIER_ROLES = ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'SYSTEM_ADMIN'];

export const INTEROP_PERMISSION_KEYS = [
  'acc_interop',
  'interop_access',
  'interop_dispatch',
  'interop_execute_disposal',
  'interop_portfolio_all',
  'interop_revoked',
];

export const canManageInteropAccess = (user) => {
  if (!user) return false;
  const role = String(user.role || '').trim().toUpperCase();
  const pos = String(user.position || '').trim().toUpperCase();

  if (['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role)) return true;
  if (pos.includes('KMP COMMANDER') || pos.includes('DEPUTY KMP COMMANDER')) return true;
  if (pos.includes('KMP') && pos.includes('CID') && pos.includes('COMMANDER')) return true;

  return false;
};

export const isChargeOfficeAccount = (user) => {
  if (!user) return false;
  const role = String(user.role || '').trim().toUpperCase();
  const pos = String(user.position || '').trim().toUpperCase();
  const fnum = String(user.fnum || '').trim().toUpperCase();
  return (
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(role) ||
    pos.includes('CHARGE OFFICE') ||
    fnum.startsWith('CO-')
  );
};

export const buildRevokedInteropPermissions = (currentPerms = {}) => {
  const next = {
    ...(currentPerms || {}),
    super_admin_locks: { ...((currentPerms && currentPerms.super_admin_locks) || {}) },
  };

  INTEROP_PERMISSION_KEYS.forEach((key) => {
    next[key] = key === 'interop_revoked';
    if (key !== 'interop_revoked') {
      next.super_admin_locks[key] = true;
    }
  });
  next.interop_scope = '';

  return next;
};

export const getRoleWeight = (role) => {
  if (role === 'SUPER_ADMIN') return 100;
  if (role === 'ASSISTANT_SUPER_ADMIN') return 90;
  if (role === 'SYSTEM_ADMIN') return 80;
  if (role === 'ADMIN_USER' || role === 'ADMIN' || role === 'RPC') return 70;
  if (role === 'DIVISION_ADMIN') return 60; 
  if (role === 'STATION_ADMIN') return 50;  
  if (role === 'USER') return 10;
  return 0; 
};

export const canModifyUser = (currentUser, targetUser) => {
  if (!currentUser || !targetUser) return false;
  if (currentUser.role === 'SUPER_ADMIN') return true; 
  if (currentUser.fnum === targetUser.fnum) return false; 
   
  const currWeight = getRoleWeight(currentUser.role);
  const targetWeight = getRoleWeight(targetUser.role);
   
  if (currWeight <= targetWeight) return false; 
  if (currentUser.role === 'ASSISTANT_SUPER_ADMIN') return true; 
   
  return currentUser.region === targetUser.region; 
};

export const grantExpressAccess = (role, currentPerms) => {
  let newPerms = { ...(currentPerms || {}) };
   
  const baseModules = ['acc_home', 'acc_profile', 'acc_comms', 'acc_crime', 'acc_ops', 'acc_stories', 'acc_documents', 'acc_lockup', 'log_lockup'];
  const adminModules = ['log_lockup', 'acc_est', 'acc_analytics', 'acc_hr', 'acc_ledgers'];
  const topModules = ['acc_approvals', 'acc_consolidated', 'acc_roster'];

  if (role !== 'REVOKED') {
      baseModules.forEach(key => {
          if (!newPerms?.super_admin_locks?.[key]) newPerms[key] = true;
      });
  }

  if (['STATION_ADMIN', 'DIVISION_ADMIN', 'ADMIN_USER', 'ADMIN', 'RPC', 'SYSTEM_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role)) {
      adminModules.forEach(key => {
          if (!newPerms?.super_admin_locks?.[key]) newPerms[key] = true;
      });
  }

  if (['SYSTEM_ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(role)) {
      topModules.forEach(key => {
          if (!newPerms?.super_admin_locks?.[key]) newPerms[key] = true;
      });
  }

  if (role === 'ASSISTANT_SUPER_ADMIN') {
      if (!newPerms?.super_admin_locks?.view_global_roster) newPerms.view_global_roster = true;
      if (!newPerms?.super_admin_locks?.export_data) newPerms.export_data = true;
  }

  // 🟢 AUTOMATICALLY UNLOCK ALL VIEW MODULES IF GLOBAL OBSERVER, GLOBAL ROSTER, OR GLOBAL FULL ACCESS IS ACTIVE
  if (newPerms.global_observer === true || newPerms.view_global_roster === true || newPerms.global_open === true) {
      const allModules = [...baseModules, ...adminModules, ...topModules];
      allModules.forEach(key => {
          newPerms[key] = true;
      });
  }

  if (currentPerms?.interop_revoked === true) {
    newPerms = buildRevokedInteropPermissions(newPerms);
  }
   
  return newPerms;
};

export const CLEARANCE_MATRIX_COLS = [
  { key: 'global_observer', label: 'Global Observer (Read-Only)', color: 'fuchsia', bg: 'bg-fuchsia-50/50' },
  { key: 'global_open', label: 'Global Full Access (Open/Editable)', color: 'blue', bg: 'bg-blue-50/50' },
  { key: 'ai_hr_access', label: 'AI Nominal Roll', color: 'amber', bg: 'bg-amber-100/60' },
  { key: 'acc_home', label: 'Home Dash', color: 'slate', bg: 'bg-slate-100/50' },
  { key: 'acc_profile', label: 'Profile', color: 'slate', bg: 'bg-slate-100/50' },
  { key: 'acc_comms', label: 'Command Comms', color: 'blue', bg: 'bg-blue-50/50' },
  { key: 'acc_crime', label: 'Crime Registry', color: 'blue', bg: 'bg-blue-50/50' },
  { key: 'acc_lockup', label: 'Access Lock-up Matrix', color: 'amber', bg: 'bg-amber-50/50' }, // 🟢 Added Lock-up Access
  { key: 'log_lockup', label: 'Feed Lock-up Census', color: 'amber', bg: 'bg-amber-50/50' },     // 🟢 Added Lock-up Data Entry
  { key: 'acc_ops', label: 'Disruptive Ops', color: 'blue', bg: 'bg-blue-50/50' },
  { key: 'acc_stories', label: 'Success Stories', color: 'blue', bg: 'bg-blue-50/50' },
  { key: 'acc_est', label: 'Establishments', color: 'indigo', bg: 'bg-indigo-50/50' },
  { key: 'acc_hr', label: 'Nominal Roll', color: 'indigo', bg: 'bg-indigo-50/50' },
  { key: 'acc_documents', label: 'Documents', color: 'indigo', bg: 'bg-indigo-50/50' },
  { key: 'acc_ledgers', label: 'Reports & Ledgers', color: 'emerald', bg: 'bg-emerald-50/50' },
  { key: 'acc_consolidated', label: 'Consolidated', color: 'emerald', bg: 'bg-emerald-50/50' },
  { key: 'acc_analytics', label: 'Analytics & Reports', color: 'emerald', bg: 'bg-emerald-50/50' },
  { key: 'acc_approvals', label: 'Access Approvals', color: 'red', bg: 'bg-red-50/50' },
  { key: 'acc_roster', label: 'System Roster', color: 'red', bg: 'bg-red-50/50' },
  { key: 'acc_online', label: 'Active Online', color: 'red', bg: 'bg-red-50/50' },
  { key: 'export_data', label: 'Master Export', color: 'red', bg: 'bg-red-50/50' },
  { key: 'export_logs', label: 'Export Logs', color: 'red', bg: 'bg-red-50/50' },
  { key: 'acc_documents_download', label: 'Documents Download', color: 'indigo', bg: 'bg-indigo-50/50' },
  { key: 'acc_exhibits', label: 'Impounded Fleet & Exhibits', color: 'emerald', bg: 'bg-emerald-50/50' },
  { key: 'acc_eru_999', label: '999 ERU' },
  { key: 'acc_interop', label: 'Interop Gateway', color: 'red', bg: 'bg-red-50/50', interopOnly: true },
  { key: 'interop_revoked', label: 'Interop Revoked', color: 'red', bg: 'bg-red-100/60', interopOnly: true },
  { key: 'acc_cold_archive', label: 'Cold Archive' }
];

// 🟢 Enforces Force/File Number first, followed by Rank and Name
export const formatOfficerHeader = (user) => {
  if (!user) return 'UNKNOWN OFFICER';
  const fnum = stripHtmlTags(user.fnum || user.f_num || 'NO-FNUM').trim().toUpperCase();
  const rank = stripHtmlTags(user.rank || 'OFFICER').trim().toUpperCase();
  const name = stripHtmlTags(user.name || 'UNKNOWN').trim().toUpperCase();
  return `${fnum} ${rank} ${name}`.trim();
};
