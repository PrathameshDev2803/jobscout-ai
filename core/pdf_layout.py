"""Content-aware, metric-exact one-page resume PDF layout, optimization, rendering, and validation engine.

Subsystems (independently testable, zero Streamlit dependency):
1. LayoutConstraints & template presets — configurable readability bounds and hierarchy rules.
2. Metric-exact layout calculator — FPDF proportional font wrapping & height breakdown.
3. 4-level controlled optimizer — whitespace -> content efficiency -> safe margins -> controlled typography,
   followed by JD-ranked secondary deprioritization and honest overflow warning reporting.
4. Adaptive FPDF renderer — non-clipping, overlap-free rendering for every resume section.
5. PyMuPDF quality validator — post-render inspection of page count, bboxes, overlaps, fonts, links, and ATS order.
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from fpdf import FPDF
import pymupdf

from core.config import RESUME_TEMPLATES
from core.url_utils import (
    format_contact_link_label,
    format_plain_text_url,
    normalize_contact_info,
    normalize_url,
    sanitize_project_links,
    verify_project_links_http,
)

PT_TO_MM = 25.4 / 72.0
MM_TO_PT = 72.0 / 25.4


class ResumeLayoutOverflowError(ValueError):
    """Raised in strict mode when content cannot fit one page within readability floors."""

    def __init__(self, message: str, report: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.report = report or {}


@dataclass(frozen=True)
class LayoutConstraints:
    """Configurable minimum readability and spacing boundaries (A4 default)."""

    page_width_mm: float = 210.0
    page_height_mm: float = 297.0

    min_margin_left: float = 9.0
    min_margin_right: float = 9.0
    min_margin_top: float = 9.0
    min_margin_bottom: float = 8.5

    min_font_name: float = 14.5
    min_font_role: float = 9.0
    min_font_section: float = 9.5
    min_font_company: float = 9.0
    min_font_entry_title: float = 8.8
    min_font_body: float = 8.4
    min_font_meta: float = 8.0

    min_line_height_body: float = 3.85
    min_line_height_ratio: float = 1.25

    min_section_margin: float = 1.8
    min_section_header_gap: float = 1.2
    min_item_margin: float = 1.1
    min_bullet_gap: float = 0.15
    min_header_rule_gap: float = 1.0


DEFAULT_CONSTRAINTS = LayoutConstraints()


DEFAULT_LAYOUT_PRESET: Dict[str, Any] = {
    "margin_left": 12.0,
    "margin_right": 12.0,
    "margin_top": 11.5,
    "margin_bottom": 11.0,
    "font_size_name": 18.0,
    "font_size_role": 10.0,
    "font_size_section": 10.5,
    "font_size_company": 10.0,
    "font_size_entry_title": 9.5,
    "font_size_body": 9.2,
    "font_size_meta": 8.7,
    "line_height_body": 4.55,
    "line_height_section": 5.3,
    "section_margin": 3.2,
    "section_header_gap": 2.1,
    "item_margin": 2.0,
    "bullet_gap": 0.35,
    "header_rule_gap": 1.8,
    "compact_header": False,
    "allow_two_pages": False,
    "fit_status": "fitted_comfortable",
}

TEMPLATE_LAYOUT_PRESETS: Dict[str, Dict[str, Any]] = {
    "Compact Dev": {
        **DEFAULT_LAYOUT_PRESET,
        "margin_left": 10.5,
        "margin_right": 10.5,
        "margin_top": 10.5,
        "margin_bottom": 10.0,
        "font_size_name": 17.0,
        "font_size_role": 9.6,
        "font_size_section": 10.0,
        "font_size_company": 9.6,
        "font_size_entry_title": 9.2,
        "font_size_body": 8.9,
        "font_size_meta": 8.4,
        "line_height_body": 4.3,
        "line_height_section": 5.0,
        "section_margin": 2.4,
        "section_header_gap": 1.7,
        "item_margin": 1.5,
        "bullet_gap": 0.25,
        "header_rule_gap": 1.4,
    }
}


def resolve_template_style(template: str = "Modern Clean") -> Tuple[str, Dict[str, Any]]:
    """Resolve template name and color config from RESUME_TEMPLATES safely."""
    t_raw = (template or "").strip()
    t_clean = t_raw.lower()
    for k, v in RESUME_TEMPLATES.items():
        if k.lower() == t_clean or (t_clean and (k.lower() in t_clean or t_clean in k.lower())):
            return k, v
    if "classic" in t_clean:
        return "Classic ATS", RESUME_TEMPLATES["Classic ATS"]
    if "tech" in t_clean or "emerald" in t_clean:
        return "Tech Emerald", RESUME_TEMPLATES["Tech Emerald"]
    if "executive" in t_clean or "slate" in t_clean:
        return "Executive Slate", RESUME_TEMPLATES["Executive Slate"]
    if "minimal" in t_clean or "indigo" in t_clean:
        return "Minimal Dev", RESUME_TEMPLATES["Minimal Dev"]
    if "compact" in t_clean or "teal" in t_clean:
        return "Compact Dev", RESUME_TEMPLATES["Compact Dev"]
    return "Modern Clean", RESUME_TEMPLATES["Modern Clean"]


def get_initial_layout(
    template: str = "Modern Clean",
    overrides: Optional[Dict[str, Any]] = None,
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Dict[str, Any]:
    """Return initial template-aware layout dict clamped within readability constraints."""
    tpl_name, _ = resolve_template_style(template)
    base = dict(TEMPLATE_LAYOUT_PRESETS.get(tpl_name, DEFAULT_LAYOUT_PRESET))
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                base[k] = v
    return clamp_layout_to_constraints(base, constraints)


def clamp_layout_to_constraints(
    layout: Dict[str, Any],
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Dict[str, Any]:
    """Enforce readability floors and visual font hierarchy invariants."""
    cfg = dict(DEFAULT_LAYOUT_PRESET)
    cfg.update(layout or {})

    cfg["margin_left"] = max(constraints.min_margin_left, float(cfg["margin_left"]))
    cfg["margin_right"] = max(constraints.min_margin_right, float(cfg["margin_right"]))
    cfg["margin_top"] = max(constraints.min_margin_top, float(cfg["margin_top"]))
    cfg["margin_bottom"] = max(constraints.min_margin_bottom, float(cfg["margin_bottom"]))

    cfg["font_size_meta"] = max(constraints.min_font_meta, float(cfg["font_size_meta"]))
    cfg["font_size_body"] = max(constraints.min_font_body, float(cfg["font_size_body"]))
    cfg["font_size_entry_title"] = max(
        constraints.min_font_entry_title,
        float(cfg["font_size_entry_title"]),
        cfg["font_size_body"] + 0.2,
    )
    cfg["font_size_company"] = max(
        constraints.min_font_company,
        float(cfg["font_size_company"]),
        cfg["font_size_entry_title"] + 0.2,
    )
    cfg["font_size_role"] = max(
        constraints.min_font_role,
        float(cfg["font_size_role"]),
        cfg["font_size_body"] + 0.4,
    )
    cfg["font_size_section"] = max(
        constraints.min_font_section,
        float(cfg["font_size_section"]),
        cfg["font_size_body"] + 0.6,
    )
    cfg["font_size_name"] = max(
        constraints.min_font_name,
        float(cfg["font_size_name"]),
        cfg["font_size_section"] + 3.0,
    )

    min_lh_from_font = round(cfg["font_size_body"] * PT_TO_MM * constraints.min_line_height_ratio, 2)
    cfg["line_height_body"] = max(
        constraints.min_line_height_body,
        min_lh_from_font,
        float(cfg["line_height_body"]),
    )
    cfg["line_height_section"] = max(
        round(cfg["font_size_section"] * PT_TO_MM * 1.32, 2),
        float(cfg["line_height_section"]),
    )

    cfg["section_margin"] = max(constraints.min_section_margin, float(cfg["section_margin"]))
    cfg["section_header_gap"] = max(constraints.min_section_header_gap, float(cfg["section_header_gap"]))
    cfg["item_margin"] = max(constraints.min_item_margin, float(cfg["item_margin"]))
    cfg["bullet_gap"] = max(constraints.min_bullet_gap, float(cfg["bullet_gap"]))
    cfg["header_rule_gap"] = max(constraints.min_header_rule_gap, float(cfg["header_rule_gap"]))
    return cfg


def sanitize_pdf_text(text: Any) -> str:
    """Normalize and clean Unicode characters so core PDF fonts never fail or corrupt."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""
    replacements = {
        "\u2014": " - ",
        "\u2013": "-",
        "\u2012": "-",
        "\u2010": "-",
        "\u2011": "-",
        "\u2022": "-",
        "\u2023": "-",
        "\u25cf": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00a0": " ",
        "\u200b": "",
        "\u2003": " ",
        "\u2002": " ",
        "\u20b9": "Rs.",
        "\u20ac": "EUR",
        "\u00a3": "GBP",
        "\u00a9": "(c)",
        "\u00ae": "(R)",
        "\u2122": "(TM)",
    }
    for orig, repl in replacements.items():
        text = text.replace(orig, repl)
    return text.encode("latin-1", "replace").decode("latin-1")


def _new_measure_pdf(layout: Dict[str, Any], constraints: LayoutConstraints) -> FPDF:
    """Create an FPDF instance configured with exact page dimensions and margins."""
    pdf = FPDF(format=(constraints.page_width_mm, constraints.page_height_mm))
    pdf.set_margins(layout["margin_left"], layout["margin_top"], layout["margin_right"])
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    return pdf


def _wrap_text_lines(
    pdf: FPDF,
    text: str,
    style: str,
    size_pt: float,
    avail_w: float,
    line_h: float,
) -> List[str]:
    """Measure exact wrapped lines using FPDF's own proportional font text shaper."""
    clean = sanitize_pdf_text(text).strip()
    if not clean:
        return []
    pdf.set_font("Helvetica", style, size_pt)
    safe_w = max(8.0, float(avail_w))
    lines = pdf.multi_cell(safe_w, max(1.0, float(line_h)), clean, dry_run=True, output="LINES")
    return [ln for ln in lines if ln is not None] or [clean]


def _wrap_comma_tokens(
    pdf: FPDF,
    text: str,
    style: str,
    size_pt: float,
    avail_w: float,
    line_h: float,
) -> List[str]:
    """Wrap comma-separated lists (skills/stacks) cleanly without clipping long tokens."""
    clean = sanitize_pdf_text(text).strip()
    if not clean:
        return []
    pdf.set_font("Helvetica", style, size_pt)
    safe_w = max(10.0, float(avail_w))
    usable_w = max(6.0, safe_w - (2.0 * pdf.c_margin) - 0.3)
    if pdf.get_string_width(clean) <= usable_w:
        return [clean]

    parts = [p.strip() for p in re.split(r"\s*,\s*", clean) if p.strip()]
    if len(parts) <= 1:
        return _wrap_text_lines(pdf, clean, style, size_pt, safe_w, line_h)

    lines_out: List[str] = []
    cur = ""
    for idx, tok in enumerate(parts):
        is_last = idx == len(parts) - 1
        cand = f"{cur}, {tok}" if cur else tok
        need_comma = "" if is_last else ","
        if cur and pdf.get_string_width(cand + need_comma) > usable_w:
            lines_out.append(cur + ",")
            cur = tok
        else:
            cur = cand
        if cur and "," not in cur and pdf.get_string_width(cur + need_comma) > usable_w:
            wrapped_single = _wrap_text_lines(pdf, cur + need_comma, style, size_pt, safe_w, line_h)
            lines_out.extend(wrapped_single[:-1])
            cur = wrapped_single[-1].rstrip(",")
    if cur:
        lines_out.append(cur)
    return lines_out or _wrap_text_lines(pdf, clean, style, size_pt, safe_w, line_h)


