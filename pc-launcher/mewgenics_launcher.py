from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import tkinter.filedialog as filedialog
import tkinter.messagebox as messagebox
from pathlib import Path
from typing import Any

import customtkinter as ctk

from i18n import tr
from sync_core import (
    GLOBAL_SERVER_URL,
    PRESET_CUSTOM,
    PRESET_GLOBAL,
    PRESET_RU,
    STEAM_RUN_URI,
    YANDEX_SERVER_URL,
    ConflictError,
    LocalSnapshot,
    SyncClient,
    SyncError,
    claim_pair_code,
    detect_all_saves_dirs,
    detect_default_paths,
    format_timestamp,
    get_active_token,
    latest_mtime_ms,
    load_config,
    load_state,
    perform_pull,
    perform_push,
    pre_launch_sync,
    register_new_account,
    resolve_language,
    resolve_server_url,
    save_config,
    save_state,
    scan_saves,
    set_active_token,
)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def is_process_running(exe_name: str) -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        return exe_name.lower() in out.lower()
    except Exception:
        return False


class ConflictDialog(ctk.CTkToplevel):
    def __init__(self, parent: ctk.CTk, lang: str, local_snap: LocalSnapshot, cloud_meta: dict[str, Any]):
        super().__init__(parent)
        self.title(tr(lang, "conflict_title"))
        self.geometry("500x340")
        self.resizable(False, False)
        self.result = "skip"
        self.transient(parent)
        self.grab_set()

        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frame,
            text=tr(lang, "conflict_heading"),
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(16, 6))

        ctk.CTkLabel(
            frame,
            text=tr(lang, "conflict_sub"),
            text_color="#98a2b3",
            font=ctk.CTkFont(size=13),
        ).pack(anchor="w", padx=16, pady=(0, 12))

        local_files = ", ".join(sorted(local_snap.files.keys())) or tr(lang, "no_files")
        cloud_files = ", ".join(sorted((cloud_meta.get("files") or {}).keys())) or tr(lang, "no_files")

        info_box = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        info_box.pack(fill="x", padx=16, pady=(0, 14))

        ctk.CTkLabel(
            info_box,
            text=tr(
                lang,
                "conflict_local_box",
                ts=format_timestamp(latest_mtime_ms(local_snap)),
                files=local_files,
                sha=local_snap.bundle_sha256[:12],
            ),
            justify="left",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            info_box,
            text=tr(
                lang,
                "conflict_cloud_box",
                device=cloud_meta.get("device", "?"),
                ts=format_timestamp(cloud_meta),
                files=cloud_files,
                sha=str(cloud_meta.get("bundleSha256") or "")[:12],
            ),
            justify="left",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=12, pady=(0, 10))

        btn_row = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        ctk.CTkButton(
            btn_row,
            text=tr(lang, "btn_conflict_download"),
            fg_color="#7c5cff",
            hover_color="#6a47ff",
            command=lambda: self._pick("download"),
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text=tr(lang, "btn_conflict_upload"),
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=lambda: self._pick("upload"),
        ).pack(side="left", expand=True, fill="x", padx=6)

        ctk.CTkButton(
            btn_row,
            text=tr(lang, "btn_conflict_skip"),
            fg_color="#374151",
            hover_color="#4b5563",
            command=lambda: self._pick("skip"),
        ).pack(side="left", expand=True, fill="x", padx=(6, 0))

        self.protocol("WM_DELETE_WINDOW", lambda: self._pick("skip"))

    def _pick(self, value: str) -> None:
        self.result = value
        self.destroy()


