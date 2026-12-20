// src/components/InteropHubPage.jsx
import React, { useEffect, useMemo, useState } from "react";
import { ArrowLeft, Globe, RefreshCw } from "lucide-react";
import InteropCasePanel from "./InteropCasePanel";
import { authFetch, getAuthToken } from "../api";
import { stripHtmlTags } from "../helpers";

const cleanUpper = (val) => stripHtmlTags(String(val || "")).trim().toUpperCase();

export default function InteropHubPage({ currentUser, setCurrentPage, isReadOnlyObserver = false }) {
  const userRegion = cleanUpper(currentUser?.region || "KMP HEADQUARTERS");

  const [hierarchy, setHierarchy] = useState({});
  const [isGlobal, setIsGlobal] = useState(false);
  const [loadingHierarchy, setLoadingHierarchy] = useState(true);

  const [selectedRegion, setSelectedRegion] = useState(userRegion);
  const [selectedDivision, setSelectedDivision] = useState("ALL DIVISIONS");
  const [selectedStation, setSelectedStation] = useState("");

  const [stationCases, setStationCases] = useState([]);
  const [loadingCases, setLoadingCases] = useState(false);
  const [selectedReportId, setSelectedReportId] = useState("");

  const loadHierarchy = async () => {
    setLoadingHierarchy(true);
    try {
      const res = await authFetch("/api/v1/interop/hierarchy");
      if (res && res.ok) {
        const data = await res.json();
        const tree = data.hierarchy || {};
        const scopeVal = cleanUpper(data.scope);
        const globalAccess =
          Boolean(data.is_global) || ["GLOBAL", "ALL", "KMP_ALL"].includes(scopeVal);

        setHierarchy(tree);
        setIsGlobal(globalAccess);

        if (!globalAccess) {
          const lockedRegion = cleanUpper(data.user_region || data.regions?.[0] || userRegion);
          setSelectedRegion(lockedRegion);
        } else if (data.regions?.length && !tree[selectedRegion]) {
          setSelectedRegion("ALL REGIONS");
        }
      }
    } finally {
      setLoadingHierarchy(false);
    }
  };

  useEffect(() => {
    loadHierarchy();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!selectedStation) {
      setStationCases([]);
      setSelectedReportId("");
      return;
    }
    let active = true;
    setLoadingCases(true);
    const params = new URLSearchParams({ station: selectedStation });
    if (selectedRegion && selectedRegion !== "ALL REGIONS") {
      params.set("region", selectedRegion);
    }
    authFetch(`/api/v1/interop/station-cases?${params.toString()}`)
      .then((res) => (res && res.ok ? res.json() : { cases: [] }))
      .then((data) => {
        if (!active) return;
        setStationCases(Array.isArray(data.cases) ? data.cases : []);
        setSelectedReportId("");
      })
      .finally(() => {
        if (active) setLoadingCases(false);
      });
    return () => {
      active = false;
    };
  }, [selectedStation, selectedRegion]);

  const availableRegions = useMemo(() => Object.keys(hierarchy).sort(), [hierarchy]);

  const availableDivisions = useMemo(() => {
    if (selectedRegion === "ALL REGIONS") {
      const divs = new Set();
      Object.values(hierarchy).forEach((dMap) => Object.keys(dMap).forEach((d) => divs.add(d)));
      return Array.from(divs).sort();
    }
    return Object.keys(hierarchy[selectedRegion] || {}).sort();
  }, [hierarchy, selectedRegion]);

  const availableStations = useMemo(() => {
    const stations = new Set();
    const regs = selectedRegion === "ALL REGIONS" ? Object.keys(hierarchy) : [selectedRegion];
    regs.forEach((reg) => {
      const dMap = hierarchy[reg] || {};
      const divs = selectedDivision === "ALL DIVISIONS" ? Object.keys(dMap) : [selectedDivision];
      divs.forEach((div) => (dMap[div] || []).forEach((s) => stations.add(s)));
    });
    return Array.from(stations).sort();
  }, [hierarchy, selectedRegion, selectedDivision]);

  const selectedCase = useMemo(
    () => stationCases.find((c) => String(c.id) === String(selectedReportId)) || null,
    [stationCases, selectedReportId]
  );

  return (
    <div className="relative z-10 p-4 md:p-6 max-w-[1600px] mx-auto space-y-4 font-sans text-slate-900 dark:text-slate-100">
      <div className="bg-slate-900 text-white px-5 py-4 rounded-xl border border-slate-700 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Globe className="w-5 h-5 text-blue-400 shrink-0" />
          <div>
            <h1 className="text-base font-bold leading-tight">Inter-Agency Interoperability Gateway</h1>
            <p className="text-xs text-slate-300 mt-0.5">
              Server-scoped Region, Division, Station, and SD Reference routing for CRMS, CID, ODPP / PROCAMIS, and ECCMIS.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={loadHierarchy}
            disabled={loadingHierarchy}
            className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-xs font-semibold text-white flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw size={14} className={loadingHierarchy ? "animate-spin" : ""} /> Sync
          </button>
          <button
            type="button"
            onClick={() => setCurrentPage && setCurrentPage("home")}
            className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-xs font-semibold text-white flex items-center gap-1.5 cursor-pointer"
          >
            <ArrowLeft size={14} /> Return to Dashboard
          </button>
        </div>
      </div>

      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">1. Region</label>
          <select
            value={selectedRegion}
            disabled={!isGlobal || loadingHierarchy}
            onChange={(e) => {
              setSelectedRegion(e.target.value);
              setSelectedDivision("ALL DIVISIONS");
              setSelectedStation("");
            }}
            className="w-full px-3 py-2 border border-slate-300 dark:border-slate-600 rounded-lg bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:ring-2 focus:ring-blue-500 disabled:opacity-60"
          >
            {isGlobal && <option value="ALL REGIONS">All Regions</option>}
            {availableRegions.map((reg) => (
              <option key={reg} value={reg}>{reg}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">2. Division / District</label>
          <select
            value={selectedDivision}
            disabled={loadingHierarchy}
            onChange={(e) => {
              setSelectedDivision(e.target.value);
              setSelectedStation("");
            }}
            className="w-full px-3 py-2 border border-slate-300 dark:border-slate-600 rounded-lg bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:ring-2 focus:ring-blue-500"
          >
            <option value="ALL DIVISIONS">All Divisions ({availableDivisions.length})</option>
            {availableDivisions.map((div) => (
              <option key={div} value={div}>{div}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">3. Station / Post</label>
          <select
            value={selectedStation}
            disabled={loadingHierarchy}
            onChange={(e) => setSelectedStation(e.target.value)}
            className="w-full px-3 py-2 border border-slate-300 dark:border-slate-600 rounded-lg bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:ring-2 focus:ring-blue-500"
          >
            <option value="">
              {loadingHierarchy ? "Loading..." : `Select Station (${availableStations.length})`}
            </option>
            {availableStations.map((stn) => (
              <option key={stn} value={stn}>{stn}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">4. SD Reference</label>
          <select
            value={selectedReportId}
            disabled={!selectedStation || loadingCases || stationCases.length === 0}
            onChange={(e) => setSelectedReportId(e.target.value)}
            className="w-full px-3 py-2 border border-slate-300 dark:border-slate-600 rounded-lg bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:ring-2 focus:ring-blue-500 disabled:opacity-60"
          >
            <option value="">
              {!selectedStation
                ? "Select station first"
                : loadingCases
                ? "Loading SD refs..."
                : stationCases.length === 0
                ? "No SD references"
                : `Select SD Ref (${stationCases.length})`}
            </option>
            {stationCases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.sd_ref} — {c.offence_category}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">5. Offence Category</label>
          <input
            type="text"
            readOnly
            value={selectedCase?.offence_category || "—"}
            className="w-full px-3 py-2 border border-slate-200 dark:border-slate-700 rounded-lg bg-slate-50 dark:bg-slate-800/70 text-slate-800 dark:text-slate-200"
          />
        </div>
      </div>

      {selectedCase ? (
        <InteropCasePanel
          kmpSdRef={selectedCase.sd_ref}
          stationCode={selectedCase.station_code}
          offenceCategory={selectedCase.offence_category}
          region={selectedCase.region || selectedRegion}
          stationName={selectedCase.station || selectedStation}
          currentUserFnum={currentUser?.fnum || ""}
          authToken={getAuthToken() || ""}
          readOnly={isReadOnlyObserver}
        />
      ) : (
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl p-10 text-center text-xs text-slate-600 dark:text-slate-400 shadow-sm">
          Select a Region, Station / Post, and SD Reference to load inter-agency routing.
        </div>
      )}
    </div>
  );
}
