"""Starlink Space Safety Platform Conjunction Data Message (CDM) integration.

Integrates with SpaceX's Starlink Space Safety API (mTLS client certificate authentication):
  curl --key client.key --cert client.crt -L -X GET 'https://space-safety.starlink.com/api/v1/cdm/:id' \\
       -H 'Accept: text/plain'

Supports:
- mTLS authenticated requests via client.crt and client.key (or env-configured paths)
- Standard CCSDS Conjunction Data Message (CDM, CCSDS 508.0-B-1) KVN (Key-Value Notation) parsing
- JSON CDM format parsing
- Telemetry, covariance, relative geometry, miss distance, and Pc extraction
- Integration with KesslerWatch AI risk scoring and Go / No-Go decision recommendation engine
- Offline/sample CDMs for validation, demonstrations, and test suites
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

import decision
import ml

log = logging.getLogger("kesslerwatch.starlink")

BASE_DIR = Path(__file__).parent
CACHE_DIR = BASE_DIR / "cache" / "starlink_cdm"
SAMPLE_DIR = BASE_DIR / "cache" / "starlink_samples"

DEFAULT_STARLINK_URL = "https://space-safety.starlink.com/api/v1"
USER_AGENT = "KesslerWatch/0.2 (Starlink-Space-Safety-Integration)"

# Ensure directories exist
CACHE_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_DIR.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- Configuration


def _resolve_path(path_str: str | None) -> Path | None:
    if not path_str:
        return None
    p = Path(path_str.strip().strip('"').strip("'"))
    if p.is_absolute():
        return p if p.exists() else None
    # Check relative to backend/ then project root
    for candidate in [BASE_DIR / p, BASE_DIR.parent / p, Path.cwd() / p]:
        if candidate.exists():
            return candidate
    return None


def get_starlink_base_url() -> str:
    url = os.environ.get("STARLINK_SPACE_SAFETY_URL", "").strip()
    return url.rstrip("/") if url else DEFAULT_STARLINK_URL


def get_cert_path() -> Path | None:
    # 1. Explicit env var
    env_path = os.environ.get("STARLINK_CLIENT_CERT_PATH")
    resolved = _resolve_path(env_path)
    if resolved:
        return resolved
    # 2. Default filenames in backend/ or root
    for default_name in ["client.crt", "starlink.crt", "starlink_client.crt"]:
        resolved = _resolve_path(default_name)
        if resolved:
            return resolved
    return None


def get_key_path() -> Path | None:
    # 1. Explicit env var
    env_path = os.environ.get("STARLINK_CLIENT_KEY_PATH")
    resolved = _resolve_path(env_path)
    if resolved:
        return resolved
    # 2. Default filenames in backend/ or root
    for default_name in ["client.key", "starlink.key", "starlink_client.key"]:
        resolved = _resolve_path(default_name)
        if resolved:
            return resolved
    return None


def starlink_configured() -> bool:
    """Returns True if both client certificate and private key files exist."""
    return bool(get_cert_path() and get_key_path())


def get_config_status() -> dict[str, Any]:
    cert_p = get_cert_path()
    key_p = get_key_path()
    configured = bool(cert_p and key_p)
    return {
        "configured": configured,
        "base_url": get_starlink_base_url(),
        "cert_path": str(cert_p) if cert_p else None,
        "key_path": str(key_p) if key_p else None,
        "cert_found": cert_p is not None,
        "key_found": key_p is not None,
        "sample_cdms": [s["id"] for s in list_samples()],
        "documentation": "https://docs.space-safety.starlink.com",
        "onboarding_email": "space-safety-onboarding@spacex.com",
    }


# --------------------------------------------------------------------------- CCSDS CDM KVN Parser


_NUM_RE = re.compile(r"^[-+]?[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?$")


def _clean_val(raw_val: str) -> tuple[Any, str | None]:
    """Strip comments, brackets, units, and cast numeric values."""
    val = raw_val.strip()
    # Strip trailing comments if any
    if "//" in val:
        val = val.split("//", 1)[0].strip()
    if "#" in val:
        val = val.split("#", 1)[0].strip()

    # Extract unit if present, e.g. "412.8 [m]" -> ("412.8", "m")
    unit = None
    if "[" in val and val.endswith("]"):
        val_part, unit_part = val.rsplit("[", 1)
        val = val_part.strip()
        unit = unit_part.rstrip("]").strip()

    # Cast to float or int if numeric
    if _NUM_RE.match(val):
        try:
            return (float(val) if ("." in val or "e" in val.lower()) else int(val)), unit
        except ValueError:
            pass
    return val, unit


def parse_cdm_kvn(text: str) -> dict[str, Any]:
    """Parse standard CCSDS Conjunction Data Message (CDM 508.0-B-1) in KVN format."""
    lines = text.splitlines()
    header: dict[str, Any] = {}
    relative: dict[str, Any] = {}
    obj1: dict[str, Any] = {}
    obj2: dict[str, Any] = {}
    comments: list[str] = []

    current_section = "relative"  # "header", "relative", "obj1", "obj2"

    for line_num, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        if s.startswith("COMMENT"):
            comments.append(s[7:].strip())
            continue
        if s.startswith("//"):
            # Section marker comment
            lower_s = s.lower()
            if "object1" in lower_s or "object 1" in lower_s:
                current_section = "obj1"
            elif "object2" in lower_s or "object 2" in lower_s:
                current_section = "obj2"
            continue

        if "=" not in s:
            continue

        key, raw_val = s.split("=", 1)
        key = key.strip().upper()
        val, unit = _clean_val(raw_val)

        # Detect section switches
        if key == "OBJECT":
            val_str = str(val).upper()
            if "OBJECT1" in val_str or val_str == "1":
                current_section = "obj1"
            elif "OBJECT2" in val_str or val_str == "2":
                current_section = "obj2"
            continue

        target: dict[str, Any]
        if current_section == "obj1" or key.startswith("OBJECT1_"):
            target = obj1
            if key.startswith("OBJECT1_"):
                key = key[8:]
        elif current_section == "obj2" or key.startswith("OBJECT2_"):
            target = obj2
            if key.startswith("OBJECT2_"):
                key = key[8:]
        elif key in {"CCSDS_CDM_VERS", "CREATION_DATE", "ORIGINATOR", "MESSAGE_FOR", "MESSAGE_ID"}:
            target = header
        else:
            target = relative

        target[key] = {"value": val, "unit": unit} if unit else val

    # Helper to unpack key with optional unit
    def get_val(d: dict, k: str, default: Any = None) -> Any:
        v = d.get(k, default)
        return v["value"] if isinstance(v, dict) and "value" in v else v

    def get_unit(d: dict, k: str) -> str | None:
        v = d.get(k)
        return v["unit"] if isinstance(v, dict) else None

    # Process miss distance
    miss_val = get_val(relative, "MISS_DISTANCE")
    miss_unit = get_unit(relative, "MISS_DISTANCE")
    miss_km = 0.0
    miss_m = 0.0
    if miss_val is not None:
        try:
            m_f = float(miss_val)
            if miss_unit == "km":
                miss_km = m_f
                miss_m = m_f * 1000.0
            else:  # default or [m]
                miss_m = m_f
                miss_km = m_f / 1000.0
        except (ValueError, TypeError):
            pass

    # Process relative speed
    rel_speed_val = get_val(relative, "RELATIVE_SPEED")
    rel_speed_unit = get_unit(relative, "RELATIVE_SPEED")
    vrel_kms = 0.0
    vrel_ms = 0.0
    if rel_speed_val is not None:
        try:
            v_f = float(rel_speed_val)
            if rel_speed_unit == "km/s":
                vrel_kms = v_f
                vrel_ms = v_f * 1000.0
            else:  # default or [m/s]
                vrel_ms = v_f
                vrel_kms = v_f / 1000.0
        except (ValueError, TypeError):
            pass

    # Process collision probability
    pc_val = get_val(relative, "COLLISION_PROBABILITY", 0.0)
    try:
        pc_float = float(pc_val)
    except (ValueError, TypeError):
        pc_float = 0.0

    # Process TCA
    tca_str = str(get_val(relative, "TCA", ""))

    # Covariance extraction for objects (CR_R, CT_T, CN_N are diagonal position variances in RTN)
    def parse_object_details(raw_obj: dict, default_name: str) -> dict[str, Any]:
        designator = get_val(raw_obj, "OBJECT_DESIGNATOR", "")
        norad_id = None
        try:
            norad_id = int(designator)
        except (ValueError, TypeError):
            pass

        # Diagonal variances (default m^2 in CCSDS)
        cr_r = get_val(raw_obj, "CR_R")
        ct_t = get_val(raw_obj, "CT_T")
        cn_n = get_val(raw_obj, "CN_N")

        def var_to_sigma_km(v: Any, unit_hint: str | None) -> float:
            if v is None:
                return 0.0
            try:
                vf = float(v)
                if vf <= 0:
                    return 0.0
                sigma = math.sqrt(vf)
                if unit_hint and "km" in unit_hint:
                    return sigma
                return sigma / 1000.0  # from meters to km
            except (ValueError, TypeError):
                return 0.0

        sr = var_to_sigma_km(cr_r, get_unit(raw_obj, "CR_R"))
        st = var_to_sigma_km(ct_t, get_unit(raw_obj, "CT_T"))
        sn = var_to_sigma_km(cn_n, get_unit(raw_obj, "CN_N"))
        sigma_tot = math.hypot(sr, st, sn) if (sr or st or sn) else 0.5  # default 0.5 km if not given

        obj_type_raw = str(get_val(raw_obj, "OBJECT_TYPE", "UNKNOWN")).upper()
        if "PAYLOAD" in obj_type_raw:
            norm_type = "PAYLOAD"
        elif "DEB" in obj_type_raw:
            norm_type = "DEBRIS"
        elif "ROCKET" in obj_type_raw or "R/B" in obj_type_raw:
            norm_type = "ROCKET BODY"
        else:
            norm_type = "UNKNOWN"

        return {
            "name": str(get_val(raw_obj, "OBJECT_NAME", default_name)),
            "norad": norad_id,
            "object_type": norm_type,
            "int_designator": str(get_val(raw_obj, "INTERNATIONAL_DESIGNATOR", "")),
            "operator": str(get_val(raw_obj, "OPERATOR_ORGANIZATION", get_val(raw_obj, "OPERATOR_CONTACT_POSITION", "Unknown"))),
            "operator_email": str(get_val(raw_obj, "OPERATOR_EMAIL", "")),
            "maneuverable": str(get_val(raw_obj, "MANEUVERABLE", "UNKNOWN")).upper(),
            "ref_frame": str(get_val(raw_obj, "REF_FRAME", "EME2000")),
            "ephemeris_name": str(get_val(raw_obj, "EPHEMERIS_NAME", "")),
            "position_km": {
                "x": float(get_val(raw_obj, "X", 0.0)),
                "y": float(get_val(raw_obj, "Y", 0.0)),
                "z": float(get_val(raw_obj, "Z", 0.0)),
            },
            "velocity_kms": {
                "x": float(get_val(raw_obj, "X_DOT", 0.0)),
                "y": float(get_val(raw_obj, "Y_DOT", 0.0)),
                "z": float(get_val(raw_obj, "Z_DOT", 0.0)),
            },
            "sigma_rtn_km": {
                "radial": round(sr, 4),
                "in_track": round(st, 4),
                "cross_track": round(sn, 4),
            },
            "sigma_km": round(sigma_tot, 4),
        }

    parsed_obj1 = parse_object_details(obj1, "OBJECT 1 (STARLINK)")
    parsed_obj2 = parse_object_details(obj2, "OBJECT 2")

    # Combined sigma
    comb_sigma = math.hypot(parsed_obj1["sigma_km"], parsed_obj2["sigma_km"])

    # Relative RTN geometry
    def rel_coord(k: str) -> float:
        v = get_val(relative, k)
        u = get_unit(relative, k)
        if v is None:
            return 0.0
        try:
            vf = float(v)
            return vf if (u == "km") else vf / 1000.0
        except (ValueError, TypeError):
            return 0.0

    r_r = rel_coord("RELATIVE_POSITION_R")
    r_t = rel_coord("RELATIVE_POSITION_T")
    r_n = rel_coord("RELATIVE_POSITION_N")

    message_id = str(get_val(header, "MESSAGE_ID", ""))
    originator = str(get_val(header, "ORIGINATOR", "SPACEX_STARLINK"))
    creation_date = str(get_val(header, "CREATION_DATE", ""))
    pc_method = str(get_val(relative, "COLLISION_PROBABILITY_METHOD", "FOSTER-1992"))

    return {
        "cdm_id": message_id,
        "format": "KVN",
        "originator": originator,
        "creation_date": creation_date,
        "tca_utc": tca_str,
        "miss_distance_m": round(miss_m, 2),
        "miss_distance_km": round(miss_km, 4),
        "relative_speed_ms": round(vrel_ms, 2),
        "relative_speed_kms": round(vrel_kms, 4),
        "collision_probability": pc_float,
        "collision_probability_method": pc_method,
        "relative_position_rtn_km": {
            "radial": round(r_r, 4),
            "in_track": round(r_t, 4),
            "cross_track": round(r_n, 4),
        },
        "combined_sigma_km": round(comb_sigma, 4),
        "object1": parsed_obj1,
        "object2": parsed_obj2,
        "comments": comments,
        "raw_text": text,
    }


def parse_cdm_json(data: dict[str, Any], raw_text: str = "") -> dict[str, Any]:
    """Parse JSON format CDM from Starlink Space Safety or CCSDS JSON."""
    cdm_id = str(data.get("id") or data.get("cdm_id") or data.get("message_id") or "")
    originator = str(data.get("originator") or "SPACEX_STARLINK")
    creation_date = str(data.get("creation_date") or data.get("created_at") or "")
    tca_utc = str(data.get("tca") or data.get("tca_utc") or "")

    miss_m = float(data.get("miss_distance_m") or (float(data.get("miss_distance_km", 0.0)) * 1000.0) or data.get("miss_distance", 0.0))
    miss_km = miss_m / 1000.0 if miss_m > 0 else float(data.get("miss_distance_km", 0.0))

    vrel_kms = float(data.get("relative_speed_kms") or (float(data.get("relative_speed_ms", 0.0)) / 1000.0) or data.get("relative_speed", 0.0))
    vrel_ms = vrel_kms * 1000.0

    pc = float(data.get("collision_probability") or data.get("pc") or 0.0)
    pc_method = str(data.get("collision_probability_method") or "FOSTER-1992")

    raw_obj1 = data.get("object1") or data.get("object_1") or {}
    raw_obj2 = data.get("object2") or data.get("object_2") or {}

    def parse_json_obj(o: dict, default_name: str) -> dict[str, Any]:
        norad = o.get("norad") or o.get("norad_cat_id") or o.get("object_designator")
        try:
            norad = int(norad) if norad is not None else None
        except (ValueError, TypeError):
            norad = None

        return {
            "name": str(o.get("name") or o.get("object_name") or default_name),
            "norad": norad,
            "object_type": str(o.get("object_type") or "PAYLOAD").upper(),
            "int_designator": str(o.get("int_designator") or o.get("international_designator") or ""),
            "operator": str(o.get("operator") or o.get("operator_organization") or "SpaceX"),
            "operator_email": str(o.get("operator_email") or ""),
            "maneuverable": str(o.get("maneuverable") or "YES").upper(),
            "ref_frame": str(o.get("ref_frame") or "EME2000"),
            "ephemeris_name": str(o.get("ephemeris_name") or ""),
            "position_km": o.get("position_km") or {"x": 0.0, "y": 0.0, "z": 0.0},
            "velocity_kms": o.get("velocity_kms") or {"x": 0.0, "y": 0.0, "z": 0.0},
            "sigma_rtn_km": o.get("sigma_rtn_km") or {"radial": 0.1, "in_track": 0.2, "cross_track": 0.1},
            "sigma_km": float(o.get("sigma_km") or 0.25),
        }

    p_obj1 = parse_json_obj(raw_obj1, "STARLINK")
    p_obj2 = parse_json_obj(raw_obj2, "SECONDARY")
    comb_sigma = math.hypot(p_obj1["sigma_km"], p_obj2["sigma_km"])

    return {
        "cdm_id": cdm_id,
        "format": "JSON",
        "originator": originator,
        "creation_date": creation_date,
        "tca_utc": tca_utc,
        "miss_distance_m": round(miss_m, 2),
        "miss_distance_km": round(miss_km, 4),
        "relative_speed_ms": round(vrel_ms, 2),
        "relative_speed_kms": round(vrel_kms, 4),
        "collision_probability": pc,
        "collision_probability_method": pc_method,
        "relative_position_rtn_km": data.get("relative_position_rtn_km", {"radial": 0.0, "in_track": 0.0, "cross_track": 0.0}),
        "combined_sigma_km": round(comb_sigma, 4),
        "object1": p_obj1,
        "object2": p_obj2,
        "comments": data.get("comments", []),
        "raw_text": raw_text or json.dumps(data, indent=2),
    }


def parse_cdm(raw_content: str) -> dict[str, Any]:
    """Auto-detect format (KVN or JSON) and return parsed CDM structure."""
    stripped = raw_content.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
            return parse_cdm_json(data, raw_text=raw_content)
        except json.JSONDecodeError:
            pass
    return parse_cdm_kvn(raw_content)


# --------------------------------------------------------------------------- Risk & Decision Evaluation


def evaluate_starlink_cdm(parsed_cdm: dict[str, Any], catalog_lookup: Any = None) -> dict[str, Any]:
    """Map parsed CDM into KesslerWatch conjunction model and run AI scoring & Go/No-Go decision rules."""
    obj1 = parsed_cdm["object1"]
    obj2 = parsed_cdm["object2"]

    primary_norad = obj1.get("norad") or 54210  # default Starlink
    secondary_norad = obj2.get("norad") or 0

    tca_str = parsed_cdm["tca_utc"]
    now_utc = datetime.now(timezone.utc)

    # Calculate hours to TCA
    hours_to_tca = None
    try:
        tca_dt = datetime.fromisoformat(tca_str.replace("Z", "+00:00"))
        hours_to_tca = round((tca_dt - now_utc).total_seconds() / 3600.0, 1)
    except Exception:
        pass

    miss_km = parsed_cdm["miss_distance_km"]
    vrel_kms = parsed_cdm["relative_speed_kms"]
    sigma_km = parsed_cdm["combined_sigma_km"]
    pc = parsed_cdm["collision_probability"]

    rel_rtn = parsed_cdm.get("relative_position_rtn_km", {})

    # Construct standard KesslerWatch conjunction object
    conj_item = {
        "norad": secondary_norad,
        "name": obj2["name"],
        "object_type": obj2["object_type"],
        "tca_utc": tca_str,
        "miss_km": miss_km,
        "radial_km": rel_rtn.get("radial", 0.0),
        "in_track_km": rel_rtn.get("in_track", 0.0),
        "cross_track_km": rel_rtn.get("cross_track", 0.0),
        "vrel_kms": vrel_kms,
        "sigma_km": sigma_km,
        "primary_tle_age_h": 2.0,  # Starlink ephemeris is fresh (< 2h)
        "secondary_tle_age_h": 12.0,
        "pc": pc,
        "alert": pc >= 1e-4,
        "level": "alert" if pc >= 1e-4 else ("watch" if pc >= 1e-6 else "low"),
        "primary_norad": primary_norad,
        "primary_name": obj1["name"],
        "primary_object_type": obj1["object_type"],
    }

    # Run AI risk scoring (ESA Kelvins model)
    try:
        score_base = now_utc if hours_to_tca is not None else None
        ml.score_conjunctions([conj_item], score_base)
    except Exception as e:
        log.warning("AI scoring for Starlink CDM failed: %s", e)

    # Run Go / No-Go decision recommendation
    try:
        periods = {primary_norad: 95.0, secondary_norad: 95.0}  # ~LEO orbital period (min)
        decision.annotate([conj_item], now_utc, periods)
    except Exception as e:
        log.warning("Decision annotate for Starlink CDM failed: %s", e)

    return {
        "conjunction": conj_item,
        "decision": conj_item.get("decision"),
        "ai_risk": {
            "ai_p_high": conj_item.get("ai_p_high"),
            "ai_log10_risk": conj_item.get("ai_log10_risk"),
            "ai_in_domain": conj_item.get("ai_in_domain"),
            "ai_threshold": conj_item.get("ai_threshold"),
            "ai_contributions": conj_item.get("ai_contributions"),
        },
        "hours_to_tca": hours_to_tca,
        "maneuver_possible": obj1.get("maneuverable") == "YES" or obj2.get("maneuverable") == "YES",
    }


# --------------------------------------------------------------------------- Sample Starlink CDMs


SAMPLE_CDMS: dict[str, dict[str, Any]] = {
    "starlink-4892-cosmos-deb": {
        "id": "starlink-4892-cosmos-deb",
        "title": "STARLINK-4892 vs COSMOS 1408 DEB (Critical / Alert)",
        "summary": "High risk conjunction with high-velocity ASAT debris. Pc = 3.85e-4 (Alert, Confirmed GO for maneuver).",
        "filename": "starlink-4892-cosmos-deb.kvn",
        "kvn": """CCSDS_CDM_VERS = 1.0