class PairDialog(ctk.CTkToplevel):
    def __init__(self, parent: "MewgenicsLauncherApp"):
        super().__init__(parent)
        self.app = parent
        self.lang = resolve_language(parent.config_data)
        self.title(tr(self.lang, "pair_title"))
        self.geometry("460x400")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frame,
            text=tr(self.lang, "pair_heading"),
            font=ctk.CTkFont(size=18, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(16, 4))

        ctk.CTkLabel(
            frame,
            text=tr(self.lang, "pair_sub"),
            text_color="#98a2b3",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=16, pady=(0, 12))

        s1 = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        s1.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(s1, text=tr(self.lang, "pair_s1_title"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        self.code_label = ctk.CTkLabel(
            s1,
            text="— — —   — — —",
            font=ctk.CTkFont(family="Consolas", size=24, weight="bold"),
            text_color="#a78bfa",
        )
        self.code_label.pack(pady=(4, 4))
        self.code_hint = ctk.CTkLabel(s1, text="", font=ctk.CTkFont(size=11), text_color="#98a2b3")
        self.code_hint.pack(pady=(0, 4))
        self.gen_btn = ctk.CTkButton(
            s1,
            text=tr(self.lang, "btn_gen_code"),
            fg_color="#7c5cff",
            hover_color="#6a47ff",
            command=self._generate_code,
        )
        self.gen_btn.pack(fill="x", padx=12, pady=(4, 12))

        s2 = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        s2.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(s2, text=tr(self.lang, "pair_s2_title"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 6)
        )
        row = ctk.CTkFrame(s2, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 10))
        self.code_entry = ctk.CTkEntry(
            row, placeholder_text=tr(self.lang, "pair_code_placeholder"), font=ctk.CTkFont(size=14)
        )
        self.code_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.claim_btn = ctk.CTkButton(
            row,
            text=tr(self.lang, "btn_link"),
            width=100,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self._claim_code,
        )
        self.claim_btn.pack(side="left")

        self.pair_status = ctk.CTkLabel(frame, text="", font=ctk.CTkFont(size=12), text_color="#98a2b3")
        self.pair_status.pack(anchor="w", padx=16, pady=(0, 6))

    def _generate_code(self) -> None:
        self.gen_btn.configure(state="disabled")
        self.pair_status.configure(text=tr(self.lang, "pair_status_requesting"), text_color="#60a5fa")

        def worker():
            try:
                self.app._ensure_token()
                client = self.app._make_client()
                info = client.create_pair_code()
                code = str(info.get("code") or "")
                formatted = f"{code[:3]} {code[3:]}" if len(code) == 6 else code

                def _ok():
                    self.code_label.configure(text=formatted)
                    self.code_hint.configure(text=tr(self.lang, "pair_code_hint"))
                    self.clipboard_clear()
                    self.clipboard_append(code)
                    self.pair_status.configure(text=tr(self.lang, "pair_status_ready"), text_color="#22c55e")
                    self.gen_btn.configure(state="normal")
                self.after(0, _ok)
            except Exception as e:
                self.after(0, lambda: [
                    self.pair_status.configure(text=tr(self.lang, "status_error", err=e), text_color="#ef4444"),
                    self.gen_btn.configure(state="normal"),
                ])

        threading.Thread(target=worker, daemon=True).start()

    def _claim_code(self) -> None:
        raw = self.code_entry.get().strip()
        if not raw:
            self.pair_status.configure(text=tr(self.lang, "pair_status_enter"), text_color="#f59e0b")
            return
        self.claim_btn.configure(state="disabled")
        self.pair_status.configure(text=tr(self.lang, "pair_status_checking"), text_color="#60a5fa")

        def worker():
            try:
                server_url = resolve_server_url(self.app.config_data)
                new_token = claim_pair_code(server_url, raw)

                def _ok():
                    set_active_token(self.app.config_data, new_token)
                    save_config(self.app.config_data)
                    save_state({"last_synced_bundle_sha256": ""}, server_url=server_url)
                    self.app._append_log(tr(self.lang, "log_paired"))
                    self.app._run_bg(self.app._check_cloud_silent)
                    messagebox.showinfo(tr(self.lang, "pair_done_title"), tr(self.lang, "pair_done_msg"), parent=self)
                    self.destroy()
                self.after(0, _ok)
            except Exception as e:
                self.after(0, lambda: [
                    self.pair_status.configure(text=tr(self.lang, "status_error", err=e), text_color="#ef4444"),
                    self.claim_btn.configure(state="normal"),
                ])

        threading.Thread(target=worker, daemon=True).start()


class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, parent: ctk.CTk, config: dict[str, Any], on_save):
        super().__init__(parent)
        self.lang = resolve_language(config)
        self.title(tr(self.lang, "settings_title"))
        self.geometry("600x680")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_save = on_save
        self.config_copy = dict(config)
        if isinstance(config.get("tokens"), dict):
            self.config_copy["tokens"] = dict(config["tokens"])

        scroll = ctk.CTkScrollableFrame(self, corner_radius=12)
        scroll.pack(fill="both", expand=True, padx=16, pady=16)

        # Server & language preset
        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_server_section"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(8, 4)
        )
        self.server_labels = {
            tr(self.lang, "preset_ru"): PRESET_RU,
            tr(self.lang, "preset_global"): PRESET_GLOBAL,
            tr(self.lang, "preset_custom"): PRESET_CUSTOM,
        }
        cur_preset = str(config.get("server_preset") or PRESET_GLOBAL)
        cur_preset_label = next(
            (k for k, v in self.server_labels.items() if v == cur_preset),
            tr(self.lang, "preset_global"),
        )
        self.server_preset_var = ctk.StringVar(value=cur_preset_label)
        self.server_seg = ctk.CTkSegmentedButton(
            scroll,
            values=list(self.server_labels.keys()),
            variable=self.server_preset_var,
            command=lambda _: self._update_server_ui(),
        )
        self.server_seg.pack(fill="x", padx=12, pady=(0, 6))

        self.server_url_label = ctk.CTkLabel(
            scroll, text=tr(self.lang, "settings_custom_url"), font=ctk.CTkFont(size=12), text_color="#cbd5e1"
        )
        self.server_url_label.pack(anchor="w", padx=12, pady=(2, 2))
        self.server_entry = ctk.CTkEntry(scroll)
        self.server_entry.pack(fill="x", padx=12)

        self.custom_lang_label = ctk.CTkLabel(
            scroll, text=tr(self.lang, "settings_custom_lang"), font=ctk.CTkFont(size=12), text_color="#cbd5e1"
        )
        self.custom_lang_label.pack(anchor="w", padx=12, pady=(6, 2))
        self.lang_choices = {tr(self.lang, "settings_lang_ru"): "ru", tr(self.lang, "settings_lang_en"): "en"}
        cur_cl = str(config.get("custom_lang") or "ru")
        cur_cl_label = next((k for k, v in self.lang_choices.items() if v == cur_cl), tr(self.lang, "settings_lang_ru"))
        self.custom_lang_var = ctk.StringVar(value=cur_cl_label)
        self.custom_lang_seg = ctk.CTkSegmentedButton(
            scroll,
            values=list(self.lang_choices.keys()),
            variable=self.custom_lang_var,
        )
        self.custom_lang_seg.pack(fill="x", padx=12, pady=(0, 6))

        # Launch mode preset (PC only)
        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_launch_section"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(14, 4)
        )
        self.mode_steam_lbl = tr(self.lang, "mode_steam")
        self.mode_custom_lbl = tr(self.lang, "mode_custom")
        initial_mode = self.mode_steam_lbl if config.get("launch_mode", "steam") == "steam" else self.mode_custom_lbl
        self.mode_var = ctk.StringVar(value=initial_mode)
        self.mode_seg = ctk.CTkSegmentedButton(
            scroll,
            values=[self.mode_steam_lbl, self.mode_custom_lbl],
            variable=self.mode_var,
            command=lambda _: self._update_mode_ui(),
        )
        self.mode_seg.pack(fill="x", padx=12, pady=(0, 6))

        self.mode_hint = ctk.CTkLabel(
            scroll,
            text="",
            justify="left",
            wraplength=520,
            font=ctk.CTkFont(size=11),
            text_color="#98a2b3",
        )
        self.mode_hint.pack(anchor="w", padx=12, pady=(0, 6))

        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_exe_label"), font=ctk.CTkFont(size=12), text_color="#cbd5e1").pack(
            anchor="w", padx=12, pady=(4, 2)
        )
        exe_row = ctk.CTkFrame(scroll, fg_color="transparent")
        exe_row.pack(fill="x", padx=12)
        self.exe_entry = ctk.CTkEntry(exe_row)
        self.exe_entry.insert(0, config.get("game_exe", ""))
        self.exe_entry.pack(side="left", fill="x", expand=True)
        self.exe_browse_btn = ctk.CTkButton(exe_row, text="...", width=40, command=self._browse_exe)
        self.exe_browse_btn.pack(side="left", padx=(6, 0))

        # Saves directory
        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_saves_section"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(14, 4)
        )
        self.saves_auto_var = ctk.BooleanVar(value=bool(config.get("saves_auto", True)))
        ctk.CTkCheckBox(
            scroll,
            text=tr(self.lang, "settings_saves_auto"),
            variable=self.saves_auto_var,
            command=self._update_saves_ui,
        ).pack(anchor="w", padx=12, pady=(0, 6))

        self.found_profiles = detect_all_saves_dirs(launch_mode=config.get("launch_mode", "steam"))
        self.profile_map: dict[str, str] = {}
        profile_labels: list[str] = []
        for label, path in self.found_profiles:
            display = f"{label}  ({path})"
            self.profile_map[display] = path
            profile_labels.append(display)

        if profile_labels:
            self.profile_menu = ctk.CTkOptionMenu(
                scroll,
                values=profile_labels,
                command=self._on_profile_picked,
            )
            self.profile_menu.pack(fill="x", padx=12, pady=(0, 6))
        else:
            self.profile_menu = None

        saves_row = ctk.CTkFrame(scroll, fg_color="transparent")
        saves_row.pack(fill="x", padx=12)
        self.saves_entry = ctk.CTkEntry(saves_row)
        self.saves_entry.insert(0, config.get("saves_dir", ""))
        self.saves_entry.pack(side="left", fill="x", expand=True)
        self.saves_browse_btn = ctk.CTkButton(saves_row, text="...", width=40, command=self._browse_dir)
        self.saves_browse_btn.pack(side="left", padx=(6, 0))

        ctk.CTkLabel(
            scroll,
            text=tr(self.lang, "settings_saves_hint"),
            justify="left",
            wraplength=520,
            font=ctk.CTkFont(size=11),
            text_color="#98a2b3",
        ).pack(anchor="w", padx=12, pady=(6, 6))

        self.auto_var = ctk.BooleanVar(value=bool(config.get("auto_launch", False)))
        ctk.CTkCheckBox(
            scroll,
            text=tr(self.lang, "settings_auto_launch"),
            variable=self.auto_var,
        ).pack(anchor="w", padx=12, pady=(10, 8))

        # Advanced section
        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_advanced_section"), font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        ctk.CTkLabel(scroll, text=tr(self.lang, "settings_device_label"), font=ctk.CTkFont(size=12), text_color="#cbd5e1").pack(
            anchor="w", padx=12, pady=(2, 2)
        )
        self.device_entry = ctk.CTkEntry(scroll)
        self.device_entry.insert(0, config.get("device_name", "PC"))
        self.device_entry.pack(fill="x", padx=12)

        ctk.CTkButton(
            scroll,
            text=tr(self.lang, "btn_reset_profile"),
            fg_color="#374151",
            hover_color="#4b5563",
            height=30,
            command=self._reset_profile,
        ).pack(anchor="w", padx=12, pady=(10, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(
            btn_row, text=tr(self.lang, "btn_save"), fg_color="#7c5cff", hover_color="#6a47ff", command=self._save
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            btn_row, text=tr(self.lang, "btn_cancel"), fg_color="#374151", hover_color="#4b5563", command=self.destroy
        ).pack(side="right")

        self._update_server_ui()
        self._update_mode_ui()
        self._update_saves_ui()

    def _selected_preset(self) -> str:
        return self.server_labels.get(self.server_preset_var.get(), PRESET_GLOBAL)

    def _update_server_ui(self) -> None:
        preset = self._selected_preset()
        self.server_entry.configure(state="normal")
        self.server_entry.delete(0, "end")
        if preset == PRESET_GLOBAL:
            self.server_entry.insert(0, GLOBAL_SERVER_URL)
            self.server_entry.configure(state="disabled")
            self.custom_lang_seg.configure(state="disabled")
        elif preset == PRESET_RU:
            val = str(self.config_copy.get("yandex_server_url") or "") or YANDEX_SERVER_URL
            self.server_entry.insert(0, val)
            if YANDEX_SERVER_URL:
                self.server_entry.configure(state="disabled")
            self.custom_lang_seg.configure(state="disabled")
        else:
            self.server_entry.insert(0, str(self.config_copy.get("custom_server_url") or ""))
            self.custom_lang_seg.configure(state="normal")

    def _update_mode_ui(self) -> None:
        is_steam = self.mode_var.get() == self.mode_steam_lbl
        if is_steam:
            self.exe_entry.configure(state="disabled")
            self.exe_browse_btn.configure(state="disabled")
            self.mode_hint.configure(text=tr(self.lang, "settings_mode_steam_hint", uri=STEAM_RUN_URI))
        else:
            self.exe_entry.configure(state="normal")
            self.exe_browse_btn.configure(state="normal")
            self.mode_hint.configure(text=tr(self.lang, "settings_mode_custom_hint"))

    def _update_saves_ui(self) -> None:
        if self.saves_auto_var.get():
            mode = "steam" if self.mode_var.get() == self.mode_steam_lbl else "custom"
            _, auto_saves = detect_default_paths(launch_mode=mode)
            if auto_saves:
                self.saves_entry.configure(state="normal")
                self.saves_entry.delete(0, "end")
                self.saves_entry.insert(0, auto_saves)
            self.saves_entry.configure(state="disabled")
            self.saves_browse_btn.configure(state="disabled")
        else:
            self.saves_entry.configure(state="normal")
            self.saves_browse_btn.configure(state="normal")

    def _on_profile_picked(self, choice: str) -> None:
        path = self.profile_map.get(choice)
        if path:
            self.saves_auto_var.set(False)
            self.saves_entry.configure(state="normal")
            self.saves_browse_btn.configure(state="normal")
            self.saves_entry.delete(0, "end")
            self.saves_entry.insert(0, path)

    def _browse_exe(self) -> None:
        path = filedialog.askopenfilename(title=tr(self.lang, "dlg_browse_exe"), filetypes=[("EXE", "*.exe"), ("All", "*.*")])
        if path:
            self.exe_entry.delete(0, "end")
            self.exe_entry.insert(0, path)

    def _browse_dir(self) -> None:
        path = filedialog.askdirectory(title=tr(self.lang, "dlg_browse_dir"))
        if path:
            self.saves_entry.delete(0, "end")
            self.saves_entry.insert(0, path)

    def _reset_profile(self) -> None:
        if not messagebox.askyesno(
            tr(self.lang, "settings_reset_title"),
            tr(self.lang, "settings_reset_confirm"),
            parent=self,
        ):
            return
        preset = self._selected_preset()
        set_active_token(self.config_copy, "", preset=preset)
        url = resolve_server_url({**self.config_copy, "server_preset": preset})
        if url:
            save_state({"last_synced_bundle_sha256": ""}, server_url=url)
        messagebox.showinfo(tr(self.lang, "pair_done_title"), tr(self.lang, "settings_reset_done"), parent=self)

    def _save(self) -> None:
        preset = self._selected_preset()
        mode = "steam" if self.mode_var.get() == self.mode_steam_lbl else "custom"
        saves_auto = bool(self.saves_auto_var.get())
        saves_dir = self.saves_entry.get().strip()
        if saves_auto:
            _, detected = detect_default_paths(launch_mode=mode)
            if detected:
                saves_dir = detected

        entered_url = self.server_entry.get().strip().rstrip("/")
        yandex_url = str(self.config_copy.get("yandex_server_url") or "")
        custom_url = str(self.config_copy.get("custom_server_url") or "")
        if preset == PRESET_RU and not YANDEX_SERVER_URL:
            yandex_url = entered_url
        elif preset == PRESET_CUSTOM:
            custom_url = entered_url

        cfg = {
            **self.config_copy,
            "server_preset": preset,
            "yandex_server_url": yandex_url,
            "custom_server_url": custom_url,
            "custom_lang": self.lang_choices.get(self.custom_lang_var.get(), "ru"),
            "device_name": self.device_entry.get().strip() or "PC",
            "launch_mode": mode,
            "game_exe": self.exe_entry.get().strip(),
            "saves_dir": saves_dir,
            "saves_auto": saves_auto,
            "auto_launch": bool(self.auto_var.get()),
        }
        save_config(cfg)
        self.on_save(cfg)
        self.destroy()


class MewgenicsLauncherApp(ctk.CTk):
    def __init__(self, auto_flag: bool = False):
        super().__init__()
        self.config_data = load_config()
        self.lang = resolve_language(self.config_data)
        self.title(tr(self.lang, "app_title"))
        self.geometry("580x495")
        self.minsize(540, 460)
        self.busy = False
        self.last_cloud_meta: dict[str, Any] | None = None
        self.auto_flag = auto_flag

        self._build_ui()
        self._apply_language()
        self._refresh_local_info()

        self._run_bg(lambda: self._bootstrap(auto_start=auto_flag or bool(self.config_data.get("auto_launch"))))

    def _t(self, key: str, **kwargs) -> str:
        return tr(self.lang, key, **kwargs)

    def _build_ui(self) -> None:
        root = ctk.CTkFrame(self, corner_radius=0, fg_color="#111318")
        root.pack(fill="both", expand=True)

        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", padx=22, pady=(18, 8))
        self.header_title = ctk.CTkLabel(header, text="", font=ctk.CTkFont(size=24, weight="bold"))
        self.header_title.pack(side="left")

        self.settings_btn = ctk.CTkButton(
            header,
            text="",
            width=105,
            fg_color="#252936",
            hover_color="#323748",
            command=self._open_settings,
        )
        self.settings_btn.pack(side="right")

        self.pair_btn = ctk.CTkButton(
            header,
            text="",
            width=155,
            fg_color="#252936",
            hover_color="#323748",
            command=self._open_pair,
        )
        self.pair_btn.pack(side="right", padx=(0, 8))

        # Server / language quick switcher
        switch_row = ctk.CTkFrame(root, fg_color="transparent")
        switch_row.pack(fill="x", padx=22, pady=(0, 10))
        self.switch_label = ctk.CTkLabel(
            switch_row, text="", font=ctk.CTkFont(size=12), text_color="#98a2b3"
        )
        self.switch_label.pack(side="left", padx=(0, 10))

        self.ru_label = "RU (Yandex)"
        self.global_label = "Global (Vercel)"
        initial_switch = self.ru_label if self.config_data.get("server_preset") == PRESET_RU else self.global_label
        self.server_switch_var = ctk.StringVar(value=initial_switch)
        self.server_switch = ctk.CTkSegmentedButton(
            switch_row,
            values=[self.ru_label, self.global_label],
            variable=self.server_switch_var,
            command=self._on_server_switch,
        )
        self.server_switch.pack(side="left", fill="x", expand=True)

        card = ctk.CTkFrame(root, fg_color="#1a1d24", corner_radius=14, border_width=1, border_color="#2c313d")
        card.pack(fill="x", padx=22, pady=(2, 14))

        self.status_label = ctk.CTkLabel(
            card,
            text="",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#60a5fa",
        )
        self.status_label.pack(anchor="w", padx=16, pady=(14, 8))

        self.local_info_label = ctk.CTkLabel(
            card,
            text="",
            justify="left",
            font=ctk.CTkFont(size=12),
            text_color="#cbd5e1",
        )
        self.local_info_label.pack(anchor="w", padx=16, pady=2)

        self.cloud_info_label = ctk.CTkLabel(
            card,
            text="",
            justify="left",
            font=ctk.CTkFont(size=12),
            text_color="#98a2b3",
        )
        self.cloud_info_label.pack(anchor="w", padx=16, pady=(2, 8))

        self.paths_label = ctk.CTkLabel(
            card,
            text="",
            justify="left",
            wraplength=500,
            font=ctk.CTkFont(size=11),
            text_color="#64748b",
        )
        self.paths_label.pack(anchor="w", padx=16, pady=(0, 14))

        self.play_btn = ctk.CTkButton(
            root,
            text="",
            height=48,
            corner_radius=12,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color="#7c5cff",
            hover_color="#6a47ff",
            command=self._on_play,
        )
        self.play_btn.pack(fill="x", padx=22, pady=(4, 10))

        sub_row = ctk.CTkFrame(root, fg_color="transparent")
        sub_row.pack(fill="x", padx=22, pady=(0, 12))

        self.pull_btn = ctk.CTkButton(
            sub_row,
            text="",
            height=36,
            fg_color="#252936",
            hover_color="#323748",
            command=self._on_pull,
        )
        self.pull_btn.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.push_btn = ctk.CTkButton(
            sub_row,
            text="",
            height=36,
            fg_color="#252936",
            hover_color="#323748",
            command=self._on_push,
        )
        self.push_btn.pack(side="left", expand=True, fill="x", padx=5)

        self.refresh_btn = ctk.CTkButton(
            sub_row,
            text="",
            height=36,
            width=104,
            fg_color="#252936",
            hover_color="#323748",
            command=lambda: self._run_bg(self._check_cloud_silent),
        )
        self.refresh_btn.pack(side="left", padx=(5, 0))

        self.log_box = ctk.CTkTextbox(
            root,
            height=104,
            fg_color="#0e1015",
            border_width=1,
            border_color="#232733",
            font=ctk.CTkFont(family="Consolas", size=11),
        )
        self.log_box.pack(fill="both", expand=True, padx=22, pady=(0, 18))
        self.log_box.configure(state="disabled")

    def _apply_language(self) -> None:
        self.lang = resolve_language(self.config_data)
        self.title(self._t("app_title"))
        self.header_title.configure(text=self._t("header_title"))
        self.settings_btn.configure(text=self._t("btn_settings"))
        self.pair_btn.configure(text=self._t("btn_pair"))
        self.switch_label.configure(text=self._t("label_server_switch"))
        self.play_btn.configure(text=self._t("btn_play"))
        self.pull_btn.configure(text=self._t("btn_pull"))
        self.push_btn.configure(text=self._t("btn_push"))
        self.refresh_btn.configure(text=self._t("btn_refresh"))
        self.status_label.configure(text=self._t("status_connecting"))
        self.cloud_info_label.configure(text=self._t("label_cloud_unchecked"))

        preset = self.config_data.get("server_preset")
        if preset == PRESET_RU:
            self.server_switch_var.set(self.ru_label)
        elif preset == PRESET_GLOBAL:
            self.server_switch_var.set(self.global_label)

    def _on_server_switch(self, value: str) -> None:
        new_preset = PRESET_RU if value == self.ru_label else PRESET_GLOBAL
        if self.config_data.get("server_preset") == new_preset:
            return
        self.config_data["server_preset"] = new_preset
        save_config(self.config_data)
        self._apply_language()
        self._refresh_local_info()
        self._append_log(self._t("log_server_switched", server=value, lang=self.lang.upper()))
        self._run_bg(self._check_cloud_silent)

    def _append_log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")

        def _do():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{stamp}] {text}\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _do)

    def _set_status(self, text: str, color: str = "#e8ecf4") -> None:
        self.after(0, lambda: self.status_label.configure(text=text, text_color=color))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.after(0, lambda: [
            self.play_btn.configure(state=state),
            self.pull_btn.configure(state=state),
            self.push_btn.configure(state=state),
            self.refresh_btn.configure(state=state),
            self.server_switch.configure(state=state),
        ])

    def _ensure_token(self) -> None:
        server_url = resolve_server_url(self.config_data)
        if not server_url:
            if self.config_data.get("server_preset") == PRESET_RU:
                raise SyncError(self._t("status_yandex_not_set"))
            raise SyncError(self._t("err_server_not_configured"))
        if not get_active_token(self.config_data):
            self._set_status(self._t("status_creating_profile"), "#60a5fa")
            reg = register_new_account(server_url)
            set_active_token(self.config_data, reg["token"])
            save_config(self.config_data)
            self._append_log(self._t("log_profile_created"))

    def _bootstrap(self, auto_start: bool = False) -> None:
        self._ensure_token()
        self._check_cloud_silent()
        if auto_start:
            self.after(300, self._on_play)

    def _refresh_local_info(self) -> None:
        saves_dir = self.config_data.get("saves_dir", "")
        mode = self.config_data.get("launch_mode", "steam")
        game_exe = self.config_data.get("game_exe", "")
        snap = scan_saves(saves_dir) if saves_dir else None
        if snap and snap.files:
            names = ", ".join(sorted(snap.files.keys()))
            self.local_info_label.configure(
                text=self._t(
                    "label_local_fmt",
                    names=names,
                    ts=format_timestamp(latest_mtime_ms(snap)),
                    sha=snap.bundle_sha256[:10],
                )
            )
        else:
            self.local_info_label.configure(text=self._t("label_local_none"))
        launch_desc = self._t("mode_steam") if mode == "steam" else (game_exe or self._t("label_exe_missing"))
        self.paths_label.configure(
            text=self._t(
                "label_paths_fmt",
                launch=launch_desc,
                saves=saves_dir or self._t("label_saves_auto_pending"),
            )
        )

    def _make_client(self) -> SyncClient:
        return SyncClient(
            server_url=resolve_server_url(self.config_data),
            token=get_active_token(self.config_data),
            device_name=self.config_data.get("device_name", "PC"),
        )

    def _run_bg(self, fn) -> None:
        if self.busy:
            return
        self._set_busy(True)

        def runner():
            try:
                fn()
            except Exception as e:
                self._set_status(self._t("status_error", err=e), "#ef4444")
                self._append_log(self._t("log_error", err=e))
            finally:
                self._set_busy(False)
                self.after(0, self._refresh_local_info)

        threading.Thread(target=runner, daemon=True).start()

    def _check_cloud_silent(self) -> None:
        server_url = resolve_server_url(self.config_data)
        if not server_url:
            msg = self._t("status_yandex_not_set") if self.config_data.get("server_preset") == PRESET_RU else self._t("err_server_not_configured")
            self._set_status(msg, "#f59e0b")
            self.after(0, lambda: self.cloud_info_label.configure(text=self._t("label_cloud_unchecked"), text_color="#98a2b3"))
            return
        self._ensure_token()
        self._set_status(self._t("status_checking_cloud"), "#60a5fa")
        client = self._make_client()
        meta = client.get_meta()
        self.last_cloud_meta = meta
        if meta.get("exists"):
            txt = self._t(
                "label_cloud_fmt",
                device=meta.get("device", "?"),
                ts=format_timestamp(meta),
                sha=str(meta.get("bundleSha256") or "")[:10],
            )
            self.after(0, lambda: self.cloud_info_label.configure(text=txt, text_color="#cbd5e1"))
            self._set_status(self._t("status_connected"), "#22c55e")
        else:
            self.after(0, lambda: self.cloud_info_label.configure(text=self._t("label_cloud_empty"), text_color="#98a2b3"))
            self._set_status(self._t("status_empty_cloud"), "#22c55e")

    def _resolve_conflict_on_ui(self, local_snap: LocalSnapshot, cloud_meta: dict[str, Any]) -> str:
        done = threading.Event()
        holder = {"choice": "skip"}

        def show():
            dlg = ConflictDialog(self, self.lang, local_snap, cloud_meta)
            self.wait_window(dlg)
            holder["choice"] = dlg.result
            done.set()

        self.after(0, show)
        done.wait()
        return holder["choice"]

    def _open_pair(self) -> None:
        if not resolve_server_url(self.config_data):
            self._set_status(self._t("status_yandex_not_set"), "#f59e0b")
            return
        PairDialog(self)

    def _open_settings(self) -> None:
        def on_save(cfg: dict[str, Any]):
            self.config_data = cfg
            self._apply_language()
            self._refresh_local_info()
            self._append_log(self._t("log_settings_saved"))
            self._run_bg(self._bootstrap)
        SettingsDialog(self, self.config_data, on_save)

    def _current_exe_name(self) -> str:
        if self.config_data.get("launch_mode", "steam") == "steam":
            return "Mewgenics.exe"
        return Path(self.config_data.get("game_exe") or "Mewgenics.exe").name

    def _on_pull(self) -> None:
        self._run_bg(self._do_pull)

    def _do_pull(self) -> None:
        self._ensure_token()
        saves_dir = self.config_data.get("saves_dir", "")
        if not saves_dir:
            raise SyncError(self._t("err_no_saves_dir"))
        if is_process_running(self._current_exe_name()):
            raise SyncError(self._t("err_game_running"))
        self._set_status(self._t("status_downloading"), "#60a5fa")
        self._append_log(self._t("log_pull_start"))
        client = self._make_client()
        snap = perform_pull(client, saves_dir)
        self._append_log(self._t("log_pull_done", files=", ".join(sorted(snap.files.keys())), sha=snap.bundle_sha256[:10]))
        self._set_status(self._t("status_downloaded"), "#22c55e")
        self._check_cloud_silent()

    def _on_push(self) -> None:
        self._run_bg(self._do_push)

    def _do_push(self) -> None:
        self._ensure_token()
        saves_dir = self.config_data.get("saves_dir", "")
        if not saves_dir:
            raise SyncError(self._t("err_no_saves_dir"))
        if is_process_running(self._current_exe_name()):
            raise SyncError(self._t("err_game_running"))
        self._set_status(self._t("status_uploading"), "#60a5fa")
        self._append_log(self._t("log_push_start"))
        client = self._make_client()
        snap, _ = perform_push(client, saves_dir, force=True)
        self._append_log(self._t("log_push_done", files=", ".join(sorted(snap.files.keys())), sha=snap.bundle_sha256[:10]))
        self._set_status(self._t("status_uploaded"), "#22c55e")
        self._check_cloud_silent()

    def _on_play(self) -> None:
        self._run_bg(self._do_play_flow)

    def _do_play_flow(self) -> None:
        self._ensure_token()
        mode = self.config_data.get("launch_mode", "steam")
        game_exe = self.config_data.get("game_exe", "")
        saves_dir = self.config_data.get("saves_dir", "")
        exe_name = self._current_exe_name()

        if mode == "custom" and (not game_exe or not Path(game_exe).is_file()):
            raise SyncError(self._t("err_exe_not_found", exe=game_exe))
        if is_process_running(exe_name):
            raise SyncError(self._t("err_already_running", exe=exe_name))

        client = self._make_client()
        action = "skip"
        pre_sha = ""

        if saves_dir:
            self._set_status(self._t("status_sync_before_play"), "#60a5fa")
            action, pre_snap = pre_launch_sync(
                client,
                saves_dir,
                conflict_resolver=self._resolve_conflict_on_ui,
                status_cb=lambda m: self._append_log(m),
            )
            pre_sha = pre_snap.bundle_sha256
            self.after(0, self._refresh_local_info)
        else:
            self._append_log(self._t("log_no_saves_pre"))

        self._set_status(self._t("status_launching"), "#a78bfa")
        if mode == "steam":
            self._append_log(self._t("log_launch_steam", uri=STEAM_RUN_URI))
            os.startfile(STEAM_RUN_URI)  # type: ignore[attr-defined]
            self.after(0, self.iconify)
            started = False
            for _ in range(60):
                if is_process_running(exe_name):
                    started = True
                    break
                time.sleep(1.0)
            if not started:
                self.after(0, self.deiconify)
                raise SyncError(self._t("err_steam_timeout"))
            while is_process_running(exe_name):
                time.sleep(1.5)
        else:
            self._append_log(self._t("log_launch_custom", exe=game_exe, action=action))
            proc = subprocess.Popen([game_exe], cwd=str(Path(game_exe).parent))
            self.after(0, self.iconify)
            proc.wait()
            while is_process_running(exe_name):
                time.sleep(1.5)

        self.after(0, self.deiconify)
        self._append_log(self._t("log_game_closed"))
        self._set_status(self._t("status_checking_after"), "#60a5fa")
        time.sleep(1.5)

        if self.config_data.get("saves_auto", True):
            _, detected = detect_default_paths(launch_mode=mode)
            if detected and detected != saves_dir:
                saves_dir = detected
                self.config_data["saves_dir"] = detected
                save_config(self.config_data)
                self._append_log(self._t("log_saves_detected", path=detected))

        if not saves_dir:
            self._set_status(self._t("status_no_saves_dir_after"), "#f59e0b")
            return

        post_snap = scan_saves(saves_dir)
        state = load_state(server_url=client.server_url)
        last_sha = str(state.get("last_synced_bundle_sha256") or "")

        if not post_snap.files:
            self._append_log(self._t("log_no_saves_post"))
            self._set_status(self._t("status_no_saves_after"), "#98a2b3")
            return

        if post_snap.bundle_sha256 == pre_sha and post_snap.bundle_sha256 == last_sha:
            self._append_log(self._t("log_unchanged"))
            self._set_status(self._t("status_unchanged"), "#22c55e")
            return

        if action == "skip":
            self._append_log(self._t("log_skip_confirm"))
            ans = self._ask_yes_no_ui(self._t("dlg_skip_push_confirm"))
            if not ans:
                self._set_status(self._t("status_upload_canceled"), "#98a2b3")
                return
            snap, _ = perform_push(client, saves_dir, force=True)
            self._append_log(self._t("log_push_post_done", sha=snap.bundle_sha256[:10]))
            self._set_status(self._t("status_uploaded"), "#22c55e")
            self._check_cloud_silent()
            return

        self._append_log(self._t("log_changes_detected"))
        self._set_status(self._t("status_uploading_new"), "#60a5fa")
        try:
            snap, _ = perform_push(client, saves_dir, expected_sha256=last_sha or None, force=False)
            self._append_log(self._t("log_sync_done", sha=snap.bundle_sha256[:10]))
            self._set_status(self._t("status_synced"), "#22c55e")
            self._check_cloud_silent()
        except ConflictError as ce:
            choice = self._resolve_conflict_on_ui(post_snap, ce.server_meta)
            if choice == "upload":
                snap, _ = perform_push(client, saves_dir, force=True)
                self._append_log(self._t("log_conflict_upload", sha=snap.bundle_sha256[:10]))
                self._set_status(self._t("status_local_uploaded"), "#22c55e")
            elif choice == "download":
                snap = perform_pull(client, saves_dir, ce.server_meta)
                self._append_log(self._t("log_conflict_download", sha=snap.bundle_sha256[:10]))
                self._set_status(self._t("status_cloud_installed"), "#22c55e")
            else:
                self._set_status(self._t("status_conflict_skipped"), "#f59e0b")

    def _ask_yes_no_ui(self, prompt: str) -> bool:
        done = threading.Event()
        holder = {"ans": False}

        def show():
            holder["ans"] = messagebox.askyesno(self._t("dlg_app_title"), prompt, parent=self)
            done.set()

        self.after(0, show)
        done.wait()
        return holder["ans"]


def main() -> int:
    if "--check" in sys.argv:
        cfg = load_config()
        print(
            f"OK preset={cfg.get('server_preset')} lang={resolve_language(cfg)} "
            f"mode={cfg.get('launch_mode')} game_exe={cfg.get('game_exe')} "
            f"saves_dir={cfg.get('saves_dir')} server={resolve_server_url(cfg)}"
        )
        return 0
    auto_flag = "--auto" in sys.argv
    app = MewgenicsLauncherApp(auto_flag=auto_flag)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
