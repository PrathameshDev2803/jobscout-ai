"""Supabase REST, Auth (Google OAuth PKCE), Storage, and Session store.

Uses standard HTTPS calls via `requests` so no heavy SDK dependency is required.
Supports modern Supabase publishable/secret keys (`sb_publishable_*`, `sb_secret_*`)
as well as legacy JWT keys (`anon`, `service_role`).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

RESUMES_BUCKET = "resumes"
_BUCKET_READY = False


def _env_value(*names: str) -> str:
    """Read the first non-empty env var from candidate names."""
    for name in names:
        val = (os.getenv(name) or "").strip()
        if val:
            return val
    return ""


def get_supabase_config() -> dict[str, str]:
    """Return normalized Supabase URL and keys from the environment."""
    return {
        "url": _env_value("SUPABASE_URL").rstrip("/"),
        "publishable_key": _env_value("SUPABASE_PUBLISHABLE_KEY", "SUPABASE_ANON_KEY"),
        "secret_key": _env_value("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY"),
    }


def is_supabase_configured() -> bool:
    """True when Supabase URL and at least a server secret key are configured."""
    cfg = get_supabase_config()
    return bool(cfg["url"] and cfg["secret_key"])


def _api_headers(key: str, extra: Optional[dict[str, str]] = None, json_ct: bool = True) -> dict[str, str]:
    """Build headers compatible with both `sb_*` keys and legacy JWT keys."""
    headers = {"apikey": key}
    if json_ct:
        headers["Content-Type"] = "application/json"
    # Supabase `sb_publishable_*` / `sb_secret_*` keys are non-JWT API keys and
    # must be passed in `apikey` only (never `Authorization: Bearer sb_*`).
    if key and not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    if extra:
        headers.update(extra)
    return headers


def _json_safe(value: Any) -> Any:
    """Convert arbitrary Python values into JSON-serializable structures."""
    return json.loads(json.dumps(value, default=str))


def _rest_request(
    method: str,
    path: str,
    *,
    params: Optional[dict[str, str]] = None,
    json_body: Any = None,
    extra_headers: Optional[dict[str, str]] = None,
    use_secret: bool = True,
    timeout: int = 12,
) -> requests.Response:
    """Execute an HTTP call against Supabase REST/Auth/Storage."""
    cfg = get_supabase_config()
    if not cfg["url"]:
        raise RuntimeError("SUPABASE_URL is not configured.")
    key = cfg["secret_key"] if use_secret else (cfg["publishable_key"] or cfg["secret_key"])
    if not key:
        raise RuntimeError("Supabase API key is not configured.")
    headers = _api_headers(key, extra=extra_headers, json_ct=(json_body is not None))
    return requests.request(
        method,
        f"{cfg['url']}{path}",
        params=params,
        json=_json_safe(json_body) if json_body is not None else None,
        headers=headers,
        timeout=timeout,
    )


def _extract_error_message(resp: requests.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            return str(data.get("error_description") or data.get("msg") or data.get("message") or data.get("error") or resp.text)
    except Exception:
        pass
    return (getattr(resp, "text", "") or f"HTTP {resp.status_code}")[:300]


# ---------------------------------------------------------------------------
# Google OAuth 2.0 (PKCE) via Supabase Auth
# ---------------------------------------------------------------------------

def build_google_oauth_url(redirect_to: str) -> tuple[str, str]:
    """Generate a Supabase Google OAuth PKCE authorize URL and code_verifier."""
    cfg = get_supabase_config()
    if not cfg["url"]:
        raise RuntimeError("SUPABASE_URL is not configured.")
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    query = urllib.parse.urlencode({
        "provider": "google",
        "redirect_to": redirect_to,
        "code_challenge": code_challenge,
        "code_challenge_method": "s256",
    })
    return f"{cfg['url']}/auth/v1/authorize?{query}", code_verifier


def exchange_oauth_code(auth_code: str, code_verifier: str) -> tuple[Optional[dict[str, str]], str]:
    """Exchange a Supabase PKCE authorization code for verified user identity."""
    if not auth_code or not code_verifier:
        return None, "Missing Google sign-in verification code. Please try again."
    try:
        resp = _rest_request(
            "POST",
            "/auth/v1/token",
            params={"grant_type": "pkce"},
            json_body={"auth_code": auth_code.strip(), "code_verifier": code_verifier.strip()},
            use_secret=False,
        )
        if not resp.ok:
            return None, _extract_error_message(resp)
        payload = resp.json() if resp.text else {}
        user = payload.get("user") or {}
        uid = str(user.get("id") or "").strip()
        email = str(user.get("email") or "").strip().lower()
        meta = user.get("user_metadata") or {}
        name = str(meta.get("full_name") or meta.get("name") or "").strip()
        if not uid or not email:
            return None, "Google sign-in did not return a verified email address."
        return {
            "user_id": uid,
            "email": email,
            "name": name,
            "access_token": str(payload.get("access_token") or ""),
        }, ""
    except Exception as exc:
        return None, str(exc)


# ---------------------------------------------------------------------------
# 30-Day Persistent Sessions (`public.user_sessions`)
# ---------------------------------------------------------------------------

def _parse_iso_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def create_supabase_session(user_id: str, email: str, duration_days: int = 30) -> tuple[Optional[str], Optional[str]]:
    """Create a persistent session row in Supabase valid for `duration_days`."""
    if not user_id or not is_supabase_configured():
        return None, None
    days = max(1, int(duration_days or 30))
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=days)).isoformat()
    sid = secrets.token_urlsafe(32)
    try:
        resp = _rest_request(
            "POST",
            "/rest/v1/user_sessions",
            json_body={
                "sid": sid,
                "user_id": user_id,
                "email": (email or "").strip().lower(),
                "duration_days": days,
                "created_at": now.isoformat(),
                "expires_at": expires_at,
            },
            extra_headers={"Prefer": "return=minimal"},
        )
        if not resp.ok:
            return None, None
        # Best-effort pruning of expired sessions for this user.
        try:
            _rest_request(
                "DELETE",
                "/rest/v1/user_sessions",
                params={"user_id": f"eq.{user_id}", "expires_at": f"lt.{now.isoformat()}"},
            )
        except Exception:
            pass
        return sid, expires_at
    except Exception:
        return None, None


def get_supabase_session(sid: str) -> Optional[dict[str, str]]:
    """Return active session info when `sid` exists and has not expired."""
    if not sid or not isinstance(sid, str) or not is_supabase_configured():
        return None
    clean_sid = sid.strip()
    if not clean_sid:
        return None
    try:
        resp = _rest_request(
            "GET",
            "/rest/v1/user_sessions",
            params={
                "sid": f"eq.{clean_sid}",
                "select": "sid,user_id,email,duration_days,expires_at",
                "limit": "1",
            },
        )
        if not resp.ok:
            return None
        rows = resp.json() or []
        if not rows:
            return None
        row = rows[0]
        if datetime.now(timezone.utc) > _parse_iso_dt(row["expires_at"]):
            delete_supabase_session(clean_sid)
            return None
        return {
            "sid": str(row["sid"]),
            "user_id": str(row["user_id"]),
            "email": str(row.get("email") or "").strip().lower(),
            "duration_days": int(row.get("duration_days") or 30),
            "expires_at": str(row["expires_at"]),
        }
    except Exception:
        return None


def delete_supabase_session(sid: str) -> None:
    """Delete a session row from Supabase."""
    if not sid or not isinstance(sid, str) or not is_supabase_configured():
        return
    try:
        _rest_request("DELETE", "/rest/v1/user_sessions", params={"sid": f"eq.{sid.strip()}"})
    except Exception:
        pass


# ---------------------------------------------------------------------------
# User Profiles (`public.user_profiles`)
# ---------------------------------------------------------------------------

def get_user_profile(user_id: str) -> Optional[dict[str, Any]]:
    """Fetch a user's saved profile row from Supabase, or None if not created."""
    if not user_id or not is_supabase_configured():
        return None
    try:
        resp = _rest_request(
            "GET",
            "/rest/v1/user_profiles",
            params={
                "user_id": f"eq.{user_id}",
                "select": "user_id,email,name,profile_json,onboarded,updated_at",
                "limit": "1",
            },
        )
        if not resp.ok:
            return None
        rows = resp.json() or []
        if not rows:
            return None
        row = rows[0]
        prof = row.get("profile_json")
        if isinstance(prof, str):
            prof = json.loads(prof)
        return {
            "user_id": str(row["user_id"]),
            "email": str(row.get("email") or "").strip().lower(),
            "name": str(row.get("name") or ""),
            "profile_json": prof if isinstance(prof, dict) else {},
            "onboarded": bool(row.get("onboarded")),
        }
    except Exception:
        return None


