from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests

APP_NAME = "MewgenicsSync"

PRESET_RU = "ru"
PRESET_GLOBAL = "global"
PRESET_CUSTOM = "custom"

GLOBAL_SERVER_URL = "https://mewgenics-sync.vercel.app"
YANDEX_SERVER_URL = "https://d5dh2ghaacbbgbdso33o.sive1a5y.apigw.yandexcloud.net"
DEFAULT_SERVER_URL = GLOBAL_SERVER_URL


def default_preset_for_os() -> str:
    try:
        import locale

        lang = (locale.getdefaultlocale()[0] or "").lower()
        if lang.startswith("ru"):
            return PRESET_RU
    except Exception:
        pass
    return PRESET_GLOBAL

STEAM_APP_ID = "686060"
STEAM_RUN_URI = f"steam://rungameid/{STEAM_APP_ID}"
CRACKED_STEAM_ID = "76561197960271872"

SQLITE_HEADER = b"SQLite format 3\x00"
ZIP_MAGIC = b"PK\x03\x04"
DIRECT_UPLOAD_LIMIT = 1_700_000
MAX_ZIP_SIZE = 25 * 1024 * 1024


def get_app_data_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    path = Path(appdata) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_app_data_dir() / "config.json"


def get_state_path() -> Path:
    return get_app_data_dir() / "sync_state.json"


def resolve_server_url(cfg: dict[str, Any]) -> str:
    preset = str(cfg.get("server_preset") or PRESET_GLOBAL).lower()
    if preset == PRESET_RU:
        return (str(cfg.get("yandex_server_url") or "") or YANDEX_SERVER_URL).strip().rstrip("/")
    if preset == PRESET_CUSTOM:
        return str(cfg.get("custom_server_url") or cfg.get("server_url") or "").strip().rstrip("/")
    return GLOBAL_SERVER_URL


def resolve_language(cfg: dict[str, Any]) -> str:
    preset = str(cfg.get("server_preset") or PRESET_GLOBAL).lower()
    if preset == PRESET_RU:
        return "ru"
    if preset == PRESET_GLOBAL:
        return "en"
    custom_lang = str(cfg.get("custom_lang") or "ru").lower()
    return "ru" if custom_lang == "ru" else "en"


def get_active_token(cfg: dict[str, Any]) -> str:
    preset = str(cfg.get("server_preset") or PRESET_GLOBAL).lower()
    tokens = cfg.get("tokens")
    if isinstance(tokens, dict):
        tok = str(tokens.get(preset) or "").strip()
        if tok:
            return tok
    return str(cfg.get("token") or "").strip() if preset == PRESET_GLOBAL and not isinstance(tokens, dict) else ""


def set_active_token(cfg: dict[str, Any], token: str, preset: str | None = None) -> None:
    target = (preset or str(cfg.get("server_preset") or PRESET_GLOBAL)).lower()
    tokens = cfg.get("tokens")
    if not isinstance(tokens, dict):
        tokens = {PRESET_RU: "", PRESET_GLOBAL: "", PRESET_CUSTOM: ""}
    tokens[target] = token.strip()
    cfg["tokens"] = tokens
    if target == str(cfg.get("server_preset") or PRESET_GLOBAL).lower():
        cfg["token"] = token.strip()


def _find_steam_library_paths() -> list[Path]:
    paths: list[Path] = []
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam_path, _ = winreg.QueryValueEx(key, "SteamPath")
            if steam_path:
                sp = Path(steam_path)
                if sp.is_dir():
                    paths.append(sp)
                    vdf = sp / "steamapps" / "libraryfolders.vdf"
                    if vdf.is_file():
                        text = vdf.read_text(encoding="utf-8", errors="ignore")
                        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                            lp = Path(m.group(1).replace("\\\\", "\\"))
                            if lp.is_dir() and lp not in paths:
                                paths.append(lp)
    except Exception:
        pass
    return paths


def detect_steam_exe() -> str:
    for lib in _find_steam_library_paths():
        cand = lib / "steamapps" / "common" / "Mewgenics" / "Mewgenics.exe"
        if cand.is_file():
            return str(cand)
    return ""


