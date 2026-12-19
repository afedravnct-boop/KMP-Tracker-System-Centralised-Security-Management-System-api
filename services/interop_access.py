# services/interop_access.py
import json
import re
from dataclasses import dataclass
from typing import Optional, Set
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, text
from sqlalchemy.orm import Session

from app import models

SCOPE_RANK = {"NONE": 0, "STATION": 1, "DIVISION": 2, "REGION": 3, "KMP_ALL": 4}
HQ_REGIONS = {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"}
EMPTY_UNIT_MARKERS = {"", "N/A", "NONE", "NIL", "NULL", "HQ"}

KMP_REGIONAL_CMDR_RE = re.compile(
    r"\b(?:KMP\s+(?:NORTH|SOUTH|EAST)\s+(?:COMMANDER|COMDR)|(?:COMMANDER|COMDR)\s+KMP\s+(?:NORTH|SOUTH|EAST))\b"
)
UNIT_SUFFIX_RE = re.compile(
    r"\b(?:POLICE\s+STATION|POLICE\s+POST|SUB[\s-]*STATION|HEADQUARTERS|DIVISION|DISTRICT|STATION|POST|HQ|DIV)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class InteropAccess:
    tier: str                  # EXECUTIVE | SPECIALIST | REGIONAL_CID | REGIONAL | CID_DESK | CI_DESK | DIVISION_CID | STATION_CID | DELEGATED
    scope: str                 # KMP_ALL | REGION | DIVISION | STATION
    can_dispatch: bool
    can_execute_disposal: bool
    portfolio_filter: str      # ALL | TRAFFIC | CFPU
    via_escalation: bool


def _norm(val) -> str:
    return re.sub(r"[\s/_-]+", " ", str(val or "").strip().upper()).strip()


def _unit_core(val) -> str:
    """Normalizes unit names for matching (e.g., 'NSANGI DIVISION' -> 'NSANGI', 'NSANGI HQ' -> 'NSANGI')."""
    raw = str(val or "").strip().upper()
    if raw in EMPTY_UNIT_MARKERS:
        return ""
    stripped = UNIT_SUFFIX_RE.sub("", raw)
    stripped = re.sub(r"\s+", " ", stripped).strip(" -/")
    return stripped or raw


def _expand_unit_variants(units: Set[str]) -> Set[str]:
    """Expands clean unit names into DB string variants (exact, core, +HQ/+HEADQUARTERS/+DIVISION/+POST)."""
    variants: Set[str] = set()
    for u in units:
        clean = str(u or "").strip().upper()
        if clean in EMPTY_UNIT_MARKERS:
            continue
        variants.add(clean)
        core = _unit_core(clean)
        if core and core not in EMPTY_UNIT_MARKERS:
            variants.update({
                core,
                f"{core} HQ",
                f"{core} HEADQUARTERS",
                f"{core} DIVISION",
                f"{core} DIV",
                f"{core} POLICE STATION",
                f"{core} STATION",
                f"{core} POLICE POST",
                f"{core} POST",
            })
    return variants


def _parse_permissions(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def is_charge_office_user(user) -> bool:
    """Hard-blocks Charge Office desk accounts and SD Constables regardless of role label."""
    if not user:
        return True
    role = _norm(getattr(user, "role", ""))
    pos = _norm(getattr(user, "position", ""))
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return (
        role in {"CHARGE OFFICE", "STATION CHARGE OFFICE", "CO DESK", "CHARGE OFFICE DESK", "SD CONSTABLE"}
        or "CHARGE OFFICE" in pos
        or "SD CONSTABLE" in pos
        or "STATION DIARY CONSTABLE" in pos
        or fnum.startswith("CO-")
        or fnum.startswith("CO_")
    )


def _infer_native_tier_scope(user) -> str:
    """Infers territorial lock (REGION | DIVISION | STATION) from the user's native tier."""
    role = _norm(getattr(user, "role", ""))
    pos = _norm(getattr(user, "position", ""))
    words = set(pos.split())

    if (
        "REGIONAL" in role
        or role in {"RPC", "DEPUTY RPC", "D RPC", "RCID", "R CID"}
        or "REGIONAL" in words
        or "RPC" in words
        or bool(KMP_REGIONAL_CMDR_RE.search(pos))
    ):
        return "REGION"

    if (
        "DIVISION" in role
        or role in {"DPC", "D CID", "DIVISION CID"}
        or "DIVISION" in words
        or "DPC" in words
        or "DISTRICT" in words
    ):
        return "DIVISION"

    return "STATION"


def _default_tier_access(user):
    """Returns baseline tuple (tier, scope, can_dispatch, can_execute_disposal, portfolio) or None."""
    role = _norm(getattr(user, "role", ""))
    pos = _norm(getattr(user, "position", ""))
    reg = _norm(getattr(user, "region", ""))
    div_core = _unit_core(getattr(user, "division", ""))
    stn_core = _unit_core(getattr(user, "station", ""))
    words = set(pos.split())
    has_regional_qualifier = bool({"NORTH", "SOUTH", "EAST", "REGIONAL"} & words)

    # 1-2. Super Admin & Assistant Super Admin
    if role in {"SUPER ADMIN", "ASSISTANT SUPER ADMIN"} or pos in {"SUPER ADMIN", "ASSISTANT SUPER ADMIN"}:
        return ("EXECUTIVE", "KMP_ALL", True, True, "ALL")

    # Regional CID Officers, Regional CID Commanders & Regional CID Data Officers -> REGION
    if (
        role in {"RCID", "R CID", "REGIONAL CID", "REGIONAL CID OFFICER", "REGIONAL CID COMMANDER"}
        or "RCID" in words
        or "R CID" in pos
        or ("CID" in words and has_regional_qualifier)
    ):
        return ("REGIONAL_CID", "REGION", True, True, "ALL")

    # 10-11. RPCs & Deputy RPCs -> REGION (read-only oversight)
    if (
        role in {"RPC", "DEPUTY RPC", "D RPC"}
        or "DEPUTY RPC" in pos
        or "D RPC" in pos
        or "RPC" in words
        or bool(KMP_REGIONAL_CMDR_RE.search(pos))
        or "REGIONAL POLICE COMMANDER" in pos
        or "REGIONAL COMMANDER" in pos
    ):
        return ("REGIONAL", "REGION", False, False, "ALL")

    # 6. KMP HQ Commander CID -> KMP_ALL
    if "KMP" in words and "CID" in words and ("COMMANDER" in words or "COMDR" in words):
        return ("SPECIALIST", "KMP_ALL", True, True, "ALL")

    # 7. KMP HQ Commander CI -> KMP_ALL
    if "KMP" in words and ("CI" in words or "CRIME INTELLIGENCE" in pos) and ("COMMANDER" in words or "COMDR" in words):
        return ("SPECIALIST", "KMP_ALL", False, False, "ALL")

    # 3-5. KMP Commander, Deputy KMP Commander, KMP Admin -> KMP_ALL
    if (
        "KMP COMMANDER" in pos
        or "COMMANDER KMP" in pos
        or "DEPUTY KMP COMMANDER" in pos
        or "DEP KMP COMMANDER" in pos
        or "KMP ADMIN" in pos
        or "ADMIN KMP" in pos
        or role in {"KMP ADMIN", "ADMIN KMP", "COMD KMP", "DEPUTY COMD KMP"}
    ):
        return ("EXECUTIVE", "KMP_ALL", False, False, "ALL")

    # 8. KMP CFPU -> KMP_ALL
    if "KMP" in words and ("CFPU" in words or "CHILD AND FAMILY" in pos):
        return ("SPECIALIST", "KMP_ALL", True, False, "CFPU")

    # 9. KMP Traffic -> KMP_ALL
    if "KMP" in words and "TRAFFIC" in words:
        return ("SPECIALIST", "KMP_ALL", True, True, "TRAFFIC")

    # 12. KMP HQ CID Data Officers & Data Assistant Officers -> KMP_ALL
    if "KMP" in words and "CID" in words and ("DATA" in words or "CLERK" in words):
        return ("CID_DESK", "KMP_ALL", True, True, "ALL")

    # 13A. Explicit Division CID -> DIVISION
    if role in {"D CID", "DIVISION CID"} or "DIVISION CID" in pos or "D CID" in pos:
        return ("DIVISION_CID", "DIVISION", True, True, "ALL")

    # 13B. OC CID -> DIVISION if at division headquarters (station == division or division unset),
    #      otherwise STATION (subordinate station + its corresponding posts only)
    if role == "OC CID" or bool(re.search(r"\bO\s*C\s+CID\b", pos)):
        is_subordinate_station = bool(div_core and stn_core and div_core != stn_core)
        if is_subordinate_station:
            return ("STATION_CID", "STATION", True, True, "ALL")
        return ("DIVISION_CID", "DIVISION", True, True, "ALL")

    # 14. CI Data Officers & Data Assistant Officers -> KMP_ALL at HQ, REGION in regions,
    #     DIVISION/STATION if stationed below regional level
    if ("CI" in words or "CRIME INTELLIGENCE" in pos) and ("DATA" in words or "CLERK" in words):
        if reg in HQ_REGIONS or ("KMP" in words and not has_regional_qualifier):
            ci_scope = "KMP_ALL"
        else:
            ci_scope = _infer_native_tier_scope(user)
            if ci_scope == "STATION" and has_regional_qualifier:
                ci_scope = "REGION"
        return ("CI_DESK", ci_scope, False, False, "ALL")

    return None


def resolve_interop_access(user) -> InteropAccess:
    """
    Combines:
      1) Hard Charge Office / SD Constable block
      2) Explicit revocation (permissions.interop_revoked == True)
      3) Default 14-tier + Regional/Division CID baseline
      4) Admin Users / Approvals escalations (locked to the user's native tier unless interop_scope is raised)
    """
    if not user or is_charge_office_user(user):
        raise HTTPException(
            status_code=403,
            detail="OPSEC Denial: Charge Office desk and SD Constable accounts cannot access Inter-Agency Interoperability.",
        )

    perms = _parse_permissions(user)
    role = _norm(getattr(user, "role", ""))

    if perms.get("interop_revoked") is True and role != "SUPER ADMIN":
        raise HTTPException(
            status_code=403,
            detail="OPSEC Denial: Inter-Agency Interoperability clearance has been revoked for this account.",
        )

    baseline = _default_tier_access(user)
    explicit_grant = (
        perms.get("acc_interop") is True
        or perms.get("interop_access") is True
        or perms.get("interop_dispatch") is True
        or perms.get("interop_execute_disposal") is True
    )

    if baseline is None and not explicit_grant:
        raise HTTPException(
            status_code=403,
            detail="OPSEC Denial: Your current appointment is not cleared for Inter-Agency Interoperability.",
        )

    via_escalation = False
    if baseline is not None:
        tier, scope, can_dispatch, can_execute_disposal, portfolio = baseline
    else:
        # Delegated user inherits their native territorial tier (REGION / DIVISION / STATION)
        tier = "DELEGATED"
        scope = _infer_native_tier_scope(user)
        can_dispatch = False
        can_execute_disposal = False
        portfolio = "ALL"
        via_escalation = True

    req_scope = str(perms.get("interop_scope") or "").strip().upper()
    if req_scope in SCOPE_RANK and SCOPE_RANK[req_scope] > SCOPE_RANK[scope]:
        scope = req_scope
        via_escalation = True

    if perms.get("interop_dispatch") is True and not can_dispatch:
        can_dispatch = True
        via_escalation = True

    if perms.get("interop_execute_disposal") is True and not can_execute_disposal:
        can_execute_disposal = True
        via_escalation = True

    if perms.get("interop_portfolio_all") is True and portfolio != "ALL":
        portfolio = "ALL"
        via_escalation = True

    return InteropAccess(
        tier=tier,
        scope=scope,
        can_dispatch=can_dispatch,
        can_execute_disposal=can_execute_disposal,
        portfolio_filter=portfolio,
        via_escalation=via_escalation,
    )


# ====================================================================
# TERRITORIAL UNIT RESOLVERS (REGION / DIVISION / STATION)
# ====================================================================
def resolve_division_units(
    db: Session,
    division: Optional[str],
    station: Optional[str],
    region: Optional[str] = None,
) -> Set[str]:
    """
    DIVISION LOCK: Returns the district/division plus EVERY station, sub-station,
    and police post under that division/district from Establishments, NominalRoll, and Users.
    """
    div_raw = str(division or station or "").strip().upper()
    div_core = _unit_core(div_raw)
    reg_clean = str(region or "").strip().upper()
    if not div_core:
        return set()

    div_variants = _expand_unit_variants({div_raw, div_core})
    allowed: Set[str] = {div_raw, div_core}

    # 1. Establishments: division -> all stations, sub-stations, and posts
    EstModel = getattr(models, "Establishments", None)
    if EstModel:
        q = db.query(EstModel).filter(func.upper(func.trim(EstModel.division)).in_(list(div_variants)))
        if reg_clean and reg_clean not in HQ_REGIONS:
            q = q.filter(func.upper(func.trim(EstModel.region)) == reg_clean)
        for row in q.all():
            for field in (row.division, row.station, row.sub_station, row.post):
                val = str(field or "").strip().upper()
                if val and val not in EMPTY_UNIT_MARKERS:
                    allowed.add(val)

    # 2. NominalRoll: district -> all stations/posts listed in that district
    NomModel = getattr(models, "NominalRoll", None)
    if NomModel and hasattr(NomModel, "district") and hasattr(NomModel, "station"):
        nq = db.query(NomModel.station).filter(
            func.upper(func.trim(NomModel.district)).in_(list(div_variants)),
            NomModel.station.isnot(None),
        )
        if reg_clean and reg_clean not in HQ_REGIONS:
            nq = nq.filter(func.upper(func.trim(NomModel.region)) == reg_clean)
        for (stn_val,) in nq.distinct().all():
            val = str(stn_val or "").strip().upper()
            if val and val not in EMPTY_UNIT_MARKERS:
                allowed.add(val)

    # 3. Users: any station registered under this division
    uq = db.query(models.Users.station).filter(
        func.upper(func.trim(models.Users.division)).in_(list(div_variants)),
        models.Users.station.isnot(None),
    )
    if reg_clean and reg_clean not in HQ_REGIONS:
        uq = uq.filter(func.upper(func.trim(models.Users.region)) == reg_clean)
    for (stn_val,) in uq.distinct().all():
        val = str(stn_val or "").strip().upper()
        if val and val not in EMPTY_UNIT_MARKERS:
            allowed.add(val)

    return _expand_unit_variants(allowed)


def resolve_station_units(
    db: Session,
    station: Optional[str],
    region: Optional[str] = None,
) -> Set[str]:
    """
    STATION LOCK: Returns ONLY this station plus its corresponding sub-stations and posts.
    Never expands upward to sibling stations in the same division.
    """
    stn_raw = str(station or "").strip().upper()
    stn_core = _unit_core(stn_raw)
    reg_clean = str(region or "").strip().upper()
    if not stn_core:
        return set()

    stn_variants = _expand_unit_variants({stn_raw, stn_core})
    allowed: Set[str] = {stn_raw, stn_core}

    EstModel = getattr(models, "Establishments", None)
    if EstModel:
        q = db.query(EstModel).filter(
            or_(
                func.upper(func.trim(EstModel.station)).in_(list(stn_variants)),
                func.upper(func.trim(EstModel.sub_station)).in_(list(stn_variants)),
            )
        )
        if reg_clean and reg_clean not in HQ_REGIONS:
            q = q.filter(func.upper(func.trim(EstModel.region)) == reg_clean)
        for row in q.all():
            row_stn = str(row.station or "").strip().upper()
            row_sub = str(row.sub_station or "").strip().upper()
            row_post = str(row.post or "").strip().upper()

            # Matched as main station -> include its sub-stations and posts
            if _unit_core(row_stn) == stn_core:
                for val in (row_stn, row_sub, row_post):
                    if val and val not in EMPTY_UNIT_MARKERS:
                        allowed.add(val)
            # Matched as sub-station -> include only this sub-station and its posts (not parent station)
            elif _unit_core(row_sub) == stn_core:
                for val in (row_sub, row_post):
                    if val and val not in EMPTY_UNIT_MARKERS:
                        allowed.add(val)

    return _expand_unit_variants(allowed)


def apply_interop_scope(db: Session, user, access: InteropAccess, query, ModelClass):
    """Applies strict SQL territorial locking (KMP_ALL / REGION / DIVISION / STATION) to Interop queries."""
    if access.scope == "KMP_ALL":
        return query

    user_reg = str(getattr(user, "region", "") or "").strip().upper()

    if access.scope == "REGION":
        if not user_reg:
            return query.filter(text("1=0"))
        return query.filter(func.upper(func.trim(ModelClass.region)) == user_reg)

    if access.scope == "DIVISION":
        allowed_units = resolve_division_units(
            db,
            getattr(user, "division", None),
            getattr(user, "station", None),
            user_reg,
        )
        if not allowed_units:
            return query.filter(text("1=0"))
        conds = [func.upper(func.trim(ModelClass.station_name)).in_(list(allowed_units))]
        if hasattr(ModelClass, "division"):
            conds.append(func.upper(func.trim(ModelClass.division)).in_(list(allowed_units)))
        scope_filter = or_(*conds)
        if user_reg and user_reg not in HQ_REGIONS and hasattr(ModelClass, "region"):
            return query.filter(and_(func.upper(func.trim(ModelClass.region)) == user_reg, scope_filter))
        return query.filter(scope_filter)

    if access.scope == "STATION":
        allowed_units = resolve_station_units(db, getattr(user, "station", None), user_reg)
        if not allowed_units:
            return query.filter(text("1=0"))
        scope_filter = func.upper(func.trim(ModelClass.station_name)).in_(list(allowed_units))
        if user_reg and user_reg not in HQ_REGIONS and hasattr(ModelClass, "region"):
            return query.filter(and_(func.upper(func.trim(ModelClass.region)) == user_reg, scope_filter))
        return query.filter(scope_filter)

    return query.filter(text("1=0"))


def assert_case_in_interop_scope(
    db: Session,
    user,
    access: InteropAccess,
    target_region: Optional[str],
    target_division: Optional[str],
    target_station: Optional[str],
) -> None:
    """Enforces the exact same territorial lock on single-case reads, dispatches, and Exhibit Disposal executions."""
    if access.scope == "KMP_ALL":
        return

    user_reg = str(getattr(user, "region", "") or "").strip().upper()
    tgt_reg = str(target_region or "").strip().upper()
    tgt_div = str(target_division or "").strip().upper()
    tgt_stn = str(target_station or "").strip().upper()

    if user_reg and user_reg not in HQ_REGIONS and tgt_reg and tgt_reg != user_reg:
        raise HTTPException(
            status_code=403,
            detail=f"Jurisdiction Denied: Case belongs to {tgt_reg}, outside your {user_reg} command.",
        )

    if access.scope == "REGION":
        if not user_reg or (tgt_reg and tgt_reg != user_reg):
            raise HTTPException(status_code=403, detail="Jurisdiction Denied: Outside your regional scope.")
        return

    if access.scope == "DIVISION":
        allowed_units = resolve_division_units(
            db,
            getattr(user, "division", None),
            getattr(user, "station", None),
            user_reg,
        )
        if tgt_stn in allowed_units or _unit_core(tgt_stn) in allowed_units or (tgt_div and (tgt_div in allowed_units or _unit_core(tgt_div) in allowed_units)):
            return
        raise HTTPException(
            status_code=403,
            detail="Jurisdiction Denied: Case falls outside your division/district and its subordinate stations and posts.",
        )

    if access.scope == "STATION":
        allowed_units = resolve_station_units(db, getattr(user, "station", None), user_reg)
        if tgt_stn in allowed_units or _unit_core(tgt_stn) in allowed_units:
            return
        raise HTTPException(
            status_code=403,
            detail="Jurisdiction Denied: Case falls outside your station and its corresponding police posts.",
        )

    raise HTTPException(status_code=403, detail="Jurisdiction Denied.")


def build_station_code(region: str, station: str) -> str:
    reg_slug = re.sub(r"[^A-Z0-9]+", "-", str(region or "KMP").strip().upper()).strip("-")
    stn_clean = _unit_core(station) or "HQ"
    stn_slug = re.sub(r"[^A-Z0-9]+", "-", stn_clean).strip("-")
    return f"{reg_slug}-{stn_slug}"[:40]


def detect_ref_type(ref_str: str) -> str:
    txt = str(ref_str or "").strip().upper()
    for code in ["CRB", "GEF", "DEF", "CRR", "TAR", "CID", "SD"]:
        if re.search(rf"(?:^|[\s/:_-]){code}(?:[\s/:_-]|$)", txt):
            return code
    return "SD"
