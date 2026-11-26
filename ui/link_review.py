#!/usr/bin/env python3
"""
Link Review and Verification Workspace.

Provides an interactive native-Streamlit card interface for reviewing, editing,
classifying, verifying, and confirming extracted links using a single shared
canonical link-record schema and non-destructive reconciliation.
"""

import copy
import hashlib
import html
import os
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import requests

try:
    from core.url_utils import (
        CANONICAL_LINK_TYPES,
        CLASSIFICATION_SOURCE_LABELS,
        build_link_records_from_profile,
        classify_url_category,
        detect_project_deployment_mismatches,
        is_github_profile_url,
        is_valid_project_repo_url,
        is_valid_slot_shape,
        make_link_id,
        make_link_record,
        normalize_link_type,
        normalize_url,
        reconcile_link_records,
        sanitize_url,
        sync_profile_from_link_records,
        sync_profile_links_from_records,
    )
except (ImportError, ModuleNotFoundError):
    _BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _BASE not in sys.path:
        sys.path.insert(0, _BASE)
    from core.url_utils import (
        CANONICAL_LINK_TYPES,
        CLASSIFICATION_SOURCE_LABELS,
        build_link_records_from_profile,
        classify_url_category,
        detect_project_deployment_mismatches,
        is_github_profile_url,
        is_valid_project_repo_url,
        is_valid_slot_shape,
        make_link_id,
        make_link_record,
        normalize_link_type,
        normalize_url,
        reconcile_link_records,
        sanitize_url,
        sync_profile_from_link_records,
        sync_profile_links_from_records,
    )

BLOCKED_DOMAINS = (
    "linkedin.com", "instagram.com", "facebook.com", "twitter.com", "x.com"
)


# ─── warning & tab helpers (consumed by app.py) ─────────────────────────────

def count_link_warnings(profile: dict) -> int:
    """Count missing core profile slots and unresolved/unassigned links."""
    if not isinstance(profile, dict):
        return 0
    warnings = 0
    for slot in ("linkedin", "github", "portfolio"):
        if not str(profile.get(slot) or "").strip():
            warnings += 1
    records = profile.get("link_records")
    if isinstance(records, list) and records:
        warnings += sum(
            1 for r in records
            if isinstance(r, dict)
            and r.get("review_status") != "discarded"
            and r.get("keep", True)
            and (normalize_link_type(r.get("link_type")) == "UNASSIGNED" or bool(r.get("conflict_note")))
        )
    else:
        unreviewed = profile.get("unreviewed_links") or []
        if isinstance(unreviewed, list):
            warnings += len([u for u in unreviewed if u])
    return warnings


def get_links_tab_label(profile: dict) -> str:
    """Tab label showing warning count when unassigned or missing links exist."""
    count = count_link_warnings(profile)
    return f"Links ⚠ {count}" if count > 0 else "Links"


# ─── ID, hashing, and state conversion helpers ──────────────────────────────

def _gen_id(url: str, link_type: str = "", belongs_to: str = "") -> str:
    """Stable unique ID derived from normalized URL so edits do not break identity."""
    return make_link_id(url)


