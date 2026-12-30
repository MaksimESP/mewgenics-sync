from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import i18n
import sync_core


def make_mock_handler(state: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, code: int, payload: dict):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _resolve_ns(self) -> tuple[str, str] | None:
            auth = self.headers.get("Authorization") or ""
            if not auth.startswith("Bearer "):
                return None
            tok = auth[7:].strip()
            if tok in state["users"]:
                return tok, tok
            return None

        def do_POST(self):
            if self.path == "/api/auth/register":
                uid = f"u_{len(state['users']) + 1:016x}"
                tok = f"{uid}.{'a' * 64}"
                state["users"][tok] = {}
                self._send_json(200, {"userId": uid, "token": tok})
                return
            if self.path == "/api/pair/create":
                res = self._resolve_ns()
                if not res:
                    self._send_json(401, {"error": "unauthorized"})
                    return
                code = "482915"
                state["pairs"][code] = res[0]
                self._send_json(200, {"code": code, "expiresInSec": 600})
                return
            if self.path == "/api/pair/claim":
                ln = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
                code = str(body.get("code") or "").replace(" ", "")
                tok = state["pairs"].pop(code, None)
                if not tok:
                    self._send_json(404, {"error": "invalid_or_expired"})
                    return
                self._send_json(200, {"token": tok})
                return
            if self.path == "/api/saves/upload-url":
                res = self._resolve_ns()
                if not res:
                    self._send_json(401, {"error": "unauthorized"})
                    return
                port = self.server.server_port
                self._send_json(200, {"uploadUrl": f"http://127.0.0.1:{port}/mock-s3-put/{res[1]}", "expiresInSec": 120})
                return
            if self.path == "/api/saves/commit":
                res = self._resolve_ns()
                if not res:
                    self._send_json(401, {"error": "unauthorized"})
                    return
                ln = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
                store = state["users"][res[1]]
                assert store.get("zip", b"").startswith(b"PK\x03\x04"), "Missing uploaded zip before commit"
                meta = {
                    "exists": True,
                    "version": 1,
                    "updatedAt": "2026-12-25T12:00:00.000Z",
                    "updatedAtMs": 1798200000000,
                    "device": body.get("device", "PC"),
                    "bundleSha256": body["bundleSha256"],
                    "files": body["files"],
                }
                store["meta"] = meta
                self._send_json(200, meta)
                return
            self._send_json(404, {"error": "not_found"})

        def do_GET(self):
            if self.path.startswith("/mock-s3-get/"):
                key = self.path.split("/mock-s3-get/", 1)[1]
                data = state["users"][key]["zip"]
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            res = self._resolve_ns()
            if not res:
                self._send_json(401, {"error": "unauthorized"})
                return
            store = state["users"][res[1]]
            if self.path == "/api/meta":
                self._send_json(200, store.get("meta") or {"exists": False})
                return
            if self.path == "/api/saves":
                data = store.get("zip")
                if not data:
                    self._send_json(404, {"error": "not_found"})
                    return
                if store.get("use_redirect"):
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/mock-s3-get/{res[1]}")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self._send_json(404, {"error": "not_found"})

        def do_PUT(self):
            if self.path.startswith("/mock-s3-put/"):
                assert "Authorization" not in self.headers, "S3 presigned PUT must NOT send Authorization header"
                key = self.path.split("/mock-s3-put/", 1)[1]
                length = int(self.headers.get("Content-Length") or "0")
                state["users"][key]["zip"] = self.rfile.read(length)
                self.send_response(200)
                self.end_headers()
                return
            res = self._resolve_ns()
            if not res:
                self._send_json(401, {"error": "unauthorized"})
                return
            store = state["users"][res[1]]
            if self.path != "/api/saves":
                self._send_json(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(length)
            if not body.startswith(b"PK\x03\x04"):
                self._send_json(400, {"error": "invalid_zip"})
                return
            expected = self.headers.get("X-Expected-Sha256")
            force = self.headers.get("X-Force") == "true"
            cur_meta = store.get("meta")
            if not force and expected and cur_meta and cur_meta.get("bundleSha256") != expected:
                self._send_json(409, {"error": "conflict", "serverMeta": cur_meta})
                return
            files_meta = json.loads(base64.b64decode(self.headers["X-Files-Meta"]).decode("utf-8"))
            meta = {
                "exists": True,
                "version": 1,
                "updatedAt": "2026-12-25T12:00:00.000Z",
                "updatedAtMs": 1798200000000,
                "device": self.headers.get("X-Device-Name", "PC"),
                "bundleSha256": self.headers["X-Bundle-Sha256"],
                "files": files_meta,
            }
            store["zip"] = body
            store["meta"] = meta
            self._send_json(200, meta)

    return Handler


def find_real_save() -> Path:
    appdata = Path(os.environ["APPDATA"]) / "Glaiel Games" / "Mewgenics"
    for p in appdata.rglob("steamcampaign01.sav"):
        return p
    raise FileNotFoundError("Real steamcampaign01.sav not found for read-only copy test")


def run_tests():
    real_save = find_real_save()
    state: dict = {"users": {}, "pairs": {}}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_mock_handler(state))
    base_url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with tempfile.TemporaryDirectory(prefix="mew_pc_test_") as td:
            tmp = Path(td)
            pc_saves = tmp / "pc_saves"
            phone_saves = tmp / "phone_saves"
            state_dir = tmp / "state"
            fake_mew_root = tmp / "Mewgenics"
            pc_saves.mkdir()
            phone_saves.mkdir()
            state_dir.mkdir()

            # Create fake Steam + cracked profile dirs to test prioritization
            cracked_dir = fake_mew_root / sync_core.CRACKED_STEAM_ID / "saves"
            real_steam_dir = fake_mew_root / "76561198123456789" / "saves"
            cracked_dir.mkdir(parents=True)
            real_steam_dir.mkdir(parents=True)
            shutil.copy2(real_save, cracked_dir / "steamcampaign01.sav")
            shutil.copy2(real_save, real_steam_dir / "steamcampaign01.sav")
            os.utime(cracked_dir / "steamcampaign01.sav", (time.time() + 100, time.time() + 100))

            detected_steam = sync_core.detect_all_saves_dirs(launch_mode="steam", mew_root=fake_mew_root)
            assert detected_steam[0][0] == "76561198123456789", f"Expected real SteamID first in steam mode, got {detected_steam}"

            # Copy real save for sync tests (never modify original)
            shutil.copy2(real_save, pc_saves / "steamcampaign01.sav")

            with patch.object(sync_core, "get_app_data_dir", return_value=state_dir):
                # 1. Auto-register new account
                reg = sync_core.register_new_account(base_url)
                tok = reg["token"]
                assert tok.startswith("u_")

                # 2. Validate SQLite & upload
                ok, msg = sync_core.validate_sqlite_file(pc_saves / "steamcampaign01.sav")
                assert ok, msg
                snap = sync_core.scan_saves(pc_saves)
                expected_canonical = hashlib.sha256(
                    f"steamcampaign01.sav:{snap.files['steamcampaign01.sav']['sha256']}\n".encode("utf-8")
                ).hexdigest()
                assert snap.bundle_sha256 == expected_canonical

                client = sync_core.SyncClient(base_url, tok, "PC")
                action, _ = sync_core.pre_launch_sync(client, pc_saves, lambda l, c: "skip")
                assert action == "upload"

                # 3. Pair code round-trip
                pair = client.create_pair_code()
                claimed_tok = sync_core.claim_pair_code(base_url, f"{pair['code'][:3]} {pair['code'][3:]}")
                assert claimed_tok == tok
                try:
                    sync_core.claim_pair_code(base_url, pair["code"])
                    raise AssertionError("Second claim must fail")
                except sync_core.SyncError:
                    pass

                # 4. Pull on second device using claimed token
                sync_core.save_state({"last_synced_bundle_sha256": ""})
                phone_client = sync_core.SyncClient(base_url, claimed_tok, "Android")
                action2, phone_snap = sync_core.pre_launch_sync(phone_client, phone_saves, lambda l, c: "skip")
                assert action2 == "download"
                assert phone_snap.bundle_sha256 == snap.bundle_sha256

                # 5. Corrupt SQLite rejection
                bad = tmp / "bad.sav"
                bad.write_bytes(b"NOT A SQLITE DATABASE AT ALL" * 10)
                ok_bad, _ = sync_core.validate_sqlite_file(bad)
                assert not ok_bad

                # 6. Presigned S3 upload (simulated large file threshold) + 302 redirect download
                big_zip = b"PK\x03\x04" + b"x" * 200
                orig_limit = sync_core.DIRECT_UPLOAD_LIMIT
                try:
                    sync_core.DIRECT_UPLOAD_LIMIT = 50
                    meta_p = client.upload_saves(big_zip, snap, force=True)
                    assert meta_p["bundleSha256"] == snap.bundle_sha256
                finally:
                    sync_core.DIRECT_UPLOAD_LIMIT = orig_limit

                state["users"][tok]["use_redirect"] = True
                downloaded_p = client.download_saves()
                assert downloaded_p == big_zip, "302 redirect download must return exact ZIP bytes"

                # 7. i18n key parity (RU and EN must have identical key sets)
                ru_keys = set(i18n.STRINGS["ru"].keys())
                en_keys = set(i18n.STRINGS["en"].keys())
                assert ru_keys == en_keys, f"i18n key mismatch: ru-en={ru_keys - en_keys}, en-ru={en_keys - ru_keys}"

                # 8. Server preset language mapping & legacy token migration
                assert sync_core.resolve_language({"server_preset": "ru"}) == "ru"
                assert sync_core.resolve_language({"server_preset": "global"}) == "en"
                assert sync_core.resolve_language({"server_preset": "custom", "custom_lang": "en"}) == "en"
                assert sync_core.resolve_language({"server_preset": "custom", "custom_lang": "ru"}) == "ru"

                cfg_path = state_dir / "config.json"
                cfg_path.write_text(
                    json.dumps({"server_url": sync_core.GLOBAL_SERVER_URL, "token": "legacy-tok"}),
                    encoding="utf-8",
                )
                migrated = sync_core.load_config()
                assert migrated["server_preset"] == "global"
                assert migrated["tokens"]["global"] == "legacy-tok"
                assert migrated["tokens"]["ru"] == ""
                sync_core.set_active_token(migrated, "ru-tok", preset="ru")
                migrated["server_preset"] = "ru"
                assert sync_core.get_active_token(migrated) == "ru-tok"
                migrated["server_preset"] = "global"
                assert sync_core.get_active_token(migrated) == "legacy-tok"

                # 9. Per-server sync state isolation
                sync_core.save_state({"last_synced_bundle_sha256": "aaa"}, server_url="https://ru.example")
                sync_core.save_state({"last_synced_bundle_sha256": "bbb"}, server_url="https://global.example")
                assert sync_core.load_state("https://ru.example")["last_synced_bundle_sha256"] == "aaa"
                assert sync_core.load_state("https://global.example")["last_synced_bundle_sha256"] == "bbb"

        print("ALL PC SYNC TESTS PASSED!")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run_tests()