COMMENT SpaceX Starlink Space Safety Platform Conjunction Data Message
CREATION_DATE = 2026-10-10T18:45:00.000Z
ORIGINATOR = SPACEX_STARLINK
MESSAGE_FOR = OPERATOR
MESSAGE_ID = CDM-20261010-SL4892-001

TCA = 2026-10-12T14:32:18.520Z
MISS_DISTANCE = 312.4 [m]
RELATIVE_SPEED = 14810.5 [m/s]
RELATIVE_POSITION_R = -95.2 [m]
RELATIVE_POSITION_T = 282.1 [m]
RELATIVE_POSITION_N = 81.4 [m]
RELATIVE_VELOCITY_R = -5.4 [m/s]
RELATIVE_VELOCITY_T = -14802.1 [m/s]
RELATIVE_VELOCITY_N = 412.3 [m/s]
START_SCREEN_PERIOD = 2026-10-10T00:00:00.000Z
STOP_SCREEN_PERIOD = 2026-10-17T00:00:00.000Z
SCREEN_VOLUME_FRAME = RTN
SCREEN_VOLUME_SHAPE = BOX
SCREEN_VOLUME_X = 20.0 [km]
SCREEN_VOLUME_Y = 50.0 [km]
SCREEN_VOLUME_Z = 20.0 [km]
COLLISION_PROBABILITY = 3.85e-04
COLLISION_PROBABILITY_METHOD = FOSTER-1992

