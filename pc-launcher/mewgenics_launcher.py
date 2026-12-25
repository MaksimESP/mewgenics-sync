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

from sync_core import (
    DEFAULT_SERVER_URL,
    STEAM_RUN_URI,
    ConflictError,
    LocalSnapshot,
    SyncClient,
    SyncError,
    claim_pair_code,
    detect_all_saves_dirs,
    detect_default_paths,
    format_timestamp,
    latest_mtime_ms,
    load_config,
    load_state,
    perform_pull,
    perform_push,
    pre_launch_sync,
    register_new_account,
    save_config,
    save_state,
    scan_saves,
)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

MODE_STEAM_LABEL = "По умолчанию (Steam)"
MODE_CUSTOM_LABEL = "На свой выбор"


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
    def __init__(self, parent: ctk.CTk, local_snap: LocalSnapshot, cloud_meta: dict[str, Any]):
        super().__init__(parent)
        self.title("Конфликт сохранений")
        self.geometry("500x340")
        self.resizable(False, False)
        self.result = "skip"
        self.transient(parent)
        self.grab_set()

        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frame,
            text="Локальный и облачный сейвы отличаются",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(16, 6))

        ctk.CTkLabel(
            frame,
            text="Выберите, какую версию использовать перед запуском игры:",
            text_color="#98a2b3",
            font=ctk.CTkFont(size=13),
        ).pack(anchor="w", padx=16, pady=(0, 12))

        local_files = ", ".join(sorted(local_snap.files.keys())) or "нет файлов"
        cloud_files = ", ".join(sorted((cloud_meta.get("files") or {}).keys())) or "нет файлов"

        info_box = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        info_box.pack(fill="x", padx=16, pady=(0, 14))

        ctk.CTkLabel(
            info_box,
            text=(
                f"💻 Локально (этот ПК):\n"
                f"   Изменён: {format_timestamp(latest_mtime_ms(local_snap))}\n"
                f"   Файлы: {local_files}\n"
                f"   SHA-256: {local_snap.bundle_sha256[:12]}…"
            ),
            justify="left",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            info_box,
            text=(
                f"☁️ Облако ({cloud_meta.get('device', 'неизвестно')}):\n"
                f"   Обновлён: {format_timestamp(cloud_meta)}\n"
                f"   Файлы: {cloud_files}\n"
                f"   SHA-256: {str(cloud_meta.get('bundleSha256') or '')[:12]}…"
            ),
            justify="left",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=12, pady=(0, 10))

        btn_row = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        ctk.CTkButton(
            btn_row,
            text="Скачать с облака",
            fg_color="#7c5cff",
            hover_color="#6a47ff",
            command=lambda: self._pick("download"),
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Загрузить локальный",
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=lambda: self._pick("upload"),
        ).pack(side="left", expand=True, fill="x", padx=6)

        ctk.CTkButton(
            btn_row,
            text="Без синка",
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
        self.title("Связать устройство")
        self.geometry("460x400")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frame,
            text="Синхронизация без ключей",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(16, 4))

        ctk.CTkLabel(
            frame,
            text="Свяжите ПК и телефон одноразовым 6-значным кодом.",
            text_color="#98a2b3",
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=16, pady=(0, 12))

        # Section 1: Generate code
        s1 = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        s1.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(s1, text="Подключить телефон / другой ПК", font=ctk.CTkFont(size=13, weight="bold")).pack(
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
            text="Получить 6-значный код",
            fg_color="#7c5cff",
            hover_color="#6a47ff",
            command=self._generate_code,
        )
        self.gen_btn.pack(fill="x", padx=12, pady=(4, 12))

        # Section 2: Enter code from other device
        s2 = ctk.CTkFrame(frame, fg_color="#111318", corner_radius=10)
        s2.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(s2, text="Ввести код с другого устройства", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 6)
        )
        row = ctk.CTkFrame(s2, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 10))
        self.code_entry = ctk.CTkEntry(row, placeholder_text="Например: 482 915", font=ctk.CTkFont(size=14))
        self.code_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.claim_btn = ctk.CTkButton(
            row,
            text="Связать",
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
        self.pair_status.configure(text="Запрос кода...", text_color="#60a5fa")

        def worker():
            try:
                client = self.app._make_client()
                info = client.create_pair_code()
                code = str(info.get("code") or "")
                formatted = f"{code[:3]} {code[3:]}" if len(code) == 6 else code

                def _ok():
                    self.code_label.configure(text=formatted)
                    self.code_hint.configure(text="Код скопирован в буфер • действует 10 минут")
                    self.clipboard_clear()
                    self.clipboard_append(code)
                    self.pair_status.configure(text="Введите этот код на телефоне (кнопка «Связать»).", text_color="#22c55e")
                    self.gen_btn.configure(state="normal")
                self.after(0, _ok)
            except Exception as e:
                self.after(0, lambda: [
                    self.pair_status.configure(text=f"Ошибка: {e}", text_color="#ef4444"),
                    self.gen_btn.configure(state="normal"),
                ])

        threading.Thread(target=worker, daemon=True).start()

    def _claim_code(self) -> None:
        raw = self.code_entry.get().strip()
        if not raw:
            self.pair_status.configure(text="Введите 6-значный код", text_color="#f59e0b")
            return
        self.claim_btn.configure(state="disabled")
        self.pair_status.configure(text="Проверка кода...", text_color="#60a5fa")

        def worker():
            try:
                server_url = self.app.config_data.get("server_url") or DEFAULT_SERVER_URL
                new_token = claim_pair_code(server_url, raw)

                def _ok():
                    self.app.config_data["token"] = new_token
                    save_config(self.app.config_data)
                    save_state({"last_synced_bundle_sha256": ""})
                    self.app._append_log("Устройство успешно связано с облачным профилем!")
                    self.app._run_bg(self.app._check_cloud_silent)
                    messagebox.showinfo("Готово", "Устройство связано! Ваши сохранения синхронизируются автоматически.", parent=self)
                    self.destroy()
                self.after(0, _ok)
            except Exception as e:
                self.after(0, lambda: [
                    self.pair_status.configure(text=f"Ошибка: {e}", text_color="#ef4444"),
                    self.claim_btn.configure(state="normal"),
                ])

        threading.Thread(target=worker, daemon=True).start()


class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, parent: ctk.CTk, config: dict[str, Any], on_save):
        super().__init__(parent)
        self.title("Настройки Mewgenics Sync")
        self.geometry("580x620")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_save = on_save
        self.config_copy = dict(config)

        scroll = ctk.CTkScrollableFrame(self, corner_radius=12)
        scroll.pack(fill="both", expand=True, padx=16, pady=16)

        # Launch mode preset (PC only)
        ctk.CTkLabel(scroll, text="Способ запуска игры", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(8, 4)
        )
        initial_mode = MODE_STEAM_LABEL if config.get("launch_mode", "steam") == "steam" else MODE_CUSTOM_LABEL
        self.mode_var = ctk.StringVar(value=initial_mode)
        self.mode_seg = ctk.CTkSegmentedButton(
            scroll,
            values=[MODE_STEAM_LABEL, MODE_CUSTOM_LABEL],
            variable=self.mode_var,
            command=lambda _: self._update_mode_ui(),
        )
        self.mode_seg.pack(fill="x", padx=12, pady=(0, 6))

        self.mode_hint = ctk.CTkLabel(
            scroll,
            text="",
            justify="left",
            wraplength=510,
            font=ctk.CTkFont(size=11),
            text_color="#98a2b3",
        )
        self.mode_hint.pack(anchor="w", padx=12, pady=(0, 6))

        # Custom exe path
        ctk.CTkLabel(scroll, text="Путь к Mewgenics.exe (для режима «На свой выбор»)", font=ctk.CTkFont(size=12), text_color="#cbd5e1").pack(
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
        ctk.CTkLabel(scroll, text="Папка сохранений (saves/)", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(16, 4)
        )
        self.saves_auto_var = ctk.BooleanVar(value=bool(config.get("saves_auto", True)))
        ctk.CTkCheckBox(
            scroll,
            text="Автопоиск папки сохранений (рекомендуется)",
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
            text="Файлы .sav совместимы между Steam и другими версиями.\nВ Steam рекомендуем отключить Steam Cloud для Mewgenics, чтобы избежать конфликтов.",
            justify="left",
            wraplength=510,
            font=ctk.CTkFont(size=11),
            text_color="#98a2b3",
        ).pack(anchor="w", padx=12, pady=(6, 6))

        self.auto_var = ctk.BooleanVar(value=bool(config.get("auto_launch", False)))
        ctk.CTkCheckBox(
            scroll,
            text="Автоматически синхронизировать и запускать игру при открытии",
            variable=self.auto_var,
        ).pack(anchor="w", padx=12, pady=(10, 8))

        # Advanced section
        ctk.CTkLabel(scroll, text="Дополнительно", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=12, pady=(12, 4)
        )
        ctk.CTkLabel(scroll, text="Имя устройства", font=ctk.CTkFont(size=12), text_color="#cbd5e1").pack(
            anchor="w", padx=12, pady=(2, 2)
        )
        self.device_entry = ctk.CTkEntry(scroll)
        self.device_entry.insert(0, config.get("device_name", "PC"))
        self.device_entry.pack(fill="x", padx=12)

        ctk.CTkLabel(scroll, text="Сервер (свой Vercel URL, необязательно)", font=ctk.CTkFont(size=12), text_color="#cbd5e1").pack(
            anchor="w", padx=12, pady=(8, 2)
        )
        self.server_entry = ctk.CTkEntry(scroll)
        self.server_entry.insert(0, config.get("server_url", DEFAULT_SERVER_URL))
        self.server_entry.pack(fill="x", padx=12)

        ctk.CTkButton(
            scroll,
            text="Создать новый чистый профиль синхронизации",
            fg_color="#374151",
            hover_color="#4b5563",
            height=30,
            command=self._reset_profile,
        ).pack(anchor="w", padx=12, pady=(10, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(btn_row, text="Сохранить", fg_color="#7c5cff", hover_color="#6a47ff", command=self._save).pack(
            side="right", padx=(8, 0)
        )
        ctk.CTkButton(btn_row, text="Отмена", fg_color="#374151", hover_color="#4b5563", command=self.destroy).pack(
            side="right"
        )

        self._update_mode_ui()
        self._update_saves_ui()

    def _update_mode_ui(self) -> None:
        is_steam = self.mode_var.get() == MODE_STEAM_LABEL
        if is_steam:
            self.exe_entry.configure(state="disabled")
            self.exe_browse_btn.configure(state="disabled")
            self.mode_hint.configure(text=f"Запуск через Steam ({STEAM_RUN_URI}). Путь к .exe не требуется.")
        else:
            self.exe_entry.configure(state="normal")
            self.exe_browse_btn.configure(state="normal")
            self.mode_hint.configure(text="Укажите любой Mewgenics.exe на диске (например, переносную версию).")

    def _update_saves_ui(self) -> None:
        if self.saves_auto_var.get():
            mode = "steam" if self.mode_var.get() == MODE_STEAM_LABEL else "custom"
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
        path = filedialog.askopenfilename(title="Выберите Mewgenics.exe", filetypes=[("EXE", "*.exe"), ("All", "*.*")])
        if path:
            self.exe_entry.delete(0, "end")
            self.exe_entry.insert(0, path)

    def _browse_dir(self) -> None:
        path = filedialog.askdirectory(title="Выберите папку saves с файлами .sav")
        if path:
            self.saves_entry.delete(0, "end")
            self.saves_entry.insert(0, path)

    def _reset_profile(self) -> None:
        if not messagebox.askyesno(
            "Новый профиль",
            "Отвязать этот ПК от текущего облачного профиля и создать новый?\nЛокальные сейвы не удалятся.",
            parent=self,
        ):
            return
        self.config_copy["token"] = ""
        save_state({"last_synced_bundle_sha256": ""})
        messagebox.showinfo("Готово", "После нажатия «Сохранить» создастся новый профиль.", parent=self)

    def _save(self) -> None:
        mode = "steam" if self.mode_var.get() == MODE_STEAM_LABEL else "custom"
        saves_auto = bool(self.saves_auto_var.get())
        saves_dir = self.saves_entry.get().strip()
        if saves_auto:
            _, detected = detect_default_paths(launch_mode=mode)
            if detected:
                saves_dir = detected

        cfg = {
            "server_url": (self.server_entry.get().strip() or DEFAULT_SERVER_URL).rstrip("/"),
            "token": self.config_copy.get("token", ""),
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
        self.title("Mewgenics Save Sync")
        self.geometry("560x450")
        self.minsize(520, 420)
        self.config_data = load_config()
        self.busy = False
        self.last_cloud_meta: dict[str, Any] | None = None
        self.auto_flag = auto_flag

        self._build_ui()
        self._refresh_local_info()

        self._run_bg(lambda: self._bootstrap(auto_start=auto_flag or bool(self.config_data.get("auto_launch"))))

    def _build_ui(self) -> None:
        root = ctk.CTkFrame(self, corner_radius=0, fg_color="#111318")
        root.pack(fill="both", expand=True)

        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", padx=22, pady=(20, 10))
        ctk.CTkLabel(header, text="Mewgenics Sync", font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")

        ctk.CTkButton(
            header,
            text="Настройки",
            width=100,
            fg_color="#252936",
            hover_color="#323748",
            command=self._open_settings,
        ).pack(side="right")

        ctk.CTkButton(
            header,
            text="Связать устройство",
            width=145,
            fg_color="#252936",
            hover_color="#323748",
            command=self._open_pair,
        ).pack(side="right", padx=(0, 8))

        card = ctk.CTkFrame(root, fg_color="#1a1d24", corner_radius=14, border_width=1, border_color="#2c313d")
        card.pack(fill="x", padx=22, pady=(4, 14))

        self.status_label = ctk.CTkLabel(
            card,
            text="Подключение...",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#60a5fa",
        )
        self.status_label.pack(anchor="w", padx=16, pady=(14, 8))

        self.local_info_label = ctk.CTkLabel(
            card,
            text="Локальные сейвы: ...",
            justify="left",
            font=ctk.CTkFont(size=12),
            text_color="#cbd5e1",
        )
        self.local_info_label.pack(anchor="w", padx=16, pady=2)

        self.cloud_info_label = ctk.CTkLabel(
            card,
            text="Облако: не проверено",
            justify="left",
            font=ctk.CTkFont(size=12),
            text_color="#98a2b3",
        )
        self.cloud_info_label.pack(anchor="w", padx=16, pady=(2, 8))

        self.paths_label = ctk.CTkLabel(
            card,
            text="",
            justify="left",
            wraplength=480,
            font=ctk.CTkFont(size=11),
            text_color="#64748b",
        )
        self.paths_label.pack(anchor="w", padx=16, pady=(0, 14))

        self.play_btn = ctk.CTkButton(
            root,
            text="Синхронизировать и играть",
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
            text="Только скачать",
            height=36,
            fg_color="#252936",
            hover_color="#323748",
            command=self._on_pull,
        )
        self.pull_btn.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.push_btn = ctk.CTkButton(
            sub_row,
            text="Только загрузить",
            height=36,
            fg_color="#252936",
            hover_color="#323748",
            command=self._on_push,
        )
        self.push_btn.pack(side="left", expand=True, fill="x", padx=5)

        self.refresh_btn = ctk.CTkButton(
            sub_row,
            text="Обновить",
            height=36,
            width=96,
            fg_color="#252936",
            hover_color="#323748",
            command=lambda: self._run_bg(self._check_cloud_silent),
        )
        self.refresh_btn.pack(side="left", padx=(5, 0))

        self.log_box = ctk.CTkTextbox(
            root,
            height=100,
            fg_color="#0e1015",
            border_width=1,
            border_color="#232733",
            font=ctk.CTkFont(family="Consolas", size=11),
        )
        self.log_box.pack(fill="both", expand=True, padx=22, pady=(0, 18))
        self.log_box.configure(state="disabled")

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
        ])

    def _ensure_token(self) -> None:
        if not self.config_data.get("token"):
            self._set_status("Создание личного профиля...", "#60a5fa")
            server_url = self.config_data.get("server_url") or DEFAULT_SERVER_URL
            reg = register_new_account(server_url)
            self.config_data["token"] = reg["token"]
            save_config(self.config_data)
            self._append_log("Создан личный профиль синхронизации — можно сразу играть!")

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
                text=f"Локально: {names}  •  {format_timestamp(latest_mtime_ms(snap))}  •  {snap.bundle_sha256[:10]}…"
            )
        else:
            self.local_info_label.configure(text="Локально: файлы *.sav не найдены")
        launch_desc = MODE_STEAM_LABEL if mode == "steam" else (game_exe or "не указан .exe")
        self.paths_label.configure(text=f"Запуск: {launch_desc}\nSaves: {saves_dir or 'автоопределение при запуске'}")

    def _make_client(self) -> SyncClient:
        return SyncClient(
            server_url=self.config_data.get("server_url") or DEFAULT_SERVER_URL,
            token=self.config_data.get("token", ""),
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
                self._set_status(f"Ошибка: {e}", "#ef4444")
                self._append_log(f"ОШИБКА: {e}")
            finally:
                self._set_busy(False)
                self.after(0, self._refresh_local_info)

        threading.Thread(target=runner, daemon=True).start()

    def _check_cloud_silent(self) -> None:
        self._ensure_token()
        self._set_status("Проверка облака...", "#60a5fa")
        client = self._make_client()
        meta = client.get_meta()
        self.last_cloud_meta = meta
        if meta.get("exists"):
            txt = (
                f"Облако: {meta.get('device', '?')}  •  {format_timestamp(meta)}  •  "
                f"{str(meta.get('bundleSha256') or '')[:10]}…"
            )
            self.after(0, lambda: self.cloud_info_label.configure(text=txt, text_color="#cbd5e1"))
            self._set_status("Подключено к облаку", "#22c55e")
        else:
            self.after(0, lambda: self.cloud_info_label.configure(text="Облако: пока пусто", text_color="#98a2b3"))
            self._set_status("Готово (облако пустое)", "#22c55e")

    def _resolve_conflict_on_ui(self, local_snap: LocalSnapshot, cloud_meta: dict[str, Any]) -> str:
        done = threading.Event()
        holder = {"choice": "skip"}

        def show():
            dlg = ConflictDialog(self, local_snap, cloud_meta)
            self.wait_window(dlg)
            holder["choice"] = dlg.result
            done.set()

        self.after(0, show)
        done.wait()
        return holder["choice"]

    def _open_pair(self) -> None:
        if not self.config_data.get("token"):
            self._run_bg(self._ensure_token)
            return
        PairDialog(self)

    def _open_settings(self) -> None:
        def on_save(cfg: dict[str, Any]):
            self.config_data = cfg
            self._refresh_local_info()
            self._append_log("Настройки сохранены")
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
            raise SyncError("Не найдена папка сохранений. Запустите игру 1 раз или укажите путь в Настройках.")
        if is_process_running(self._current_exe_name()):
            raise SyncError("Сначала закройте игру Mewgenics!")
        self._set_status("Скачивание сейва...", "#60a5fa")
        self._append_log("Скачивание сохранения из облака...")
        client = self._make_client()
        snap = perform_pull(client, saves_dir)
        self._append_log(f"Установлено: {', '.join(sorted(snap.files.keys()))} ({snap.bundle_sha256[:10]}…)")
        self._set_status("Сохранение скачано", "#22c55e")
        self._check_cloud_silent()

    def _on_push(self) -> None:
        self._run_bg(self._do_push)

    def _do_push(self) -> None:
        self._ensure_token()
        saves_dir = self.config_data.get("saves_dir", "")
        if not saves_dir:
            raise SyncError("Не найдена папка сохранений")
        if is_process_running(self._current_exe_name()):
            raise SyncError("Сначала закройте игру Mewgenics!")
        self._set_status("Загрузка сейва...", "#60a5fa")
        self._append_log("Загрузка локального сохранения в облако...")
        client = self._make_client()
        snap, _ = perform_push(client, saves_dir, force=True)
        self._append_log(f"Загружено: {', '.join(sorted(snap.files.keys()))} ({snap.bundle_sha256[:10]}…)")
        self._set_status("Сохранение загружено в облако", "#22c55e")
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
            raise SyncError(f"Не найден исполняемый файл игры: {game_exe}")
        if is_process_running(exe_name):
            raise SyncError(f"{exe_name} уже запущен!")

        client = self._make_client()
        action = "skip"
        pre_sha = ""

        if saves_dir:
            self._set_status("Синхронизация перед запуском...", "#60a5fa")
            action, pre_snap = pre_launch_sync(
                client,
                saves_dir,
                conflict_resolver=self._resolve_conflict_on_ui,
                status_cb=lambda m: self._append_log(m),
            )
            pre_sha = pre_snap.bundle_sha256
            self.after(0, self._refresh_local_info)
        else:
            self._append_log("Папка сохранений пока не создана — запускаем игру, затем подтянем сейвы")

        # Launch game
        self._set_status("Запуск Mewgenics...", "#a78bfa")
        if mode == "steam":
            self._append_log(f"Запуск через Steam: {STEAM_RUN_URI}")
            os.startfile(STEAM_RUN_URI)  # type: ignore[attr-defined]
            self.after(0, self.iconify)
            # Wait up to 60s for Mewgenics.exe to appear
            started = False
            for _ in range(60):
                if is_process_running(exe_name):
                    started = True
                    break
                time.sleep(1.0)
            if not started:
                self.after(0, self.deiconify)
                raise SyncError("Игра Mewgenics не запустилась за 60 секунд (проверьте Steam).")
            while is_process_running(exe_name):
                time.sleep(1.5)
        else:
            self._append_log(f"Запуск {game_exe} (действие синка: {action})")
            proc = subprocess.Popen([game_exe], cwd=str(Path(game_exe).parent))
            self.after(0, self.iconify)
            proc.wait()
            while is_process_running(exe_name):
                time.sleep(1.5)

        self.after(0, self.deiconify)
        self._append_log("Игра закрыта. Ожидание записи SQLite (1.5 сек)...")
        self._set_status("Проверка изменений после игры...", "#60a5fa")
        time.sleep(1.5)

        # Re-detect saves dir if auto is enabled (handles first Steam run creating real SteamID folder)
        if self.config_data.get("saves_auto", True):
            _, detected = detect_default_paths(launch_mode=mode)
            if detected and detected != saves_dir:
                saves_dir = detected
                self.config_data["saves_dir"] = detected
                save_config(self.config_data)
                self._append_log(f"Обнаружена папка сохранений: {detected}")

        if not saves_dir:
            self._set_status("Игра закрыта (папка saves не найдена)", "#f59e0b")
            return

        post_snap = scan_saves(saves_dir)
        state = load_state()
        last_sha = str(state.get("last_synced_bundle_sha256") or "")

        if not post_snap.files:
            self._append_log("После выхода нет файлов *.sav")
            self._set_status("Игра закрыта (нет сейвов)", "#98a2b3")
            return

        if post_snap.bundle_sha256 == pre_sha and post_snap.bundle_sha256 == last_sha:
            self._append_log("Сохранения не изменились — загрузка не требуется")
            self._set_status("Готово (сейв без изменений)", "#22c55e")
            return

        if action == "skip":
            self._append_log("Перед запуском синк был пропущен — запрашиваю подтверждение")
            ans = self._ask_yes_no_ui("Синхронизация пропущена до запуска.\nЗагрузить текущий сейв в облако (перезаписать)?")
            if not ans:
                self._set_status("Загрузка отменена", "#98a2b3")
                return
            snap, _ = perform_push(client, saves_dir, force=True)
            self._append_log(f"Загружено: {snap.bundle_sha256[:10]}…")
            self._set_status("Сохранение загружено в облако", "#22c55e")
            self._check_cloud_silent()
            return

        self._append_log("Обнаружены изменения — проверка SQLite и загрузка в облако...")
        self._set_status("Загрузка нового сейва...", "#60a5fa")
        try:
            snap, _ = perform_push(client, saves_dir, expected_sha256=last_sha or None, force=False)
            self._append_log(f"Успешно загружено в облако ({snap.bundle_sha256[:10]}…)")
            self._set_status("Сейв синхронизирован!", "#22c55e")
            self._check_cloud_silent()
        except ConflictError as ce:
            choice = self._resolve_conflict_on_ui(post_snap, ce.server_meta)
            if choice == "upload":
                snap, _ = perform_push(client, saves_dir, force=True)
                self._append_log(f"Локальный сейв перезаписал облако ({snap.bundle_sha256[:10]}…)")
                self._set_status("Локальный сейв загружен", "#22c55e")
            elif choice == "download":
                snap = perform_pull(client, saves_dir, ce.server_meta)
                self._append_log(f"Скачана облачная версия ({snap.bundle_sha256[:10]}…)")
                self._set_status("Облачный сейв установлен", "#22c55e")
            else:
                self._set_status("Конфликт оставлен без изменений", "#f59e0b")

    def _ask_yes_no_ui(self, prompt: str) -> bool:
        done = threading.Event()
        holder = {"ans": False}

        def show():
            holder["ans"] = messagebox.askyesno("Mewgenics Sync", prompt, parent=self)
            done.set()

        self.after(0, show)
        done.wait()
        return holder["ans"]


def main() -> int:
    if "--check" in sys.argv:
        cfg = load_config()
        print(
            f"OK mode={cfg.get('launch_mode')} game_exe={cfg.get('game_exe')} "
            f"saves_dir={cfg.get('saves_dir')} server={cfg.get('server_url')}"
        )
        return 0
    auto_flag = "--auto" in sys.argv
    app = MewgenicsLauncherApp(auto_flag=auto_flag)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