def upsert_user_profile(user_id: str, email: str, profile: Optional[dict[str, Any]], onboarded: bool = True) -> bool:
    """Create or update a user's saved resume profile in Supabase."""
    if not user_id or not is_supabase_configured():
        return False
    prof = dict(profile or {})
    clean_email = (email or prof.get("email") or "").strip().lower()
    if clean_email and not prof.get("email"):
        prof["email"] = clean_email
    try:
        resp = _rest_request(
            "POST",
            "/rest/v1/user_profiles",
            params={"on_conflict": "user_id"},
            json_body={
                "user_id": user_id,
                "email": clean_email,
                "name": str(prof.get("name") or "").strip(),
                "profile_json": prof,
                "onboarded": bool(onboarded),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        return resp.ok
    except Exception:
        return False


def set_user_onboarded_flag(user_id: str, onboarded: bool) -> bool:
    """Toggle `onboarded` without erasing stored profile data."""
    if not user_id or not is_supabase_configured():
        return False
    try:
        resp = _rest_request(
            "PATCH",
            "/rest/v1/user_profiles",
            params={"user_id": f"eq.{user_id}"},
            json_body={"onboarded": bool(onboarded), "updated_at": datetime.now(timezone.utc).isoformat()},
        )
        return resp.ok
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Jobs & Applications (`public.jobs`)
# ---------------------------------------------------------------------------

def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _synthetic_hash(company: str, title: str, stamp: str) -> str:
    raw = "|".join([(company or "").strip().lower(), (title or "").strip().lower(), (stamp or "").strip()])
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _job_url_hash(url: str, company: str, title: str, salt: str) -> str:
    clean = (url or "").strip()
    if clean:
        return hashlib.sha256(clean.encode()).hexdigest()[:32]
    return _synthetic_hash(company, title, salt)


def upsert_supabase_jobs(user_id: str, rows: list[dict[str, Any]]) -> int:
    """Insert fetched jobs for `user_id`, ignoring existing (user_id, url_hash)."""
    if not user_id or not rows or not is_supabase_configured():
        return 0
    now = datetime.now(timezone.utc).isoformat()
    payload = []
    for r in rows:
        if not r.get("url"):
            continue
        posted = str(r.get("posted_at", "") or "").strip()
        if posted.lower() in ("nan", "none", "null"):
            posted = ""
        payload.append({
            "user_id": user_id,
            "url_hash": hashlib.sha256(r["url"].encode()).hexdigest()[:32],
            "title": str(r.get("title") or "")[:300],
            "company": str(r.get("company") or "")[:200],
            "location": str(r.get("location") or "")[:200],
            "description": str(r.get("description") or "")[:8000],
            "url": r["url"],
            "source": str(r.get("source") or ""),
            "posted_at": posted,
            "created_at": now,
            "alert_sent": 0,
        })
    if not payload:
        return 0
    resp = _rest_request(
        "POST",
        "/rest/v1/jobs",
        params={"on_conflict": "user_id,url_hash"},
        json_body=payload,
        extra_headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
    )
    if not resp.ok:
        raise RuntimeError(f"Failed saving jobs to Supabase: {_extract_error_message(resp)}")
    return len(resp.json() or [])


def upsert_supabase_application(
    user_id: str,
    company: str,
    title: str,
    url: str = "",
    status: str = "Applied",
    applied_date: Optional[str] = None,
    notes: str = "",
    resume_id: Optional[int] = None,
    source: str = "manual",
    preserve_date: bool = True,
) -> str:
    """Create or update a tracked application row in Supabase for `user_id`."""
    clean_url = (url or "").strip()
    h = _job_url_hash(clean_url, company, title, applied_date or _today_iso())
    now = datetime.now(timezone.utc).isoformat()
    existing_resp = _rest_request(
        "GET",
        "/rest/v1/jobs",
        params={
            "user_id": f"eq.{user_id}",
            "url_hash": f"eq.{h}",
            "select": "applied_date,resume_id,title,company,url",
            "limit": "1",
        },
    )
    if not existing_resp.ok:
        raise RuntimeError(_extract_error_message(existing_resp))
    rows = existing_resp.json() or []
    if not rows:
        resp = _rest_request(
            "POST",
            "/rest/v1/jobs",
            json_body={
                "user_id": user_id,
                "url_hash": h,
                "title": title.strip()[:300],
                "company": company.strip()[:200],
                "location": "",
                "description": "",
                "url": clean_url,
                "source": source,
                "posted_at": "",
                "created_at": now,
                "applied": 1,
                "app_status": status,
                "app_notes": (notes or "").strip(),
                "applied_date": applied_date or _today_iso(),
                "resume_id": resume_id,
            },
            extra_headers={"Prefer": "return=minimal"},
        )
    else:
        cur = rows[0]
        keep_date = (cur.get("applied_date") or "") if preserve_date and (cur.get("applied_date") or "") else (applied_date or _today_iso())
        keep_resume = resume_id if resume_id is not None else cur.get("resume_id")
        patch_body: dict[str, Any] = {
            "applied": 1,
            "app_status": status,
            "app_notes": (notes or "").strip(),
            "applied_date": keep_date,
            "resume_id": keep_resume,
        }
        if not (cur.get("title") or "").strip():
            patch_body["title"] = title.strip()[:300]
        if not (cur.get("company") or "").strip():
            patch_body["company"] = company.strip()[:200]
        if not (cur.get("url") or "").strip() and clean_url:
            patch_body["url"] = clean_url
        resp = _rest_request(
            "PATCH",
            "/rest/v1/jobs",
            params={"user_id": f"eq.{user_id}", "url_hash": f"eq.{h}"},
            json_body=patch_body,
        )
    if not resp.ok:
        raise RuntimeError(_extract_error_message(resp))
    return h


def shortlist_supabase_job(user_id: str, company: str, title: str, url: str = "") -> str:
    """Flag a job as shortlisted in Supabase for `user_id`."""
    clean_url = (url or "").strip()
    h = _job_url_hash(clean_url, company, title, "shortlist")
    now = datetime.now(timezone.utc).isoformat()
    existing_resp = _rest_request(
        "GET",
        "/rest/v1/jobs",
        params={"user_id": f"eq.{user_id}", "url_hash": f"eq.{h}", "select": "url_hash", "limit": "1"},
    )
    if not existing_resp.ok:
        raise RuntimeError(_extract_error_message(existing_resp))
    if not (existing_resp.json() or []):
        resp = _rest_request(
            "POST",
            "/rest/v1/jobs",
            json_body={
                "user_id": user_id,
                "url_hash": h,
                "title": (title or "Role").strip()[:300],
                "company": (company or "Unknown").strip()[:200],
                "location": "",
                "description": "",
                "url": clean_url,
                "source": "manual",
                "posted_at": "",
                "created_at": now,
                "applied": 0,
                "shortlisted": 1,
                "app_status": "Applied",
            },
            extra_headers={"Prefer": "return=minimal"},
        )
    else:
        resp = _rest_request(
            "PATCH",
            "/rest/v1/jobs",
            params={"user_id": f"eq.{user_id}", "url_hash": f"eq.{h}"},
            json_body={"shortlisted": 1},
        )
    if not resp.ok:
        raise RuntimeError(_extract_error_message(resp))
    return h


def set_supabase_application_status(user_id: str, url_hash: str, status: str) -> int:
    """Update application status for `user_id` and `url_hash`."""
    resp = _rest_request(
        "PATCH",
        "/rest/v1/jobs",
        params={"user_id": f"eq.{user_id}", "url_hash": f"eq.{url_hash}"},
        json_body={"app_status": status},
        extra_headers={"Prefer": "return=representation"},
    )
    if not resp.ok:
        raise RuntimeError(_extract_error_message(resp))
    return len(resp.json() or [])


def remove_supabase_application(user_id: str, url_hash: str) -> int:
    """Untrack application in Supabase (clears applied/shortlisted flags)."""
    resp = _rest_request(
        "PATCH",
        "/rest/v1/jobs",
        params={"user_id": f"eq.{user_id}", "url_hash": f"eq.{url_hash}"},
        json_body={"applied": 0, "shortlisted": 0},
        extra_headers={"Prefer": "return=representation"},
    )
    if not resp.ok:
        raise RuntimeError(_extract_error_message(resp))
    return len(resp.json() or [])


def get_supabase_applications(user_id: str) -> list[dict[str, Any]]:
    """Fetch tracked (applied or shortlisted) jobs for `user_id`, newest first."""
    if not user_id or not is_supabase_configured():
        return []
    resp = _rest_request(
        "GET",
        "/rest/v1/jobs",
        params={
            "user_id": f"eq.{user_id}",
            "or": "(applied.eq.1,shortlisted.eq.1)",
            "select": "*",
            "order": "created_at.desc",
        },
    )
    if not resp.ok:
        return []
    rows = resp.json() or []
    rows.sort(
        key=lambda r: ((r.get("applied_date") or "") or (r.get("created_at") or ""), r.get("created_at") or ""),
        reverse=True,
    )
    return rows


# ---------------------------------------------------------------------------
# Generated Resumes (`public.generated_resumes` + Storage `resumes` bucket)
# ---------------------------------------------------------------------------

def _ensure_resumes_bucket() -> None:
    global _BUCKET_READY
    if _BUCKET_READY:
        return
    try:
        resp = _rest_request("GET", f"/storage/v1/bucket/{RESUMES_BUCKET}")
        if resp.ok:
            _BUCKET_READY = True
            return
        create_resp = _rest_request(
            "POST",
            "/storage/v1/bucket",
            json_body={"id": RESUMES_BUCKET, "name": RESUMES_BUCKET, "public": False},
        )
        if create_resp.ok or create_resp.status_code == 409:
            _BUCKET_READY = True
    except Exception:
        pass


def _slug_filename(company: str, title: str) -> str:
    slug = lambda s: (re.sub(r"[^a-z0-9]+", "_", (s or "anon").lower()).strip("_") or "anon")[:40]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:19]
    return f"Resume_{slug(company)}_{slug(title)}_{stamp}.pdf"


def _upload_resume_bytes(storage_path: str, pdf_bytes: bytes) -> bool:
    _ensure_resumes_bucket()
    cfg = get_supabase_config()
    if not cfg["url"] or not cfg["secret_key"]:
        return False
    encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in storage_path.split("/"))
    headers = _api_headers(
        cfg["secret_key"],
        extra={"x-upsert": "true", "Content-Type": "application/pdf"},
        json_ct=False,
    )
    try:
        resp = requests.post(
            f"{cfg['url']}/storage/v1/object/{RESUMES_BUCKET}/{encoded_path}",
            headers=headers,
            data=bytes(pdf_bytes),
            timeout=15,
        )
        return resp.ok
    except Exception:
        return False