// OBJECT 1 (Starlink Satellite)
OBJECT = OBJECT1
OBJECT_DESIGNATOR = 54210
CATALOG_NAME = SATCAT
OBJECT_NAME = STARLINK-4892
INTERNATIONAL_DESIGNATOR = 2022-140A
OBJECT_TYPE = PAYLOAD
OPERATOR_CONTACT_POSITION = SPACEX_SPACE_SAFETY
OPERATOR_ORGANIZATION = SPACEX
OPERATOR_EMAIL = space-safety@spacex.com
EPHEMERIS_NAME = STARLINK_PREDICTED_EPHEMERIS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = YES
REF_FRAME = EME2000
X = 6871.240 [km]
Y = -342.110 [km]
Z = 1205.430 [km]
X_DOT = 0.380 [km/s]
Y_DOT = 7.120 [km/s]
Z_DOT = 2.450 [km/s]
CR_R = 1.450e-02 [m**2]
CT_R = 3.200e-03 [m**2]
CT_T = 2.890e-01 [m**2]
CN_R = -1.100e-04 [m**2]
CN_T = 8.400e-03 [m**2]
CN_N = 1.120e-02 [m**2]

// OBJECT 2 (Cosmos 1408 ASAT Debris)
OBJECT = OBJECT2
OBJECT_DESIGNATOR = 49830
CATALOG_NAME = SATCAT
OBJECT_NAME = COSMOS 1408 DEB
INTERNATIONAL_DESIGNATOR = 1982-092BD
OBJECT_TYPE = DEBRIS
OPERATOR_CONTACT_POSITION = UNKNOWN
OPERATOR_ORGANIZATION = UNKNOWN
EPHEMERIS_NAME = SPACE_TRACK_SPECIAL_PERTURBATIONS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = NO
REF_FRAME = EME2000
X = 6871.310 [km]
Y = -341.830 [km]
Z = 1205.500 [km]
X_DOT = -1.420 [km/s]
Y_DOT = -7.210 [km/s]
Z_DOT = -1.890 [km/s]
CR_R = 4.820e-01 [m**2]
CT_R = 1.120e-02 [m**2]
CT_T = 9.450e+00 [m**2]
CN_R = -2.300e-03 [m**2]
CN_T = 1.540e-01 [m**2]
CN_N = 3.890e-01 [m**2]
""",
    },
    "starlink-5104-oneweb": {
        "id": "starlink-5104-oneweb",
        "title": "STARLINK-5104 vs ONEWEB-0342 (Coordination / Watch)",
        "summary": "Commercial payload encounter. Miss distance 1.42 km, Pc = 4.2e-6 (Watch level, bilateral coordination).",
        "filename": "starlink-5104-oneweb.kvn",
        "kvn": """CCSDS_CDM_VERS = 1.0
