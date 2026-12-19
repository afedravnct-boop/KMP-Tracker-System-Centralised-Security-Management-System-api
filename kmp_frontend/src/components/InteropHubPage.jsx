// src/components/InteropHubPage.jsx
import React, { useState } from "react";
import { ArrowLeft, Globe, Search } from "lucide-react";
import InteropCasePanel from "./InteropCasePanel";
import { getAuthToken } from "../api";

export default function InteropHubPage({ currentUser, setCurrentPage, isReadOnlyObserver = false }) {
  const [stationCode, setStationCode] = useState(
    String(currentUser?.station || "KMP HEADQUARTERS").trim().toUpperCase()
  );
  const [kmpSdRef, setKmpSdRef] = useState("");
  const [offenceCategory, setOffenceCategory] = useState("GENERAL CRIME");
  const [cidCrbNo, setCidCrbNo] = useState("");
  const [activeCase, setActiveCase] = useState(null);

  const handleLoadCase = (e) => {
    e.preventDefault();
    if (!stationCode.trim() || !kmpSdRef.trim()) {
      alert("Enter both Station Code and KMP SD Reference.");
      return;
    }
    setActiveCase({
      stationCode: stationCode.trim().toUpperCase(),
      kmpSdRef: kmpSdRef.trim().toUpperCase(),
      offenceCategory: offenceCategory.trim().toUpperCase() || "GENERAL CRIME",
      cidCrbNo: cidCrbNo.trim().toUpperCase(),
    });
  };

  return (
    <div className="p-4 md:p-6 max-w-5xl mx-auto space-y-4">
      <div className="bg-slate-900 text-white px-5 py-4 rounded-2xl border border-slate-800 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Globe className="w-5 h-5 text-sky-400" />
          <div>
            <h1 className="text-base font-black uppercase tracking-wide">
              Inter-Agency Interoperability Gateway
            </h1>
            <p className="text-[11px] text-slate-400">
              Track &amp; dispatch cases across CRMS, CID, ODPP / PROCAMIS, and ECCMIS.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setCurrentPage && setCurrentPage("home")}
          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold flex items-center gap-1.5 cursor-pointer"
        >
          <ArrowLeft size={14} /> Return to Dashboard
        </button>
      </div>

      <form
        onSubmit={handleLoadCase}
        className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs"
      >
        <div>
          <label className="block text-[10px] font-bold uppercase text-slate-500 mb-1">
            Station Code / Name *
          </label>
          <input
            type="text"
            value={stationCode}
            onChange={(e) => setStationCode(e.target.value.toUpperCase())}
            placeholder="e.g. NSANGI or CPS KAMPALA"
            className="w-full px-2.5 py-2 border border-slate-300 dark:border-slate-700 rounded-lg bg-white dark:bg-slate-950 font-bold uppercase"
          />
        </div>
        <div>
          <label className="block text-[10px] font-bold uppercase text-slate-500 mb-1">
            KMP SD Reference *
          </label>
          <input
            type="text"
            value={kmpSdRef}
            onChange={(e) => setKmpSdRef(e.target.value.toUpperCase())}
            placeholder="e.g. SD REF 12/19/12/2026"
            className="w-full px-2.5 py-2 border border-slate-300 dark:border-slate-700 rounded-lg bg-white dark:bg-slate-950 font-bold uppercase"
          />
        </div>
        <div>
          <label className="block text-[10px] font-bold uppercase text-slate-500 mb-1">
            Offence Category
          </label>
          <input
            type="text"
            value={offenceCategory}
            onChange={(e) => setOffenceCategory(e.target.value.toUpperCase())}
            placeholder="e.g. AGGRAVATED ROBBERY"
            className="w-full px-2.5 py-2 border border-slate-300 dark:border-slate-700 rounded-lg bg-white dark:bg-slate-950 font-bold uppercase"
          />
        </div>
        <div className="flex items-end">
          <button
            type="submit"
            className="w-full py-2 px-3 rounded-lg bg-blue-700 hover:bg-blue-800 text-white font-extrabold uppercase flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Search size={13} /> Load Case Routing
          </button>
        </div>
      </form>

      {activeCase ? (
        <InteropCasePanel
          kmpSdRef={activeCase.kmpSdRef}
          stationCode={activeCase.stationCode}
          offenceCategory={activeCase.offenceCategory}
          cidCrbNo={activeCase.cidCrbNo}
          region={currentUser?.region || ""}
          stationName={currentUser?.station || ""}
          currentUserFnum={currentUser?.fnum || ""}
          authToken={getAuthToken() || ""}
          readOnly={isReadOnlyObserver}
        />
      ) : (
        <div className="bg-white dark:bg-slate-900 border border-dashed border-slate-300 dark:border-slate-700 rounded-xl p-10 text-center text-xs text-slate-500">
          Enter a <strong>Station Code</strong> and <strong>KMP SD Reference</strong> above to inspect CRMS / CID / ODPP / ECCMIS status and dispatch actions.
        </div>
      )}
    </div>
  );
}
