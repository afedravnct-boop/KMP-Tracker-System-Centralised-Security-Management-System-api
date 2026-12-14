// src/components/AccountActivityHistoryTab.jsx
import React, { useState, useEffect, useCallback } from 'react';
import {
  Search, Download, Calendar, Shield, UserCheck, UserX, Trash2,
  Loader2, Eye, RefreshCw, Activity, Maximize2, Minimize2,
  ChevronDown, ChevronUp, ChevronsDownUp, ChevronsUpDown
} from 'lucide-react';
import { authFetch } from './api';
import AuditLogDossierModal from './AuditLogDossierModal';

const TIME_PRESETS = [
  { key: 'ALL_SINCE_SIGNUP', label: 'Since Signup' },
  { key: 'TODAY', label: 'Today' },
  { key: '1W', label: '1 Week' },
  { key: '1M', label: '1 Month' },
  { key: '3M', label: '3 Months' },
  { key: '6M', label: '6 Months' },
  { key: '1Y', label: '1 Year' },
  { key: 'CUSTOM', label: 'Custom Range' },
];

const AccountActivityHistoryTab = () => {
  const [accountGroup, setAccountGroup] = useState('ACTIVE');
  const [accountSearch, setAccountSearch] = useState('');
  const [accounts, setAccounts] = useState([]);
  const [loadingAccounts, setLoadingAccounts] = useState(false);

  const [selectedAccount, setSelectedAccount] = useState(null);
  const [preset, setPreset] = useState('ALL_SINCE_SIGNUP');
  const [startDt, setStartDt] = useState('');
  const [endDt, setEndDt] = useState('');
  const [actionFilter, setActionFilter] = useState('ALL');

  const [timeline, setTimeline] = useState(null);
  const [loadingTimeline, setLoadingTimeline] = useState(false);
  const [exportingZip, setExportingZip] = useState(false);
  const [dossierLog, setDossierLog] = useState(null);

  // Panel & row expand/collapse states
  const [isWorkspaceExpanded, setIsWorkspaceExpanded] = useState(false);
  const [isBodyCollapsed, setIsBodyCollapsed] = useState(false);
  const [expandedRowIds, setExpandedRowIds] = useState({});

  const fetchAccounts = useCallback(async () => {
    setLoadingAccounts(true);
    try {
      const params = new URLSearchParams({ group: accountGroup });
      if (accountSearch.trim()) params.append('search', accountSearch.trim());
      const res = await authFetch(`/api/v1/account-activity/accounts?${params.toString()}`);
      if (res && res.ok) {
        const data = await res.json();
        setAccounts(Array.isArray(data.accounts) ? data.accounts : []);
      } else {
        setAccounts([]);
      }
    } catch {
      setAccounts([]);
    } finally {
      setLoadingAccounts(false);
    }
  }, [accountGroup, accountSearch]);

  useEffect(() => {
    const timer = setTimeout(fetchAccounts, 250);
    return () => clearTimeout(timer);
  }, [fetchAccounts]);

  const fetchTimeline = useCallback(async (targetFnum) => {
    if (!targetFnum) return;
    setLoadingTimeline(true);
    setExpandedRowIds({});
    try {
      const params = new URLSearchParams({ preset, action_filter: actionFilter });
      if (preset === 'CUSTOM') {
        if (startDt) params.append('start_dt', startDt);
        if (endDt) params.append('end_dt', endDt);
      }
      const res = await authFetch(
        `/api/v1/account-activity/timeline/${encodeURIComponent(targetFnum)}?${params.toString()}`
      );
      if (res && res.ok) {
        const data = await res.json();
        setTimeline(data);
      } else {
        const err = await res.json().catch(() => ({}));
        alert(`❌ ${err.detail || 'Failed to load account timeline.'}`);
      }
    } catch (err) {
      alert(`❌ Error loading timeline: ${err.message}`);
    } finally {
      setLoadingTimeline(false);
    }
  }, [preset, startDt, endDt, actionFilter]);

  useEffect(() => {
    if (selectedAccount?.fnum) {
      if (preset !== 'CUSTOM' || (startDt && endDt)) {
        fetchTimeline(selectedAccount.fnum);
      }
    }
  }, [selectedAccount, preset, startDt, endDt, actionFilter, fetchTimeline]);

  const toggleRowExpand = (e, rowId) => {
    e.stopPropagation();
    setExpandedRowIds((prev) => ({ ...prev, [rowId]: !prev[rowId] }));
  };

  const toggleExpandAllRows = () => {
    if (!timeline?.events?.length) return;
    const anyExpanded = Object.values(expandedRowIds).some(Boolean);
    if (anyExpanded) {
      setExpandedRowIds({});
    } else {
      const allMap = {};
      timeline.events.forEach((ev) => {
        allMap[ev.id] = true;
      });
      setExpandedRowIds(allMap);
    }
  };

  const handleExportAesZip = async () => {
    if (!selectedAccount?.fnum) return;
    setExportingZip(true);
    try {
      const params = new URLSearchParams({ preset, action_filter: actionFilter });
      if (preset === 'CUSTOM') {
        if (startDt) params.append('start_dt', startDt);
        if (endDt) params.append('end_dt', endDt);
      }
      const res = await authFetch(
        `/api/v1/account-activity/export-aes-zip/${encodeURIComponent(selectedAccount.fnum)}?${params.toString()}`,
        { method: 'POST' }
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'AES ZIP export failed.');
      }

      const blob = await res.blob();
      const disposition = res.headers.get('content-disposition') || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const filename = match ? match[1] : `KMP_Activity_${selectedAccount.fnum}.zip`;

      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);

      alert(`✅ Forensic AES-256 ZIP exported (${filename}).\nArchive Password: ${selectedAccount.fnum}`);
    } catch (err) {
      alert(`❌ Export Error: ${err.message}`);
    } finally {
      setExportingZip(false);
    }
  };

  const anyRowExpanded = Object.values(expandedRowIds).some(Boolean);

  return (
    <div
      className={`bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 overflow-hidden shadow-xs text-slate-900 dark:text-slate-100 transition-all ${
        isWorkspaceExpanded
          ? 'fixed inset-3 z-[250] rounded-2xl shadow-2xl flex flex-col'
          : 'rounded-xl'
      }`}
    >
      {/* Top Dark Header Bar */}
      <div className="bg-slate-900 dark:bg-slate-950 px-3.5 py-2 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2">
          <Activity size={14} className="text-cyan-400" />
          <span className="text-[11px] font-extrabold uppercase tracking-wider text-white">
            Individual Account &amp; Charge Office Forensic Activity Trail
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {/* Account Group Switcher */}
          <div className="flex items-center gap-1 bg-slate-800 p-0.5 rounded-lg border border-slate-700">
            {[
              { id: 'ACTIVE', label: 'Active Accounts', icon: UserCheck, activeCls: 'bg-emerald-600 text-white shadow-xs' },
              { id: 'REVOKED', label: 'Revoked Vault', icon: UserX, activeCls: 'bg-amber-600 text-white shadow-xs' },
              { id: 'DELETED', label: 'Deleted Accounts', icon: Trash2, activeCls: 'bg-red-600 text-white shadow-xs' },
            ].map((g) => {
              const Icon = g.icon;
              return (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => {
                    setAccountGroup(g.id);
                    setSelectedAccount(null);
                    setTimeline(null);
                    setIsBodyCollapsed(false);
                  }}
                  className={`px-2 py-1 rounded-md text-[10px] font-extrabold uppercase flex items-center gap-1 transition cursor-pointer ${
                    accountGroup === g.id ? g.activeCls : 'text-slate-300 hover:text-white hover:bg-slate-700/60'
                  }`}
                >
                  <Icon size={11} /> {g.label}
                </button>
              );
            })}
          </div>

          {/* Expand / Collapse Controls */}
          <button
            type="button"
            onClick={() => {
              setIsWorkspaceExpanded((prev) => !prev);
              setIsBodyCollapsed(false);
            }}
            title={isWorkspaceExpanded ? 'Restore Standard View' : 'Expand Workspace Fullscreen'}
            className="px-2 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-cyan-300 border border-slate-700 text-[10px] font-extrabold uppercase flex items-center gap-1 cursor-pointer transition"
          >
            {isWorkspaceExpanded ? <Minimize2 size={11} /> : <Maximize2 size={11} />}
            <span>{isWorkspaceExpanded ? 'Restore' : 'Expand'}</span>
          </button>

          {!isWorkspaceExpanded && (
            <button
              type="button"
              onClick={() => setIsBodyCollapsed((prev) => !prev)}
              title={isBodyCollapsed ? 'Expand Activity Section' : 'Collapse Activity Section'}
              className="px-2 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-[10px] font-extrabold uppercase flex items-center gap-1 cursor-pointer transition"
            >
              {isBodyCollapsed ? <ChevronDown size={12} /> : <ChevronUp size={12} />}
              <span>{isBodyCollapsed ? 'Show' : 'Collapse'}</span>
            </button>
          )}
        </div>
      </div>

      {!isBodyCollapsed && (
        <div
          className={`grid grid-cols-1 lg:grid-cols-12 ${
            isWorkspaceExpanded ? 'flex-1 min-h-0' : 'min-h-[460px]'
          }`}
        >
          {/* Left: Compact Account Selector */}
          <div className="lg:col-span-3 border-b lg:border-b-0 lg:border-r border-slate-200 dark:border-slate-800 flex flex-col bg-slate-50 dark:bg-slate-950/40 min-h-0">
            <div className="p-2 border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shrink-0">
              <div className="relative flex items-center">
                <Search size={12} className="absolute left-2.5 text-slate-400" />
                <input
                  type="text"
                  value={accountSearch}
                  onChange={(e) => setAccountSearch(e.target.value)}
                  placeholder={`Search ${accountGroup.toLowerCase()} F/No, CO, name...`}
                  className="w-full h-7 pl-7 pr-2.5 rounded-md border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-[11px] font-semibold text-slate-900 dark:text-slate-100 placeholder:text-slate-400 outline-none focus:border-cyan-600 focus:bg-white dark:focus:bg-slate-900"
                />
              </div>
            </div>

            <div
              className={`flex-1 overflow-y-auto custom-scrollbar divide-y divide-slate-200 dark:divide-slate-800 ${
                isWorkspaceExpanded ? '' : 'max-h-[460px]'
              }`}
            >
              {loadingAccounts ? (
                <div className="p-6 text-center text-[11px] text-slate-600 dark:text-slate-400 font-semibold flex items-center justify-center gap-1.5">
                  <Loader2 size={13} className="animate-spin text-cyan-600" /> Loading {accountGroup.toLowerCase()} accounts...
                </div>
              ) : accounts.length === 0 ? (
                <div className="p-6 text-center text-[11px] text-slate-600 dark:text-slate-400 font-semibold">
                  No {accountGroup.toLowerCase()} accounts matched your scope/filter.
                </div>
              ) : (
                accounts.map((acc) => {
                  const isSelected = selectedAccount?.fnum === acc.fnum;
                  return (
                    <button
                      key={acc.fnum}
                      type="button"
                      onClick={() => setSelectedAccount(acc)}
                      className={`w-full text-left px-3 py-2 transition cursor-pointer ${
                        isSelected
                          ? 'bg-cyan-50 dark:bg-cyan-950/60 border-l-4 border-cyan-600 dark:border-cyan-400'
                          : 'bg-white dark:bg-transparent hover:bg-slate-100 dark:hover:bg-slate-800/60'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="font-mono font-extrabold text-[11px] text-blue-700 dark:text-cyan-400 truncate">
                          {acc.fnum}
                        </span>
                        {acc.is_charge_office && (
                          <span className="px-1.5 py-0.2 rounded bg-amber-100 text-amber-800 border border-amber-300 dark:bg-amber-500/20 dark:text-amber-300 dark:border-amber-500/40 text-[8px] font-black uppercase shrink-0">
                            Charge Office
                          </span>
                        )}
                      </div>
                      <div className="font-bold text-[11px] text-slate-900 dark:text-slate-100 mt-0.5 truncate leading-tight">
                        {acc.rank ? `${acc.rank} ` : ''}{acc.name || 'N/A'}
                      </div>
                      <div className="text-[9.5px] font-medium text-slate-500 dark:text-slate-400 mt-0.5 truncate">
                        {acc.station || 'N/A'} / {acc.region || 'N/A'}
                      </div>
                      {acc.deleted_at && (
                        <div className="text-[9px] text-red-600 dark:text-red-400 font-mono font-bold mt-0.5">
                          Deleted: {acc.deleted_at.slice(0, 16).replace('T', ' ')}
                        </div>
                      )}
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Right: Timeline & Controls */}
          <div className="lg:col-span-9 flex flex-col min-w-0 min-h-0 bg-white dark:bg-slate-900">
            {!selectedAccount ? (
              <div className="flex-1 flex flex-col items-center justify-center p-10 text-center bg-slate-50/50 dark:bg-slate-900">
                <Shield size={32} className="text-slate-300 dark:text-slate-700 mb-2" />
                <p className="text-[11px] font-extrabold uppercase tracking-wider text-slate-700 dark:text-slate-300">
                  Select an account on the left to isolate its forensic timeline
                </p>
                <p className="text-[10.5px] text-slate-500 dark:text-slate-400 mt-1">
                  Tracks individual officers, Charge Office terminals, revoked accounts, and deleted account tombstones.
                </p>
              </div>
            ) : (
              <>
                {/* Account Summary & Time Controls */}
                <div className="px-3 py-2.5 border-b border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-950/70 space-y-2 shrink-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h4 className="text-xs font-black uppercase text-slate-900 dark:text-white flex flex-wrap items-center gap-1.5">
                        <span>{selectedAccount.fnum} — {selectedAccount.rank} {selectedAccount.name}</span>
                        <span
                          className={`text-[9px] px-1.5 py-0.2 rounded-full font-extrabold border ${
                            selectedAccount.account_group === 'DELETED'
                              ? 'bg-red-100 text-red-800 border-red-300 dark:bg-red-950 dark:text-red-300 dark:border-red-800'
                              : selectedAccount.account_group === 'REVOKED'
                              ? 'bg-amber-100 text-amber-800 border-amber-300 dark:bg-amber-950 dark:text-amber-300 dark:border-amber-800'
                              : 'bg-emerald-100 text-emerald-800 border-emerald-300 dark:bg-emerald-950 dark:text-emerald-300 dark:border-emerald-800'
                          }`}
                        >
                          {selectedAccount.account_group}
                        </span>
                      </h4>
                      <p className="text-[10px] font-semibold text-slate-600 dark:text-slate-400 mt-0.5">
                        {selectedAccount.station || 'N/A'} / {selectedAccount.region || 'N/A'} • Signup:{' '}
                        <span className="font-mono font-bold text-slate-800 dark:text-slate-200">
                          {selectedAccount.signup_date ? selectedAccount.signup_date.slice(0, 10) : 'Historical'}
                        </span>
                      </p>
                    </div>

                    <div className="flex items-center gap-1.5">
                      {timeline?.events?.length > 0 && (
                        <button
                          type="button"
                          onClick={toggleExpandAllRows}
                          className="h-7 px-2 py-1 rounded-md bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 text-[10px] font-bold flex items-center gap-1 cursor-pointer border border-slate-300 dark:border-slate-700"
                        >
                          {anyRowExpanded ? <ChevronsDownUp size={11} /> : <ChevronsUpDown size={11} />}
                          {anyRowExpanded ? 'Collapse All Rows' : 'Expand All Rows'}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => fetchTimeline(selectedAccount.fnum)}
                        className="h-7 px-2 py-1 rounded-md bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-200 text-[10px] font-bold flex items-center gap-1 cursor-pointer border border-slate-300 dark:border-slate-700"
                      >
                        <RefreshCw size={11} className="text-blue-600 dark:text-blue-400" /> Refresh
                      </button>
                      <button
                        type="button"
                        onClick={handleExportAesZip}
                        disabled={exportingZip || loadingTimeline}
                        className="h-7 px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-[10px] font-extrabold flex items-center gap-1 cursor-pointer shadow-xs"
                      >
                        {exportingZip ? <Loader2 size={11} className="animate-spin" /> : <Download size={11} />}
                        Export AES ZIP (Court Dossier)
                      </button>
                    </div>
                  </div>

                  {/* Time Presets */}
                  <div className="flex flex-wrap items-center gap-1">
                    <Calendar size={12} className="text-cyan-700 dark:text-cyan-400 mr-0.5" />
                    {TIME_PRESETS.map((tp) => (
                      <button
                        key={tp.key}
                        type="button"
                        onClick={() => setPreset(tp.key)}
                        className={`px-2 py-0.5 rounded text-[9.5px] font-extrabold transition cursor-pointer border ${
                          preset === tp.key
                            ? 'bg-cyan-600 border-cyan-600 text-white shadow-2xs'
                            : 'bg-white dark:bg-slate-900 border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800'
                        }`}
                      >
                        {tp.label}
                      </button>
                    ))}
                  </div>

                  {preset === 'CUSTOM' && (
                    <div className="flex flex-wrap items-center gap-2.5 pt-0.5">
                      <div className="flex items-center gap-1 text-[10.5px]">
                        <span className="text-[9.5px] uppercase font-extrabold text-slate-700 dark:text-slate-400">From:</span>
                        <input
                          type="datetime-local"
                          value={startDt}
                          onChange={(e) => setStartDt(e.target.value)}
                          className="h-7 bg-white dark:bg-slate-950 border border-slate-300 dark:border-slate-700 rounded px-2 py-0.5 text-[10.5px] font-bold text-slate-900 dark:text-white"
                        />
                      </div>
                      <div className="flex items-center gap-1 text-[10.5px]">
                        <span className="text-[9.5px] uppercase font-extrabold text-slate-700 dark:text-slate-400">To:</span>
                        <input
                          type="datetime-local"
                          value={endDt}
                          onChange={(e) => setEndDt(e.target.value)}
                          className="h-7 bg-white dark:bg-slate-950 border border-slate-300 dark:border-slate-700 rounded px-2 py-0.5 text-[10.5px] font-bold text-slate-900 dark:text-white"
                        />
                      </div>
                    </div>
                  )}
                </div>

                {/* Events Table */}
                <div
                  className={`flex-1 overflow-auto custom-scrollbar bg-white dark:bg-slate-900 ${
                    isWorkspaceExpanded ? '' : 'max-h-[420px]'
                  }`}
                >
                  {loadingTimeline ? (
                    <div className="p-8 text-center text-[11px] text-slate-600 dark:text-slate-400 font-semibold flex items-center justify-center gap-1.5">
                      <Loader2 size={14} className="animate-spin text-cyan-600" /> Fetching forensic activity records...
                    </div>
                  ) : !timeline?.events?.length ? (
                    <div className="p-8 text-center text-[11px] text-slate-600 dark:text-slate-400 font-semibold">
                      No activity events found for {selectedAccount.fnum} in this time window.
                    </div>
                  ) : (
                    <table className="w-full divide-y divide-slate-200 dark:divide-slate-800 text-[10.5px]">
                      <thead className="bg-slate-900 dark:bg-slate-950 text-blue-100 uppercase font-black text-[9.5px] sticky top-0 z-10">
                        <tr>
                          <th className="px-2.5 py-2 text-left w-36 whitespace-nowrap">Timestamp</th>
                          <th className="px-2.5 py-2 text-left w-36 whitespace-nowrap">Action</th>
                          <th className="px-2.5 py-2 text-left">Details (Click Row for Dossier)</th>
                          <th className="px-2.5 py-2 text-right w-24 whitespace-nowrap">Inspect</th>
                        </tr>
                      </thead>
                      <tbody className="bg-white dark:bg-slate-900 divide-y divide-slate-200 dark:divide-slate-800">
                        {timeline.events.map((ev) => {
                          const isRowExpanded = !!expandedRowIds[ev.id];
                          return (
                            <tr
                              key={ev.id}
                              onClick={() => setDossierLog(ev)}
                              className="hover:bg-blue-50/60 dark:hover:bg-slate-800/70 cursor-pointer transition-colors align-top"
                            >
                              <td className="px-2.5 py-2 font-mono text-[9.5px] font-semibold text-slate-600 dark:text-slate-400 whitespace-nowrap">
                                {ev.created_at ? ev.created_at.slice(0, 19).replace('T', ' ') : 'N/A'}
                              </td>
                              <td className="px-2.5 py-2 whitespace-nowrap">
                                <span className="inline-block px-1.5 py-0.5 rounded bg-blue-100 text-blue-800 border border-blue-200 dark:bg-blue-900/40 dark:text-blue-300 dark:border-blue-800 text-[8.5px] font-extrabold uppercase">
                                  {ev.action}
                                </span>
                                <div className="text-[8.5px] font-bold text-slate-500 dark:text-slate-400 mt-0.5 truncate max-w-[135px]">
                                  {ev.module}
                                </div>
                              </td>
                              <td className="px-2.5 py-2 text-[10.5px] font-medium text-slate-800 dark:text-slate-200">
                                <div className={isRowExpanded ? 'whitespace-normal break-words leading-relaxed' : 'line-clamp-1 break-words leading-snug'}>
                                  {ev.details}
                                </div>
                              </td>
                              <td className="px-2.5 py-2 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-1.5">
                                  <button
                                    type="button"
                                    onClick={(e) => toggleRowExpand(e, ev.id)}
                                    title={isRowExpanded ? 'Collapse details' : 'Expand details inline'}
                                    className="px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 text-[9px] font-bold inline-flex items-center gap-0.5 cursor-pointer"
                                  >
                                    {isRowExpanded ? <ChevronUp size={10} /> : <ChevronDown size={10} />}
                                    {isRowExpanded ? 'Less' : 'More'}
                                  </button>
                                  <span className="inline-flex items-center gap-0.5 text-[9.5px] font-extrabold text-blue-700 dark:text-cyan-400">
                                    <Eye size={11} /> View
                                  </span>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      <AuditLogDossierModal log={dossierLog} onClose={() => setDossierLog(null)} />
    </div>
  );
};

export default AccountActivityHistoryTab;