COMMENT SpaceX Starlink Space Safety Platform Conjunction Data Message
CREATION_DATE = 2026-10-10T12:00:00.000Z
ORIGINATOR = SPACEX_STARLINK
MESSAGE_FOR = OPERATOR
MESSAGE_ID = CDM-20261010-SL5104-OW0342

TCA = 2026-10-13T09:18:42.100Z
MISS_DISTANCE = 1420.0 [m]
RELATIVE_SPEED = 10185.0 [m/s]
RELATIVE_POSITION_R = 210.0 [m]
RELATIVE_POSITION_T = 1280.0 [m]
RELATIVE_POSITION_N = 560.0 [m]
RELATIVE_VELOCITY_R = 12.0 [m/s]
RELATIVE_VELOCITY_T = -10150.0 [m/s]
RELATIVE_VELOCITY_N = 820.0 [m/s]
START_SCREEN_PERIOD = 2026-10-10T00:00:00.000Z
STOP_SCREEN_PERIOD = 2026-10-17T00:00:00.000Z
SCREEN_VOLUME_FRAME = RTN
SCREEN_VOLUME_SHAPE = BOX
SCREEN_VOLUME_X = 20.0 [km]
SCREEN_VOLUME_Y = 50.0 [km]
SCREEN_VOLUME_Z = 20.0 [km]
COLLISION_PROBABILITY = 4.20e-06
COLLISION_PROBABILITY_METHOD = FOSTER-1992

