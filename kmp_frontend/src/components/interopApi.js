// src/interopApi.js
// Client helper for KMP-CSDMS Inter-Agency Interoperability (/api/v1/interop)
// Conforms strictly to CaseHandoffV1 (extra="forbid" on backend Pydantic models).

const API_URL = import.meta.env.VITE_API_URL || "https://kmp-ops-data.onrender.com";
const INTEROP_BASE = `${API_URL.replace(/\/$/, "")}/api/v1/interop`;

function getStoredToken(explicitToken) {
  if (explicitToken) return explicitToken;
  try {
    // Adjust if src/api.js stores the JWT under a different key
    return (
      localStorage.getItem("kmp_token") ||
      localStorage.getItem("access_token") ||
      localStorage.getItem("token") ||
      sessionStorage.getItem("kmp_token") ||
      sessionStorage.getItem("access_token") ||
      ""
    );
  } catch {
    return "";
  }
}

function buildAuthHeaders(token, idempotencyKey) {
  const headers = { "Content-Type": "application/json" };
  const resolvedToken = getStoredToken(token);
  if (resolvedToken) headers.Authorization = `Bearer ${resolvedToken}`;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  return headers;
}

function buildHandoffPayload({
  kmpSdRef,
  stationCode,
  crmsRef,
  cidCrbNo,
  procamisCaseId,
  eccmisFileNo,
  stage,
  offenceCategory,
  suspectsInCustody = 0,
  hoursSinceArrest = null,
  exhibitCount = 0,
  eru999Ref,
  cctvClipRef,
  region,
  stationName,
  dispatchedByFnum,
}) {
  const correlation = {
    kmp_sd_ref: String(kmpSdRef || "").trim().toUpperCase(),
    station_code: String(stationCode || "").trim().toUpperCase(),
  };
  if (crmsRef) correlation.crms_ref = String(crmsRef).trim().toUpperCase();
  if (cidCrbNo) correlation.cid_crb_no = String(cidCrbNo).trim().toUpperCase();
  if (procamisCaseId) correlation.procamis_case_id = String(procamisCaseId).trim().toUpperCase();
  if (eccmisFileNo) correlation.eccmis_file_no = String(eccmisFileNo).trim().toUpperCase();

  const payload = {
    schema_version: "1.0",
    correlation,
    stage,
    offence_category: String(offenceCategory || "").trim().toUpperCase(),
    custody_flag: {
      suspects_in_custody: Number(suspectsInCustody) || 0,
      hours_since_arrest:
        hoursSinceArrest === null || hoursSinceArrest === "" ? null : Number(hoursSinceArrest),
      approaching_48h_warning: false,
      overstay_warning: false,
    },
    exhibit_count: Number(exhibitCount) || 0,
    dispatched_by_fnum: String(dispatchedByFnum || "").trim().toUpperCase(),
  };

  if (eru999Ref) payload.eru_999_ref = String(eru999Ref).trim().toUpperCase();
  if (cctvClipRef) payload.cctv_clip_ref = String(cctvClipRef).trim().toUpperCase();
  if (region) payload.region = String(region).trim().toUpperCase();
  if (stationName) payload.station_name = String(stationName).trim().toUpperCase();

  return payload;
}

async function parseJsonOrThrow(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `Request failed (HTTP ${response.status})`);
  }
  return data;
}

export async function getInteropHealth() {
  const res = await fetch(`${INTEROP_BASE}/health`);
  return parseJsonOrThrow(res);
}

export async function syncCaseToCrms(params, { token, idempotencyKey } = {}) {
  const body = buildHandoffPayload({ ...params, stage: params.stage || "SYNCED_TO_CRMS" });
  const res = await fetch(`${INTEROP_BASE}/crms/sync`, {
    method: "POST",
    headers: buildAuthHeaders(token, idempotencyKey),
    body: JSON.stringify(body),
  });
  return parseJsonOrThrow(res);
}

export async function handoffCaseToCid(params, { token, idempotencyKey } = {}) {
  const body = buildHandoffPayload({ ...params, stage: params.stage || "HANDED_TO_CID" });
  const res = await fetch(`${INTEROP_BASE}/cid/handoff`, {
    method: "POST",
    headers: buildAuthHeaders(token, idempotencyKey),
    body: JSON.stringify(body),
  });
  return parseJsonOrThrow(res);
}

export async function submitCaseToOdppProcamis(params, { token, idempotencyKey } = {}) {
  if (!params.cidCrbNo || !String(params.cidCrbNo).trim()) {
    throw new Error("CID CRB Number is required before submitting to ODPP PROCAMIS.");
  }
  const body = buildHandoffPayload({
    ...params,
    stage: "SUBMITTED_TO_ODPP_FOR_SANCTION",
  });
  const res = await fetch(`${INTEROP_BASE}/odpp/submit-sanction`, {
    method: "POST",
    headers: buildAuthHeaders(token, idempotencyKey),
    body: JSON.stringify(body),
  });
  return parseJsonOrThrow(res);
}

export async function getCaseInteropStatus(stationCode, kmpSdRef, { token } = {}) {
  const encodedStation = encodeURIComponent(String(stationCode || "").trim().toUpperCase());
  // Preserve "/" path separators required by FastAPI's {kmp_sd_ref:path} parameter
  const encodedSdPath = String(kmpSdRef || "")
    .trim()
    .toUpperCase()
    .split("/")
    .map(encodeURIComponent)
    .join("/");

  const res = await fetch(`${INTEROP_BASE}/cases/${encodedStation}/${encodedSdPath}/status`, {
    headers: buildAuthHeaders(token),
  });
  return parseJsonOrThrow(res);
}