def _split_long_segment_for_width(
    pdf: FPDF,
    label: str,
    uri: Optional[str],
    style: str,
    size_pt: float,
    max_w: float,
) -> List[Tuple[str, Optional[str]]]:
    """Wrap an oversized single contact segment across multiple lines without overflowing."""
    pdf.set_font("Helvetica", style, size_pt)
    pad = (2.0 * pdf.c_margin) + 0.5
    if pdf.get_string_width(label) + pad <= max_w:
        return [(label, uri)]
    chunks = _wrap_text_lines(pdf, label, style, size_pt, max_w, 4.0)
    return [(ch, uri) for ch in chunks if ch]


def _pack_contact_rows(
    pdf: FPDF,
    contact: Dict[str, str],
    printable_w: float,
    layout: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Pack header contact fields and links into centered rows that never overflow or shrink below min_font_meta."""
    font_meta = float(layout["font_size_meta"])
    line_h = max(round(font_meta * PT_TO_MM * 1.38, 2), 3.9)
    sep_txt = "   |   "

    primary_segs: List[Tuple[str, Optional[str]]] = []
    if contact.get("location"):
        primary_segs.append((sanitize_pdf_text(contact["location"]), None))
    if contact.get("phone"):
        primary_segs.append((sanitize_pdf_text(contact["phone"]), None))
    if contact.get("email"):
        em = str(contact["email"]).strip()
        primary_segs.append((sanitize_pdf_text(em), f"mailto:{em}"))

    link_slots = [(slot, contact[slot]) for slot in ("github", "linkedin", "portfolio") if contact.get(slot)]
    link_labels = {slot: format_contact_link_label(slot, url) for slot, url in link_slots}
    link_segs: List[Tuple[str, Optional[str]]] = [
        (sanitize_pdf_text(link_labels[slot]), url) for slot, url in link_slots
    ]

    def _seg_width(lbl: str, uri: Optional[str], fs: float) -> float:
        st = "U" if (uri and not uri.startswith("mailto:")) else ""
        pdf.set_font("Helvetica", st, fs)
        return pdf.get_string_width(lbl) + (2.0 * pdf.c_margin) + 0.4

    def _row_width(segs: List[Tuple[str, Optional[str]]], fs: float) -> Tuple[float, List[float], float]:
        pdf.set_font("Helvetica", "", fs)
        sep_w = pdf.get_string_width(sep_txt) + 0.2
        ws = [_seg_width(lbl, uri, fs) for lbl, uri in segs]
        tot = sum(ws) + (sep_w * max(0, len(segs) - 1))
        return tot, ws, sep_w

    # Compact single-row opportunity when primary + 1 link fit comfortably
    if len(link_segs) == 1 and primary_segs and (len(primary_segs) + 1) <= 4:
        combined = primary_segs + link_segs
        comb_w, comb_ws, comb_sep = _row_width(combined, font_meta)
        if comb_w <= printable_w - 4.0:
            return [{
                "segs": combined,
                "widths": comb_ws,
                "sep_w": comb_sep,
                "sep_txt": sep_txt,
                "total_w": comb_w,
                "font_size": font_meta,
                "line_h": line_h,
            }]

    # Keep full plain-text URLs in header rows; multi-row packing wraps long rows cleanly without hiding URLs
    cur_link_segs = list(link_segs)

    rows_out: List[Dict[str, Any]] = []
    for group in (primary_segs, cur_link_segs):
        if not group:
            continue
        expanded: List[Tuple[str, Optional[str]]] = []
        for lbl, uri in group:
            st = "U" if (uri and not uri.startswith("mailto:")) else ""
            expanded.extend(_split_long_segment_for_width(pdf, lbl, uri, st, font_meta, printable_w - 1.0))

        cur_row: List[Tuple[str, Optional[str]]] = []
        for seg in expanded:
            cand_row = cur_row + [seg]
            cw, _, _ = _row_width(cand_row, font_meta)
            if cur_row and cw > printable_w - 1.0:
                rw, rws, rsep = _row_width(cur_row, font_meta)
                rows_out.append({
                    "segs": cur_row,
                    "widths": rws,
                    "sep_w": rsep,
                    "sep_txt": sep_txt,
                    "total_w": rw,
                    "font_size": font_meta,
                    "line_h": line_h,
                })
                cur_row = [seg]
            else:
                cur_row = cand_row
        if cur_row:
            rw, rws, rsep = _row_width(cur_row, font_meta)
            rows_out.append({
                "segs": cur_row,
                "widths": rws,
                "sep_w": rsep,
                "sep_txt": sep_txt,
                "total_w": rw,
                "font_size": font_meta,
                "line_h": line_h,
            })

    return rows_out


def _get_normalizers() -> Dict[str, Callable[..., Any]]:
    """Lazy-import canonical normalizers/formatters from core.resume_optimizer without circular import."""
    from core.resume_optimizer import (
        format_education_date_text,
        format_education_degree_line,
        format_education_details,
        format_education_metadata,
        format_experience_metadata,
        normalize_education_entries,
        normalize_experience_entries,
        normalize_skill_token,
    )
    return {
        "normalize_experience_entries": normalize_experience_entries,
        "format_experience_metadata": format_experience_metadata,
        "normalize_education_entries": normalize_education_entries,
        "format_education_degree_line": format_education_degree_line,
        "format_education_date_text": format_education_date_text,
        "format_education_metadata": format_education_metadata,
        "format_education_details": format_education_details,
        "normalize_skill_token": normalize_skill_token,
    }


def _clean_skill_categories(raw_skills: Any) -> Dict[str, str]:
    """Prune empty skill categories and cross-category duplicate tokens without losing evidence."""
    if not isinstance(raw_skills, dict):
        return {}
    norms = _get_normalizers()
    norm_tok_fn = norms["normalize_skill_token"]
    clean_cats: Dict[str, str] = {}
    seen_keys: Set[str] = set()
    for raw_k, raw_v in raw_skills.items():
        cat_label = re.sub(r"\s+", " ", str(raw_k or "")).strip()
        if not cat_label:
            continue
        if not cat_label.endswith(":"):
            cat_label = f"{cat_label}:"
        tokens = raw_v if isinstance(raw_v, list) else [x.strip() for x in str(raw_v or "").split(",") if x.strip()]
        kept: List[str] = []
        for tok in tokens:
            t_str = re.sub(r"\s+", " ", str(tok or "")).strip()
            if not t_str:
                continue
            nk, _, _ = norm_tok_fn(t_str)
            dedup_k = nk or t_str.lower()
            if dedup_k not in seen_keys:
                seen_keys.add(dedup_k)
                kept.append(t_str)
        if kept:
            if cat_label in clean_cats:
                prev = [x.strip() for x in clean_cats[cat_label].split(",") if x.strip()]
                clean_cats[cat_label] = ", ".join(prev + kept)
            else:
                clean_cats[cat_label] = ", ".join(kept)
    return clean_cats


def _build_render_plan(
    canonical_resume: Dict[str, Any],
    layout: Dict[str, Any],
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Dict[str, Any]:
    """Compute exact font-metric render plan shared identically by layout measurement and PDF rendering."""
    norms = _get_normalizers()
    cfg = clamp_layout_to_constraints(layout, constraints)
    pdf = _new_measure_pdf(cfg, constraints)

    printable_w = constraints.page_width_mm - cfg["margin_left"] - cfg["margin_right"]
    available_h = constraints.page_height_mm - cfg["margin_top"] - cfg["margin_bottom"]

    lh_body = cfg["line_height_body"]
    lh_sec = cfg["line_height_section"]
    sec_gap_after_hdr = cfg["section_header_gap"]
    sec_margin = cfg["section_margin"]
    item_margin = cfg["item_margin"]
    bullet_gap = cfg["bullet_gap"]
    bullet_indent = 3.5

    # 1. Header
    name_raw = str(canonical_resume.get("name") or "").strip()
    role_raw = str(canonical_resume.get("role_title") or "").strip()
    lh_name = max(6.4, round(cfg["font_size_name"] * PT_TO_MM * 1.28, 2))
    lh_role = max(4.4, round(cfg["font_size_role"] * PT_TO_MM * 1.35, 2))
    name_lines = _wrap_text_lines(pdf, name_raw.upper(), "B", cfg["font_size_name"], printable_w, lh_name) if name_raw else []
    role_lines = _wrap_text_lines(pdf, role_raw.upper(), "B", cfg["font_size_role"], printable_w, lh_role) if role_raw else []

    contact_norm = normalize_contact_info(
        canonical_resume.get("contact") if isinstance(canonical_resume.get("contact"), dict) else {}
    )
    contact_rows = _pack_contact_rows(pdf, contact_norm, printable_w, cfg)

    h_header = (
        len(name_lines) * lh_name
        + len(role_lines) * lh_role
        + sum(r["line_h"] for r in contact_rows)
        + cfg["header_rule_gap"]
        + sec_margin
    )

    sections_order: List[str] = []
    sec_heights: Dict[str, float] = {"header": round(h_header, 2)}

    # 2. Professional Summary
    summary_raw = str(canonical_resume.get("summary") or "").strip()
    summary_lines = _wrap_text_lines(pdf, summary_raw, "", cfg["font_size_body"], printable_w, lh_body) if summary_raw else []
    if summary_lines:
        h_summary = lh_sec + sec_gap_after_hdr + (len(summary_lines) * lh_body) + sec_margin
        sections_order.append("summary")
    else:
        h_summary = 0.0
    sec_heights["summary"] = round(h_summary, 2)

    # 3. Technical Skills
    clean_skills = _clean_skill_categories(canonical_resume.get("categorized_skills"))
    skill_rows: List[Dict[str, Any]] = []
    h_skills = 0.0
    if clean_skills:
        fs_skill_lbl = max(constraints.min_font_body, cfg["font_size_body"] - 0.1)
        pdf.set_font("Helvetica", "B", fs_skill_lbl)
        max_lbl_w = max(
            pdf.get_string_width(sanitize_pdf_text(k)) + (2.0 * pdf.c_margin) + 0.6
            for k in clean_skills
        )
        max_inline_w = min(54.0, printable_w * 0.34)
        inline_col_w = max(24.0, min(max_lbl_w, max_inline_w))
        lh_skill = max(lh_body, 4.15)
        for cat_name, cat_val in clean_skills.items():
            lbl_s = sanitize_pdf_text(cat_name)
            lbl_w_actual = pdf.get_string_width(lbl_s) + (2.0 * pdf.c_margin) + 0.6
            if lbl_w_actual <= inline_col_w:
                val_lines = _wrap_comma_tokens(
                    pdf, cat_val, "", cfg["font_size_body"], printable_w - inline_col_w, lh_skill
                )
                skill_rows.append({
                    "mode": "inline",
                    "label": lbl_s,
                    "label_w": inline_col_w,
                    "label_lines": [lbl_s],
                    "val_lines": val_lines,
                    "font_label": fs_skill_lbl,
                    "line_h": lh_skill,
                })
                h_skills += max(1, len(val_lines)) * lh_skill
            else:
                lbl_lines = _wrap_text_lines(pdf, lbl_s, "B", fs_skill_lbl, printable_w, lh_skill)
                val_lines = _wrap_comma_tokens(
                    pdf, cat_val, "", cfg["font_size_body"], printable_w - 4.0, lh_skill
                )
                skill_rows.append({
                    "mode": "stacked",
                    "label": lbl_s,
                    "label_w": printable_w,
                    "label_lines": lbl_lines,
                    "val_lines": val_lines,
                    "font_label": fs_skill_lbl,
                    "line_h": lh_skill,
                })
                h_skills += (len(lbl_lines) + len(val_lines)) * lh_skill
        h_skills = lh_sec + sec_gap_after_hdr + h_skills + sec_margin
        sections_order.append("skills")
    sec_heights["skills"] = round(h_skills, 2)

    # 4. Professional Experience
    raw_exps = canonical_resume.get("experience") or []
    prof_exps = norms["normalize_experience_entries"](raw_exps, sort_reverse_chrono=True)
    exp_plans: List[Dict[str, Any]] = []
    h_exp = 0.0
    if prof_exps:
        lh_comp = max(4.1, round(cfg["font_size_company"] * PT_TO_MM * 1.32, 2))
        lh_erole = max(3.9, round(cfg["font_size_entry_title"] * PT_TO_MM * 1.30, 2))
        lh_emeta = max(3.8, round(cfg["font_size_meta"] * PT_TO_MM * 1.32, 2))
        for idx, exp in enumerate(prof_exps):
            comp_txt = str(exp.get("company") or "").strip()
            role_txt = str(exp.get("role") or "").strip()
            meta_txt = norms["format_experience_metadata"](exp)
            comp_lines = _wrap_text_lines(pdf, comp_txt.upper(), "B", cfg["font_size_company"], printable_w, lh_comp) if comp_txt else []
            erole_lines = _wrap_text_lines(pdf, role_txt, "B", cfg["font_size_entry_title"], printable_w, lh_erole) if role_txt else []
            emeta_lines = _wrap_text_lines(pdf, meta_txt, "I", cfg["font_size_meta"], printable_w, lh_emeta) if meta_txt else []
            bullets_raw = [str(b).strip() for b in (exp.get("bullets") or []) if str(b).strip()]
            b_plans = [
                _wrap_text_lines(pdf, b, "", cfg["font_size_body"], printable_w - bullet_indent, lh_body)
                for b in bullets_raw
            ]
            b_plans = [bp for bp in b_plans if bp]

            entry_h = (
                len(comp_lines) * lh_comp
                + len(erole_lines) * lh_erole
                + len(emeta_lines) * lh_emeta
            )
            if b_plans:
                entry_h += 0.35 + sum((len(bp) * lh_body) + bullet_gap for bp in b_plans)
            if idx < len(prof_exps) - 1:
                entry_h += item_margin

            exp_plans.append({
                "company": comp_txt,
                "role": role_txt,
                "company_lines": comp_lines,
                "role_lines": erole_lines,
                "meta_lines": emeta_lines,
                "bullets": b_plans,
                "lh_comp": lh_comp,
                "lh_role": lh_erole,
                "lh_meta": lh_emeta,
                "height_mm": entry_h,
            })
            h_exp += entry_h
        h_exp += lh_sec + sec_gap_after_hdr + sec_margin
        sections_order.append("experience")
    sec_heights["experience"] = round(h_exp, 2)

    # 5. Selected Projects
    raw_projects = canonical_resume.get("projects") or []
    proj_plans: List[Dict[str, Any]] = []
    h_proj = 0.0
    if raw_projects:
        lh_ptitle = max(4.1, round(cfg["font_size_entry_title"] * PT_TO_MM * 1.38, 2))
        fs_link = max(constraints.min_font_meta, cfg["font_size_meta"] - 0.2)
        fs_stack = max(constraints.min_font_meta, cfg["font_size_meta"] - 0.1)
        lh_stack = max(3.8, round(fs_stack * PT_TO_MM * 1.32, 2))
        for idx, prj in enumerate(raw_projects):
            if not isinstance(prj, dict):
                continue
            raw_name = str(prj.get("name") or "").strip()
            if not raw_name:
                continue
            p_title_s = sanitize_pdf_text(raw_name.upper())
            prj_links = sanitize_project_links(prj, contact_links=contact_norm)
            repo_link = prj_links["repo_url"]
            live_link = "" if prj.get("_omit_live_link") else prj_links["live_url"]
            vis_links: List[Tuple[str, str]] = []
            if repo_link:
                rp_plain = sanitize_pdf_text(format_plain_text_url(repo_link))
                if rp_plain:
                    vis_links.append((f"GitHub: {rp_plain}", repo_link))
            if live_link:
                lp_plain = sanitize_pdf_text(format_plain_text_url(live_link))
                if lp_plain:
                    vis_links.append((f"Live: {lp_plain}", live_link))

            pdf.set_font("Helvetica", "B", cfg["font_size_entry_title"])
            title_w = pdf.get_string_width(p_title_s) + (2.0 * pdf.c_margin) + 0.4

            # Pack full plain-text project link segments into 1+ single-column rows without clipping
            link_rows: List[Dict[str, Any]] = []
            if vis_links:
                expanded_segs: List[Tuple[str, str]] = []
                for lbl, url in vis_links:
                    expanded_segs.extend(_split_long_segment_for_width(pdf, lbl, url, "U", fs_link, printable_w - 1.0))
                pdf.set_font("Helvetica", "", fs_link)
                sep_lnk = " | "
                sep_lnk_w = pdf.get_string_width(sep_lnk) + 0.2

                def _link_seg_w(txt_s: str) -> float:
                    pdf.set_font("Helvetica", "U", fs_link)
                    return pdf.get_string_width(txt_s) + (2.0 * pdf.c_margin) + 0.2

                cur_lrow: List[Tuple[str, str, float]] = []
                cur_w = 0.0
                for slbl, suri in expanded_segs:
                    sw = _link_seg_w(slbl)
                    add_w = sw + (sep_lnk_w if cur_lrow else 0.0)
                    if cur_lrow and (cur_w + add_w) > printable_w - 0.5:
                        link_rows.append({"segs": cur_lrow, "sep": sep_lnk, "sep_w": sep_lnk_w})
                        cur_lrow = [(slbl, suri, sw)]
                        cur_w = sw
                    else:
                        cur_lrow.append((slbl, suri, sw))
                        cur_w += add_w
                if cur_lrow:
                    link_rows.append({"segs": cur_lrow, "sep": sep_lnk, "sep_w": sep_lnk_w})

            lh_link = max(3.75, round(fs_link * PT_TO_MM * 1.32, 2))
            stack_raw = str(prj.get("stack") or "").strip()
            stack_s = sanitize_pdf_text(stack_raw)
            pdf.set_font("Helvetica", "I", fs_stack)
            stack_w = (pdf.get_string_width(stack_s) + (2.0 * pdf.c_margin) + 0.4) if stack_s else 0.0

            if title_w + (3.0 if stack_s else 0.0) + stack_w <= printable_w:
                hdr_mode = "inline"
                title_lines = [p_title_s]
                stack_lines = [stack_s] if stack_s else []
                hdr_h = lh_ptitle
            elif title_w <= printable_w:
                hdr_mode = "two_line"
                title_lines = [p_title_s]
                stack_lines = _wrap_comma_tokens(pdf, stack_s, "I", fs_stack, printable_w, lh_stack) if stack_s else []
                hdr_h = lh_ptitle + (len(stack_lines) * lh_stack)
            else:
                hdr_mode = "wrapped_title"
                title_lines = _wrap_text_lines(pdf, p_title_s, "B", cfg["font_size_entry_title"], printable_w, lh_ptitle)
                stack_lines = _wrap_comma_tokens(pdf, stack_s, "I", fs_stack, printable_w, lh_stack) if stack_s else []
                hdr_h = (len(title_lines) * lh_ptitle) + (len(stack_lines) * lh_stack)

            hdr_h += len(link_rows) * lh_link

            b_raw = [str(b).strip() for b in (prj.get("bullets") or []) if str(b).strip()]
            b_plans = [
                _wrap_text_lines(pdf, b, "", cfg["font_size_body"], printable_w - bullet_indent, lh_body)
                for b in b_raw
            ]
            b_plans = [bp for bp in b_plans if bp]

            entry_h = hdr_h + sum((len(bp) * lh_body) + bullet_gap for bp in b_plans)
            if idx < len(raw_projects) - 1:
                entry_h += item_margin

            proj_plans.append({
                "name": raw_name,
                "repo_url": repo_link,
                "live_url": live_link,
                "hdr_mode": hdr_mode,
                "title_lines": title_lines,
                "title_w": title_w,
                "link_rows": link_rows,
                "lh_link": lh_link,
                "fs_link": fs_link,
                "fs_stack": fs_stack,
                "stack_lines": stack_lines,
                "lh_ptitle": lh_ptitle,
                "lh_stack": lh_stack,
                "bullets": b_plans,
                "height_mm": entry_h,
            })
            h_proj += entry_h
        if proj_plans:
            h_proj += lh_sec + sec_gap_after_hdr + sec_margin
            sections_order.append("projects")
    sec_heights["projects"] = round(h_proj, 2)

    # 6. Education
    raw_edus = canonical_resume.get("education") or []
    edus = norms["normalize_education_entries"](raw_edus, sort_reverse_chrono=True)
    edu_plans: List[Dict[str, Any]] = []
    h_edu = 0.0
    if edus:
        lh_deg = max(4.1, round(cfg["font_size_entry_title"] * PT_TO_MM * 1.32, 2))
        lh_edumeta = max(3.9, round(cfg["font_size_body"] * PT_TO_MM * 1.30, 2))
        fs_det = max(constraints.min_font_meta, cfg["font_size_body"] - 0.4)
        lh_det = max(3.75, round(fs_det * PT_TO_MM * 1.30, 2))

        for idx, edu in enumerate(edus):
            deg_line = norms["format_education_degree_line"](edu)
            meta_line = norms["format_education_metadata"](edu)
            det_line = norms["format_education_details"](edu)

            deg_lines = _wrap_text_lines(pdf, deg_line, "B", cfg["font_size_entry_title"], printable_w, lh_deg) if deg_line else []
            meta_lines: List[str] = []
            if meta_line:
                pdf.set_font("Helvetica", "", cfg["font_size_body"])
                meta_s = sanitize_pdf_text(meta_line)
                inst_s = sanitize_pdf_text(edu.get("institution", ""))
                date_s = sanitize_pdf_text(norms["format_education_date_text"](edu))
                usable_w = printable_w - (2.0 * pdf.c_margin) - 0.5
                if inst_s and date_s and pdf.get_string_width(meta_s) > usable_w:
                    meta_lines.extend(_wrap_text_lines(pdf, inst_s, "", cfg["font_size_body"], printable_w, lh_edumeta))
                    meta_lines.extend(_wrap_text_lines(pdf, date_s, "", cfg["font_size_body"], printable_w, lh_edumeta))
                else:
                    meta_lines.extend(_wrap_text_lines(pdf, meta_s, "", cfg["font_size_body"], printable_w, lh_edumeta))
            det_lines = _wrap_text_lines(pdf, det_line, "I", fs_det, printable_w, lh_det) if det_line else []

            entry_h = (
                len(deg_lines) * lh_deg
                + len(meta_lines) * lh_edumeta
                + len(det_lines) * lh_det
            )
            if idx < len(edus) - 1:
                entry_h += item_margin
            edu_plans.append({
                "degree": deg_line,
                "institution": str(edu.get("institution") or "").strip(),
                "deg_lines": deg_lines,
                "meta_lines": meta_lines,
                "det_lines": det_lines,
                "fs_det": fs_det,
                "lh_deg": lh_deg,
                "lh_meta": lh_edumeta,
                "lh_det": lh_det,
                "height_mm": entry_h,
            })
            h_edu += entry_h
        h_edu += lh_sec + sec_gap_after_hdr
        sections_order.append("education")
    sec_heights["education"] = round(h_edu, 2)

    # Remove trailing sec_margin from the very last non-education section so measurement matches actual bottom y
    last_sec = sections_order[-1] if sections_order else "header"
    trailing_trim = sec_margin if last_sec in ("summary", "skills", "experience", "projects") else 0.0
    content_h = round(sum(sec_heights.values()) - trailing_trim, 2)
    if trailing_trim > 0.0 and last_sec in sec_heights:
        sec_heights[last_sec] = round(max(0.0, sec_heights[last_sec] - trailing_trim), 2)

    return {
        "layout": cfg,
        "printable_width_mm": round(printable_w, 2),
        "available_height_mm": round(available_h, 2),
        "content_height_mm": content_h,
        "overflow_mm": round(max(0.0, content_h - available_h), 2),
        "section_heights_mm": sec_heights,
        "sections_order": sections_order,
        "bullet_indent_mm": bullet_indent,
        "header": {
            "name_raw": name_raw,
            "role_raw": role_raw,
            "name_lines": name_lines,
            "role_lines": role_lines,
            "lh_name": lh_name,
            "lh_role": lh_role,
            "contact": contact_norm,
            "contact_rows": contact_rows,
        },
        "summary_lines": summary_lines,
        "skill_rows": skill_rows,
        "experience_plans": exp_plans,
        "project_plans": proj_plans,
        "education_plans": edu_plans,
    }


def measure_resume_layout(
    canonical_resume: Dict[str, Any],
    layout: Optional[Dict[str, Any]] = None,
    *,
    template: str = "Modern Clean",
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Dict[str, Any]:
    """Measure exact vertical height and per-section line breakdown using FPDF font metrics."""
    resolved_layout = get_initial_layout(template=template, overrides=layout, constraints=constraints)
    plan = _build_render_plan(canonical_resume, resolved_layout, constraints)
    return {
        "content_height_mm": plan["content_height_mm"],
        "available_height_mm": plan["available_height_mm"],
        "overflow_mm": plan["overflow_mm"],
        "section_heights_mm": plan["section_heights_mm"],
        "sections_order": plan["sections_order"],
        "printable_width_mm": plan["printable_width_mm"],
    }


# -----------------------------------------------------------------------------
# Level 2 Content Efficiency Helpers (Evidence-Preserving Condensation)
# -----------------------------------------------------------------------------

_CANON_TECH_CHECK_RX: Optional[List[Tuple[str, re.Pattern]]] = None


def _get_tech_patterns() -> List[Tuple[str, re.Pattern]]:
    global _CANON_TECH_CHECK_RX
    if _CANON_TECH_CHECK_RX is None:
        from core.resume_optimizer import COMPILED_EXTRA_JD_SKILLS, COMPILED_TECH, _PROJECT_LIB_PATTERNS
        _CANON_TECH_CHECK_RX = [
            (name, rx)
            for name, rx, _ in (list(COMPILED_TECH) + list(COMPILED_EXTRA_JD_SKILLS) + list(_PROJECT_LIB_PATTERNS))
        ]
    return _CANON_TECH_CHECK_RX


def _extract_tech_and_nums(text: str) -> Tuple[Set[str], Set[str]]:
    """Extract canonical technology mentions and numeric metrics so condensation never drops evidence."""
    t_str = str(text or "")
    techs = {name.lower() for name, rx in _get_tech_patterns() if rx.search(t_str)}
    nums = set(re.findall(r"\b\d+(?:[.,]\d+)?%?\b", t_str))
    return techs, nums


_VERBOSE_REPLACEMENTS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"^(?:was\s+)?responsible\s+for\s+", re.I), ""),
    (re.compile(r"^(?:tasked\s+with|worked\s+on)\s+", re.I), ""),
    (re.compile(r"^worked\s+closely\s+with\s+(?:the\s+)?(?:team|cross-functional\s+teams?)\s+to\s+", re.I), "Collaborated to "),
    (re.compile(r"\bsuccessfully\s+(?=[a-z]+ed\b)", re.I), ""),
    (re.compile(r"\beffectively\s+(?=[a-z]+ed\b)", re.I), ""),
    (re.compile(r"\bin\s+order\s+to\b", re.I), "to"),
    (re.compile(r"\bwith\s+the\s+help\s+of\b", re.I), "using"),
    (re.compile(r"\bmaking\s+use\s+of\b", re.I), "using"),
    (re.compile(r"\butilizing\b", re.I), "using"),
    (re.compile(r"\bleveraging\b", re.I), "using"),
    (re.compile(r"\ba\s+wide\s+(?:variety|range)\s+of\b", re.I), "various"),
    (re.compile(r"\bon\s+a\s+(?:daily|regular)\s+basis\b", re.I), ""),
    (re.compile(r"\bas\s+part\s+of\s+(?:my\s+)?daily\s+(?:duties|responsibilities|work)\b", re.I), ""),
    (re.compile(r",?\s*\bensuring\s+(?:high\s+quality|smooth\s+operation|better\s+user\s+experience|overall\s+reliability)\b\.?$", re.I), "."),
    (re.compile(r",?\s*\bwhich\s+(?:helped\s+to\s+)?improved?\s+overall\s+(?:efficiency|quality|workflow)\b\.?$", re.I), "."),
)


def _condense_text_preserving_evidence(text: str) -> str:
    """Shorten wordy filler phrasing strictly when all technical tokens and numbers survive."""
    orig = re.sub(r"\s+", " ", str(text or "")).strip()
    if not orig:
        return ""
    orig_techs, orig_nums = _extract_tech_and_nums(orig)
    cand = orig
    for pat, repl in _VERBOSE_REPLACEMENTS:
        cand = pat.sub(repl, cand)
    cand = re.sub(r"\s+", " ", cand).strip(" ,;")
    if cand and cand[0].islower():
        cand = cand[0].upper() + cand[1:]
    if orig.endswith(".") and cand and not cand.endswith((".", "!", "?")):
        cand += "."
    new_techs, new_nums = _extract_tech_and_nums(cand)
    if not orig_techs.issubset(new_techs) or not orig_nums.issubset(new_nums):
        return orig
    return cand if len(cand) >= 12 else orig


def _trim_overlong_bullet_tail(text: str, pdf: FPDF, avail_w: float, font_pt: float, lh: float, target_max_lines: int = 2) -> str:
    """Condense a 3+ line bullet by trimming trailing non-technical filler clauses safely."""
    orig = str(text or "").strip()
    if not orig:
        return orig
    lines = _wrap_text_lines(pdf, orig, "", font_pt, avail_w, lh)
    if len(lines) <= target_max_lines:
        return orig

    orig_techs, orig_nums = _extract_tech_and_nums(orig)
    # Try stripping trailing parenthetical filler or trailing clause after ';' / ', which' / ', while'
    for sep_pat in (
        r"\s*;\s*[^;]{12,}$",
        r",\s+(?:while|thereby|ensuring|allowing|helping)\s+[^,]{12,}$",
        r"\s+\([^)]{12,}\)\.?$",
    ):
        cand = re.sub(sep_pat, ".", orig, flags=re.I).strip()
        cand = re.sub(r"\.\.+", ".", cand)
        if cand == orig or len(cand) < 20:
            continue
        new_techs, new_nums = _extract_tech_and_nums(cand)
        if orig_techs.issubset(new_techs) and orig_nums.issubset(new_nums):
            new_lines = _wrap_text_lines(pdf, cand, "", font_pt, avail_w, lh)
            if len(new_lines) < len(lines):
                return cand
    return orig


def _condense_summary_preserving_evidence(summary: str, pdf: FPDF, avail_w: float, font_pt: float, lh: float) -> str:
    """Condense overly long (>3 line) summary while keeping role and all technical keywords."""
    orig = re.sub(r"\s+", " ", str(summary or "")).strip()
    if not orig:
        return ""
    lines = _wrap_text_lines(pdf, orig, "", font_pt, avail_w, lh)
    if len(lines) <= 3:
        return orig

    orig_techs, orig_nums = _extract_tech_and_nums(orig)
    condensed = _condense_text_preserving_evidence(orig)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", condensed) if s.strip()]
    if len(sentences) >= 3:
        cand = " ".join(sentences[:2])
        nt, nn = _extract_tech_and_nums(cand)
        if orig_techs.issubset(nt) and orig_nums.issubset(nn):
            return cand
    return condensed


def _deduplicate_entry_bullets(bullets: List[str]) -> List[str]:
    """Remove near-duplicate bullets whose tokens/techs are already covered by a richer sibling."""
    if len(bullets) <= 1:
        return bullets
    kept: List[str] = []
    for b in bullets:
        b_techs, b_nums = _extract_tech_and_nums(b)
        b_words = {w for w in re.findall(r"[a-z0-9]+", b.lower()) if len(w) > 2}
        is_redundant = False
        for idx, ex in enumerate(kept):
            ex_techs, ex_nums = _extract_tech_and_nums(ex)
            ex_words = {w for w in re.findall(r"[a-z0-9]+", ex.lower()) if len(w) > 2}
            if not b_words or not ex_words:
                continue
            inter = len(b_words & ex_words)
            union = len(b_words | ex_words)
            jacc = inter / union if union else 0.0
            if jacc >= 0.68 and b_techs.issubset(ex_techs) and b_nums.issubset(ex_nums):
                is_redundant = True
                break
            if jacc >= 0.68 and ex_techs.issubset(b_techs) and ex_nums.issubset(b_nums) and len(b) > len(ex):
                kept[idx] = b
                is_redundant = True
                break
        if not is_redundant:
            kept.append(b)
    return kept


def _score_text_jd_evidence(text: str, jd_skills_low: Set[str]) -> float:
    """Rank bullet/item value using JD skill overlap + verified technical density (no hardcoding)."""
    techs, nums = _extract_tech_and_nums(text)
    jd_hits = len(techs & jd_skills_low)
    return (jd_hits * 4.0) + (len(techs) * 1.5) + (len(nums) * 0.8) + min(1.0, len(text) / 140.0)


def _rank_drop_lowest_bullets(bullets: List[str], cap: int, jd_skills_low: Set[str]) -> Tuple[List[str], List[str]]:
    """Keep top-`cap` bullets in original relative order based on JD relevance and technical evidence."""
    if len(bullets) <= cap or cap < 1:
        return bullets, []
    scored = [(_score_text_jd_evidence(b, jd_skills_low), -idx, idx, b) for idx, b in enumerate(bullets)]
    scored.sort(reverse=True)
    keep_idxs = sorted(x[2] for x in scored[:cap])
    kept = [bullets[i] for i in keep_idxs]
    dropped = [bullets[i] for i in range(len(bullets)) if i not in set(keep_idxs)]
    return kept, dropped


# -----------------------------------------------------------------------------
# Controlled 4-Level + Evidence-Safe Optimization Ladder
# -----------------------------------------------------------------------------

def optimize_resume_layout(
    canonical_resume: Dict[str, Any],
    *,
    template: str = "Modern Clean",
    max_height_mm: Optional[float] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Optimize resume layout and efficiency strictly within readability bounds.

    Priority order:
      Pre-pass: Hygiene (blank lines, empty skill categories, cross-category duplicates).
      Level 1:  Remove unnecessary whitespace & compact header rows.
      Level 2:  Improve content efficiency (dedup, strip verbosity preserving evidence).
      Level 3:  Adjust layout spacing, line heights, and margins within safe limits.
      Level 4:  Controlled typography adjustments maintaining clear hierarchy above floors.
      Level 5:  JD-ranked secondary deprioritization (excess 4th project, excess bullets, tail skills)
                while strictly preserving contact, education, employers/roles, and core evidence.
      Overflow: Stop before breaking readability; return structured layout_warning.
    """
    res = copy.deepcopy(canonical_resume or {})
    if isinstance(res.get("categorized_skills"), dict):
        res["categorized_skills"] = _clean_skill_categories(res["categorized_skills"])

    # Normalize whitespace inside bullets/summary cleanly without changing facts
    if isinstance(res.get("summary"), str):
        res["summary"] = re.sub(r"\s+", " ", res["summary"]).strip()
    for exp in (res.get("experience") or []):
        if isinstance(exp, dict) and isinstance(exp.get("bullets"), list):
            exp["bullets"] = [re.sub(r"\s+", " ", str(b)).strip() for b in exp["bullets"] if str(b).strip()]
    for prj in (res.get("projects") or []):
        if isinstance(prj, dict) and isinstance(prj.get("bullets"), list):
            prj["bullets"] = [re.sub(r"\s+", " ", str(b)).strip() for b in prj["bullets"] if str(b).strip()]

    jd = jd_analysis or {}
    jd_skills_low: Set[str] = {
        str(s).lower()
        for s in (
            list(jd.get("mandatory_skills") or [])
            + list(jd.get("preferred_skills") or [])
            + list(jd.get("all_skills") or [])
        )
        if str(s).strip()
    }
    if not jd_skills_low and isinstance(res.get("role_title"), str):
        rt_techs, _ = _extract_tech_and_nums(res["role_title"])
        jd_skills_low.update(rt_techs)

    layout = get_initial_layout(template=template, constraints=constraints)
    steps_attempted: List[str] = []
    condensed_items: List[str] = []
    deprioritized_items: List[str] = []

    def _effective_budget(cfg: Dict[str, Any]) -> float:
        page_avail = constraints.page_height_mm - cfg["margin_top"] - cfg["margin_bottom"]
        if max_height_mm is not None:
            return min(float(max_height_mm), page_avail)
        return page_avail

    def _evaluate(cfg: Dict[str, Any]) -> Tuple[Dict[str, Any], float, float]:
        clamped = clamp_layout_to_constraints(cfg, constraints)
        plan = _build_render_plan(res, clamped, constraints)
        budget = _effective_budget(clamped)
        return plan, plan["content_height_mm"], round(max(0.0, plan["content_height_mm"] - budget), 2)

    plan, curr_h, excess = _evaluate(layout)
    if excess <= 0.0:
        layout["fit_status"] = "fitted_comfortable"
        layout["optimization_report"] = {
            "fit_status": "fitted_comfortable",
            "steps_attempted": [],
            "condensed_items": [],
            "deprioritized_items": [],
            "content_height_mm": curr_h,
            "available_height_mm": _effective_budget(layout),
            "section_heights_mm": plan["section_heights_mm"],
        }
        layout["layout_warning"] = None
        return res, layout

    # Level 1: Remove unnecessary whitespace & pack compact header
    steps_attempted.append("Level 1: Whitespace normalization & compact header packing")
    layout["compact_header"] = True
    layout["bullet_gap"] = 0.2
    layout["header_rule_gap"] = 1.25
    layout["section_header_gap"] = 1.55
    layout["item_margin"] = min(layout["item_margin"], 1.45)
    layout["section_margin"] = min(layout["section_margin"], 2.3)
    layout = clamp_layout_to_constraints(layout, constraints)
    plan, curr_h, excess = _evaluate(layout)

    # Level 2: Improve content efficiency without losing evidence
    if excess > 0.0:
        steps_attempted.append("Level 2: Evidence-preserving deduplication & verbosity condensation")
        measure_pdf = _new_measure_pdf(layout, constraints)
        avail_w = constraints.page_width_mm - layout["margin_left"] - layout["margin_right"]

        if isinstance(res.get("summary"), str) and res["summary"]:
            new_sum = _condense_summary_preserving_evidence(
                res["summary"], measure_pdf, avail_w, layout["font_size_body"], layout["line_height_body"]
            )
            if new_sum != res["summary"]:
                condensed_items.append("Summary condensed")
                res["summary"] = new_sum

        for exp in (res.get("experience") or []):
            if not isinstance(exp, dict):
                continue
            orig_bs = list(exp.get("bullets") or [])
            dedup_bs = _deduplicate_entry_bullets(orig_bs)
            if len(dedup_bs) < len(orig_bs):
                condensed_items.append(f"Deduplicated {len(orig_bs) - len(dedup_bs)} overlapping bullet(s) in {exp.get('company') or 'experience'}")
            new_bs = []
            for b in dedup_bs:
                c_b = _condense_text_preserving_evidence(b)
                c_b = _trim_overlong_bullet_tail(
                    c_b, measure_pdf, avail_w - 3.5, layout["font_size_body"], layout["line_height_body"], target_max_lines=2
                )
                if c_b != b:
                    condensed_items.append(f"Condensed verbose bullet in {exp.get('company') or 'experience'}")
                new_bs.append(c_b)
            exp["bullets"] = new_bs

        for prj in (res.get("projects") or []):
            if not isinstance(prj, dict):
                continue
            orig_bs = list(prj.get("bullets") or [])
            dedup_bs = _deduplicate_entry_bullets(orig_bs)
            new_bs = []
            for b in dedup_bs:
                c_b = _condense_text_preserving_evidence(b)
                c_b = _trim_overlong_bullet_tail(
                    c_b, measure_pdf, avail_w - 3.5, layout["font_size_body"], layout["line_height_body"], target_max_lines=2
                )
                if c_b != b:
                    condensed_items.append(f"Condensed verbose bullet in {prj.get('name') or 'project'}")
                new_bs.append(c_b)
            prj["bullets"] = new_bs

        plan, curr_h, excess = _evaluate(layout)

    # Level 3: Adjust layout dimensions within safe limits (2 progressive steps)
    if excess > 0.0:
        steps_attempted.append("Level 3: Safe layout dimensions & margin adjustment")
        dim_steps = [
            {
                "margin_left": 10.2,
                "margin_right": 10.2,
                "margin_top": 10.0,
                "margin_bottom": 9.5,
                "section_margin": 2.0,
                "item_margin": 1.25,
                "section_header_gap": 1.35,
                "line_height_body": 4.15,
            },
            {
                "margin_left": constraints.min_margin_left,
                "margin_right": constraints.min_margin_right,
                "margin_top": constraints.min_margin_top,
                "margin_bottom": constraints.min_margin_bottom,
                "section_margin": constraints.min_section_margin,
                "item_margin": constraints.min_item_margin,
                "section_header_gap": constraints.min_section_header_gap,
                "bullet_gap": constraints.min_bullet_gap,
                "header_rule_gap": constraints.min_header_rule_gap,
                "line_height_body": 3.95,
            },
        ]
        for ds in dim_steps:
            for k, v in ds.items():
                layout[k] = min(layout[k], v)
            layout = clamp_layout_to_constraints(layout, constraints)
            plan, curr_h, excess = _evaluate(layout)
            if excess <= 0.0:
                break

    # Level 4: Controlled typography adjustments within readability hierarchy limits
    if excess > 0.0:
        steps_attempted.append("Level 4: Controlled typography adjustment within readability minimums")
        typo_steps = [
            {
                "font_size_body": 8.8,
                "font_size_entry_title": 9.1,
                "font_size_company": 9.5,
                "font_size_section": 10.0,
                "font_size_role": 9.5,
                "font_size_name": 16.5,
                "font_size_meta": 8.4,
                "line_height_body": 4.0,
            },
            {
                "font_size_body": 8.5,
                "font_size_entry_title": 8.9,
                "font_size_company": 9.2,
                "font_size_section": 9.7,
                "font_size_role": 9.2,
                "font_size_name": 15.5,
                "font_size_meta": 8.1,
                "line_height_body": 3.90,
            },
            {
                "font_size_body": constraints.min_font_body,
                "font_size_entry_title": constraints.min_font_entry_title,
                "font_size_company": constraints.min_font_company,
                "font_size_section": constraints.min_font_section,
                "font_size_role": constraints.min_font_role,
                "font_size_name": constraints.min_font_name,
                "font_size_meta": constraints.min_font_meta,
                "line_height_body": constraints.min_line_height_body,
            },
        ]
        for ts in typo_steps:
            for k, v in ts.items():
                layout[k] = min(layout[k], v)
            layout = clamp_layout_to_constraints(layout, constraints)
            plan, curr_h, excess = _evaluate(layout)
            if excess <= 0.0:
                break

    # Level 5: Safe JD-ranked secondary deprioritization (never removes contact, education, employers, or core skills)
    if excess > 0.0:
        steps_attempted.append("Level 5: JD-ranked secondary bullet/project deprioritization")
        # 5a: If >3 projects, deprioritize lowest-relevance projects beyond top 3
        projs = res.get("projects") or []
        if len(projs) > 3:
            kept_p = projs[:3]
            dropped_p = projs[3:]
            res["projects"] = kept_p
            rep = res.get("project_selection_report")
            if isinstance(rep, dict):
                dropped_names = {d.get("name") for d in dropped_p if isinstance(d, dict)}
                if isinstance(rep.get("selected"), list):
                    rep["selected"] = [s for s in rep["selected"] if s.get("name") not in dropped_names]
                excl = rep.setdefault("excluded", [])
                for d in dropped_p:
                    if isinstance(d, dict):
                        excl.append({
                            "name": d.get("name", ""),
                            "stack": d.get("stack", ""),
                            "score": d.get("_selection_score", 0.0),
                            "dimensions": d.get("_selection_dimensions", {}),
                            "reason": "Deprioritized by 1-page layout optimizer after whitespace, condensation, margin, and font passes.",
                            "evidence_tier": "moderate",
                        })
            for d in dropped_p:
                if isinstance(d, dict):
                    deprioritized_items.append(f"Project omitted: {d.get('name', 'Project')}")
            plan, curr_h, excess = _evaluate(layout)

        # 5b: Cap secondary project bullets (<=2) first, then primary project (>3 -> 3) and experience (>5 -> 5)
        if excess > 0.0:
            for p_idx, prj in enumerate(res.get("projects") or []):
                p_cap = 3 if p_idx == 0 else 2
                if isinstance(prj, dict) and len(prj.get("bullets") or []) > p_cap:
                    kept, dropped = _rank_drop_lowest_bullets(prj["bullets"], p_cap, jd_skills_low)
                    prj["bullets"] = kept
                    if dropped:
                        deprioritized_items.append(f"Trimmed {len(dropped)} secondary bullet(s) in {prj.get('name') or 'project'}")
            plan, curr_h, excess = _evaluate(layout)
            if excess > 0.0:
                projs = res.get("projects") or []
                if projs and isinstance(projs[0], dict) and len(projs[0].get("bullets") or []) > 2:
                    kept, dropped = _rank_drop_lowest_bullets(projs[0]["bullets"], 2, jd_skills_low)
                    projs[0]["bullets"] = kept
                    if dropped:
                        deprioritized_items.append(f"Trimmed {len(dropped)} secondary bullet(s) in {projs[0].get('name') or 'project'}")
            for exp in (res.get("experience") or []):
                if isinstance(exp, dict) and len(exp.get("bullets") or []) > 5:
                    kept, dropped = _rank_drop_lowest_bullets(exp["bullets"], 5, jd_skills_low)
                    exp["bullets"] = kept
                    if dropped:
                        deprioritized_items.append(f"Trimmed {len(dropped)} secondary bullet(s) in {exp.get('company') or 'experience'}")
            plan, curr_h, excess = _evaluate(layout)

        # 5c: Under extreme 1-page pressure, cap experience bullets (5 -> 4 -> 3, never below 1)
        if excess > 0.0:
            for exp in (res.get("experience") or []):
                if isinstance(exp, dict) and len(exp.get("bullets") or []) > 3:
                    kept, dropped = _rank_drop_lowest_bullets(exp["bullets"], 3, jd_skills_low)
                    exp["bullets"] = kept
                    if dropped:
                        deprioritized_items.append(f"Trimmed {len(dropped)} trailing bullet(s) in {exp.get('company') or 'experience'}")
            plan, curr_h, excess = _evaluate(layout)

        # 5d: Compact wrapped skill lines (>5 items) keeping JD-matched items first
        if excess > 0.0 and isinstance(res.get("categorized_skills"), dict):
            compacted_sk: Dict[str, str] = {}
            for sk_cat, sk_val in res["categorized_skills"].items():
                items = [x.strip() for x in str(sk_val or "").split(",") if x.strip()]
                if len(items) > 5:
                    jd_first = [it for it in items if it.lower() in jd_skills_low]
                    non_jd = [it for it in items if it.lower() not in jd_skills_low]
                    ordered = jd_first + non_jd
                    items = ordered[:max(5, len(jd_first))]
                    if len(ordered) > len(items):
                        deprioritized_items.append(f"Trimmed {len(ordered) - len(items)} non-JD skill(s) from {sk_cat}")
                if items:
                    compacted_sk[sk_cat] = ", ".join(items)
            res["categorized_skills"] = compacted_sk
            plan, curr_h, excess = _evaluate(layout)

    # Final fit vs structured overflow evaluation
    budget = _effective_budget(layout)
    if excess <= 0.0:
        fit_status = "fitted_optimized" if steps_attempted else "fitted_comfortable"
        layout["allow_two_pages"] = False
        layout["fit_status"] = fit_status
        layout["layout_warning"] = None
    else:
        fit_status = "overflow_unavoidable"
        layout["allow_two_pages"] = True
        layout["fit_status"] = fit_status

        sec_h = plan["section_heights_mm"]
        ranked_secs = sorted(
            ((k, v) for k, v in sec_h.items() if v > 0),
            key=lambda kv: kv[1],
            reverse=True,
        )
        suggestions: List[str] = []
        if res.get("summary") and sec_h.get("summary", 0) > 24.0:
            suggestions.append("Shorten Professional Summary to 2–3 concise lines.")
        for exp in (res.get("experience") or []):
            if isinstance(exp, dict) and len(exp.get("bullets") or []) > 2:
                suggestions.append(f"Trim extra bullets under {exp.get('company') or exp.get('role') or 'Experience'} ({len(exp['bullets'])} bullets).")
        if len(res.get("projects") or []) > 2:
            suggestions.append(f"Reduce Selected Projects from {len(res['projects'])} to 2 most relevant projects.")
        if sec_h.get("skills", 0) > 32.0:
            suggestions.append("Consolidate Technical Skills categories or prune secondary tools.")

        layout["layout_warning"] = {
            "status": "overflow_unavoidable",
            "message": (
                f"Resume content requires {curr_h:.1f} mm, exceeding readable 1-page capacity "
                f"({budget:.1f} mm) by {excess:.1f} mm without breaching minimum typography ({constraints.min_font_body} pt)."
            ),
            "excess_mm": excess,
            "required_height_mm": curr_h,
            "available_height_mm": budget,
            "overflowing_sections": [
                {"section": s, "height_mm": h, "share_pct": round((h / curr_h) * 100.0, 1) if curr_h else 0.0}
                for s, h in ranked_secs[:4]
            ],
            "steps_attempted": list(steps_attempted),
            "condensable_suggestions": suggestions[:5],
        }

    layout["optimization_report"] = {
        "fit_status": fit_status,
        "steps_attempted": list(steps_attempted),
        "condensed_items": list(dict.fromkeys(condensed_items)),
        "deprioritized_items": list(dict.fromkeys(deprioritized_items)),
        "content_height_mm": curr_h,
        "available_height_mm": budget,
        "overflow_mm": excess,
        "section_heights_mm": plan["section_heights_mm"],
    }
    return res, layout


# -----------------------------------------------------------------------------
# Adaptive FPDF Renderer (Consumes Identical Pre-Measured Plan)
# -----------------------------------------------------------------------------

def render_resume_pdf(
    canonical_resume: Dict[str, Any],
    layout: Optional[Dict[str, Any]] = None,
    *,
    template: str = "Modern Clean",
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> bytes:
    """Render an ATS-friendly resume PDF using pre-measured exact layout primitives."""
    _, tpl_cfg = resolve_template_style(template)
    c_head = tpl_cfg["c_head"]
    c_accent = tpl_cfg["c_accent"]
    c_rule = tpl_cfg["c_rule"]
    c_text = tpl_cfg.get("c_text", (30, 41, 59))
    c_meta = tpl_cfg.get("c_meta", (71, 85, 105))

    plan = _build_render_plan(canonical_resume, get_initial_layout(template, layout, constraints), constraints)
    cfg = plan["layout"]
    printable_w = plan["printable_width_mm"]
    bullet_indent = plan["bullet_indent_mm"]
    allow_multi = bool(cfg.get("allow_two_pages"))

    pdf = FPDF(format=(constraints.page_width_mm, constraints.page_height_mm))
    pdf.set_margins(cfg["margin_left"], cfg["margin_top"], cfg["margin_right"])
    pdf.set_auto_page_break(auto=allow_multi, margin=cfg["margin_bottom"])
    pdf.add_page()

    page_bottom_y = constraints.page_height_mm - cfg["margin_bottom"]

    def _ensure_space(needed_h: float) -> None:
        if allow_multi and (pdf.get_y() + needed_h > page_bottom_y):
            pdf.add_page()

    def _draw_section_header(title: str, min_content_h: float) -> None:
        _ensure_space(cfg["line_height_section"] + cfg["section_header_gap"] + min_content_h)
        pdf.set_font("Helvetica", "B", cfg["font_size_section"])
        pdf.set_text_color(*c_head)
        pdf.cell(printable_w, cfg["line_height_section"], sanitize_pdf_text(title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(*c_rule)
        pdf.set_line_width(0.25)
        y_line = pdf.get_y()
        pdf.line(cfg["margin_left"], y_line, constraints.page_width_mm - cfg["margin_right"], y_line)
        pdf.ln(cfg["section_header_gap"])

    def _draw_bullet(lines: List[str], lh: float) -> None:
        if not lines:
            return
        _ensure_space(len(lines) * lh)
        y0 = pdf.get_y()
        pdf.set_xy(cfg["margin_left"], y0)
        pdf.set_font("Helvetica", "", cfg["font_size_body"])
        pdf.set_text_color(*c_text)
        pdf.cell(bullet_indent - 0.3, lh, "-", new_x="RIGHT", new_y="TOP")
        pdf.set_xy(cfg["margin_left"] + bullet_indent, y0)
        pdf.multi_cell(printable_w - bullet_indent, lh, "\n".join(lines), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(cfg["bullet_gap"])

    # 1. Header
    hdr = plan["header"]
    if hdr["name_lines"]:
        pdf.set_font("Helvetica", "B", cfg["font_size_name"])
        pdf.set_text_color(*c_head)
        pdf.multi_cell(printable_w, hdr["lh_name"], "\n".join(hdr["name_lines"]), align="C", new_x="LMARGIN", new_y="NEXT")

    if hdr["role_lines"]:
        pdf.set_font("Helvetica", "B", cfg["font_size_role"])
        pdf.set_text_color(*c_accent)
        pdf.multi_cell(printable_w, hdr["lh_role"], "\n".join(hdr["role_lines"]), align="C", new_x="LMARGIN", new_y="NEXT")

    for crow in hdr["contact_rows"]:
        row_y = pdf.get_y()
        start_x = max(
            cfg["margin_left"],
            cfg["margin_left"] + max(0.0, (printable_w - crow["total_w"]) / 2.0),
        )
        pdf.set_xy(start_x, row_y)
        fs_c = crow["font_size"]
        lh_c = crow["line_h"]
        for idx, ((s_lbl, s_uri), seg_w) in enumerate(zip(crow["segs"], crow["widths"])):
            if idx > 0:
                pdf.set_font("Helvetica", "", fs_c)
                pdf.set_text_color(*c_meta)
                pdf.cell(crow["sep_w"], lh_c, crow["sep_txt"], new_x="RIGHT", new_y="TOP")
            if s_uri:
                is_mailto = s_uri.startswith("mailto:")
                pdf.set_font("Helvetica", "" if is_mailto else "U", fs_c)
                pdf.set_text_color(*(c_meta if is_mailto else c_accent))
                pdf.cell(seg_w, lh_c, s_lbl, link=s_uri, new_x="RIGHT", new_y="TOP")
            else:
                pdf.set_font("Helvetica", "", fs_c)
                pdf.set_text_color(*c_meta)
                pdf.cell(seg_w, lh_c, s_lbl, new_x="RIGHT", new_y="TOP")
        pdf.set_xy(cfg["margin_left"], row_y + lh_c)

    pdf.ln(cfg["header_rule_gap"])
    pdf.set_draw_color(*c_rule)
    pdf.set_line_width(0.35)
    pdf.line(cfg["margin_left"], pdf.get_y(), constraints.page_width_mm - cfg["margin_right"], pdf.get_y())
    pdf.ln(cfg["section_margin"])

    lh_body = cfg["line_height_body"]
    active_sections = plan["sections_order"]

    # 2. Professional Summary
    if plan["summary_lines"]:
        _draw_section_header("PROFESSIONAL SUMMARY", lh_body)
        pdf.set_font("Helvetica", "", cfg["font_size_body"])
        pdf.set_text_color(*c_text)
        pdf.multi_cell(printable_w, lh_body, "\n".join(plan["summary_lines"]), new_x="LMARGIN", new_y="NEXT")
        if active_sections[-1] != "summary":
            pdf.ln(cfg["section_margin"])

    # 3. Technical Skills
    if plan["skill_rows"]:
        _draw_section_header("TECHNICAL SKILLS", plan["skill_rows"][0]["line_h"])
        for srow in plan["skill_rows"]:
            lh_s = srow["line_h"]
            if srow["mode"] == "inline":
                _ensure_space(len(srow["val_lines"]) * lh_s)
                row_y = pdf.get_y()
                pdf.set_xy(cfg["margin_left"], row_y)
                pdf.set_font("Helvetica", "B", srow["font_label"])
                pdf.set_text_color(*c_accent)
                pdf.cell(srow["label_w"], lh_s, srow["label"], new_x="RIGHT", new_y="TOP")
                pdf.set_font("Helvetica", "", cfg["font_size_body"])
                pdf.set_text_color(*c_text)
                for l_idx, val_ln in enumerate(srow["val_lines"]):
                    if l_idx > 0:
                        pdf.set_x(cfg["margin_left"] + srow["label_w"])
                    pdf.cell(printable_w - srow["label_w"], lh_s, val_ln, new_x="LMARGIN", new_y="NEXT")
            else:
                _ensure_space((len(srow["label_lines"]) + len(srow["val_lines"])) * lh_s)
                pdf.set_font("Helvetica", "B", srow["font_label"])
                pdf.set_text_color(*c_accent)
                pdf.multi_cell(printable_w, lh_s, "\n".join(srow["label_lines"]), new_x="LMARGIN", new_y="NEXT")
                pdf.set_font("Helvetica", "", cfg["font_size_body"])
                pdf.set_text_color(*c_text)
                for val_ln in srow["val_lines"]:
                    pdf.set_x(cfg["margin_left"] + 4.0)
                    pdf.cell(printable_w - 4.0, lh_s, val_ln, new_x="LMARGIN", new_y="NEXT")
        if active_sections[-1] != "skills":
            pdf.ln(cfg["section_margin"])

    # 4. Professional Experience
    if plan["experience_plans"]:
        first_exp = plan["experience_plans"][0]
        _draw_section_header("PROFESSIONAL EXPERIENCE", min(first_exp["height_mm"], 16.0))
        for idx, ep in enumerate(plan["experience_plans"]):
            min_head_h = (
                len(ep["company_lines"]) * ep["lh_comp"]
                + len(ep["role_lines"]) * ep["lh_role"]
                + len(ep["meta_lines"]) * ep["lh_meta"]
            )
            _ensure_space(min_head_h + (lh_body if ep["bullets"] else 0.0))
            if ep["company_lines"]:
                pdf.set_font("Helvetica", "B", cfg["font_size_company"])
                pdf.set_text_color(*c_head)
                pdf.multi_cell(printable_w, ep["lh_comp"], "\n".join(ep["company_lines"]), new_x="LMARGIN", new_y="NEXT")
            if ep["role_lines"]:
                pdf.set_font("Helvetica", "B", cfg["font_size_entry_title"])
                pdf.set_text_color(*c_accent)
                pdf.multi_cell(printable_w, ep["lh_role"], "\n".join(ep["role_lines"]), new_x="LMARGIN", new_y="NEXT")
            if ep["meta_lines"]:
                pdf.set_font("Helvetica", "I", cfg["font_size_meta"])
                pdf.set_text_color(*c_meta)
                pdf.multi_cell(printable_w, ep["lh_meta"], "\n".join(ep["meta_lines"]), new_x="LMARGIN", new_y="NEXT")
            if ep["bullets"]:
                pdf.ln(0.35)
                for bp in ep["bullets"]:
                    _draw_bullet(bp, lh_body)
            if idx < len(plan["experience_plans"]) - 1:
                pdf.ln(cfg["item_margin"])
        if active_sections[-1] != "experience":
            pdf.ln(cfg["section_margin"])

    # 5. Selected Projects
    if plan["project_plans"]:
        first_pr = plan["project_plans"][0]
        _draw_section_header("SELECTED PROJECTS", min(first_pr["height_mm"], 15.0))
        for idx, pp in enumerate(plan["project_plans"]):
            min_ph = (len(pp["title_lines"]) * pp["lh_ptitle"]) + (lh_body if pp["bullets"] else 0.0)
            _ensure_space(min_ph)
            if pp["hdr_mode"] == "inline":
                row_y = pdf.get_y()
                pdf.set_xy(cfg["margin_left"], row_y)
                pdf.set_font("Helvetica", "B", cfg["font_size_entry_title"])
                pdf.set_text_color(*c_head)
                pdf.cell(pp["title_w"], pp["lh_ptitle"], pp["title_lines"][0], new_x="RIGHT", new_y="TOP")
                if pp["stack_lines"]:
                    pdf.set_font("Helvetica", "I", pp["fs_stack"])
                    pdf.set_text_color(*c_meta)
                    rem_w = max(10.0, constraints.page_width_mm - cfg["margin_right"] - pdf.get_x())
                    pdf.cell(rem_w, pp["lh_ptitle"], pp["stack_lines"][0], new_x="LMARGIN", new_y="NEXT", align="R")
                else:
                    pdf.set_xy(cfg["margin_left"], row_y + pp["lh_ptitle"])
            else:
                pdf.set_font("Helvetica", "B", cfg["font_size_entry_title"])
                pdf.set_text_color(*c_head)
                pdf.multi_cell(printable_w, pp["lh_ptitle"], "\n".join(pp["title_lines"]), new_x="LMARGIN", new_y="NEXT")
                if pp["stack_lines"]:
                    pdf.set_font("Helvetica", "I", pp["fs_stack"])
                    pdf.set_text_color(*c_meta)
                    pdf.multi_cell(printable_w, pp["lh_stack"], "\n".join(pp["stack_lines"]), new_x="LMARGIN", new_y="NEXT")

            for lrow in pp["link_rows"]:
                row_y = pdf.get_y()
                pdf.set_xy(cfg["margin_left"], row_y)
                for seg_idx, (slbl, suri, sw) in enumerate(lrow["segs"]):
                    if seg_idx > 0:
                        pdf.set_font("Helvetica", "", pp["fs_link"])
                        pdf.set_text_color(*c_meta)
                        pdf.cell(lrow["sep_w"], pp["lh_link"], lrow["sep"], new_x="RIGHT", new_y="TOP")
                    pdf.set_font("Helvetica", "U", pp["fs_link"])
                    pdf.set_text_color(*c_accent)
                    pdf.cell(sw, pp["lh_link"], slbl, link=suri, new_x="RIGHT", new_y="TOP")
                pdf.set_xy(cfg["margin_left"], row_y + pp["lh_link"])

            for bp in pp["bullets"]:
                _draw_bullet(bp, lh_body)
            if idx < len(plan["project_plans"]) - 1:
                pdf.ln(cfg["item_margin"])
        if active_sections[-1] != "projects":
            pdf.ln(cfg["section_margin"])

    # 6. Education
    if plan["education_plans"]:
        first_edu = plan["education_plans"][0]
        _draw_section_header("EDUCATION", min(first_edu["height_mm"], 14.0))
        for idx, ep in enumerate(plan["education_plans"]):
            _ensure_space(ep["height_mm"])
            if ep["deg_lines"]:
                pdf.set_font("Helvetica", "B", cfg["font_size_entry_title"])
                pdf.set_text_color(*c_head)
                pdf.multi_cell(printable_w, ep["lh_deg"], "\n".join(ep["deg_lines"]), new_x="LMARGIN", new_y="NEXT")
            if ep["meta_lines"]:
                pdf.set_font("Helvetica", "", cfg["font_size_body"])
                pdf.set_text_color(*c_meta)
                for mln in ep["meta_lines"]:
                    pdf.multi_cell(printable_w, ep["lh_meta"], mln, new_x="LMARGIN", new_y="NEXT")
            if ep["det_lines"]:
                pdf.set_font("Helvetica", "I", ep["fs_det"])
                pdf.set_text_color(*c_meta)
                pdf.multi_cell(printable_w, ep["lh_det"], "\n".join(ep["det_lines"]), new_x="LMARGIN", new_y="NEXT")
            if idx < len(plan["education_plans"]) - 1:
                pdf.ln(cfg["item_margin"])

    return bytes(pdf.output())


# -----------------------------------------------------------------------------
# Post-Render PyMuPDF Quality Validation Layer
# -----------------------------------------------------------------------------

def validate_rendered_pdf(
    pdf_bytes: bytes,
    canonical_resume: Optional[Dict[str, Any]] = None,
    layout: Optional[Dict[str, Any]] = None,
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
) -> Dict[str, Any]:
    """Validate rendered PDF bytes for page count, boundaries, overlap, fonts, links, and evidence."""
    errors: List[str] = []
    warnings: List[str] = []
    boundary_violations: List[Dict[str, Any]] = []
    overlapping_blocks: List[Dict[str, Any]] = []
    font_violations: List[Dict[str, Any]] = []
    missing_sections: List[str] = []
    missing_evidence: List[str] = []
    missing_links: List[str] = []

    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        return {
            "passed": False,
            "page_count": 0,
            "min_font_pt_observed": 0.0,
            "max_x_pt": 0.0,
            "max_y_pt": 0.0,
            "missing_sections": [],
            "missing_evidence": [],
            "boundary_violations": [],
            "overlapping_blocks": [],
            "font_violations": [],
            "missing_links": [],
            "warnings": [],
            "errors": ["Invalid or empty PDF payload"],
        }

    cfg = clamp_layout_to_constraints(layout or DEFAULT_LAYOUT_PRESET, constraints)
    min_allowed_font = min(constraints.min_font_meta, constraints.min_font_body) - 0.15
    margin_l_pt = cfg["margin_left"] * MM_TO_PT
    margin_r_pt = cfg["margin_right"] * MM_TO_PT
    margin_t_pt = cfg["margin_top"] * MM_TO_PT
    margin_b_pt = cfg["margin_bottom"] * MM_TO_PT

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        page_count = doc.page_count
        if page_count != 1:
            errors.append(f"Expected 1 page, rendered {page_count} pages")

        all_text_pages: List[str] = []
        all_uris: Set[str] = set()
        min_font_seen: Optional[float] = None
        max_x_seen = 0.0
        max_y_seen = 0.0

        for p_idx in range(page_count):
            page = doc.load_page(p_idx)
            pw = float(page.rect.width)
            ph = float(page.rect.height)
            all_text_pages.append(page.get_text("text") or "")
            if page.get_images():
                errors.append(f"Embedded image found on page {p_idx + 1}; text-only ATS layout required")

            for lnk in page.get_links():
                uri = lnk.get("uri")
                rect = lnk.get("from")
                if uri:
                    all_uris.add(uri)
                if rect is not None:
                    if rect.width <= 0 or rect.height <= 0 or rect.x1 > pw + 1.0 or rect.y1 > ph + 1.0:
                        boundary_violations.append({
                            "page": p_idx + 1,
                            "type": "link_rect",
                            "uri": uri,
                            "bbox": (rect.x0, rect.y0, rect.x1, rect.y1),
                        })

            page_dict = page.get_text("dict")
            line_boxes: List[Tuple[float, float, float, float, str]] = []
            for blk in page_dict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    spans = ln.get("spans", [])
                    line_txt = "".join(sp.get("text", "") for sp in spans).strip()
                    if not line_txt:
                        continue
                    lb = ln.get("bbox", (0, 0, 0, 0))
                    line_boxes.append((float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3]), line_txt))
                    for sp in spans:
                        sp_txt = str(sp.get("text") or "")
                        if not sp_txt.strip():
                            continue
                        sz = float(sp.get("size") or 0.0)
                        if min_font_seen is None or sz < min_font_seen:
                            min_font_seen = sz
                        if sz < min_allowed_font:
                            font_violations.append({
                                "page": p_idx + 1,
                                "font_pt": round(sz, 2),
                                "min_pt": round(min_allowed_font, 2),
                                "text": sp_txt[:60],
                            })
                        bx0, by0, bx1, by1 = [float(v) for v in sp.get("bbox", (0, 0, 0, 0))]
                        max_x_seen = max(max_x_seen, bx1)
                        max_y_seen = max(max_y_seen, by1)
                        # Check page bounds + printable margins (with slight italic overhang tolerance)
                        if (
                            bx0 < max(0.0, margin_l_pt - 3.0)
                            or bx1 > min(pw, pw - margin_r_pt + 3.0)
                            or by0 < max(0.0, margin_t_pt - 4.0)
                            or by1 > min(ph, ph - margin_b_pt + 4.0)
                        ):
                            boundary_violations.append({
                                "page": p_idx + 1,
                                "type": "text_span",
                                "text": sp_txt[:60],
                                "bbox": (round(bx0, 1), round(by0, 1), round(bx1, 1), round(by1, 1)),
                                "bounds": (round(margin_l_pt, 1), round(margin_t_pt, 1), round(pw - margin_r_pt, 1), round(ph - margin_b_pt, 1)),
                            })

            # Pairwise line overlap check on this page
            for i in range(len(line_boxes)):
                ax0, ay0, ax1, ay1, atxt = line_boxes[i]
                for j in range(i + 1, len(line_boxes)):
                    bx0, by0, bx1, by1, btxt = line_boxes[j]
                    h_ov = min(ax1, bx1) - max(ax0, bx0)
                    v_ov = min(ay1, by1) - max(ay0, by0)
                    # Note: FPDF line descent/ascent padding between stacked lines can touch ~1.2pt; >2.2pt signals real text collision
                    if h_ov > 2.0 and v_ov > 2.2:
                        overlapping_blocks.append({
                            "page": p_idx + 1,
                            "a": atxt[:50],
                            "b": btxt[:50],
                            "h_overlap_pt": round(h_ov, 2),
                            "v_overlap_pt": round(v_ov, 2),
                        })

        full_text = "\n".join(all_text_pages)
        full_norm = re.sub(r"\s+", " ", full_text).strip()
        full_dehyphen = re.sub(r"-\s+", "-", full_norm)

        if boundary_violations:
            errors.append(f"{len(boundary_violations)} boundary/clipping violation(s) detected")
        if overlapping_blocks:
            errors.append(f"{len(overlapping_blocks)} overlapping text line(s) detected")
        if font_violations:
            errors.append(f"{len(font_violations)} span(s) below minimum font size")

        if canonical_resume:
            has_any_input = bool(
                str(canonical_resume.get("name") or "").strip()
                or str(canonical_resume.get("summary") or "").strip()
                or canonical_resume.get("categorized_skills")
                or canonical_resume.get("experience")
                or canonical_resume.get("projects")
                or canonical_resume.get("education")
            )
            if has_any_input and len(full_norm) < 10:
                errors.append("Extracted PDF text is unexpectedly empty")

            # Verify expected sections exist
            expected_sections: List[Tuple[str, bool]] = [
                ("PROFESSIONAL SUMMARY", bool(str(canonical_resume.get("summary") or "").strip())),
                ("TECHNICAL SKILLS", bool(_clean_skill_categories(canonical_resume.get("categorized_skills")))),
                ("PROFESSIONAL EXPERIENCE", bool(canonical_resume.get("experience"))),
                ("SELECTED PROJECTS", bool(canonical_resume.get("projects"))),
                ("EDUCATION", bool(canonical_resume.get("education"))),
            ]
            sec_positions: List[int] = []
            for sec_title, should_exist in expected_sections:
                if should_exist:
                    pos = full_text.find(sec_title)
                    if pos < 0:
                        missing_sections.append(sec_title)
                    else:
                        sec_positions.append(pos)
            if sec_positions != sorted(sec_positions):
                errors.append("Resume sections are not in logical reading order")

            # Verify key candidate evidence preserved (normalize wrapped whitespace & hyphens)
            full_norm_up = full_norm.upper()
            full_deh_up = full_dehyphen.upper()
            full_norm_low = full_norm.lower()
            full_deh_low = full_dehyphen.lower()

            cand_name = sanitize_pdf_text(str(canonical_resume.get("name") or "").strip()).upper()
            if cand_name and cand_name not in full_norm_up and cand_name not in full_deh_up:
                missing_evidence.append(f"name:{cand_name}")

            c_norm = normalize_contact_info(
                canonical_resume.get("contact") if isinstance(canonical_resume.get("contact"), dict) else {}
            )
            if c_norm.get("email") and sanitize_pdf_text(c_norm["email"]) not in full_norm and sanitize_pdf_text(c_norm["email"]) not in full_dehyphen:
                missing_evidence.append(f"email:{c_norm['email']}")
            if c_norm.get("email") and f"mailto:{c_norm['email']}" not in all_uris:
                missing_links.append(f"mailto:{c_norm['email']}")
            for slot in ("github", "linkedin", "portfolio"):
                if c_norm.get(slot) and c_norm[slot] not in all_uris:
                    missing_links.append(c_norm[slot])

            for exp in (canonical_resume.get("experience") or []):
                if not isinstance(exp, dict):
                    continue
                comp = sanitize_pdf_text(str(exp.get("company") or "").strip())
                if comp and comp.upper() not in full_norm_up and comp.upper() not in full_deh_up:
                    missing_evidence.append(f"company:{comp}")
                role = sanitize_pdf_text(str(exp.get("role") or "").strip())
                if role and role.lower() not in full_norm_low and role.lower() not in full_deh_low:
                    missing_evidence.append(f"role:{role}")

            for prj in (canonical_resume.get("projects") or []):
                if not isinstance(prj, dict):
                    continue
                pname = sanitize_pdf_text(str(prj.get("name") or "").strip())
                if pname and pname.upper() not in full_norm_up and pname.upper() not in full_deh_up:
                    missing_evidence.append(f"project:{pname}")
                plinks = sanitize_project_links(prj, contact_links=c_norm)
                for lkey in ("repo_url", "live_url"):
                    if plinks.get(lkey) and plinks[lkey] not in all_uris:
                        missing_links.append(plinks[lkey])

            norms = _get_normalizers()
            for edu in norms["normalize_education_entries"](canonical_resume.get("education") or [], sort_reverse_chrono=True):
                deg = sanitize_pdf_text(norms["format_education_degree_line"](edu))
                if deg and deg.lower() not in full_norm_low and deg.lower() not in full_deh_low:
                    missing_evidence.append(f"education:{deg}")
                inst = sanitize_pdf_text(str(edu.get("institution") or "").strip())
                if inst and inst.lower() not in full_norm_low and inst.lower() not in full_deh_low:
                    missing_evidence.append(f"institution:{inst}")

            # Check no consecutive empty headings
            present_titles = [t for t, ok in expected_sections if ok and t in full_text]
            for idx in range(len(present_titles) - 1):
                cur_t, nxt_t = present_titles[idx], present_titles[idx + 1]
                between = full_text.split(cur_t, 1)[1].split(nxt_t, 1)[0].strip()
                if not between:
                    errors.append(f"Empty section detected: {cur_t}")

            if missing_sections:
                errors.append(f"Missing sections: {', '.join(missing_sections)}")
            if missing_evidence:
                errors.append(f"Missing candidate evidence: {', '.join(missing_evidence[:5])}")
            if missing_links:
                errors.append(f"Missing hyperlink annotations: {', '.join(missing_links[:5])}")

        return {
            "passed": len(errors) == 0,
            "page_count": page_count,
            "min_font_pt_observed": round(min_font_seen or 0.0, 2),
            "max_x_pt": round(max_x_seen, 2),
            "max_y_pt": round(max_y_seen, 2),
            "missing_sections": missing_sections,
            "missing_evidence": missing_evidence,
            "boundary_violations": boundary_violations,
            "overlapping_blocks": overlapping_blocks,
            "font_violations": font_violations,
            "missing_links": missing_links,
            "warnings": warnings,
            "errors": errors,
        }
    finally:
        doc.close()


def verify_canonical_project_links(
    canonical_resume: Dict[str, Any],
    *,
    verify_links: bool = False,
    link_checker: Optional[Callable[..., Dict[str, Any]]] = None,
    link_check_results: Optional[Dict[str, Any]] = None,
    drop_dead_links: bool = True,
    keep_dead_urls: Optional[Any] = None,
    link_check_timeout: float = 5.0,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Verify project URLs via HEAD/GET, strip dead links by default, and gate live/deployed claims."""
    res = copy.deepcopy(canonical_resume or {})
    projs = res.get("projects") if isinstance(res.get("projects"), list) else []
    contact = normalize_contact_info(res.get("contact") if isinstance(res.get("contact"), dict) else {})

    should_check = bool(verify_links or link_checker is not None or link_check_results is not None)
    if not should_check or not projs:
        return res, {
            "checked": False,
            "results_by_url": {},
            "dead_links": [],
            "alive_urls": set(),
            "dead_urls": set(),
            "dropped_urls": [],
        }

    report = link_check_results or verify_project_links_http(
        projs,
        timeout=link_check_timeout,
        checker=link_checker,
        contact_links=contact,
    )
    results_by_url = report.get("results_by_url") or {}
    alive_norms = {normalize_url(u) for u in (report.get("alive_urls") or set()) if u}
    dead_norms = {normalize_url(u) for u in (report.get("dead_urls") or set()) if u}
    keep_norms = {normalize_url(u) for u in (keep_dead_urls or []) if u}
    dropped_urls: List[str] = []

    from core.resume_optimizer import sanitize_project_deployment_claims

    updated_projs: List[Dict[str, Any]] = []
    for prj in projs:
        if not isinstance(prj, dict):
            continue
        cp = copy.deepcopy(prj)
        plinks = sanitize_project_links(cp, contact_links=contact)
        repo_u = plinks.get("repo_url") or ""
        live_u = plinks.get("live_url") or ""

        if repo_u:
            nr = normalize_url(repo_u)
            if nr in dead_norms and drop_dead_links and nr not in keep_norms:
                dropped_urls.append(repo_u)
                cp["repo_url"] = ""

        live_is_alive = False
        if live_u:
            nl_u = normalize_url(live_u)
            if nl_u in alive_norms:
                live_is_alive = True
            elif nl_u in dead_norms:
                if drop_dead_links and nl_u not in keep_norms:
                    dropped_urls.append(live_u)
                    cp["live_url"] = ""
                    cp["demo_url"] = ""
                    cp["extra_live_urls"] = []
                else:
                    # Explicitly kept for display URL only, never claim deployed/live
                    cp["_omit_live_link"] = False
            else:
                cp["live_url"] = ""
                cp["demo_url"] = ""

        cp["_live_verified"] = live_is_alive
        cp = sanitize_project_deployment_claims(cp, live_verified=live_is_alive)
        updated_projs.append(cp)

    res["projects"] = updated_projs
    return res, {
        "checked": True,
        "results_by_url": results_by_url,
        "dead_links": list(report.get("dead_links") or []),
        "alive_urls": set(report.get("alive_urls") or set()),
        "dead_urls": set(report.get("dead_urls") or set()),
        "dropped_urls": dropped_urls,
    }


def generate_resume_pdf_with_report(
    canonical_resume: Dict[str, Any],
    *,
    template: str = "Modern Clean",
    max_height_mm: Optional[float] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    constraints: LayoutConstraints = DEFAULT_CONSTRAINTS,
    strict_one_page: bool = False,
    verify_links: bool = False,
    link_checker: Optional[Callable[..., Dict[str, Any]]] = None,
    link_check_results: Optional[Dict[str, Any]] = None,
    drop_dead_links: bool = True,
    keep_dead_urls: Optional[Any] = None,
    link_check_timeout: float = 5.0,
) -> Dict[str, Any]:
    """Run link verification, metric optimization, adaptive rendering, 1-pass rounding recovery, and PyMuPDF validation."""
    verified_canonical, link_report = verify_canonical_project_links(
        canonical_resume,
        verify_links=verify_links,
        link_checker=link_checker,
        link_check_results=link_check_results,
        drop_dead_links=drop_dead_links,
        keep_dead_urls=keep_dead_urls,
        link_check_timeout=link_check_timeout,
    )
    opt_canonical, layout = optimize_resume_layout(
        verified_canonical,
        template=template,
        max_height_mm=max_height_mm,
        jd_analysis=jd_analysis,
        constraints=constraints,
    )
    pdf_bytes = render_resume_pdf(opt_canonical, layout, template=template, constraints=constraints)
    validation = validate_rendered_pdf(pdf_bytes, opt_canonical, layout, constraints=constraints)

    # 1-pass rounding guard if FPDF pushed a borderline fit onto page 2 by sub-mm rounding
    if validation["page_count"] > 1 and layout.get("fit_status") != "overflow_unavoidable":
        cur_budget = layout["optimization_report"]["available_height_mm"]
        tightened_budget = max(140.0, cur_budget - 4.0)
        opt_canonical, layout = optimize_resume_layout(
            verified_canonical,
            template=template,
            max_height_mm=tightened_budget,
            jd_analysis=jd_analysis,
            constraints=constraints,
        )
        pdf_bytes = render_resume_pdf(opt_canonical, layout, template=template, constraints=constraints)
        validation = validate_rendered_pdf(pdf_bytes, opt_canonical, layout, constraints=constraints)

    result = {
        "pdf_bytes": pdf_bytes,
        "canonical": opt_canonical,
        "layout": layout,
        "optimization_report": layout.get("optimization_report", {}),
        "layout_warning": layout.get("layout_warning"),
        "link_verification": link_report,
        "validation": validation,
        "constraints": asdict(constraints),
    }
    if strict_one_page and not validation["passed"]:
        msg = "; ".join(validation["errors"])
        if layout.get("layout_warning"):
            msg = f"{layout['layout_warning']['message']} ({msg})"
        raise ResumeLayoutOverflowError(msg, report=result)
    return result