def detect_all_saves_dirs(launch_mode: str = "steam", mew_root: Path | None = None) -> list[tuple[str, str]]:
    """
    Returns list of (steam_id_label, saves_dir_path).
    When launch_mode == 'steam', real SteamID folders are prioritized ahead of the common cracked ID.
    Within the same priority, folders with the most recently modified *.sav come first.
    """
    if mew_root is None:
        appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        mew_root = appdata / "Glaiel Games" / "Mewgenics"

    if not mew_root.is_dir():
        return []

    items: list[tuple[int, int, float, str, str]] = []
    for child in mew_root.iterdir():
        if not child.is_dir():
            continue
        sdir = child / "saves"
        if not sdir.is_dir():
            continue
        savs = [f for f in sdir.iterdir() if f.is_file() and f.suffix.lower() == ".sav"]
        has_sav = 0 if savs else 1
        latest_mtime = max((f.stat().st_mtime for f in savs), default=0.0)
        is_cracked = 1 if child.name == CRACKED_STEAM_ID else 0
        if launch_mode == "steam":
            rank = (is_cracked, has_sav, -latest_mtime, child.name, str(sdir))
        else:
            rank = (0, has_sav, -latest_mtime, child.name, str(sdir))
        items.append(rank)

    items.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
    return [(t[3], t[4]) for t in items]


def detect_default_paths(launch_mode: str = "steam") -> tuple[str, str]:
    game_exe = detect_steam_exe()
    if not game_exe:
        candidates = [
            Path(r"C:\Games\Mewgenics-InsaneRamZes\Mewgenics.exe"),
            Path(r"C:\Games\Mewgenics\Mewgenics.exe"),
        ]
        for cand in candidates:
            if cand.is_file():
                game_exe = str(cand)
                break

    if not game_exe:
        games_dir = Path(r"C:\Games")
        if games_dir.is_dir():
            for child in sorted(games_dir.iterdir()):
                if child.is_dir() and "mewgenics" in child.name.lower():
                    exe = child / "Mewgenics.exe"
                    if exe.is_file():
                        game_exe = str(exe)
                        break

    saves_list = detect_all_saves_dirs(launch_mode=launch_mode)
    saves_dir = saves_list[0][1] if saves_list else ""
    return game_exe, saves_dir


def load_config() -> dict[str, Any]:
    initial_preset = default_preset_for_os()
    default_cfg: dict[str, Any] = {
        "server_preset": initial_preset,
        "server_url": YANDEX_SERVER_URL if initial_preset == PRESET_RU else GLOBAL_SERVER_URL,
        "yandex_server_url": "",
        "custom_server_url": "",
        "custom_lang": "ru",
        "token": "",
        "tokens": {PRESET_RU: "", PRESET_GLOBAL: "", PRESET_CUSTOM: ""},
        "device_name": f"PC ({os.environ.get('COMPUTERNAME', 'Windows')})",
        "launch_mode": "steam",
        "game_exe": "",
        "saves_dir": "",
        "saves_auto": True,
        "auto_launch": False,
    }
    path = get_config_path()
    loaded_raw: dict[str, Any] = {}
    if path.is_file():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                loaded_raw = parsed
                default_cfg.update(parsed)
        except Exception:
            pass

    # Migrate legacy single-token config -> per-server tokens map
    if not isinstance(loaded_raw.get("tokens"), dict):
        tokens = {PRESET_RU: "", PRESET_GLOBAL: "", PRESET_CUSTOM: ""}
        legacy_url = str(loaded_raw.get("server_url") or GLOBAL_SERVER_URL).strip().rstrip("/")
        legacy_token = str(loaded_raw.get("token") or "").strip()
        if "server_preset" not in loaded_raw:
            if not legacy_url or legacy_url == GLOBAL_SERVER_URL or "vercel.app" in legacy_url:
                default_cfg["server_preset"] = PRESET_GLOBAL
                tokens[PRESET_GLOBAL] = legacy_token
            elif "apigw.yandexcloud.net" in legacy_url:
                default_cfg["server_preset"] = PRESET_RU
                default_cfg["yandex_server_url"] = legacy_url
                tokens[PRESET_RU] = legacy_token
            else:
                default_cfg["server_preset"] = PRESET_CUSTOM
                default_cfg["custom_server_url"] = legacy_url
                tokens[PRESET_CUSTOM] = legacy_token
        else:
            p = str(default_cfg["server_preset"]).lower()
            if p in tokens:
                tokens[p] = legacy_token
        default_cfg["tokens"] = tokens
    else:
        tokens = {PRESET_RU: "", PRESET_GLOBAL: "", PRESET_CUSTOM: ""}
        for k, v in loaded_raw["tokens"].items():
            if k in tokens:
                tokens[k] = str(v or "").strip()
        default_cfg["tokens"] = tokens

    if default_cfg.get("server_preset") not in (PRESET_RU, PRESET_GLOBAL, PRESET_CUSTOM):
        default_cfg["server_preset"] = PRESET_GLOBAL
    if default_cfg.get("custom_lang") not in ("ru", "en"):
        default_cfg["custom_lang"] = "ru"
    if default_cfg.get("launch_mode") not in ("steam", "custom"):
        default_cfg["launch_mode"] = "steam"

    default_cfg["server_url"] = resolve_server_url(default_cfg)
    default_cfg["token"] = get_active_token(default_cfg)

    default_exe, default_saves = detect_default_paths(launch_mode=str(default_cfg["launch_mode"]))
    if not default_cfg.get("game_exe") and default_exe:
        default_cfg["game_exe"] = default_exe
    if default_cfg.get("saves_auto", True) or not default_cfg.get("saves_dir"):
        if default_saves:
            default_cfg["saves_dir"] = default_saves
    return default_cfg