def download_supabase_resume_bytes(storage_path: str) -> Optional[bytes]:
    """Download saved tailored PDF bytes from Supabase Storage."""
    if not storage_path or not is_supabase_configured():
        return None
    cfg = get_supabase_config()
    encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in storage_path.split("/"))
    headers = _api_headers(cfg["secret_key"], json_ct=False)
    try:
        resp = requests.get(
            f"{cfg['url']}/storage/v1/object/{RESUMES_BUCKET}/{encoded_path}",
            headers=headers,
            timeout=15,
        )
        if resp.ok and resp.content:
            return resp.content
    except Exception:
        pass
    return None


def _delete_storage_object(storage_path: str) -> None:
    if not storage_path or not is_supabase_configured():
        return
    try:
        _rest_request(
            "DELETE",
            f"/storage/v1/object/{RESUMES_BUCKET}",
            json_body={"prefixes": [storage_path]},
        )
    except Exception:
        pass


def save_supabase_generated_resume(
    user_id: str,
    pdf_bytes: bytes,
    job_title: str = "",
    company: str = "",
    match_score: Optional[int] = None,
    application_url: str = "",
    local_dir: Optional[str] = None,
) -> int:
    """Persist generated PDF bytes & metadata for `user_id`, idempotent on hash."""
    if not pdf_bytes or not isinstance(pdf_bytes, (bytes, bytearray)):
        raise ValueError("Refusing to library an empty/failed PDF.")
    raw = bytes(pdf_bytes)
    pdf_hash = hashlib.sha256(raw).hexdigest()
    dup_resp = _rest_request(
        "GET",
        "/rest/v1/generated_resumes",
        params={"user_id": f"eq.{user_id}", "pdf_hash": f"eq.{pdf_hash}", "select": "id", "limit": "1"},
    )
    if dup_resp.ok:
        dups = dup_resp.json() or []
        if dups:
            return int(dups[0]["id"])

    filename = _slug_filename(company, job_title)
    storage_path = f"{user_id}/{filename}"
    uploaded = _upload_resume_bytes(storage_path, raw)
    if local_dir:
        try:
            os.makedirs(local_dir, exist_ok=True)
            with open(os.path.join(local_dir, filename), "wb") as fp:
                fp.write(raw)
        except Exception:
            pass
    resp = _rest_request(
        "POST",
        "/rest/v1/generated_resumes",
        json_body={
            "user_id": user_id,
            "filename": filename,
            "job_title": (job_title or "")[:300],
            "company": (company or "")[:200],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "match_score": match_score,
            "storage_path": storage_path if uploaded else "",
            "pdf_hash": pdf_hash,
            "application_url": application_url or "",
        },
        extra_headers={"Prefer": "return=representation"},
    )
    if not resp.ok:
        raise RuntimeError(_extract_error_message(resp))
    rows = resp.json() or []
    return int(rows[0]["id"])


