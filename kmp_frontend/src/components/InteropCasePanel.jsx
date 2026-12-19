// src/components/InteropCasePanel.jsx
import React, { useEffect, useState } from "react";
import { RefreshCw, Send, ShieldCheck, AlertTriangle, Scale, CheckCircle2 } from "lucide-react";
import {
  getInteropHealth,
  getCaseInteropStatus,
  syncCaseToCrms,
  handoffCaseToCid,
  submitCaseToOdppProcamis,
} from "./interopApi";

export default function InteropCasePanel({
  kmpSdRef = "",
  stationCode = "",
  offenceCategory = "",
  cidCrbNo: initialCrb = "",
  suspectsInCustody = 0,
  hoursSinceArrest = "",
  exhibitCount = 0,
  eru999Ref = "",
  region = "",
  stationName = "",
  currentUserFnum = "",
  authToken = "",
  readOnly = false,
}) {
  const [health, setHealth] = useState(null);
  const [statusData, setStatusData] = useState(null);
  const [cidCrbNo, setCidCrbNo] = useState(initialCrb);
  const [cctvClipRef, setCctvClipRef] = useState("");
  const [busyAction, setBusyAction] = useState("");
  const [feedback, setFeedback] = useState(null);

  useEffect(() => {
    setCidCrbNo(initialCrb || "");
  }, [initialCrb]);

  useEffect(() => {
    let active = true;
    getInteropHealth()
      .then((data) => {
        if (active) setHealth(data);
      })
      .catch(() => {
        if (active) setHealth(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const loadStatus = async () => {
    if (!stationCode || !kmpSdRef) return;
    setBusyAction("STATUS");
    setFeedback(null);
    try {
      const data = await getCaseInteropStatus(stationCode, kmpSdRef, { token: authToken });
      setStatusData(data);
    } catch (err) {
      setStatusData(null);
      setFeedback({ type: "warn", text: err.message });
    } finally {
      setBusyAction("");
    }
  };

  useEffect(() => {
    if (stationCode && kmpSdRef) loadStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stationCode, kmpSdRef]);

  const handleDispatch = async (target) => {
    if (readOnly || !kmpSdRef || !stationCode || !offenceCategory || !currentUserFnum) return;
    setBusyAction(target);
    setFeedback(null);

    const params = {
      kmpSdRef,
      stationCode,
      cidCrbNo: cidCrbNo.trim() || undefined,
      offenceCategory,
      suspectsInCustody,
      hoursSinceArrest,
      exhibitCount,
      eru999Ref: eru999Ref || undefined,
      cctvClipRef: cctvClipRef.trim() || undefined,
      region: region || undefined,
      stationName: stationName || undefined,
      dispatchedByFnum: currentUserFnum,
    };

    try {
      let res;
      if (target === "CRMS") {
        res = await syncCaseToCrms(params, { token: authToken });
      } else if (target === "CID") {
        res = await handoffCaseToCid(params, { token: authToken });
      } else {
        res = await submitCaseToOdppProcamis(params, { token: authToken });
      }

      setFeedback({
        type: res.fallback_recommended ? "warn" : "ok",
        text: `${res.status} (${res.mode}) — ${res.message}`,
      });
      await loadStatus();
    } catch (err) {
      setFeedback({ type: "error", text: err.message });
    } finally {
      setBusyAction("");
    }
  };

  const liveEnabled = Boolean(health?.interop_enabled);

  return (
    <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 space-y-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div className="flex items-center gap-1.5 font-bold text-slate-900 uppercase tracking-wide text-[11px]">
          <Scale size={14} className="text-blue-700" />
          <span>Inter-Agency Routing (CRMS / CID / ODPP / ECCMIS)</span>
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`px-2 py-0.5 rounded-full text-[9px] font-bold uppercase border ${
              liveEnabled
                ? "bg-emerald-50 text-emerald-800 border-emerald-300"
                : "bg-amber-50 text-amber-800 border-amber-300"
            }`}
          >
            {health ? (liveEnabled ? "Live Gateway" : "Safe Stub Mode") : "Probe Offline"}
          </span>
          <button
            type="button"
            onClick={loadStatus}
            disabled={busyAction === "STATUS" || !kmpSdRef || !stationCode}
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 text-[10px] font-bold cursor-pointer disabled:opacity-50"
          >
            <RefreshCw size={11} className={busyAction === "STATUS" ? "animate-spin" : ""} />
            Refresh
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <div>
          <label className="block text-[10px] font-bold text-slate-700 uppercase mb-0.5">
            CID CRB Number (required for ODPP)
          </label>
          <input
            type="text"
            value={cidCrbNo}
            onChange={(e) => setCidCrbNo(e.target.value.toUpperCase())}
            disabled={readOnly}
            placeholder="e.g. NSG/CRB/0000/2026"
            className="w-full px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs font-normal uppercase"
          />
        </div>
        <div>
          <label className="block text-[10px] font-bold text-slate-700 uppercase mb-0.5">
            CCTV Clip Reference (optional)
          </label>
          <input
            type="text"
            value={cctvClipRef}
            onChange={(e) => setCctvClipRef(e.target.value.toUpperCase())}
            disabled={readOnly}
            placeholder="e.g. CAM-NSG-000"
            className="w-full px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs font-normal uppercase"
          />
        </div>
      </div>

      {!readOnly && (
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            disabled={Boolean(busyAction)}
            onClick={() => handleDispatch("CRMS")}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-900 text-white text-[10px] font-bold uppercase cursor-pointer disabled:opacity-50"
          >
            <Send size={11} /> {busyAction === "CRMS" ? "Syncing..." : "Sync CRMS"}
          </button>
          <button
            type="button"
            disabled={Boolean(busyAction)}
            onClick={() => handleDispatch("CID")}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-blue-700 hover:bg-blue-800 text-white text-[10px] font-bold uppercase cursor-pointer disabled:opacity-50"
          >
            <ShieldCheck size={11} /> {busyAction === "CID" ? "Sending..." : "Handoff CID"}
          </button>
          <button
            type="button"
            disabled={Boolean(busyAction) || !cidCrbNo.trim()}
            onClick={() => handleDispatch("ODPP")}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-emerald-700 hover:bg-emerald-800 text-white text-[10px] font-bold uppercase cursor-pointer disabled:opacity-50"
          >
            <Scale size={11} /> {busyAction === "ODPP" ? "Submitting..." : "Submit ODPP / PROCAMIS"}
          </button>
        </div>
      )}

      {feedback && (
        <div
          className={`p-2 rounded border flex items-start gap-1.5 text-[11px] ${
            feedback.type === "ok"
              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
              : feedback.type === "warn"
              ? "bg-amber-50 border-amber-200 text-amber-800"
              : "bg-red-50 border-red-200 text-red-700"
          }`}
        >
          {feedback.type === "ok" ? (
            <CheckCircle2 size={13} className="shrink-0 mt-0.5" />
          ) : (
            <AlertTriangle size={13} className="shrink-0 mt-0.5" />
          )}
          <span>{feedback.text}</span>
        </div>
      )}

      {statusData && (
        <div className="bg-white border border-slate-200 rounded-lg p-2.5 grid grid-cols-2 sm:grid-cols-4 gap-2 text-[10.5px]">
          <div>
            <div className="text-slate-500 uppercase font-bold text-[9px]">Stage</div>
            <div className="text-slate-900 font-normal">{statusData.current_stage}</div>
          </div>
          <div>
            <div className="text-slate-500 uppercase font-bold text-[9px]">CRMS Ref</div>
            <div className="text-slate-900 font-normal">{statusData.correlation?.crms_ref || "—"}</div>
          </div>
          <div>
            <div className="text-slate-500 uppercase font-bold text-[9px]">PROCAMIS ID</div>
            <div className="text-slate-900 font-normal">{statusData.correlation?.procamis_case_id || "—"}</div>
          </div>
          <div>
            <div className="text-slate-500 uppercase font-bold text-[9px]">ECCMIS File No</div>
            <div className="text-slate-900 font-normal">{statusData.correlation?.eccmis_file_no || "—"}</div>
          </div>
          {statusData.court_status?.next_hearing_date && (
            <div className="col-span-2 sm:col-span-4 border-t border-slate-100 pt-1.5 text-slate-700">
              Court: {statusData.court_status.court_name || "Pending"} • Hearing:{" "}
              {new Date(statusData.court_status.next_hearing_date).toLocaleString()} • Outcome:{" "}
              {statusData.court_status.custody_outcome || "Pending"}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
