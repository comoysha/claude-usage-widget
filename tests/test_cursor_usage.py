"""Unit tests for Grok Build / Cursor token resolution and fallback."""
import base64
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import fetch_cursor_usage as fcu


def _make_jwt(exp):
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": "u", "exp": exp}).encode()
    ).decode().rstrip("=")
    return f"{header}.{payload}.sig"


def _write_state_db(path, token_value):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    con.execute(
        "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
        ("cursorAuth/accessToken", token_value),
    )
    con.commit()
    con.close()


class GrokBuildAuthTests(unittest.TestCase):
    def test_uses_grok_cli_auth_when_state_db_missing(self):
        tok = _make_jwt(time.time() + 3600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth = root / "auth.json"
            auth.write_text(json.dumps({"cursor::session": {"key": tok}}))
            missing_db = root / "missing.vscdb"
            with mock.patch.object(fcu, "GROK_AUTH", auth), \
                    mock.patch.object(fcu, "STATE_DB", missing_db):
                self.assertEqual([tok], fcu._candidate_tokens())
                self.assertEqual(tok, fcu._access_token())

    def test_prefers_unexpired_grok_cli_token_over_expired_desktop_token(self):
        expired_desktop = _make_jwt(time.time() - 3600)
        fresh_cli = _make_jwt(time.time() + 86400 * 30)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth = root / "auth.json"
            auth.write_text(json.dumps({"cursor::session": {"key": fresh_cli}}))
            db = root / "state.vscdb"
            _write_state_db(db, expired_desktop)
            with mock.patch.object(fcu, "GROK_AUTH", auth), \
                    mock.patch.object(fcu, "STATE_DB", db):
                self.assertEqual([fresh_cli, expired_desktop], fcu._candidate_tokens())

    def test_prefers_unexpired_desktop_token_over_expired_cli_token(self):
        expired_cli = _make_jwt(time.time() - 3600)
        fresh_desktop = _make_jwt(time.time() + 3600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth = root / "auth.json"
            auth.write_text(json.dumps({"cursor::session": {"key": expired_cli}}))
            db = root / "state.vscdb"
            _write_state_db(db, fresh_desktop)
            with mock.patch.object(fcu, "GROK_AUTH", auth), \
                    mock.patch.object(fcu, "STATE_DB", db):
                self.assertEqual([fresh_desktop, expired_cli], fcu._candidate_tokens())

    def test_curl_falls_back_to_second_token_on_401(self):
        tok1 = _make_jwt(time.time() + 7200)
        tok2 = _make_jwt(time.time() + 3600)
        seen = []

        def fake_post(url, token, payload=None, timeout=20):
            seen.append(token)
            if token == tok1:
                return 401, '{"error":"unauthorized"}', "", 0
            return 200, '{"ok": true}', "", 0

        with mock.patch.object(fcu, "_candidate_tokens", return_value=[tok1, tok2]), \
                mock.patch.object(fcu, "_post", side_effect=fake_post):
            res = fcu._curl(fcu.PERIOD_URL, None)
        self.assertEqual({"ok": True}, res)
        self.assertEqual([tok1, tok2], seen)

    def test_curl_raises_auth_error_when_all_tokens_401(self):
        tok1 = _make_jwt(time.time() + 7200)
        tok2 = _make_jwt(time.time() + 3600)
        with mock.patch.object(fcu, "_candidate_tokens", return_value=[tok1, tok2]), \
                mock.patch.object(fcu, "_post", return_value=(401, "{}", "", 0)):
            with self.assertRaises(fcu.AuthenticationError) as ctx:
                fcu._curl(fcu.PERIOD_URL, None)
        self.assertIn("认证失效", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