// OBJECT 1 (Starlink Satellite)
OBJECT = OBJECT1
OBJECT_DESIGNATOR = 55320
CATALOG_NAME = SATCAT
OBJECT_NAME = STARLINK-5104
INTERNATIONAL_DESIGNATOR = 2023-010A
OBJECT_TYPE = PAYLOAD
OPERATOR_CONTACT_POSITION = SPACEX_SPACE_SAFETY
OPERATOR_ORGANIZATION = SPACEX
OPERATOR_EMAIL = space-safety@spacex.com
EPHEMERIS_NAME = STARLINK_PREDICTED_EPHEMERIS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = YES
REF_FRAME = EME2000
X = 6920.150 [km]
Y = 410.200 [km]
Z = -980.300 [km]
X_DOT = 0.520 [km/s]
Y_DOT = 6.980 [km/s]
Z_DOT = 2.850 [km/s]
CR_R = 2.100e-02 [m**2]
CT_R = 4.500e-03 [m**2]
CT_T = 3.100e-01 [m**2]
CN_R = -2.000e-04 [m**2]
CN_T = 9.100e-03 [m**2]
CN_N = 1.800e-02 [m**2]

// OBJECT 2 (OneWeb Satellite)
OBJECT = OBJECT2
OBJECT_DESIGNATOR = 48012
CATALOG_NAME = SATCAT
OBJECT_NAME = ONEWEB-0342
INTERNATIONAL_DESIGNATOR = 2021-025E
OBJECT_TYPE = PAYLOAD
OPERATOR_CONTACT_POSITION = ONEWEB_FLIGHT_DYNAMICS
OPERATOR_ORGANIZATION = EUTELSAT_ONEWEB
OPERATOR_EMAIL = operations@oneweb.net
EPHEMERIS_NAME = ONEWEB_OWNER_OPERATOR_EPHEMERIS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = YES
REF_FRAME = EME2000
X = 6920.800 [km]
Y = 411.100 [km]
Z = -979.800 [km]
X_DOT = -2.100 [km/s]
Y_DOT = -6.800 [km/s]
Z_DOT = -2.100 [km/s]
CR_R = 3.500e-02 [m**2]
CT_R = 8.100e-03 [m**2]
CT_T = 5.400e-01 [m**2]
CN_R = -3.200e-04 [m**2]
CN_T = 1.200e-02 [m**2]
CN_N = 2.900e-02 [m**2]
""",
    },
    "starlink-3201-cz4c-deb": {
        "id": "starlink-3201-cz4c-deb",
        "title": "STARLINK-3201 vs CZ-4C R/B DEB (Monitor / Safe)",
        "summary": "Rocket body debris pass. Miss distance 4.85 km, Pc = 8.5e-8 (Monitor, No maneuver needed).",
        "filename": "starlink-3201-cz4c-deb.kvn",
        "kvn": """CCSDS_CDM_VERS = 1.0