def list_supabase_generated_resumes(user_id: str) -> list[dict[str, Any]]:
    """List saved tailored resume entries for `user_id`, newest first."""
    if not user_id or not is_supabase_configured():
        return []
    resp = _rest_request(
        "GET",
        "/rest/v1/generated_resumes",
        params={"user_id": f"eq.{user_id}", "select": "*", "order": "created_at.desc"},
    )
    if not resp.ok:
        return []
    return resp.json() or []


def delete_supabase_generated_resume(user_id: str, resume_id: int) -> bool:
    """Delete a tailored resume entry + storage object for `user_id`."""
    row_resp = _rest_request(
        "GET",
        "/rest/v1/generated_resumes",
        params={"user_id": f"eq.{user_id}", "id": f"eq.{int(resume_id)}", "select": "id,storage_path", "limit": "1"},
    )
    if not row_resp.ok:
        return False
    rows = row_resp.json() or []
    if not rows:
        return False
    storage_path = rows[0].get("storage_path") or ""
    if storage_path:
        _delete_storage_object(storage_path)
    _rest_request(
        "PATCH",
        "/rest/v1/jobs",
        params={"user_id": f"eq.{user_id}", "resume_id": f"eq.{int(resume_id)}"},
        json_body={"resume_id": None},
    )
    del_resp = _rest_request(
        "DELETE",
        "/rest/v1/generated_resumes",
        params={"user_id": f"eq.{user_id}", "id": f"eq.{int(resume_id)}"},
    )
    return del_resp.ok