def save_config(cfg: dict[str, Any]) -> None:
    cfg["server_url"] = resolve_server_url(cfg)
    cfg["token"] = get_active_token(cfg)
    path = get_config_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_raw_state() -> dict[str, Any]:
    path = get_state_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"last_synced_bundle_sha256": "", "by_server": {}}


def _write_raw_state(data: dict[str, Any]) -> None:
    path = get_state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_state(server_url: str | None = None) -> dict[str, Any]:
    raw = _read_raw_state()
    if not server_url:
        return raw
    key = server_url.strip().rstrip("/")
    by_server = raw.get("by_server")
    if isinstance(by_server, dict) and key in by_server and isinstance(by_server[key], dict):
        return by_server[key]
    # Backwards-compatible fallback for legacy state on Global Vercel
    if key == GLOBAL_SERVER_URL and raw.get("last_synced_bundle_sha256"):
        return {
            "last_synced_bundle_sha256": str(raw.get("last_synced_bundle_sha256") or ""),
            "last_sync_at": raw.get("last_sync_at", 0),
        }
    return {"last_synced_bundle_sha256": ""}


def save_state(state: dict[str, Any], server_url: str | None = None) -> None:
    if not server_url:
        _write_raw_state(state)
        return
    raw = _read_raw_state()
    by_server = raw.get("by_server")
    if not isinstance(by_server, dict):
        by_server = {}
    key = server_url.strip().rstrip("/")
    by_server[key] = state
    raw["by_server"] = by_server
    if key == GLOBAL_SERVER_URL:
        raw["last_synced_bundle_sha256"] = str(state.get("last_synced_bundle_sha256") or "")
        raw["last_sync_at"] = state.get("last_sync_at", 0)
    _write_raw_state(raw)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def compute_bundle_sha256(files_meta: dict[str, dict[str, Any]]) -> str:
    """Canonical SHA-256 identical across Server, PC, and Android."""
    if not files_meta:
        return hashlib.sha256(b"").hexdigest().lower()
    parts = [f"{name}:{files_meta[name]['sha256'].lower()}\n" for name in sorted(files_meta.keys())]
    return hashlib.sha256("".join(parts).encode("utf-8")).hexdigest().lower()


