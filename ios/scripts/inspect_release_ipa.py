#!/usr/bin/env python3
"""Read-only IPA inspector for install-hub remote_inspect verification."""

from __future__ import annotations

import argparse
import json
import plistlib
import sys
import zipfile
from pathlib import Path

PLIST_PATH = "Payload/UsageWidgetApp.app/Info.plist"


def inspect_ipa(ipa_path: Path, context_path: Path) -> dict:
    """Verify bundle_id, build_number, and UWBuildCommit inside an IPA against context.json."""
    if not ipa_path.is_file():
        raise ValueError(f"IPA artifact not found: {ipa_path}")
    if not context_path.is_file():
        raise ValueError(f"Context file not found: {context_path}")

    context = json.loads(context_path.read_text(encoding="utf-8"))
    expected_bundle_id = str(context.get("bundle_id") or "").strip()
    expected_build_number = str(context.get("build_number") or "").strip()
    expected_commit = str(context.get("source_commit") or "").strip()
    if not expected_bundle_id or not expected_build_number or not expected_commit:
        raise ValueError("context.json missing required bundle_id, build_number, or source_commit")

    try:
        with zipfile.ZipFile(ipa_path, "r") as zf:
            try:
                raw_plist = zf.read(PLIST_PATH)
            except KeyError as exc:
                raise ValueError(f"Missing {PLIST_PATH} inside IPA") from exc
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid IPA zip archive: {ipa_path}") from exc

    info = plistlib.loads(raw_plist)
    if not isinstance(info, dict):
        raise ValueError(f"Invalid plist dictionary in {PLIST_PATH}")

    actual_bundle_id = str(info.get("CFBundleIdentifier") or "").strip()
    actual_build_number = str(info.get("CFBundleVersion") or "").strip()
    actual_commit = str(info.get("UWBuildCommit") or "").strip()

    if actual_bundle_id != expected_bundle_id:
        raise ValueError(
            f"CFBundleIdentifier mismatch: expected {expected_bundle_id!r}, got {actual_bundle_id!r}"
        )
    if actual_build_number != expected_build_number:
        raise ValueError(
            f"CFBundleVersion mismatch: expected {expected_build_number!r}, got {actual_build_number!r}"
        )
    if not actual_commit:
        raise ValueError("UWBuildCommit missing or empty in Info.plist")
    if actual_commit != expected_commit:
        raise ValueError(
            f"UWBuildCommit mismatch: expected {expected_commit!r}, got {actual_commit!r}"
        )

    return {
        "build_commit": actual_commit,
        "evidence": {
            "plist_path": PLIST_PATH,
            "bundle_id": actual_bundle_id,
            "build_number": actual_build_number,
            "uw_build_commit": actual_commit,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect release IPA Info.plist against context.json")
    parser.add_argument("artifact", type=Path, help="Path to the .ipa file")
    parser.add_argument("--context", required=True, type=Path, help="Path to context.json")
    args = parser.parse_args(argv)

    try:
        result = inspect_ipa(args.artifact, args.context)
    except Exception as exc:
        print(f"inspect_release_ipa error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