def _stable_profile_hash(profile: dict) -> str:
    """Deterministic hash covering profile slots, projects, and link collections."""
    p = profile if isinstance(profile, dict) else {}
    proj_parts = [
        f"{pr.get('name', '')}|{pr.get('repo_url', '')}|{pr.get('live_url', '')}|{'|'.join(pr.get('extra_live_urls') or [])}"
        for pr in (p.get("projects") or []) if isinstance(pr, dict)
    ]
    rec_parts = [
        f"{r.get('id', '')}:{r.get('original_url', '')}:{r.get('link_type', '')}:{r.get('project_association', '')}:{r.get('user_confirmed', False)}"
        for r in (p.get("link_records") or []) if isinstance(r, dict)
    ]
    parts = [
        str(p.get("name") or ""),
        str(p.get("linkedin") or ""),
        str(p.get("github") or ""),
        str(p.get("portfolio") or ""),
        "|".join(str(x) for x in (p.get("other_links") or [])),
        "|".join(str(x) for x in (p.get("unreviewed_links") or [])),
        "|".join(proj_parts),
        "|".join(rec_parts),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _default_link_state() -> dict:
    """Default state for a single link review card."""
    return {
        "id": "",
        "review_status": "needs_review",
        "verification_status": "none",
        "verification_detail": "",
        "verification_error": "",
        "editable_url": "",
        "url": "",
        "original_url": "",
        "normalized_url": "",
        "display_text": "",
        "link_type": "UNASSIGNED",
        "classification": "UNASSIGNED",
        "assigned_project": "Profile",
        "source": "",
        "classification_source": "url_classification",
        "classification_confidence": 0.0,
        "reason": "",
        "conflict_note": "",
        "user_confirmed": False,
        "keep": True,
    }


def _record_to_state(rec: dict) -> dict:
    """Convert a canonical link record into a UI link state dict."""
    url = str(rec.get("original_url") or rec.get("url") or "").strip()
    l_type = normalize_link_type(rec.get("link_type") or rec.get("type"))
    proj = str(rec.get("project_association") or rec.get("belongs_to") or "Profile").strip() or "Profile"
    lid = str(rec.get("id") or "").strip() or _gen_id(url)
    disp = str(rec.get("display_text") or rec.get("reason") or "").strip()
    st_obj = _default_link_state()
    st_obj.update({
        "id": lid,
        "review_status": str(rec.get("review_status") or "needs_review"),
        "verification_status": str(rec.get("verification_status") or "none"),
        "verification_detail": str(rec.get("verification_detail") or ""),
        "verification_error": str(rec.get("verification_error") or ""),
        "editable_url": url,
        "url": url,
        "original_url": url,
        "normalized_url": str(rec.get("normalized_url") or normalize_url(url)),
        "display_text": disp,
        "link_type": l_type,
        "classification": l_type,
        "assigned_project": proj,
        "source": str(rec.get("detection_source") or rec.get("source") or "profile_slot"),
        "classification_source": str(rec.get("classification_source") or "url_classification"),
        "classification_confidence": float(rec.get("classification_confidence") or 0.0),
        "reason": disp or l_type,
        "conflict_note": str(rec.get("conflict_note") or ""),
        "user_confirmed": bool(rec.get("user_confirmed", False)),
        "keep": bool(rec.get("keep", True)),
    })
    return st_obj


def _state_to_record(lid: str, st_obj: dict) -> dict:
    """Convert a UI link state dict back into a canonical link record."""
    url = str(st_obj.get("editable_url") or st_obj.get("url") or st_obj.get("original_url") or "").strip()
    l_type = normalize_link_type(st_obj.get("classification") or st_obj.get("link_type"))
    proj = str(st_obj.get("assigned_project") or "Profile").strip() or "Profile"
    return make_link_record(
        url,
        link_id=str(st_obj.get("id") or lid),
        link_type=l_type,
        project_association=proj,
        display_text=str(st_obj.get("display_text") or st_obj.get("reason") or ""),
        detection_source=str(st_obj.get("source") or "profile_slot"),
        classification_source=str(st_obj.get("classification_source") or "url_classification"),
        classification_confidence=float(st_obj.get("classification_confidence") or 0.0),
        review_status=str(st_obj.get("review_status") or "needs_review"),
        verification_status=str(st_obj.get("verification_status") or "none"),
        verification_detail=str(st_obj.get("verification_detail") or ""),
        verification_error=str(st_obj.get("verification_error") or ""),
        conflict_note=str(st_obj.get("conflict_note") or ""),
        user_confirmed=bool(st_obj.get("user_confirmed", False)),
        keep=bool(st_obj.get("keep", True)),
    )


def _build_detected_links(profile: dict) -> list[dict]:
    """Return canonical link records built/reconciled from the profile."""
    return build_link_records_from_profile(profile)


def _init_link_states(profile: dict, detected_links: list[dict]) -> dict:
    """Initialize link review states from canonical or legacy detected link dicts."""
    states = {}
    records: list[dict] = []
    for link in detected_links or []:
        if not isinstance(link, dict):
            continue
        if "original_url" in link or "link_type" in link:
            records.append(link)
        else:
            # Legacy {url, type, belongs_to, source, reason} dict support
            u = str(link.get("url") or "").strip()
            if not u:
                continue
            raw_t = str(link.get("type") or "").strip().lower()
            belongs = str(link.get("belongs_to") or "Profile").strip() or "Profile"
            reason = str(link.get("reason") or "").strip()
            src = str(link.get("source") or "profile_slot").strip()
            if raw_t:
                canon_t = normalize_link_type(raw_t)
                if raw_t == "github" and is_valid_project_repo_url(u):
                    canon_t = "REPO"
                c_src = "pdf_section_classification" if raw_t in ("linkedin", "github", "portfolio") else "url_classification"
                conf = 0.95 if canon_t != "UNASSIGNED" else 0.0
            else:
                canon_t, c_src, conf = classify_url_category(
                    u, project_name=belongs if belongs != "Profile" else ""
                )
            records.append(make_link_record(
                u,
                link_type=canon_t,
                project_association=belongs,
                display_text=reason,
                detection_source=src,
                classification_source=c_src,
                classification_confidence=conf,
            ))

    reconciled = reconcile_link_records(profile.get("link_records") if isinstance(profile, dict) else [], records)
    for rec in reconciled:
        st_obj = _record_to_state(rec)
        states[st_obj["id"]] = st_obj
    return states


def reconcile_review_states(existing_states: dict, profile: dict) -> dict:
    """Reconcile existing UI review states with incoming profile records safely."""
    existing_recs = [
        _state_to_record(lid, st_obj)
        for lid, st_obj in (existing_states or {}).items()
        if isinstance(st_obj, dict)
    ]
    incoming_recs = _build_detected_links(profile)
    merged = reconcile_link_records(existing_recs, incoming_recs)
    return {rec["id"]: _record_to_state(rec) for rec in merged}


# ─── URL verification ───────────────────────────────────────────────────────

def _check_link_status(url: str, timeout: float = 5.0) -> dict:
    """Check a single URL reachability."""
    if not url or not isinstance(url, str):
        return {"status": "invalid", "final_url": "", "status_code": None, "error": "Empty URL"}
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    clean = sanitize_url(u)
    if not clean:
        return {"status": "invalid", "final_url": u, "status_code": None, "error": "Invalid URL format"}
    try:
        parsed = urllib.parse.urlparse(clean)
        domain = (parsed.netloc or "").lower()
    except Exception:
        return {"status": "invalid", "final_url": clean, "status_code": None, "error": "Parse error"}
    if any(domain == b or domain.endswith("." + b) for b in BLOCKED_DOMAINS):
        return {
            "status": "inconclusive",
            "final_url": clean,
            "status_code": None,
            "error": "Blocked domain (automated check not permitted)",
        }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    final_url = clean
    status_code = None
    try:
        resp = requests.head(clean, timeout=timeout, headers=headers, allow_redirects=True)
        status_code = resp.status_code
        final_url = resp.url
        if status_code in (405, 501):
            resp = requests.get(clean, timeout=timeout, headers=headers, stream=True, allow_redirects=True)
            status_code = resp.status_code
            final_url = resp.url
    except requests.exceptions.Timeout:
        return {"status": "unreachable", "final_url": clean, "status_code": None, "error": "Timeout"}
    except requests.exceptions.ConnectionError:
        return {"status": "unreachable", "final_url": clean, "status_code": None, "error": "Connection error"}
    except requests.exceptions.RequestException as e:
        return {"status": "inconclusive", "final_url": clean, "status_code": None, "error": str(e)}
    if 200 <= status_code < 400:
        return {"status": "accessible", "final_url": final_url, "status_code": status_code, "error": None}
    elif status_code in (403, 429, 999):
        return {
            "status": "inconclusive",
            "final_url": final_url,
            "status_code": status_code,
            "error": f"HTTP {status_code} (access may require interaction)",
        }
    elif 400 <= status_code < 600:
        return {"status": "unreachable", "final_url": final_url, "status_code": status_code, "error": f"HTTP {status_code}"}
    return {"status": "inconclusive", "final_url": final_url, "status_code": status_code, "error": None}


def check_link_status(url: str, timeout: float = 4.0) -> str:
    """Compatibility wrapper returning human-readable status string."""
    res = _check_link_status(url, timeout=timeout)
    status = res.get("status")
    if status == "accessible":
        return "OK"
    if status in ("unreachable", "invalid"):
        return "Not reachable"
    return "Couldn't check"


def _check_all_links(states: dict, timeout: float = 5.0, max_links: int = 20) -> dict:
    """Check up to max_links links concurrently, updating states dict in place."""
    urls_to_check = []
    lid_map = {}
    for lid, st_obj in (states or {}).items():
        if st_obj.get("review_status") == "discarded":
            continue
        url = str(st_obj.get("editable_url") or st_obj.get("url") or "").strip()
        if url and st_obj.get("verification_status") in ("checking", "none", ""):
            urls_to_check.append(url)
            lid_map.setdefault(url, []).append(lid)
    if not urls_to_check:
        return states
    target_urls = list(dict.fromkeys(urls_to_check))[:max_links]
    with ThreadPoolExecutor(max_workers=min(5, len(target_urls))) as executor:
        future_to_url = {executor.submit(_check_link_status, u, timeout): u for u in target_urls}
        for future in future_to_url:
            u = future_to_url[future]
            try:
                result = future.result()
            except Exception:
                result = {"status": "inconclusive", "final_url": u, "error": "Check failed"}
            for lid in lid_map.get(u, []):
                if lid in states:
                    states[lid]["verification_status"] = result["status"]
                    states[lid]["verification_detail"] = result.get("final_url", "") or ""
                    states[lid]["verification_error"] = result.get("error", "") or ""
    return states


def check_all_links(urls: list[str], timeout: float = 4.0, max_links: int = 20) -> dict[str, str]:
    """Compatibility batch reachability checker returning {url: status_label}."""
    target_urls = [u for u in (urls or []) if u and isinstance(u, str)][:max_links]
    if not target_urls:
        return {}
    results = {}
    with ThreadPoolExecutor(max_workers=min(5, len(target_urls))) as executor:
        future_to_url = {executor.submit(check_link_status, u, timeout): u for u in target_urls}
        for future in future_to_url:
            u = future_to_url[future]
            try:
                results[u] = future.result()
            except Exception:
                results[u] = "Couldn't check"
    return results


# ─── apply staged changes back to profile ──────────────────────────────────

def _apply_staged_links(profile: dict, staged_states: dict) -> dict:
    """Apply staged (reviewed/confirmed) link states back to profile losslessly."""
    records = [
        _state_to_record(lid, st_obj)
        for lid, st_obj in (staged_states or {}).items()
        if isinstance(st_obj, dict)
    ]
    return sync_profile_from_link_records(profile, records)


# ─── safe read-only HTML card header (zero inline JS event handlers) ────────

def _card_status_badge(status: str, label: str) -> str:
    """Return a colored badge HTML for a status."""
    colors = {
        "needs_review": "#f59e0b",
        "reviewed": "#3b82f6",
        "confirmed": "#10b981",
        "discarded": "#6b7280",
    }
    bg = colors.get(status, "#6b7280")
    return (
        f'<span style="background:{bg}; color:#ffffff; padding:2px 8px; '
        f'border-radius:999px; font-size:11px; font-weight:600;">{html.escape(label)}</span>'
    )


def _verification_badge(status: str, detail: str = "", error: str = "") -> str:
    """Return verification status badge."""
    labels = {
        "accessible": "Reachable",
        "redirected": "Redirected",
        "unreachable": "Unreachable",
        "invalid": "Invalid URL",
        "inconclusive": "Blocked / Check manually",
        "none": "Not checked",
    }
    colors = {
        "accessible": "#10b981",
        "redirected": "#f59e0b",
        "unreachable": "#ef4444",
        "invalid": "#ef4444",
        "inconclusive": "#8b5cf6",
        "none": "#475569",
    }
    bg = colors.get(status, "#475569")
    lbl = labels.get(status, status.replace("_", " ").title())
    extra = f" · {detail[:42]}" if detail and status == "accessible" else (f" · {error[:42]}" if error else "")
    return (
        f'<span style="background:{bg}; color:#ffffff; padding:2px 8px; '
        f'border-radius:999px; font-size:11px; font-weight:600;">{html.escape(lbl + extra)}</span>'
    )


def render_link_card(lid: str, state: dict, on_edit=None, on_approve=None, on_discard=None, on_verify=None) -> str:
    """Render a read-only HTML summary header for a link card.

    Interactive inputs, dropdowns, and action buttons are rendered natively with
    Streamlit widgets in ``render_link_review`` so no ``onclick``/``onChange``
    HTML attribute strings are ever emitted to React.
    """
    belongs = str(state.get("assigned_project") or "Profile").strip() or "Profile"
    link_type = normalize_link_type(state.get("classification") or state.get("link_type"))
    ver_status = str(state.get("verification_status") or "none")
    ver_detail = str(state.get("verification_detail") or "")
    ver_error = str(state.get("verification_error") or "")
    review_status = str(state.get("review_status") or "needs_review")
    src_key = str(state.get("classification_source") or "url_classification")
    src_label = CLASSIFICATION_SOURCE_LABELS.get(src_key, src_key.replace("_", " ").title())
    url = str(state.get("editable_url") or state.get("url") or state.get("original_url") or "").strip() or "-"
    conflict_note = str(state.get("conflict_note") or "").strip()

    status_labels = {
        "needs_review": "Needs Review",
        "reviewed": "Reviewed",
        "confirmed": "Approved",
        "discarded": "Discarded",
    }
    review_badge = _card_status_badge(review_status, status_labels.get(review_status, review_status.title()))
    ver_badge = _verification_badge(ver_status, ver_detail, ver_error)
    type_pill = (
        f'<span style="background:rgba(16,185,129,0.16); color:#34d399; border:1px solid rgba(16,185,129,0.35); '
        f'padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700;">{html.escape(link_type)}</span>'
    )
    src_pill = (
        f'<span style="background:rgba(148,163,184,0.14); color:#cbd5e1; '
        f'padding:2px 8px; border-radius:999px; font-size:11px;">Source: {html.escape(src_label)}</span>'
    )
    conflict_html = ""
    if conflict_note:
        conflict_html = (
            f'<div style="margin-top:6px; padding:6px 8px; border-radius:6px; '
            f'background:rgba(245,158,11,0.14); border:1px solid rgba(245,158,11,0.4); '
            f'color:#fcd34d; font-size:11.5px;">{html.escape(conflict_note)}</div>'
        )

    return (
        f'<div class="lr-card-header" data-link-id="{html.escape(str(lid))}" '
        f'data-link-url="{html.escape(url)}">'
        f'<div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px;">'
        f'<div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px; min-width:0;">'
        f'{review_badge}'
        f'{type_pill}'
        f'<span style="font-weight:600; font-size:13.5px; color:#f8fafc; overflow-wrap:anywhere;">{html.escape(belongs)}</span>'
        f'</div>'
        f'<div style="display:flex; flex-wrap:wrap; align-items:center; gap:6px;">'
        f'{src_pill}'
        f'{ver_badge}'
        f'</div>'
        f'</div>'
        f'{conflict_html}'
        f'</div>'
    )


def _commit_card_edit(
    lid: str,
    state: dict,
    new_url: str,
    new_type: str,
    new_proj: str,
    *,
    review_status: str,
) -> tuple[bool, str]:
    """Validate and apply widget edits onto a link state dict in place."""
    raw_u = str(new_url or "").strip()
    clean_u = sanitize_url(raw_u) if raw_u else None
    if not clean_u:
        return False, f"Invalid URL: {raw_u or '(empty)'}"

    canon_type = normalize_link_type(new_type)
    proj = str(new_proj or "Profile").strip() or "Profile"

    prev_url = str(state.get("editable_url") or state.get("url") or "").strip()
    prev_type = normalize_link_type(state.get("classification") or state.get("link_type"))
    prev_proj = str(state.get("assigned_project") or "Profile").strip() or "Profile"

    if canon_type != prev_type or proj != prev_proj or normalize_url(clean_u) != normalize_url(prev_url):
        state["classification_source"] = "manual_assignment" if (canon_type != prev_type or proj != prev_proj) else "user_confirmed"
        state["classification_confidence"] = 1.0
    elif not state.get("user_confirmed"):
        state["classification_source"] = "user_confirmed"
        state["classification_confidence"] = max(float(state.get("classification_confidence") or 0.0), 0.95)

    state["url"] = clean_u
    state["original_url"] = clean_u
    state["editable_url"] = clean_u
    state["normalized_url"] = normalize_url(clean_u)
    state["link_type"] = canon_type
    state["classification"] = canon_type
    state["assigned_project"] = proj
    state["review_status"] = review_status
    state["user_confirmed"] = True
    state["conflict_note"] = ""
    state["keep"] = True
    return True, ""


def _sync_widget_keys(st_session: dict, lid: str, state: dict, project_options: list[str]) -> None:
    """Keep Streamlit widget session_state aligned without triggering value/state conflicts."""
    url_key = f"lr_url_{lid}"
    type_key = f"lr_type_{lid}"
    proj_key = f"lr_proj_{lid}"
    sig_key = f"_lr_sig_{lid}"

    target_url = str(state.get("editable_url") or state.get("url") or "").strip()
    target_type = normalize_link_type(state.get("classification") or state.get("link_type"))
    if target_type not in CANONICAL_LINK_TYPES:
        target_type = "UNASSIGNED"
    target_proj = str(state.get("assigned_project") or "Profile").strip() or "Profile"
    if target_proj not in project_options:
        target_proj = "Profile"

    sig = (target_url, target_type, target_proj)
    if st_session.get(sig_key) != sig:
        st_session[url_key] = target_url
        st_session[type_key] = target_type
        st_session[proj_key] = target_proj
        st_session[sig_key] = sig
    else:
        st_session.setdefault(url_key, target_url)
        if st_session.get(type_key) not in CANONICAL_LINK_TYPES:
            st_session[type_key] = target_type
        if st_session.get(proj_key) not in project_options:
            st_session[proj_key] = target_proj


def _compute_summary(states: dict) -> dict:
    """Compute summary counts from link states dict."""
    total = approved = reviewed = needs_review = discarded = 0
    for state in (states or {}).values():
        total += 1
        rs = state.get("review_status", "needs_review")
        if rs == "confirmed":
            approved += 1
        elif rs == "reviewed":
            reviewed += 1
        elif rs == "needs_review":
            needs_review += 1
        elif rs == "discarded":
            discarded += 1
    return {
        "total": total,
        "approved": approved,
        "reviewed": reviewed,
        "needs_review": needs_review,
        "discarded": discarded,
    }


# ─── render_link_review ────────────────────────────────────────────────────

def render_link_review(profile: dict) -> dict:
    """Render the interactive Link Review Workspace using native Streamlit widgets."""
    import streamlit as st

    if not isinstance(profile, dict):
        return profile

    profile_hash = _stable_profile_hash(profile)
    if "link_review_states" not in st.session_state:
        detected = _build_detected_links(profile)
        st.session_state["link_review_states"] = _init_link_states(profile, detected)
        st.session_state["link_review_profile_hash"] = profile_hash
    elif profile_hash != st.session_state.get("link_review_profile_hash", ""):
        st.session_state["link_review_states"] = reconcile_review_states(
            st.session_state.get("link_review_states", {}),
            profile,
        )
        st.session_state["link_review_profile_hash"] = profile_hash

    states = st.session_state["link_review_states"]
    summary = _compute_summary(states)
    st.session_state["link_review_summary"] = summary

    st.markdown("""
    <div class="confirm-card">
        <h3 class="confirm-sec-title">🔗 Link Review</h3>
        <div class="confirm-exp-sub">
            Review, verify, classify, and assign links extracted from your resume.
            Existing classifications are preserved across steps — use <b>Verify</b> to test reachability,
            <b>Save</b> to stage edits, or <b>Approve</b> to confirm a link.
        </div>
    </div>
    """, unsafe_allow_html=True)

    mismatches = detect_project_deployment_mismatches(profile)
    if mismatches:
        mismatch_lines = [
            f"• **{m['project']}**: {m['message']}"
            for m in mismatches
        ]
        st.warning(
            "**Profile vs Links Page Deployment Mismatch Detected:**\n\n"
            + "\n".join(mismatch_lines)
            + "\n\nUse **Verify** below or update your profile text before PDF export so only live-verified projects claim deployment."
        )

    st.markdown(
        '<div style="background:#1e293b; border:1px solid #334155; border-radius:8px; '
        'padding:10px 12px; margin:10px 0 14px 0; font-size:13px; display:flex; flex-wrap:wrap; gap:14px;">'
        f'<span style="color:#10b981; font-weight:600;">{summary["approved"]} Approved</span>'
        f'<span style="color:#60a5fa; font-weight:600;">{summary["reviewed"]} Reviewed</span>'
        f'<span style="color:#f59e0b; font-weight:600;">{summary["needs_review"]} Needs Review</span>'
        f'<span style="color:#94a3b8;">{summary["discarded"]} Discarded</span>'
        f'<span style="color:#c4b5fd; font-weight:600;">{summary["total"]} Total</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    active_links = [lid for lid, st_obj in states.items() if st_obj.get("review_status") != "discarded"]
    if not active_links:
        st.info("No active links detected. Upload a resume to detect links or review discarded items.")
        return _apply_staged_links(profile, states)

    project_names = []
    for prj in (profile.get("projects") or []):
        if isinstance(prj, dict):
            nm = str(prj.get("name") or "").strip()
            if nm and nm not in project_names:
                project_names.append(nm)

    sort_order = {"confirmed": 0, "reviewed": 1, "needs_review": 2, "discarded": 3}
    sorted_lids = sorted(
        active_links,
        key=lambda l: (sort_order.get(states[l].get("review_status", "needs_review"), 2), l),
    )

    for lid in sorted_lids:
        state = states[lid]
        proj_options = ["Profile"] + list(project_names)
        curr_proj = str(state.get("assigned_project") or "Profile").strip() or "Profile"
        if curr_proj not in proj_options:
            proj_options.append(curr_proj)

        _sync_widget_keys(st.session_state, lid, state, proj_options)

        with st.container(border=True, key=f"link_card_{lid}"):
            st.markdown(render_link_card(lid, state), unsafe_allow_html=True)

            col_url, col_go = st.columns([4.0, 1.15], vertical_alignment="bottom")
            with col_url:
                new_url = st.text_input("URL", key=f"lr_url_{lid}")
            open_url = sanitize_url(str(new_url or state.get("editable_url") or state.get("url") or "").strip())
            with col_go:
                if open_url:
                    st.link_button(
                        "Go to URL",
                        open_url,
                        icon=":material/open_in_new:",
                        key=f"lr_go_{lid}",
                        use_container_width=True,
                        help="Open this URL in a new browser tab",
                    )
                else:
                    st.button(
                        "Go to URL",
                        icon=":material/open_in_new:",
                        key=f"lr_go_disabled_{lid}",
                        disabled=True,
                        use_container_width=True,
                        help="Enter a valid http(s) URL to open",
                    )
            col_type, col_proj, col_save = st.columns([1.3, 1.1, 0.7], vertical_alignment="bottom")
            with col_type:
                new_type = st.selectbox("Type", options=list(CANONICAL_LINK_TYPES), key=f"lr_type_{lid}")
            with col_proj:
                new_proj = st.selectbox("Project", options=proj_options, key=f"lr_proj_{lid}")
            with col_save:
                save_clicked = st.button("Save", key=f"lr_save_{lid}", use_container_width=True)

            col_app, col_disc, col_ver = st.columns(3)
            is_confirmed = state.get("review_status") == "confirmed"
            with col_app:
                approve_clicked = st.button(
                    "✓ Approved" if is_confirmed else "Approve",
                    key=f"lr_approve_{lid}",
                    type="secondary" if is_confirmed else "primary",
                    use_container_width=True,
                )
            with col_disc:
                discard_clicked = st.button("Discard", key=f"lr_discard_{lid}", use_container_width=True)
            with col_ver:
                verify_clicked = st.button("Verify", key=f"lr_verify_{lid}", use_container_width=True)

            if save_clicked:
                ok, err = _commit_card_edit(lid, state, new_url, new_type, new_proj, review_status="reviewed")
                if not ok:
                    st.error(err)
                else:
                    st.session_state[f"_lr_sig_{lid}"] = (state["url"], state["link_type"], state["assigned_project"])
                    updated_p = _apply_staged_links(profile, states)
                    st.session_state["pending_profile"] = updated_p
                    st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
                    st.rerun()

            if approve_clicked:
                ok, err = _commit_card_edit(lid, state, new_url, new_type, new_proj, review_status="confirmed")
                if not ok:
                    st.error(err)
                else:
                    st.session_state[f"_lr_sig_{lid}"] = (state["url"], state["link_type"], state["assigned_project"])
                    updated_p = _apply_staged_links(profile, states)
                    st.session_state["pending_profile"] = updated_p
                    st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
                    st.rerun()

            if discard_clicked:
                state["review_status"] = "discarded"
                state["keep"] = False
                state["user_confirmed"] = True
                updated_p = _apply_staged_links(profile, states)
                st.session_state["pending_profile"] = updated_p
                st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
                st.rerun()

            if verify_clicked:
                target_u = str(new_url or state.get("editable_url") or state.get("url") or "").strip()
                if not target_u:
                    st.error("Enter a URL before verifying.")
                else:
                    with st.spinner("Verifying link..."):
                        res = _check_link_status(target_u, timeout=5.0)
                    state["verification_status"] = res.get("status", "inconclusive")
                    state["verification_detail"] = res.get("final_url", "") or ""
                    state["verification_error"] = res.get("error", "") or ""
                    updated_p = _apply_staged_links(profile, states)
                    st.session_state["pending_profile"] = updated_p
                    st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
                    st.rerun()

    st.markdown("---")
    b_cols = st.columns([1, 1, 1])
    with b_cols[0]:
        if st.button("↶ Discard All", type="secondary", key="discard_all", use_container_width=True):
            for lid in states:
                states[lid]["review_status"] = "discarded"
                states[lid]["keep"] = False
                states[lid]["user_confirmed"] = True
            updated_p = _apply_staged_links(profile, states)
            st.session_state["pending_profile"] = updated_p
            st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
            st.rerun()
    with b_cols[1]:
        if st.button("🔍 Verify All", type="secondary", key="verify_all_links", use_container_width=True):
            with st.spinner("Checking links..."):
                for lid in sorted_lids:
                    states[lid]["verification_status"] = "checking"
                _check_all_links(states, timeout=5.0)
            updated_p = _apply_staged_links(profile, states)
            st.session_state["pending_profile"] = updated_p
            st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
            st.rerun()
    with b_cols[2]:
        if st.button("✅ Approve All", type="primary", key="confirm_links", use_container_width=True):
            for lid in sorted_lids:
                st_obj = states[lid]
                _commit_card_edit(
                    lid,
                    st_obj,
                    st.session_state.get(f"lr_url_{lid}", st_obj.get("url", "")),
                    st.session_state.get(f"lr_type_{lid}", st_obj.get("classification", "UNASSIGNED")),
                    st.session_state.get(f"lr_proj_{lid}", st_obj.get("assigned_project", "Profile")),
                    review_status="confirmed",
                )
            updated_p = _apply_staged_links(profile, states)
            st.session_state["pending_profile"] = updated_p
            st.session_state["link_review_profile_hash"] = _stable_profile_hash(updated_p)
            st.session_state["link_review_confirmed"] = True
            st.success("All active links approved!")
            st.rerun()

    return _apply_staged_links(profile, states)