def validate_sqlite_file(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, f"Файл не найден: {path.name}"
    try:
        size = path.stat().st_size
        if size < 100:
            return False, f"Файл слишком мал ({size} байт): {path.name}"
        with path.open("rb") as f:
            header = f.read(16)
        if header != SQLITE_HEADER:
            return False, f"Неверный заголовок SQLite 3: {path.name}"

        uri = f"{path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            cur = conn.execute("PRAGMA quick_check")
            row = cur.fetchone()
            if not row or str(row[0]).lower() != "ok":
                return False, f"Ошибка PRAGMA quick_check ({row}): {path.name}"
        finally:
            conn.close()
        return True, "ok"
    except Exception as e:
        return False, f"Ошибка проверки SQLite {path.name}: {e}"


@dataclass
class LocalSnapshot:
    saves_dir: Path
    files: dict[str, dict[str, Any]]
    bundle_sha256: str


def scan_saves(saves_dir: str | Path) -> LocalSnapshot:
    sdir = Path(saves_dir)
    files_meta: dict[str, dict[str, Any]] = {}
    if sdir.is_dir():
        for entry in sorted(sdir.iterdir(), key=lambda p: p.name):
            if not entry.is_file():
                continue
            name = entry.name
            if not name.lower().endswith(".sav"):
                continue
            st = entry.stat()
            files_meta[name] = {
                "sha256": sha256_file(entry),
                "size": st.st_size,
                "mtimeMs": int(st.st_mtime * 1000),
            }
    bundle_sha = compute_bundle_sha256(files_meta)
    return LocalSnapshot(saves_dir=sdir, files=files_meta, bundle_sha256=bundle_sha)


def validate_all_saves(saves_dir: str | Path, file_names: list[str] | None = None) -> tuple[bool, str]:
    sdir = Path(saves_dir)
    if file_names is None:
        targets = [p for p in sorted(sdir.iterdir(), key=lambda x: x.name) if p.is_file() and p.name.lower().endswith(".sav")]
    else:
        targets = [sdir / name for name in file_names]
    for p in targets:
        ok, msg = validate_sqlite_file(p)
        if not ok:
            return False, msg
    return True, "ok"


def pack_saves_zip(saves_dir: str | Path, snapshot: LocalSnapshot | None = None) -> tuple[bytes, LocalSnapshot]:
    sdir = Path(saves_dir)
    snap = snapshot or scan_saves(sdir)
    if not snap.files:
        raise ValueError("В папке сохранений нет файлов *.sav")

    ok, msg = validate_all_saves(sdir, list(snap.files.keys()))
    if not ok:
        raise ValueError(f"Проверка целостности не пройдена: {msg}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in sorted(snap.files.keys()):
            fpath = sdir / name
            zf.write(fpath, arcname=name)
    data = buf.getvalue()
    if len(data) > MAX_ZIP_SIZE:
        raise ValueError(f"Архив сейвов превышает лимит 25 МБ ({len(data)} байт)")
    return data, snap


def unpack_and_replace_saves(zip_bytes: bytes, saves_dir: str | Path) -> LocalSnapshot:
    if not zip_bytes or not zip_bytes.startswith(ZIP_MAGIC):
        raise ValueError("Полученный файл не является корректным ZIP-архивом")

    sdir = Path(saves_dir)
    sdir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mew_sync_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        extracted_names: list[str] = []

        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                raw_name = info.filename.replace("\\", "/")
                if "/" in raw_name or ".." in raw_name:
                    raise ValueError(f"Недопустимый путь в архиве: {info.filename}")
                if not raw_name.lower().endswith(".sav"):
                    continue
                target = tmp_path / raw_name
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                extracted_names.append(raw_name)

        if not extracted_names:
            raise ValueError("В скачанном архиве нет файлов *.sav")

        ok, msg = validate_all_saves(tmp_path, extracted_names)
        if not ok:
            raise ValueError(f"Скачанный сейв повреждён: {msg}")

        for name in sorted(extracted_names):
            src = tmp_path / name
            dst = sdir / name
            staging = sdir / f".{name}.sync_tmp"
            shutil.copy2(src, staging)
            os.replace(staging, dst)

        for name in extracted_names:
            for suffix in ("-wal", "-shm", "-journal"):
                jpath = sdir / f"{name}{suffix}"
                if jpath.is_file():
                    try:
                        jpath.unlink()
                    except OSError:
                        pass

    return scan_saves(sdir)


class SyncError(Exception):
    pass


class ConflictError(SyncError):
    def __init__(self, message: str, server_meta: dict[str, Any]):
        super().__init__(message)
        self.server_meta = server_meta


def register_new_account(server_url: str, timeout: float = 20.0) -> dict[str, str]:
    base = (server_url or "").strip().rstrip("/")
    if not base:
        raise SyncError("Server URL is not configured")
    try:
        resp = requests.post(f"{base}/api/auth/register", timeout=timeout)
    except requests.RequestException as e:
        raise SyncError(f"Network error during registration: {e}") from e
    if not resp.ok:
        raise SyncError(f"Registration failed: HTTP {resp.status_code} {resp.text[:200]}")
    data = resp.json()
    token = str(data.get("token") or "").strip()
    if not token:
        raise SyncError("Server did not return a token")
    return {"userId": str(data.get("userId") or ""), "token": token}


def claim_pair_code(server_url: str, code: str, timeout: float = 20.0) -> str:
    base = (server_url or "").strip().rstrip("/")
    if not base:
        raise SyncError("Server URL is not configured")
    cleaned = re.sub(r"[\s\-]+", "", code or "")
    if not re.fullmatch(r"\d{6}", cleaned):
        raise SyncError("Enter a 6-digit code")
    try:
        resp = requests.post(f"{base}/api/pair/claim", json={"code": cleaned}, timeout=timeout)
    except requests.RequestException as e:
        raise SyncError(f"Network error during pairing: {e}") from e
    if resp.status_code == 404:
        raise SyncError("Code not found or expired")
    if not resp.ok:
        raise SyncError(f"Pairing failed: HTTP {resp.status_code} {resp.text[:200]}")
    token = str((resp.json() or {}).get("token") or "").strip()
    if not token:
        raise SyncError("Server did not return a token")
    return token


class SyncClient:
    def __init__(self, server_url: str, token: str, device_name: str = "PC", timeout: float = 20.0):
        self.server_url = (server_url or "").strip().rstrip("/")
        self.token = token.strip()
        self.device_name = device_name.strip() or "PC"
        self.timeout = timeout
        self.session = requests.Session()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def _request_with_retry(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        if not self.server_url:
            raise SyncError("Server URL is not configured")
        if not self.token:
            raise SyncError("Sync profile is not created yet (missing token)")

        url = f"{self.server_url}{path}"
        headers = self._headers()
        if "headers" in kwargs and kwargs["headers"]:
            headers.update(kwargs.pop("headers"))

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = self.session.request(method, url, headers=headers, timeout=self.timeout, **kwargs)
                if resp.status_code in (502, 503, 504) and attempt < 2:
                    time.sleep(0.7 * (attempt + 1))
                    continue
                return resp
            except requests.RequestException as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.7 * (attempt + 1))
                    continue
                raise SyncError(f"Network error: {e}") from e
        raise SyncError(f"Network error: {last_err}")

    def create_pair_code(self) -> dict[str, Any]:
        resp = self._request_with_retry("POST", "/api/pair/create")
        if resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if not resp.ok:
            raise SyncError(f"Pair code error: HTTP {resp.status_code} {resp.text[:200]}")
        return resp.json()

    def get_meta(self) -> dict[str, Any]:
        resp = self._request_with_retry("GET", "/api/meta", headers={"Cache-Control": "no-store"})
        if resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if not resp.ok:
            raise SyncError(f"Metadata error: HTTP {resp.status_code} {resp.text[:200]}")
        return resp.json()

    def download_saves(self) -> bytes:
        resp = self._request_with_retry("GET", "/api/saves", headers={"Cache-Control": "no-store"})
        if resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if resp.status_code == 404:
            raise SyncError("No saves in cloud (404)")
        if not resp.ok:
            raise SyncError(f"Download error: HTTP {resp.status_code} {resp.text[:200]}")
        return resp.content

    def _upload_presigned(
        self,
        zip_bytes: bytes,
        snapshot: LocalSnapshot,
        expected_sha256: str | None = None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        """Two-step upload via presigned S3 PUT URL (Yandex Cloud). Returns None if server returns 404."""
        req_payload: dict[str, Any] = {"size": len(zip_bytes), "force": force}
        if expected_sha256:
            req_payload["expectedSha256"] = expected_sha256
        resp = self._request_with_retry("POST", "/api/saves/upload-url", json=req_payload)
        if resp.status_code == 404:
            return None
        if resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if resp.status_code == 409:
            data = resp.json() if resp.content else {}
            raise ConflictError("Cloud version conflict", data.get("serverMeta") or {})
        if not resp.ok:
            raise SyncError(f"Upload URL error: HTTP {resp.status_code} {resp.text[:200]}")

        upload_url = str((resp.json() or {}).get("uploadUrl") or "").strip()
        if not upload_url:
            raise SyncError("Server did not return uploadUrl")

        try:
            # IMPORTANT: Do NOT send Authorization header to S3 presigned URL
            put_resp = requests.put(
                upload_url,
                data=zip_bytes,
                headers={"Content-Type": "application/zip"},
                timeout=max(self.timeout, 60.0),
            )
        except requests.RequestException as e:
            raise SyncError(f"Direct storage upload failed: {e}") from e
        if not put_resp.ok:
            raise SyncError(f"Direct storage upload failed: HTTP {put_resp.status_code}")

        commit_payload: dict[str, Any] = {
            "device": self.device_name,
            "bundleSha256": snapshot.bundle_sha256,
            "files": snapshot.files,
            "force": force,
        }
        if expected_sha256:
            commit_payload["expectedSha256"] = expected_sha256
        commit_resp = self._request_with_retry("POST", "/api/saves/commit", json=commit_payload)
        if commit_resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if commit_resp.status_code == 409:
            data = commit_resp.json() if commit_resp.content else {}
            raise ConflictError("Cloud version conflict", data.get("serverMeta") or {})
        if not commit_resp.ok:
            raise SyncError(f"Commit error: HTTP {commit_resp.status_code} {commit_resp.text[:200]}")
        return commit_resp.json()

    def upload_saves(
        self,
        zip_bytes: bytes,
        snapshot: LocalSnapshot,
        expected_sha256: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        # Large archives go straight to S3 presigned URL when supported (e.g. Yandex Cloud)
        if len(zip_bytes) > DIRECT_UPLOAD_LIMIT:
            res = self._upload_presigned(zip_bytes, snapshot, expected_sha256=expected_sha256, force=force)
            if res is not None:
                return res

        files_meta_json = json.dumps(snapshot.files, separators=(",", ":"), ensure_ascii=False)
        files_meta_b64 = base64.b64encode(files_meta_json.encode("utf-8")).decode("ascii")
        headers = {
            "Content-Type": "application/zip",
            "X-Device-Name": urllib.parse.quote(self.device_name, safe=""),
            "X-Bundle-Sha256": snapshot.bundle_sha256,
            "X-Files-Meta": files_meta_b64,
        }
        if expected_sha256:
            headers["X-Expected-Sha256"] = expected_sha256
        if force:
            headers["X-Force"] = "true"

        resp = self._request_with_retry("PUT", "/api/saves", data=zip_bytes, headers=headers)
        if resp.status_code == 413:
            res = self._upload_presigned(zip_bytes, snapshot, expected_sha256=expected_sha256, force=force)
            if res is not None:
                return res
        if resp.status_code == 401:
            raise SyncError("Invalid access token (401)")
        if resp.status_code == 409:
            data = resp.json() if resp.content else {}
            raise ConflictError("Cloud version conflict", data.get("serverMeta") or {})
        if not resp.ok:
            raise SyncError(f"Upload error: HTTP {resp.status_code} {resp.text[:200]}")
        return resp.json()


def decide_pre_launch_action(
    local_snap: LocalSnapshot,
    cloud_meta: dict[str, Any],
    last_synced_sha: str,
) -> str:
    has_local = bool(local_snap.files)
    cloud_exists = bool(cloud_meta.get("exists"))
    cloud_sha = str(cloud_meta.get("bundleSha256") or "")

    if not cloud_exists:
        return "upload" if has_local else "noop"
    if not has_local:
        return "download"
    if cloud_sha == local_snap.bundle_sha256:
        return "noop"
    if last_synced_sha and local_snap.bundle_sha256 == last_synced_sha:
        return "download"
    if last_synced_sha and cloud_sha == last_synced_sha:
        return "upload"
    return "conflict"


def format_timestamp(meta_or_ms: dict[str, Any] | int | float | None) -> str:
    if isinstance(meta_or_ms, dict):
        ms = meta_or_ms.get("updatedAtMs")
    else:
        ms = meta_or_ms
    if not ms:
        return "—"
    try:
        return time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(float(ms) / 1000.0))
    except Exception:
        return str(ms)


def latest_mtime_ms(snapshot: LocalSnapshot) -> int:
    if not snapshot.files:
        return 0
    return max(int(info.get("mtimeMs") or 0) for info in snapshot.files.values())


def perform_pull(client: SyncClient, saves_dir: str | Path, cloud_meta: dict[str, Any] | None = None) -> LocalSnapshot:
    if cloud_meta is None:
        cloud_meta = client.get_meta()
    if not cloud_meta.get("exists"):
        raise SyncError("No saves in cloud yet")
    zip_bytes = client.download_saves()
    new_snap = unpack_and_replace_saves(zip_bytes, saves_dir)
    save_state(
        {"last_synced_bundle_sha256": new_snap.bundle_sha256, "last_sync_at": int(time.time() * 1000)},
        server_url=client.server_url,
    )
    return new_snap


def perform_push(
    client: SyncClient,
    saves_dir: str | Path,
    expected_sha256: str | None = None,
    force: bool = False,
) -> tuple[LocalSnapshot, dict[str, Any]]:
    snap = scan_saves(saves_dir)
    zip_bytes, snap = pack_saves_zip(saves_dir, snap)
    meta = client.upload_saves(zip_bytes, snap, expected_sha256=expected_sha256, force=force)
    save_state(
        {"last_synced_bundle_sha256": snap.bundle_sha256, "last_sync_at": int(time.time() * 1000)},
        server_url=client.server_url,
    )
    return snap, meta


def pre_launch_sync(
    client: SyncClient,
    saves_dir: str | Path,
    conflict_resolver: Callable[[LocalSnapshot, dict[str, Any]], str],
    status_cb: Callable[[str], None] | None = None,
) -> tuple[str, LocalSnapshot]:
    def log(msg: str) -> None:
        if status_cb:
            status_cb(msg)

    log("Checking cloud...")
    local_snap = scan_saves(saves_dir)
    cloud_meta = client.get_meta()
    state = load_state(server_url=client.server_url)
    last_sha = str(state.get("last_synced_bundle_sha256") or "")

    action = decide_pre_launch_action(local_snap, cloud_meta, last_sha)
    if action == "noop":
        if cloud_meta.get("exists") and local_snap.files:
            save_state(
                {"last_synced_bundle_sha256": local_snap.bundle_sha256, "last_sync_at": int(time.time() * 1000)},
                server_url=client.server_url,
            )
        log("Already in sync")
        return "noop", local_snap

    if action == "download":
        log("Downloading newer save from cloud...")
        new_snap = perform_pull(client, saves_dir, cloud_meta)
        log("Save downloaded and verified (SQLite OK)")
        return "download", new_snap

    if action == "upload":
        log("Uploading local save to cloud...")
        expected = str(cloud_meta.get("bundleSha256") or "") if cloud_meta.get("exists") else None
        try:
            perform_push(client, saves_dir, expected_sha256=expected, force=False)
            log("Local save uploaded to cloud")
            return "upload", local_snap
        except ConflictError as ce:
            cloud_meta = ce.server_meta

    choice = conflict_resolver(local_snap, cloud_meta)
    if choice == "download":
        log("Downloading cloud version...")
        new_snap = perform_pull(client, saves_dir, cloud_meta)
        log("Cloud save installed")
        return "download", new_snap
    if choice == "upload":
        log("Uploading local version (overwrite)...")
        perform_push(client, saves_dir, force=True)
        log("Local save uploaded to cloud")
        return "upload", local_snap

    log("Launching without sync")
    return "skip", local_snap
