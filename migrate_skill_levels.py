"""One-time, user-visible migration to seed profile['skill_levels'] from external JSON data.

Contains zero hardcoded skill->level defaults: all levels come from the supplied
seed JSON file or --seed-json argument and are written into profile['skill_levels'].
"""
import argparse
import json
import os
import sys
from typing import Any, Dict, Tuple

from core.resume_optimizer import (
    get_unrated_profile_skills,
    normalize_skill_level_label,
    normalize_skill_token,
)

DEFAULT_PROFILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile.json")


def _flatten_seed_levels(raw_seed: Dict[str, Any]) -> Dict[str, str]:
    """Normalize either {level: [skills]} or {skill: level} into {display_skill: level}."""
    if not isinstance(raw_seed, dict):
        raise ValueError("Seed mapping must be a JSON object.")
    out: Dict[str, str] = {}
    for k, v in raw_seed.items():
        k_str = str(k or "").strip()
        if not k_str:
            continue
        k_as_lvl = normalize_skill_level_label(k_str)
        if isinstance(v, list) and k_as_lvl in ("professional", "advanced", "intermediate", "learning"):
            for item in v:
                sk = str(item or "").strip()
                if sk:
                    out[sk] = k_as_lvl
        else:
            lvl = normalize_skill_level_label(v)
            if lvl == "unrated":
                raise ValueError(f"Invalid skill level {v!r} for {k_str!r}. Expected professional/advanced/intermediate/learning.")
            out[k_str] = lvl
    return out


def migrate_profile_skill_levels(
    profile_path: str,
    raw_seed: Dict[str, Any],
    *,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Write normalized skill_levels into a profile JSON file and return a non-PII summary."""
    with open(profile_path, "r", encoding="utf-8") as f:
        profile = json.load(f)
    if not isinstance(profile, dict):
        raise ValueError(f"Profile at {profile_path} is not a JSON object.")

    seed_map = _flatten_seed_levels(raw_seed)
    existing = dict(profile.get("skill_levels") or {}) if isinstance(profile.get("skill_levels"), dict) else {}
    existing_by_key = {
        normalize_skill_token(sk)[0]: (sk, normalize_skill_level_label(lv))
        for sk, lv in existing.items()
        if normalize_skill_token(sk)[0]
    }

    added: Dict[str, str] = {}
    updated: Dict[str, Tuple[str, str]] = {}
    unchanged: Dict[str, str] = {}

    for sk_disp, new_lvl in seed_map.items():
        ck, _, _ = normalize_skill_token(sk_disp)
        if ck in existing_by_key:
            old_disp, old_lvl = existing_by_key[ck]
            if old_lvl == new_lvl or not force:
                unchanged[old_disp] = old_lvl
                continue
            del existing[old_disp]
            existing[sk_disp] = new_lvl
            updated[sk_disp] = (old_lvl, new_lvl)
        else:
            existing[sk_disp] = new_lvl
            added[sk_disp] = new_lvl

    profile["skill_levels"] = existing
    if not dry_run and (added or updated or "skill_levels" not in profile):
        with open(profile_path, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
            f.write("\n")

    unrated_remaining = get_unrated_profile_skills(profile)
    return {
        "profile_path": profile_path,
        "dry_run": dry_run,
        "total_rated": len(existing),
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "unrated_remaining": unrated_remaining,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Seed profile['skill_levels'] from external JSON data.")
    parser.add_argument("--profile", default=DEFAULT_PROFILE_PATH, help="Path to profile.json")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--seed-file", help="Path to JSON file mapping skill->level or level->[skills]")
    group.add_argument("--seed-json", help="Inline JSON string mapping skill->level or level->[skills]")
    parser.add_argument("--force", action="store_true", help="Overwrite existing levels when different")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing file")
    args = parser.parse_args(argv)

    if args.seed_file:
        if args.seed_file == "-":
            raw_seed = json.load(sys.stdin)
        else:
            with open(args.seed_file, "r", encoding="utf-8") as f:
                raw_seed = json.load(f)
    else:
        raw_seed = json.loads(args.seed_json)

    report = migrate_profile_skill_levels(
        args.profile,
        raw_seed,
        force=args.force,
        dry_run=args.dry_run,
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
