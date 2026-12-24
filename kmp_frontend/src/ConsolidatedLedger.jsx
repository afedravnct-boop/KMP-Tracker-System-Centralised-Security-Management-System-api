import React, { useState, useEffect, useMemo } from 'react';
import { Eye, Filter, X, Download } from 'lucide-react';
import { authFetch } from './api';

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KMP NORTH", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "KMP EAST", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "KMP SOUTH", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

const cleanStr = (str) => {
  if (!str) return '';
  return String(str).replace(/\s+/g, ' ').trim().toUpperCase();
};

// 🟢 Aggressive Base Name Extractor (Handles P.P, PS, etc.)
const getBaseName = (str) => {
    if (!str) return '';
    let val = cleanStr(str);
    if (["OLD KLA", "OK", "OLD K", "O/K", "OLD KAMPALA DIVISION", "OLD KAMPALA"].includes(val)) return "OLD KAMPALA";
    return val.replace(/\s+(P\.?S\.?|P\/S|PS|P\s*STN|P\/STN|POL\s*STN|POLICE\s*STATION|DIVISION|P\.?P\.?|P\/P|P\/POST|P\s*POST|PP|P|POLICE\s*POST|HEADQUARTERS|HQ)$/, '').trim();
};

const getOfficialRegionForStation = (stationName, dbRegion) => {
    const baseStation = getBaseName(stationName);
    const cleanDbRegion = cleanStr(dbRegion);

    if (REGIONAL_HIERARCHY[cleanDbRegion]) {
        const matches = REGIONAL_HIERARCHY[cleanDbRegion].some(s => getBaseName(s) === baseStation);
        if (matches) return cleanDbRegion;
    }

    for (const [regionName, stationsList] of Object.entries(REGIONAL_HIERARCHY)) {
        if (stationsList.some(s => getBaseName(s) === baseStation)) return regionName;
    }
    return cleanDbRegion || 'KMP GENERAL';
};