COMMENT SpaceX Starlink Space Safety Platform Conjunction Data Message
CREATION_DATE = 2026-10-10T08:15:00.000Z
ORIGINATOR = SPACEX_STARLINK
MESSAGE_FOR = OPERATOR
MESSAGE_ID = CDM-20261010-SL3201-CZ4C

TCA = 2026-10-14T22:05:11.800Z
MISS_DISTANCE = 4850.0 [m]
RELATIVE_SPEED = 13950.0 [m/s]
RELATIVE_POSITION_R = -850.0 [m]
RELATIVE_POSITION_T = 4600.0 [m]
RELATIVE_POSITION_N = 1250.0 [m]
RELATIVE_VELOCITY_R = -35.0 [m/s]
RELATIVE_VELOCITY_T = -13900.0 [m/s]
RELATIVE_VELOCITY_N = 1120.0 [m/s]
START_SCREEN_PERIOD = 2026-10-10T00:00:00.000Z
STOP_SCREEN_PERIOD = 2026-10-17T00:00:00.000Z
SCREEN_VOLUME_FRAME = RTN
SCREEN_VOLUME_SHAPE = BOX
SCREEN_VOLUME_X = 20.0 [km]
SCREEN_VOLUME_Y = 50.0 [km]
SCREEN_VOLUME_Z = 20.0 [km]
COLLISION_PROBABILITY = 8.50e-08
COLLISION_PROBABILITY_METHOD = FOSTER-1992

