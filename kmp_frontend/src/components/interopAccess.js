// src/components/interopAccess.js
const SCOPE_RANK = { NONE: 0, STATION: 1, DIVISION: 2, REGION: 3, KMP_ALL: 4 };

const norm = (v) =>
  String(v || "")
    .trim()
    .toUpperCase()
    .replace(/[\s/_-]+/g, " ");

const parsePerms = (user) => {
  const raw = user?.permissions;
  if (!raw) return {};
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }
  return typeof raw === "object" ? raw : {};
};

const unitCore = (v) =>
  String(v || "")
    .trim()
    .toUpperCase()
    .replace(/\b(?:POLICE\s+STATION|POLICE\s+POST|SUB[\s-]*STATION|HEADQUARTERS|DIVISION|DISTRICT|STATION|POST|HQ|DIV)\b/g, "")
    .replace(/\s+/g, " ")
    .replace(/^[\s/-]+|[\s/-]+$/g, "");

const inferNativeScope = (user) => {
  const role = norm(user.role);
  const pos = norm(user.position);
  const words = new Set(pos ? pos.split(" ") : []);
  if (role.includes("REGIONAL") || ["RPC", "DEPUTY RPC", "D RPC", "RCID", "R CID"].includes(role) || words.has("REGIONAL") || words.has("RPC") || KMP_REGIONAL_CMDR_RE.test(pos)) {
    return "REGION";
  }
  if (role.includes("DIVISION") || ["DPC", "D CID", "DIVISION CID"].includes(role) || words.has("DIVISION") || words.has("DPC") || words.has("DISTRICT")) {
    return "DIVISION";
  }
  return "STATION";
};


export function isChargeOfficeUser(user) {
  if (!user) return true;
  const role = norm(user.role);
  const pos = norm(user.position);
  const fnum = String(user.fnum || user.fNum || "").trim().toUpperCase();
  return (
    ["CHARGE OFFICE", "STATION CHARGE OFFICE", "CO DESK"].includes(role) ||
    pos.includes("CHARGE OFFICE") ||
    fnum.startsWith("CO-")
  );
}

function getDefaultTier(user) {
  const role = norm(user.role);
  const pos = norm(user.position);

  if (["SUPER ADMIN", "ASSISTANT SUPER ADMIN"].includes(role) || ["SUPER ADMIN", "ASSISTANT SUPER ADMIN"].includes(pos)) {
    return { scope: "KMP_ALL", canDispatch: true, canExecuteDisposal: true };
  }
  if (
    (pos.includes("KMP COMMANDER") && !pos.includes("CID") && !/\bCI\b/.test(pos) && !pos.includes("CRIME INTELLIGENCE")) ||
    pos.includes("DEPUTY KMP COMMANDER") ||
    pos.includes("KMP ADMIN") ||
    role === "KMP ADMIN"
  ) {
    return { scope: "KMP_ALL", canDispatch: false, canExecuteDisposal: false };
  }
  if (pos.includes("KMP COMMANDER CID") || (pos.includes("KMP") && pos.includes("COMMANDER") && pos.includes("CID"))) {
    return { scope: "KMP_ALL", canDispatch: true, canExecuteDisposal: true };
  }
  if (pos.includes("KMP COMMANDER CI") || (pos.includes("KMP") && pos.includes("COMMANDER") && pos.includes("CRIME INTELLIGENCE"))) {
    return { scope: "KMP_ALL", canDispatch: false, canExecuteDisposal: false };
  }
  if (pos.includes("KMP CFPU") || (pos.includes("KMP") && pos.includes("CFPU"))) {
    return { scope: "KMP_ALL", canDispatch: true, canExecuteDisposal: false };
  }
  if (pos.includes("KMP TRAFFIC") || (pos.includes("KMP") && pos.includes("TRAFFIC"))) {
    return { scope: "KMP_ALL", canDispatch: true, canExecuteDisposal: true };
  }
  if (["RPC", "DEPUTY RPC"].includes(role) || pos.includes("DEPUTY RPC") || /\bRPC\b/.test(pos)) {
    return { scope: "REGION", canDispatch: false, canExecuteDisposal: false };
  }
  if ((pos.includes("KMP") && pos.includes("CID") && pos.includes("DATA")) || pos.includes("KMP CID DATA OFFICER")) {
    return { scope: "KMP_ALL", canDispatch: true, canExecuteDisposal: true };
  }
  if (/\bO\s*C\s+CID\b/.test(pos) || pos.includes("OC CID")) {
    return { scope: "STATION", canDispatch: true, canExecuteDisposal: true };
  }
  if (pos.includes("CI DATA OFFICER") || (pos.includes("CRIME INTELLIGENCE") && pos.includes("DATA"))) {
    return { scope: "KMP_ALL", canDispatch: false, canExecuteDisposal: false };
  }

  return null;
}
if (["D CID", "DIVISION CID"].includes(role) || pos.includes("DIVISION CID") || pos.includes("D CID")) {
  return { scope: "DIVISION", canDispatch: true, canExecuteDisposal: true };
}
if (role === "OC CID" || /\bO\s*C\s+CID\b/.test(pos)) {
  const divCore = unitCore(user.division);
  const stnCore = unitCore(user.station);
  const isSubStation = Boolean(divCore && stnCore && divCore !== stnCore);
  return { scope: isSubStation ? "STATION" : "DIVISION", canDispatch: true, canExecuteDisposal: true };
}
export function getInteropAccess(user) {
  if (!user || isChargeOfficeUser(user)) {
    return { allowed: false, canDispatch: false, canExecuteDisposal: false, scope: "NONE", viaEscalation: false };
  }

  const role = norm(user.role);
  const perms = parsePerms(user);

  if (perms.interop_revoked === true && role !== "SUPER ADMIN") {
    return { allowed: false, canDispatch: false, canExecuteDisposal: false, scope: "NONE", viaEscalation: false };
  }

  const baseline = getDefaultTier(user);
  const explicitGrant =
    perms.acc_interop === true ||
    perms.interop_access === true ||
    perms.interop_dispatch === true ||
    perms.interop_execute_disposal === true;

  if (!baseline && !explicitGrant) {
    return { allowed: false, canDispatch: false, canExecuteDisposal: false, scope: "NONE", viaEscalation: false };
  }

  let scope = baseline ? baseline.scope : inferNativeScope(user);
  let canDispatch = baseline ? baseline.canDispatch : false;
  let canExecuteDisposal = baseline ? baseline.canExecuteDisposal : false;
  let viaEscalation = !baseline;

  const reqScope = String(perms.interop_scope || "").trim().toUpperCase();
  if (SCOPE_RANK[reqScope] && SCOPE_RANK[reqScope] > SCOPE_RANK[scope]) {
    scope = reqScope;
    viaEscalation = true;
  }
  if (perms.interop_dispatch === true && !canDispatch) {
    canDispatch = true;
    viaEscalation = true;
  }
  if (perms.interop_execute_disposal === true && !canExecuteDisposal) {
    canExecuteDisposal = true;
    viaEscalation = true;
  }

  return { allowed: true, canDispatch, canExecuteDisposal, scope, viaEscalation };
}
