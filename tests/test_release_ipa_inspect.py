import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "ios" / "scripts" / "inspect_release_ipa.py"


def _write_fixture_ipa(ipa_path: Path, plist_data: dict | None, *, plist_fmt=plistlib.FMT_BINARY) -> None:
    with zipfile.ZipFile(ipa_path, "w") as zf:
        if plist_data is not None:
            zf.writestr(
                "Payload/UsageWidgetApp.app/Info.plist",
                plistlib.dumps(plist_data, fmt=plist_fmt),
            )


def _write_context(ctx_path: Path, *, bundle_id="com.xiayue.usagewidget", build_number="42", source_commit="a" * 40) -> None:
    ctx_path.write_text(
        json.dumps(
            {
                "version": 1,
                "bundle_id": bundle_id,
                "build_number": build_number,
                "source_commit": source_commit,
            }
        ),
        encoding="utf-8",
    )


class TestReleaseIpaInspect(unittest.TestCase):
    def test_valid_ipa_returns_expected_json(self) -> None:
        sha = "1234567890abcdef" * 2 + "12345678"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ipa = tmp_dir / "UsageWidgetApp.ipa"
            ctx = tmp_dir / "context.json"
            _write_fixture_ipa(
                ipa,
                {
                    "CFBundleIdentifier": "com.xiayue.usagewidget",
                    "CFBundleVersion": "42",
                    "UWBuildCommit": sha,
                },
            )
            _write_context(ctx, bundle_id="com.xiayue.usagewidget", build_number="42", source_commit=sha)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["build_commit"], sha)
            self.assertEqual(payload["evidence"]["bundle_id"], "com.xiayue.usagewidget")
            self.assertEqual(payload["evidence"]["build_number"], "42")
            self.assertEqual(payload["evidence"]["uw_build_commit"], sha)

    def test_missing_uw_build_commit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ipa = tmp_dir / "UsageWidgetApp.ipa"
            ctx = tmp_dir / "context.json"
            _write_fixture_ipa(
                ipa,
                {
                    "CFBundleIdentifier": "com.xiayue.usagewidget",
                    "CFBundleVersion": "42",
                },
            )
            _write_context(ctx)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("UWBuildCommit", proc.stderr)

    def test_commit_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ipa = tmp_dir / "UsageWidgetApp.ipa"
            ctx = tmp_dir / "context.json"
            _write_fixture_ipa(
                ipa,
                {
                    "CFBundleIdentifier": "com.xiayue.usagewidget",
                    "CFBundleVersion": "42",
                    "UWBuildCommit": "b" * 40,
                },
            )
            _write_context(ctx, source_commit="a" * 40)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("UWBuildCommit mismatch", proc.stderr)

    def test_bundle_id_or_build_number_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ipa = tmp_dir / "UsageWidgetApp.ipa"
            ctx = tmp_dir / "context.json"
            _write_fixture_ipa(
                ipa,
                {
                    "CFBundleIdentifier": "com.xiayue.other",
                    "CFBundleVersion": "42",
                    "UWBuildCommit": "a" * 40,
                },
            )
            _write_context(ctx)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("CFBundleIdentifier mismatch", proc.stderr)

            _write_fixture_ipa(
                ipa,
                {
                    "CFBundleIdentifier": "com.xiayue.usagewidget",
                    "CFBundleVersion": "99",
                    "UWBuildCommit": "a" * 40,
                },
            )
            proc2 = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc2.returncode, 0)
            self.assertIn("CFBundleVersion mismatch", proc2.stderr)

    def test_missing_plist_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ipa = tmp_dir / "UsageWidgetApp.ipa"
            ctx = tmp_dir / "context.json"
            _write_fixture_ipa(ipa, None)
            _write_context(ctx)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(ipa), "--context", str(ctx)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Info.plist", proc.stderr)


if __name__ == "__main__":
    unittest.main()