const ConsolidatedLedger = ({ onClose, currentUser, canViewGlobal = false }) => {
  const toLocalDateStr = (d) => {
    const tzOffset = d.getTimezoneOffset() * 60000;
    return new Date(d.getTime() - tzOffset).toISOString().split('T')[0];
  };

  const today = new Date();
  const lastWeek = new Date(today);
  lastWeek.setDate(today.getDate() - 6);

  const [startDate, setStartDate] = useState(toLocalDateStr(lastWeek));
  const [endDate, setEndDate] = useState(toLocalDateStr(today));

  const [loading, setLoading] = useState(false);
  const [ledgerDataRaw, setLedgerDataRaw] = useState(null); // Stores raw network payload

  const userRoleClean = cleanStr(currentUser?.role);
  const userPosClean = cleanStr(currentUser?.position);
  const userRegClean = cleanStr(currentUser?.region);

  const isGlobalTier = ['SUPER_ADMIN', 'ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(userRoleClean) || 
    ['KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN OFFICER'].includes(userPosClean) || 
    currentUser?.permissions?.view_global_roster === true;

  const isKmpSystemManager = userRoleClean === 'SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');
  const isKmpSpecialist = userRoleClean === 'ASSISTANT_SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');

  const canViewGlobalLevel = canViewGlobal || isGlobalTier || isKmpSystemManager || isKmpSpecialist;
  const isRegionalCommand = ['RPC', 'DEPUTY_RPC', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN'].includes(userRoleClean) && !canViewGlobalLevel;

  const [filterRegion, setFilterRegion] = useState(canViewGlobalLevel ? 'ALL REGIONS' : userRegClean);
  const [filterStation, setFilterStation] = useState((canViewGlobalLevel || isRegionalCommand) ? 'ALL STATIONS' : cleanStr(currentUser?.station));

  // 🟢 Intercepts the Raw Network Payload exactly as seen in the screenshot
  useEffect(() => {
    let isMounted = true;

    const fetchLedgerData = async () => {
      setLoading(true);
      try {
        const fullUrl = `/api/v1/reports/consolidated-ledger?start_date=${startDate}&end_date=${endDate}&region=${encodeURIComponent(filterRegion)}&station=${encodeURIComponent(filterStation)}`;
        const fullRes = await authFetch(fullUrl);
        if (fullRes.ok && isMounted) {
          const fullResult = await fullRes.json();
          // Saves the raw arrays directly from the network payload
          setLedgerDataRaw(fullResult);
        }
      } catch (error) {
        console.error("Failed to fetch ledger data:", error);
      } finally {
        if (isMounted) setLoading(false);
      }
    };

    fetchLedgerData();
    return () => { isMounted = false; };
  }, [startDate, endDate, filterRegion, filterStation]);

  // 🟢 Dynamically Aggregates the Raw Payload into the Formatted Tables
  const dataMapping = useMemo(() => {
      if (!ledgerDataRaw) {
          return {
              crimeRegional: {}, crimeRegionalTotals: {}, crimeGeneral: {}, sortedCrimeRegions: [], grandCrimeCases: 0, grandCrimeSuspects: 0,
              opsRegional: {}, opsGeneral: { arrested: 0, given_bond: 0, cautioned: 0, pending_court: 0, taken_to_court: 0, released: 0, remanded: 0, convicted: 0 }, sortedOpsRegions: [],
              storyRegional: {}, sortedStoryRegions: [], grandStories: 0
          };
      }

      // If backend was updated and returned pre-aggregated data, use it natively
      if (ledgerDataRaw.data && ledgerDataRaw.data.crimeRegional) {
          return ledgerDataRaw.data;
      }

      // OTHERWISE: Manually aggregate the raw arrays exactly as shown in the Network Tab
      const regionOrder = ["KMP NORTH", "KMP EAST", "KMP SOUTH", "KMP HEADQUARTERS", "POLICE HEADQUARTERS"];
      const crimeReg = {}; const crimeRegTotals = {}; const crimeGen = {};
      let grandCrimeCases = 0; let grandCrimeSuspects = 0;
      
      const opsReg = {}; 
      const opsGen = { arrested: 0, given_bond: 0, cautioned: 0, pending_court: 0, taken_to_court: 0, released: 0, remanded: 0, convicted: 0 };
      
      const storyReg = {}; let grandStories = 0;

      // Initialize mapping structures
      regionOrder.forEach(r => {
          crimeReg[r] = {}; crimeRegTotals[r] = { cases: 0, suspects: 0 };
          opsReg[r] = { ...opsGen }; storyReg[r] = 0;
      });

      const safeInt = (v) => { const n = parseInt(v); return isNaN(n) ? 0 : n; };

      // 1. Process Crimes Array
      (ledgerDataRaw.crimes || []).forEach(row => {
          const stn = cleanStr(row.station);
          const reg = getOfficialRegionForStation(stn, row.region);

          const category = cleanStr(row.category) || 'GENERAL CRIMES';
          const rawOff = cleanStr(row.offence) || 'UNSPECIFIED INCIDENT';
          const off = category === 'AGRIC_CRIME' ? `AGRIC: ${rawOff}` : rawOff;
          if (off.includes('LOCK-UP TOTAL')) return;

          const suspects = safeInt(row.suspects);

          if (!crimeReg[reg]) { crimeReg[reg] = {}; crimeRegTotals[reg] = {cases: 0, suspects: 0}; }
          if (!crimeReg[reg][off]) crimeReg[reg][off] = { cases: 0, suspects: 0 };

          crimeReg[reg][off].cases += 1;
          crimeReg[reg][off].suspects += suspects;
          crimeRegTotals[reg].cases += 1;
          crimeRegTotals[reg].suspects += suspects;

          if (!crimeGen[off]) crimeGen[off] = { cases: 0, suspects: 0 };
          crimeGen[off].cases += 1;
          crimeGen[off].suspects += suspects;

          grandCrimeCases += 1;
          grandCrimeSuspects += suspects;
      });

      // 2. Process Statistics Array
      (ledgerDataRaw.statistics || ledgerDataRaw.operational_stats || []).forEach(row => {
          const stn = cleanStr(row.station);
          const reg = getOfficialRegionForStation(stn, row.region);

          if (!opsReg[reg]) opsReg[reg] = { ...opsGen };
          Object.keys(opsGen).forEach(k => {
              const val = safeInt(row[k]);
              opsReg[reg][k] += val;
              opsGen[k] += val;
          });
      });

      // 3. Process Stories Array
      (ledgerDataRaw.stories || ledgerDataRaw.success_stories || []).forEach(row => {
          const stn = cleanStr(row.station);
          const reg = getOfficialRegionForStation(stn, row.region);
          
          if (storyReg[reg] === undefined) storyReg[reg] = 0;
          storyReg[reg] += 1;
          grandStories += 1;
      });

      return {
          crimeRegional: crimeReg, crimeRegionalTotals: crimeRegTotals, crimeGeneral: crimeGen,
          sortedCrimeRegions: regionOrder, grandCrimeCases, grandCrimeSuspects,
          opsRegional: opsReg, opsGeneral: opsGen, sortedOpsRegions: regionOrder,
          storyRegional: storyReg, sortedStoryRegions: regionOrder, grandStories
      };
  }, [ledgerDataRaw]);

  const handleExportLedger = async () => {
    try {
      setLoading(true);
      const url = `/api/v1/reports/consolidated-ledger/export?start_date=${startDate}&end_date=${endDate}&region=${encodeURIComponent(filterRegion)}&station=${encodeURIComponent(filterStation)}`;
      
      const response = await authFetch(url);
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || "Export failed on server.");
      }

      const blob = await response.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = downloadUrl;
      link.download = `KMP_Consolidated_Ledger_${startDate}_to_${endDate}.zip`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(downloadUrl);
    } catch (err) {
      alert(`Export Failed: ${err.message}`);
    } finally {
      setLoading(false);
    }
  };

  const getRoman = (num) => {
    const romans = ['i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x', 'xi', 'xii', 'xiii', 'xiv', 'xv', 'xvi', 'xvii', 'xviii', 'xix', 'xx'];
    return romans[num - 1] || num;
  };

  const formatDateLabel = (dateStr) => {
    if (!dateStr) return '';
    return new Date(dateStr).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: '2-digit' }).toUpperCase();
  };

  return (
    <div className="p-6 max-w-[1400px] mx-auto space-y-10 relative z-10 animate-in fade-in duration-300 bg-gray-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 min-h-screen">
      
      {/* FILTER BAR */}
      <div className="bg-white dark:bg-slate-900 p-4 rounded-xl shadow-sm border border-gray-200 dark:border-slate-800 flex flex-col lg:flex-row justify-between items-center gap-4">
        <div>
          <h2 className="text-xl font-extrabold text-slate-800 dark:text-white flex items-center">
            <Eye size={20} className="mr-2 text-blue-600"/> 
            Command Master Ledger 
            {loading && <span className="ml-3 text-xs text-blue-500 animate-pulse">(Compiling Secure Ledger...)</span>}
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <span className="text-xs font-bold text-slate-500 dark:text-slate-400 uppercase flex items-center">
            <Filter size={14} className="mr-1 text-blue-600" /> Jurisdiction:
          </span>

          <select 
            value={filterRegion} 
            onChange={(e) => { setFilterRegion(e.target.value); setFilterStation('ALL STATIONS'); }}
            disabled={!canViewGlobalLevel || loading}
            className="border border-slate-300 dark:border-slate-700 rounded-lg p-2 text-xs font-bold text-slate-800 dark:text-slate-200 bg-white dark:bg-slate-800 outline-none cursor-pointer disabled:bg-slate-100 dark:disabled:bg-slate-800 disabled:text-slate-500"
          >
            {canViewGlobalLevel ? (
              <>
                <option value="ALL REGIONS">ALL REGIONS</option>
                {Object.keys(REGIONAL_HIERARCHY).map(reg => (
                  <option key={reg} value={reg}>{reg}</option>
                ))}
              </>
            ) : (
              <option value={userRegClean}>{userRegClean || 'UNKNOWN'}</option>
            )}
          </select>

          <select 
            value={filterStation} 
            onChange={(e) => setFilterStation(e.target.value)}
            disabled={!(canViewGlobalLevel || isRegionalCommand) || loading}
            className="border border-slate-300 dark:border-slate-700 rounded-lg p-2 text-xs font-bold text-slate-800 dark:text-slate-200 bg-white dark:bg-slate-800 outline-none cursor-pointer disabled:bg-slate-100 dark:disabled:bg-slate-800 disabled:text-slate-500"
          >
            {(canViewGlobalLevel || isRegionalCommand) ? (
              <>
                <option value="ALL STATIONS">ALL STATIONS</option>
                {filterRegion !== 'ALL REGIONS' && (REGIONAL_HIERARCHY[filterRegion] || []).map(stn => (
                  <option key={stn} value={stn}>{stn}</option>
                ))}
              </>
            ) : (
              <option value={cleanStr(currentUser?.station)}>{cleanStr(currentUser?.station) || 'UNKNOWN'}</option>
            )}
          </select>

          <div>
            <label className="block text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase mb-1">From Date</label>
            <input type="date" value={startDate} disabled={loading} onChange={e => setStartDate(e.target.value)} className="text-sm font-bold text-slate-800 dark:text-slate-200 bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded px-2 py-1 outline-none disabled:opacity-50" />
          </div>
          <span className="text-slate-400 font-bold mt-4">-</span>
          <div>
            <label className="block text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase mb-1">To Date</label>
            <input type="date" value={endDate} disabled={loading} onChange={e => setEndDate(e.target.value)} className="text-sm font-bold text-slate-800 dark:text-slate-200 bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded px-2 py-1 outline-none disabled:opacity-50" />
          </div>

          <button 
            onClick={handleExportLedger} 
            disabled={loading}
            className="mt-4 bg-emerald-700 hover:bg-emerald-800 text-white px-3 py-1.5 rounded font-bold text-xs shadow-sm transition-colors cursor-pointer flex items-center disabled:opacity-50"
            title="Export Encrypted Excel (.zip)"
          >
            <Download size={14} className="mr-1.5" /> Export Encrypted Excel
          </button>

          <button onClick={onClose} className="mt-4 ml-2 bg-slate-800 hover:bg-slate-700 text-white px-3 py-1.5 rounded font-bold text-xs shadow-sm transition-colors cursor-pointer">Close Ledger</button>
        </div>
      </div>

      {/* SECTION 1: CRIME SUMMARY */}
      <div className="space-y-6">
        <div className="bg-white dark:bg-slate-900 shadow-xl overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="w-full text-sm border-collapse border-2 border-slate-400 dark:border-slate-700 bg-white dark:bg-slate-900">
            <thead>
              <tr className="bg-[#b4c6e7] dark:bg-slate-800 border-2 border-slate-400 dark:border-slate-700">
                <th colSpan="5" className="p-3 text-center font-extrabold text-slate-900 dark:text-slate-100 tracking-wide border-2 border-slate-400 dark:border-slate-700 text-[13px]">
                  SUMMARY OF CRIMES & AGRICULTURAL THEFTS REGISTERED FROM {formatDateLabel(startDate)} TO {formatDateLabel(endDate)}
                </th>
              </tr>
              <tr className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-32 uppercase text-xs">REGION</th>
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-12 uppercase text-xs">NO</th>
                <th className="p-2 text-left font-bold border-2 border-slate-400 dark:border-slate-700 uppercase text-xs">OFFENCE / PRODUCE THEFT</th>
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-32 uppercase text-xs leading-tight">NUMBER OF<br/>CASES / QTY</th>
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-32 uppercase text-xs leading-tight">SUSPECTS IN<br/>CUSTODY</th>
              </tr>
            </thead>
            <tbody className={loading ? 'opacity-50' : ''}>
              {dataMapping.sortedCrimeRegions.map(region => {
                const offences = Object.keys(dataMapping.crimeRegional[region] || {});
                const regionTotals = dataMapping.crimeRegionalTotals[region] || { cases: 0, suspects: 0 };
                
                if (offences.length === 0) return null;

                const rows = offences.map((off, idx) => {
                  const item = dataMapping.crimeRegional[region][off];
                  return (
                    <tr key={`crime-${region}-${off}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors">
                      {idx === 0 && (
                        <td rowSpan={offences.length} className="px-3 py-2 border-2 border-slate-400 dark:border-slate-700 align-middle font-bold text-center bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100">{region}</td>
                      )}
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center text-slate-600 dark:text-slate-400 font-medium">{getRoman(idx + 1)}.</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-slate-800 dark:text-slate-200 text-xs font-semibold uppercase">{off}</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center font-bold">{item.cases}</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center font-bold">{item.suspects}</td>
                    </tr>
                  );
                });
                
                rows.push(
                  <tr key={`crime-${region}-subtotal`} className="bg-[#d9d9d9] dark:bg-slate-800 font-extrabold text-slate-900 dark:text-slate-100 border-2 border-slate-400 dark:border-slate-700">
                    <td colSpan="3" className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-left pl-12 uppercase tracking-wide text-xs">SUB-TOTAL</td>
                    <td className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-center text-sm">{regionTotals.cases}</td>
                    <td className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-center text-sm">{regionTotals.suspects}</td>
                  </tr>
                );
                return rows;
              })}
              {(!loading && Object.keys(dataMapping.crimeRegional).length === 0) && (
                <tr><td colSpan="5" className="text-center py-6 text-gray-500 italic">No crimes or agricultural thefts registered in this period.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {Object.keys(dataMapping.crimeGeneral).length > 0 && (
          <div className="bg-white dark:bg-slate-900 shadow-xl overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
            <table className="w-full text-sm border-collapse border-2 border-slate-400 dark:border-slate-700 bg-white dark:bg-slate-900">
              <thead>
                <tr className="bg-[#c6e0b4] dark:bg-slate-800 border-2 border-slate-400 dark:border-slate-700">
                  <th colSpan="4" className="p-3 text-center font-extrabold text-slate-900 dark:text-slate-100 tracking-wide border-2 border-slate-400 dark:border-slate-700 text-[13px]">
                    GENERAL CRIME & AGRICULTURAL PRODUCE SUMMARY
                  </th>
                </tr>
                <tr className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                  <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-16 uppercase text-xs">NO</th>
                  <th className="p-2 text-left font-bold border-2 border-slate-400 dark:border-slate-700 uppercase text-xs">OFFENCES / AGRICULTURAL THEFTS</th>
                  <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-40 uppercase text-xs leading-tight">TOTAL CASES / QTY</th>
                  <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-40 uppercase text-xs leading-tight">SUSPECTS IN<br/>CUSTODY</th>
                </tr>
              </thead>
              <tbody>
                {Object.keys(dataMapping.crimeGeneral).map((off, idx) => {
                  const item = dataMapping.crimeGeneral[off];
                  return (
                    <tr key={`gen-crime-${off}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors">
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center text-slate-600 dark:text-slate-400 font-medium">{idx + 1}</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-slate-800 dark:text-slate-200 text-xs font-semibold uppercase">{off}</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center font-bold">{item.cases}</td>
                      <td className="px-3 py-1.5 border border-slate-400 dark:border-slate-700 text-center font-bold">{item.suspects}</td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot className="bg-[#a9d08e] dark:bg-slate-800 font-extrabold text-slate-900 dark:text-slate-100 border-2 border-slate-400 dark:border-slate-700">
                <tr>
                  <td colSpan="2" className="px-3 py-3 border border-slate-400 dark:border-slate-700 text-left pl-6 uppercase tracking-wider text-sm">GRAND TOTAL</td>
                  <td className="px-3 py-3 border border-slate-400 dark:border-slate-700 text-center text-base">{dataMapping.grandCrimeCases}</td>
                  <td className="px-3 py-3 border border-slate-400 dark:border-slate-700 text-center text-base">{dataMapping.grandCrimeSuspects}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        )}
      </div>

      {/* SECTION 2: OPERATIONAL STATISTICS TABLES */}
      <div className="space-y-6 pt-6">
        <div className="bg-white dark:bg-slate-900 shadow-xl overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full text-sm border-collapse border-2 border-slate-400 dark:border-slate-700 bg-white dark:bg-slate-900">
            <thead>
              <tr className="bg-[#ffd966] dark:bg-slate-800 border-2 border-slate-400 dark:border-slate-700">
                <th colSpan="9" className="p-3 text-center font-extrabold text-slate-900 dark:text-slate-100 tracking-wide border-2 border-slate-400 dark:border-slate-700 text-[13px]">
                  SUMMARY OF DISRUPTIVE OPERATIONS FROM {formatDateLabel(startDate)} TO {formatDateLabel(endDate)}
                </th>
              </tr>
              <tr className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                <th rowSpan="2" className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 uppercase text-[10px] align-middle">REGION</th>
                <th rowSpan="2" className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 uppercase text-[10px] align-middle">ARRESTED</th>
                <th colSpan="3" className="p-2 text-center font-black text-white bg-orange-600 uppercase text-[10px] border-2 border-slate-400">ACTION TAKEN</th>
                <th colSpan="3" className="p-2 text-center font-black text-white bg-red-600 uppercase text-[10px] border-2 border-slate-400">STATUS OF THOSE TAKEN TO COURT</th>
              </tr>
              <tr className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">GIVEN BOND</th>
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">CAUTIONED</th>
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">TAKEN TO COURT</th>
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">RELEASED BY COURT</th>
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">REMANDED</th>
                <th className="p-2 text-center font-bold border border-slate-400 uppercase text-[9px]">CONVICTED</th>
              </tr>
            </thead>
            <tbody>
              {dataMapping.sortedOpsRegions.map((region) => {
                const item = dataMapping.opsRegional[region] || { arrested: 0, given_bond: 0, cautioned: 0, pending_court: 0, taken_to_court: 0, released: 0, remanded: 0, convicted: 0 };
                return (
                  <tr key={`ops-${region}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors">
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-slate-900 dark:text-slate-100 text-xs">{region}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold">{item.arrested}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-green-700">{item.given_bond}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-blue-700">{item.cautioned}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-red-700">{item.taken_to_court}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-red-700">{item.released}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-red-700 dark:text-red-400">{item.remanded}</td>
                    <td className="px-2 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-purple-700 dark:text-purple-400">{item.convicted}</td>
                  </tr>
                );
              })}
            </tbody>
            {/* Grand Total Row */}
            <tfoot className="bg-[#e2efda] dark:bg-slate-800 font-extrabold text-slate-900 dark:text-slate-100 border-2 border-slate-400 dark:border-slate-700">
              <tr>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center uppercase tracking-wider text-xs">GRAND TOTAL</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm">{dataMapping.opsGeneral.arrested}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-green-800">{dataMapping.opsGeneral.given_bond}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-blue-800">{dataMapping.opsGeneral.cautioned}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-red-800">{dataMapping.opsGeneral.taken_to_court}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-red-800">{dataMapping.opsGeneral.released}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-red-700 dark:text-red-400">{dataMapping.opsGeneral.remanded}</td>
                <td className="px-2 py-3 border border-slate-400 dark:border-slate-700 text-center text-sm text-purple-700 dark:text-purple-400">{dataMapping.opsGeneral.convicted}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

      {/* SECTION 3: SUCCESS STORIES SUMMARY */}
      <div className="space-y-6 pt-6">
        <div className="bg-white dark:bg-slate-900 shadow-xl overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full text-sm border-collapse border-2 border-slate-400 dark:border-slate-700 bg-white dark:bg-slate-900">
            <thead>
              <tr className="bg-[#ffe699] dark:bg-slate-800 border-2 border-slate-400 dark:border-slate-700">
                <th colSpan="3" className="p-3 text-center font-extrabold text-slate-900 dark:text-slate-100 tracking-wide border-2 border-slate-400 dark:border-slate-700 text-[13px]">
                  SUMMARY OF SUCCESSFUL OPERATIONS & MILESTONES FROM {formatDateLabel(startDate)} TO {formatDateLabel(endDate)}
                </th>
              </tr>
              <tr className="bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-16 uppercase text-xs">NO</th>
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 w-48 uppercase text-xs">REGION</th>
                <th className="p-2 text-center font-bold border-2 border-slate-400 dark:border-slate-700 uppercase text-xs">TOTAL SUCCESS STORIES LOGGED</th>
              </tr>
            </thead>
            <tbody>
              {dataMapping.sortedStoryRegions.map((region, idx) => (
                <tr key={`story-${region}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors">
                  <td className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-center font-medium text-slate-600 dark:text-slate-400">{idx + 1}</td>
                  <td className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-slate-900 dark:text-slate-100">{region}</td>
                  <td className="px-3 py-2 border border-slate-400 dark:border-slate-700 text-center font-bold text-amber-600 dark:text-amber-400 text-base">{dataMapping.storyRegional[region]}</td>
                </tr>
              ))}
            </tbody>
            <tfoot className="bg-[#ffd966] dark:bg-slate-800 font-extrabold text-slate-900 dark:text-slate-100 border-2 border-slate-400 dark:border-slate-700">
              <tr>
                <td colSpan="2" className="px-3 py-3 border border-slate-400 dark:border-slate-700 text-right pr-6 uppercase tracking-wider text-sm">GRAND TOTAL MILESTONES</td>
                <td className="px-3 py-3 border border-slate-400 dark:border-slate-700 text-center text-lg">{dataMapping.grandStories}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

    </div>
  );
};

export default ConsolidatedLedger;