// OBJECT 1 (Starlink Satellite)
OBJECT = OBJECT1
OBJECT_DESIGNATOR = 51230
CATALOG_NAME = SATCAT
OBJECT_NAME = STARLINK-3201
INTERNATIONAL_DESIGNATOR = 2022-005B
OBJECT_TYPE = PAYLOAD
OPERATOR_CONTACT_POSITION = SPACEX_SPACE_SAFETY
OPERATOR_ORGANIZATION = SPACEX
OPERATOR_EMAIL = space-safety@spacex.com
EPHEMERIS_NAME = STARLINK_PREDICTED_EPHEMERIS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = YES
REF_FRAME = EME2000
X = 6885.500 [km]
Y = -210.300 [km]
Z = 1150.200 [km]
X_DOT = 0.410 [km/s]
Y_DOT = 7.150 [km/s]
Z_DOT = 2.410 [km/s]
CR_R = 1.800e-02 [m**2]
CT_R = 3.900e-03 [m**2]
CT_T = 3.000e-01 [m**2]
CN_R = -1.500e-04 [m**2]
CN_T = 8.800e-03 [m**2]
CN_N = 1.400e-02 [m**2]

// OBJECT 2 (Chang Zheng 4C Debris)
OBJECT = OBJECT2
OBJECT_DESIGNATOR = 43810
CATALOG_NAME = SATCAT
OBJECT_NAME = CZ-4C R/B DEB
INTERNATIONAL_DESIGNATOR = 2018-045D
OBJECT_TYPE = DEBRIS
OPERATOR_CONTACT_POSITION = UNKNOWN
OPERATOR_ORGANIZATION = UNKNOWN
EPHEMERIS_NAME = SPACE_TRACK_SPECIAL_PERTURBATIONS
COVARIANCE_METHOD = CALCULATED
MANEUVERABLE = NO
REF_FRAME = EME2000
X = 6886.100 [km]
Y = -209.500 [km]
Z = 1151.100 [km]
X_DOT = -1.250 [km/s]
Y_DOT = -7.100 [km/s]
Z_DOT = -2.100 [km/s]
CR_R = 6.200e-01 [m**2]
CT_R = 1.800e-02 [m**2]
CT_T = 1.150e+01 [m**2]
CN_R = -3.500e-03 [m**2]
CN_T = 2.100e-01 [m**2]
CN_N = 4.500e-01 [m**2]
""",
    },
}


def ensure_samples_written() -> None:
    for s_id, s_data in SAMPLE_CDMS.items():
        p = SAMPLE_DIR / s_data["filename"]
        if not p.exists():
            p.write_text(s_data["kvn"], encoding="utf-8")


ensure_samples_written()


def list_samples() -> list[dict[str, Any]]:
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "summary": s["summary"],
            "filename": s["filename"],
        }
        for s in SAMPLE_CDMS.values()
    ]


def get_sample_cdm(sample_id: str) -> dict[str, Any] | None:
    # Try exact match or match by removing prefix/suffix
    s_entry = SAMPLE_CDMS.get(sample_id)
    if not s_entry:
        for k, v in SAMPLE_CDMS.items():
            if sample_id in k or k in sample_id:
                s_entry = v
                break
    if not s_entry:
        return None
    return parse_cdm_kvn(s_entry["kvn"])


# --------------------------------------------------------------------------- mTLS Fetcher


class StarlinkApiError(Exception):
    def __init__(self, status_code: int, message: str, details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.details = details


def fetch_starlink_cdm_raw(
    cdm_id: str,
    accept: str = "text/plain",
    force_refresh: bool = False,
) -> tuple[str, str, str]:
    """Fetch raw CDM text.

    Returns (raw_content, source, content_type) where source is 'live', 'cache', or 'sample'.
    """
    clean_id = cdm_id.strip()

    # 1. Check local file cache unless force refresh
    ext = "json" if "json" in accept.lower() else "txt"
    cache_file = CACHE_DIR / f"{clean_id}.{ext}"
    if not force_refresh and cache_file.exists():
        return cache_file.read_text(encoding="utf-8"), "cache", accept

    # 2. Check if mTLS is configured
    cert_p = get_cert_path()
    key_p = get_key_path()

    if not (cert_p and key_p):
        # Fall back to sample if requested ID matches a known sample
        sample = get_sample_cdm(clean_id)
        if sample:
            return sample["raw_text"], "sample", "text/plain"
        raise StarlinkApiError(
            503,
            "Starlink Space Safety mTLS credentials (client.crt / client.key) are not configured. "
            "Please configure STARLINK_CLIENT_CERT_PATH and STARLINK_CLIENT_KEY_PATH in backend/.env, "
            "or test using one of the built-in sample CDMs: " + ", ".join(SAMPLE_CDMS.keys()),
        )

    # 3. Perform live mTLS request
    base_url = get_starlink_base_url()
    url = f"{base_url}/cdm/{clean_id}"
    headers = {
        "Accept": accept,
        "User-Agent": USER_AGENT,
    }

    try:
        # httpx client with mTLS client certificate and key
        with httpx.Client(cert=(str(cert_p), str(key_p)), follow_redirects=True, timeout=20.0) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code == 404:
                raise StarlinkApiError(404, f"Starlink CDM ID '{clean_id}' not found on upstream platform.")
            if resp.status_code == 401 or resp.status_code == 403:
                raise StarlinkApiError(
                    resp.status_code,
                    f"mTLS authentication denied by Starlink platform (HTTP {resp.status_code}). "
                    "Ensure client.crt and client.key are signed by SpaceX onboarding.",
                )
            resp.raise_for_status()
            text = resp.text
            # Cache response
            try:
                cache_file.write_text(text, encoding="utf-8")
            except Exception as e:
                log.warning("Failed to cache Starlink CDM %s: %s", clean_id, e)
            return text, "live", resp.headers.get("content-type", accept)
    except httpx.HTTPStatusError as e:
        raise StarlinkApiError(e.response.status_code, f"Starlink API error: {e.response.text}") from e
    except httpx.RequestError as e:
        raise StarlinkApiError(502, f"Failed to connect to Starlink Space Safety API: {e}") from e


def get_full_starlink_cdm(
    cdm_id: str,
    accept: str = "text/plain",
    force_refresh: bool = False,
    catalog_lookup: Any = None,
) -> dict[str, Any]:
    """Fetch raw CDM, parse into structured format, and evaluate risk + Go/No-Go decision."""
    raw_text, source, content_type = fetch_starlink_cdm_raw(cdm_id, accept=accept, force_refresh=force_refresh)
    parsed = parse_cdm(raw_text)
    eval_result = evaluate_starlink_cdm(parsed, catalog_lookup=catalog_lookup)

    return {
        "cdm_id": cdm_id,
        "source": source,
        "content_type": content_type,
        "parsed": parsed,
        "evaluation": eval_result,
        "raw_text": raw_text,
    }


def test_starlink_connection() -> dict[str, Any]:
    """Test mTLS connection and TLS handshake with space-safety.starlink.com."""
    cert_p = get_cert_path()
    key_p = get_key_path()
    base_url = get_starlink_base_url()

    if not (cert_p and key_p):
        return {
            "connected": False,
            "status_code": None,
            "message": "Client certificate (client.crt) or private key (client.key) missing.",
            "cert_found": cert_p is not None,
            "key_found": key_p is not None,
            "target_url": base_url,
        }

    t0 = datetime.now()
    try:
        # Check endpoint (e.g. GET /operator or /status or test ping)
        test_url = f"{base_url}/operator"
        with httpx.Client(cert=(str(cert_p), str(key_p)), follow_redirects=True, timeout=10.0) as client:
            resp = client.get(test_url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
            latency_ms = round((datetime.now() - t0).total_seconds() * 1000.0, 1)
            return {
                "connected": resp.is_success,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "message": "Handshake successful." if resp.is_success else f"HTTP {resp.status_code}: {resp.text[:200]}",
                "cert_path": str(cert_p),
                "key_path": str(key_p),
                "target_url": test_url,
            }
    except Exception as e:
        latency_ms = round((datetime.now() - t0).total_seconds() * 1000.0, 1)
        return {
            "connected": False,
            "status_code": None,
            "latency_ms": latency_ms,
            "message": f"Connection failed: {e}",
            "cert_path": str(cert_p),
            "key_path": str(key_p),
            "target_url": base_url,
        }