# ---------------------------------------------------------------------------
# One-Time Local Disk -> Supabase Migration Helper
# ---------------------------------------------------------------------------

def import_local_data_to_supabase(
    user_id: str,
    email: str,
    profile_path: str,
    resume_txt_path: str,
    db_path: str,
) -> dict[str, int | bool]:
    """Import local profile.json, resume.txt, and jobs.db rows into Supabase for `user_id`."""
    summary: dict[str, int | bool] = {"profile_imported": False, "jobs_imported": 0, "resumes_imported": 0}
    if not user_id or not is_supabase_configured():
        return summary

    if profile_path and os.path.exists(profile_path):
        try:
            with open(profile_path, encoding="utf-8") as fp:
                prof = json.load(fp)
            if isinstance(prof, dict) and prof.get("name"):
                if not prof.get("resume_text") and resume_txt_path and os.path.exists(resume_txt_path):
                    with open(resume_txt_path, encoding="utf-8") as rf:
                        prof["resume_text"] = rf.read()
                if upsert_user_profile(user_id, email, prof, onboarded=True):
                    summary["profile_imported"] = True
        except Exception:
            pass

    if db_path and os.path.exists(db_path):
        con = sqlite3.connect(db_path, timeout=30.0)
        con.row_factory = sqlite3.Row
        try:
            res_map: dict[int, int] = {}
            try:
                res_rows = [dict(r) for r in con.execute("SELECT * FROM generated_resumes")]
            except sqlite3.OperationalError:
                res_rows = []
            for rr in res_rows:
                fp = rr.get("file_path") or ""
                if fp and os.path.exists(fp):
                    try:
                        with open(fp, "rb") as pf:
                            new_id = save_supabase_generated_resume(
                                user_id,
                                pf.read(),
                                job_title=rr.get("job_title") or "",
                                company=rr.get("company") or "",
                                match_score=rr.get("match_score"),
                                application_url=rr.get("application_url") or "",
                            )
                        res_map[int(rr["id"])] = new_id
                        summary["resumes_imported"] = int(summary["resumes_imported"]) + 1
                    except Exception:
                        pass

            try:
                job_rows = [dict(r) for r in con.execute("SELECT * FROM jobs WHERE applied=1 OR shortlisted=1")]
            except sqlite3.OperationalError:
                job_rows = []
            for jr in job_rows:
                try:
                    mapped_rid = res_map.get(jr.get("resume_id")) if jr.get("resume_id") else None
                    if jr.get("applied"):
                        upsert_supabase_application(
                            user_id,
                            jr.get("company") or "Unknown",
                            jr.get("title") or "Role",
                            url=jr.get("url") or "",
                            status=jr.get("app_status") or "Applied",
                            applied_date=(jr.get("applied_date") or "").strip() or None,
                            notes=jr.get("app_notes") or "",
                            resume_id=mapped_rid,
                            source=jr.get("source") or "manual",
                        )
                    elif jr.get("shortlisted"):
                        shortlist_supabase_job(
                            user_id,
                            jr.get("company") or "Unknown",
                            jr.get("title") or "Role",
                            url=jr.get("url") or "",
                        )
                    summary["jobs_imported"] = int(summary["jobs_imported"]) + 1
                except Exception:
                    pass
        finally:
            con.close()

    return summary
