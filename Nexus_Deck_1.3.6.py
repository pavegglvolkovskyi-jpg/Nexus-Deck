import os
import sys
import json
import time
import calendar
from datetime import datetime, date
import urllib.parse
import socket
import threading
import subprocess
import webbrowser
import urllib.request
import customtkinter as ctk
import psutil
import keyboard
import pyperclip

APP_VERSION = "1.3.6"
DEFAULT_GITHUB_REPO = "pavegglvolkovskyi-jpg/Nexus-Deck"

# Keep the app in a per-user writable folder so updates do not need admin rights.
def _ensure_user_install():
    if not getattr(sys, 'frozen', False) or os.name != 'nt': return
    source = os.path.abspath(sys.executable)
    folder = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'Programs', 'NexusDeck')
    target = os.path.join(folder, 'Nexus.Deck.exe')
    if os.path.normcase(source) == os.path.normcase(target): return
    try:
        import shutil
        os.makedirs(folder, exist_ok=True)
        staged = target + '.installing'
        shutil.copy2(source, staged)
        if os.path.getsize(staged) < 1024 * 1024: raise RuntimeError('Неполная копия EXE.')
        os.replace(staged, target)
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        child = subprocess.Popen([target], cwd=folder, creationflags=flags, close_fds=True)
        ps = os.path.join(folder, 'remove_old_launcher.ps1')
        script = 'param([int]$OldPid,[string]$OldPath)\nWait-Process -Id $OldPid -ErrorAction SilentlyContinue\nfor ($i=0; $i -lt 15; $i++) { try { if (Test-Path -LiteralPath $OldPath) { Remove-Item -LiteralPath $OldPath -Force -ErrorAction Stop }; break } catch { Start-Sleep -Seconds 2 } }'
        with open(ps, 'w', encoding='utf-8-sig') as out: out.write(script)
        subprocess.Popen(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',ps,str(child.pid),source], cwd=folder, creationflags=flags, close_fds=True)
        raise SystemExit(0)
    except SystemExit: raise
    except Exception as exc:
        try:
            import tkinter.messagebox as mb
            mb.showerror('Nexus Deck', 'Не удалось перенести приложение в папку пользователя: ' + str(exc))
        except Exception: pass
        raise SystemExit(1)
DATA_FILE = os.path.join(os.path.expanduser("~"), "nexus_deck_data.json")

DEFAULT_BUTTONS = [
    {"id": 1, "title": "VS Code", "sub": "Редактор кода", "icon": "💻", "type": "cmd", "value": "code", "color": "#2563eb"},
    {"id": 2, "title": "Браузер", "sub": "Открыть сеть", "icon": "🌐", "type": "url", "value": "https://google.com", "color": "#0284c7"},
    {"id": 3, "title": "Скриншот", "sub": "Win + Shift + S", "icon": "📸", "type": "hotkey", "value": "win+shift+s", "color": "#7c3aed"},
    {"id": 4, "title": "Рабочий стол", "sub": "Свернуть окна", "icon": "🖥️", "type": "hotkey", "value": "win+d", "color": "#059669"},
    {"id": 5, "title": "Пауза / Плей", "sub": "Медиа-контроль", "icon": "⏯️", "type": "hotkey", "value": "play/pause media", "color": "#4f46e5"},
    {"id": 6, "title": "Звук Вкл/Выкл", "sub": "Mute системы", "icon": "🔇", "type": "hotkey", "value": "volume mute", "color": "#d97706"},
    {"id": 7, "title": "Загрузки", "sub": "Папка Downloads", "icon": "📥", "type": "cmd", "value": f'explorer "{os.path.join(os.path.expanduser("~"), "Downloads")}"', "color": "#0d9488"},
]

DEFAULT_COLORS = ["#2563eb", "#7c3aed", "#059669", "#d97706", "#dc2626", "#0891b2", "#be185d"]


def parse_version(v: str):
    parts = []
    for p in str(v).lstrip("vV").strip().split("."):
        try:
            parts.append(int("".join(ch for ch in p if ch.isdigit()) or 0))
        except ValueError:
            parts.append(0)
    return tuple(parts)


class NexusDeckCTk(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.data = self._load_data()
        ctk.set_appearance_mode(self.data.get("theme", "dark"))
        ctk.set_default_color_theme("blue")

        self.title(f"Nexus Deck v{APP_VERSION}")
        # Fixed window size: prevent resizing and maximize, while fitting common laptop screens.
        window_width, window_height = 940, 620
        self.update_idletasks()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        pos_x = max(0, (screen_width - window_width) // 2)
        pos_y = max(0, (screen_height - window_height) // 2)
        self.geometry(f"{window_width}x{window_height}+{pos_x}+{pos_y}")
        self.resizable(False, False)
        self.attributes("-topmost", True)

        self.is_visible = True
        self.drawer_open = True
        self.current_page = "deck"
        self.clipboard_history = list(self.data.get("clipboard_history", []))[:30]
        self._proc_pids = []
        self._filtered_clip_items = []
        self._selected_proc_idx = None
        self._selected_clip_idx = None
        self._selected_btn_color = self.data["custom_colors"][0] if self.data["custom_colors"] else "#2563eb"
        self._latest_download_url = None
        self._latest_version_str = None
        self._download_cancel_event = None
        self._proc_refresh_job = None
        self._proc_save_job = None
        self._note_save_job = None
        self._hotkey_handle = None
        self._button_hotkey_handles = []
        self._last_metrics_update = 0
        self.action_history = list(self.data.get("action_history", []))[:50]
        self._quick_launcher_hotkey = None
        self._deck_search_job = None
        self._weather_status = "Нажми «Обновить» для получения погоды."

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._apply_palette()
        self._build_layout()
        self._show_page("deck")
        self._bind_hotkeys()
        self._register_button_hotkeys()
        self._register_quick_launcher()
        self.bind_all("<Button-1>", self._handle_global_click, add="+")
        self.after(700, self._show_whats_new_once)
        # Remove an orphaned updater backup only after this version has stayed alive briefly.
        if getattr(sys, "frozen", False) and os.name == "nt":
            self.after(6000, self._cleanup_update_backup)

        threading.Thread(target=self._clipboard_watcher, daemon=True).start()
        self._update_metrics_loop()
        # Check for updates automatically after the interface has initialized.
        if getattr(sys, "frozen", False) and os.name == "nt":
            self.after(2500, self._automatic_update_check)

    def _cleanup_update_backup(self):
        """Remove the previous EXE backup after the updated app has launched successfully."""
        if not getattr(sys, "frozen", False) or os.name != "nt":
            return
        backup_path = os.path.abspath(sys.executable) + ".nexus-backup"
        try:
            if os.path.isfile(backup_path):
                os.remove(backup_path)
        except OSError:
            # Windows security software may briefly hold the file; retry without blocking the UI.
            self.after(3000, self._cleanup_update_backup)

    def _load_data(self):
        base = {
            "theme": "dark",
            "accent": "#2563eb",
            "custom_colors": list(DEFAULT_COLORS),
            "buttons": [dict(b) for b in DEFAULT_BUTTONS],
            "note": "",
            "proc_filter": "",
            "min_mem_mb": "0",
            "clip_filter": "",
            "pinned_clips": [],
            "github_repo": DEFAULT_GITHUB_REPO,
            "global_hotkey": "ctrl+alt+t",
        }
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        for k, v in base.items():
                            loaded.setdefault(k, v)
                        if not isinstance(loaded.get("buttons"), list):
                            loaded["buttons"] = [dict(b) for b in DEFAULT_BUTTONS]
                        else:
                            # Remove only the six temporary defaults introduced in v1.1.0.
                            # Keep every other button created or customized by the user.
                            temporary_defaults = {
                                8: "Блокнот win", 9: "Калькулятор", 10: "Диспетчер задач", 11: "Параметры",
                                12: "Терминал", 13: "Очистка Temp", 14: "GitHub Releases"
                            }
                            loaded["buttons"] = [
                                b for b in loaded["buttons"]
                                if not (isinstance(b, dict) and b.get("id") in temporary_defaults
                                        and b.get("title") == temporary_defaults.get(b.get("id")))
                            ]
                        # Remove the retired Notepad shortcut from older saved profiles.
                        loaded["buttons"] = [
                            b for b in loaded["buttons"]
                            if not (isinstance(b, dict) and
                                    str(b.get("title", "")).strip().lower() in
                                    ("блокнот", "блокнот win", "notepad"))
                        ]
                        if not isinstance(loaded.get("custom_colors"), list):
                            loaded["custom_colors"] = list(DEFAULT_COLORS)
                        # Upgrade the updater's saved default to the official project repository.
                        if loaded.get("github_repo") in ("", "your-username/nexus-deck", None):
                            loaded["github_repo"] = DEFAULT_GITHUB_REPO
                        return loaded
            except Exception:
                pass
        return base

    def _save_data(self):
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _bind_hotkeys(self):
        self.bind_all("<Control-Alt-t>", lambda _e: self._toggle_visibility())
        self.bind_all("<Control-Alt-T>", lambda _e: self._toggle_visibility())

        def register_global():
            try:
                if self._hotkey_handle is not None:
                    keyboard.remove_hotkey(self._hotkey_handle)
            except Exception:
                pass
            try:
                self._hotkey_handle = keyboard.add_hotkey(self.data.get("global_hotkey", "ctrl+alt+t"), self._schedule_toggle, suppress=False, trigger_on_release=True)
            except Exception as e:
                self.after(0, lambda err=e: self._notify(f"Хоткей: {err}"))

        threading.Thread(target=register_global, daemon=True).start()

    def _schedule_toggle(self):
        try:
            self.after(0, self._toggle_visibility)
        except Exception:
            pass

    def _toggle_visibility(self):
        if self.is_visible:
            self.withdraw()
            self.is_visible = False
        else:
            self.deiconify()
            self.lift()
            self.focus_force()
            self.is_visible = True
            self._update_metrics_once()

    def _apply_palette(self):
        is_dark = self.data.get("theme", "dark") == "dark"
        self.c_bg = "#0A1020" if is_dark else "#EEF3FA"
        self.c_panel = "#111B2E" if is_dark else "#FFFFFF"
        self.c_card = "#17243A" if is_dark else "#F7F9FD"
        self.c_hover = "#243550" if is_dark else "#E7EEF8"
        self.c_text = "#F4F7FC" if is_dark else "#142033"
        self.c_muted = "#91A2BC" if is_dark else "#65748B"
        self.c_accent = self.data.get("accent", "#4F8CFF")
        self.configure(fg_color=self.c_bg)

    def _build_layout(self):
        self.topbar = ctk.CTkFrame(self, fg_color=self.c_panel, corner_radius=18, height=62)
        self.topbar.pack(fill="x", padx=18, pady=(18, 12))
        self.topbar.pack_propagate(False)
        self.menu_btn = ctk.CTkButton(self.topbar, text="☰", width=42, height=40,
            corner_radius=12, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, font=ctk.CTkFont(size=18, weight="bold"),
            command=self.toggle_drawer)
        self.menu_btn.pack(side="left", padx=(12, 10), pady=9)
        self.brand_lbl = ctk.CTkLabel(self.topbar, text=f"NEXUS  /  DECK   ·   v{APP_VERSION}",
            font=ctk.CTkFont(size=16, weight="bold"), text_color=self.c_text)
        self.brand_lbl.pack(side="left")
        self.hotkey_lbl = ctk.CTkLabel(self.topbar,
            text=self.data.get("global_hotkey", "ctrl+alt+t").upper(),
            fg_color=self.c_card, corner_radius=9, padx=11, pady=5,
            font=ctk.CTkFont(size=10, weight="bold"), text_color=self.c_muted)
        self.hotkey_lbl.pack(side="left", padx=14)
        self.theme_quick_btn = ctk.CTkButton(self.topbar,
            text="☀  Светлая" if self.data.get("theme") == "dark" else "☾  Тёмная",
            width=112, height=38, corner_radius=11, fg_color=self.c_accent,
            hover_color=self.c_hover, text_color="#ffffff",
            font=ctk.CTkFont(size=11, weight="bold"), command=self.toggle_theme)
        self.theme_quick_btn.pack(side="right", padx=(6, 12), pady=10)
        self.status_lbl = ctk.CTkLabel(self.topbar, text="",
            font=ctk.CTkFont(size=10, weight="bold"), text_color=self.c_accent)
        self.status_lbl.pack(side="right", padx=8)
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        self.drawer = ctk.CTkFrame(self.body, fg_color=self.c_panel, corner_radius=18, width=205)
        self.drawer.pack_propagate(False)
        self.content = ctk.CTkFrame(self.body, fg_color="transparent")
        self.content.pack(side="right", fill="both", expand=True)
        self._build_drawer_items()
        if self.drawer_open:
            self.drawer.pack(side="left", fill="y", padx=(0, 14))
        self.metric_cards = []
        self.page_host = ctk.CTkFrame(self.content, fg_color=self.c_panel, corner_radius=18)
        self.page_host.pack(fill="both", expand=True)
        self.pages = {}
        self._create_pages()
        self._update_metrics_once()

    def _restyle_shell(self):
        self.topbar.configure(fg_color=self.c_panel)
        self.menu_btn.configure(fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text)
        self.brand_lbl.configure(text_color=self.c_text)
        self.hotkey_lbl.configure(fg_color=self.c_card, text_color=self.c_muted)
        self.theme_quick_btn.configure(
            text="☀️ Светлая" if self.data.get("theme") == "dark" else "🌙 Тёмная",
            fg_color=self.c_accent, hover_color=self.c_hover
        )
        self.status_lbl.configure(text_color=self.c_accent)
        self.drawer.configure(fg_color=self.c_panel)
        self.drawer_title.configure(text_color=self.c_muted)
        if hasattr(self, "drawer_nav"):
            self.drawer_nav.configure(fg_color="transparent")
        for group_btn in getattr(self, "nav_group_buttons", {}).values():
            group_btn.configure(fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text)
        self.hide_btn.configure(fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_muted)
        self.page_host.configure(fg_color=self.c_panel)

        for card, title_lbl, val_lbl, bar in self.metric_cards:
            card.configure(fg_color=self.c_panel)
            title_lbl.configure(text_color=self.c_muted)
            val_lbl.configure(text_color=self.c_text)
            bar.configure(progress_color=self.c_accent)

        key = self.current_page
        old_frame = self.pages[key]
        old_frame.destroy()
        new_frame = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages[key] = new_frame
        builders = {
            "deck": self._build_deck_page,
            "pc_home": self._build_pc_home_page,
            "monitor": self._build_monitor_page,
            "procs": self._build_procs_page,
            "widgets": self._build_widgets_page,
            "settings_home": self._build_settings_home_page,
            "custom": self._build_custom_page,
            "binds": self._build_binds_page,
            "updates": self._build_updates_page,
        }
        if key == "deck":
            self.metric_cards = []
        builders[key](new_frame)
        self._show_page(key)

    def _build_drawer_items(self):
        self.drawer_title = ctk.CTkLabel(self.drawer, text="WORKSPACE",
            font=ctk.CTkFont(size=10, weight="bold"), text_color=self.c_muted)
        self.drawer_title.pack(anchor="w", padx=18, pady=(20, 12))
        self.drawer_nav = ctk.CTkFrame(self.drawer, fg_color="transparent")
        self.drawer_nav.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.nav_buttons = {}
        nav_items = [
            ("deck", "▦", "Stream Deck"),
            ("pc_home", "▣", "ПК"),
            ("widgets", "◷", "Виджеты"),
            ("settings_home", "⚙", "Настройки"),
        ]
        for key, glyph, label in nav_items:
            btn = ctk.CTkButton(self.drawer_nav, text=f"  {glyph}     {label}",
                anchor="w", height=46, corner_radius=13, fg_color="transparent",
                hover_color=self.c_hover, text_color=self.c_text,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda k=key: self._show_page(k))
            btn.pack(fill="x", padx=3, pady=4)
            self.nav_buttons[key] = btn
        ctk.CTkLabel(self.drawer, text="NEXUS DECK  •  DESKTOP",
            font=ctk.CTkFont(size=9, weight="bold"), text_color=self.c_muted
        ).pack(side="bottom", anchor="w", padx=18, pady=(0, 12))

    def _toggle_nav_group(self, group_key):
        if group_key not in self.nav_group_frames:
            return
        self.nav_group_open[group_key] = not self.nav_group_open.get(group_key, False)
        frame = self.nav_group_frames[group_key]
        if self.nav_group_open[group_key]:
            frame.pack(fill="x", padx=(10, 0), pady=(0, 4))
        else:
            frame.pack_forget()
        arrow = "▾" if self.nav_group_open[group_key] else "▸"
        title = "ПК" if group_key == "pc" else "Настройки"
        self.nav_group_buttons[group_key].configure(text=f"{arrow}  {title}")

    def _open_nav_group(self, group_key):
        if group_key in self.nav_group_frames and not self.nav_group_open.get(group_key, False):
            self._toggle_nav_group(group_key)

    def toggle_drawer(self):
        self.drawer_open = not self.drawer_open
        if self.drawer_open:
            self.drawer.pack(side="left", fill="y", padx=(0, 12), before=self.content)
        else:
            self.drawer.pack_forget()

    def _make_metric_card(self, parent, col, title):
        card = ctk.CTkFrame(parent, fg_color=self.c_panel, corner_radius=12)
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 5, 0 if col == 3 else 5))
        title_lbl = ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=11), text_color=self.c_muted)
        title_lbl.pack(anchor="w", padx=12, pady=(8, 2))
        val_lbl = ctk.CTkLabel(card, text="—", font=ctk.CTkFont(size=14, weight="bold"), text_color=self.c_text)
        val_lbl.pack(anchor="w", padx=12)
        bar = ctk.CTkProgressBar(card, height=6, corner_radius=4, progress_color=self.c_accent)
        bar.set(0)
        bar.pack(fill="x", padx=12, pady=(6, 10))
        self.metric_cards.append((card, title_lbl, val_lbl, bar))
        return val_lbl, bar

    def _create_pages(self):
        page_keys = ("deck", "pc_home", "monitor", "procs", "widgets", "settings_home", "custom", "binds", "updates")
        for key in page_keys:
            self.pages[key] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self._build_deck_page(self.pages["deck"])
        self._build_pc_home_page(self.pages["pc_home"])
        self._build_procs_page(self.pages["procs"])
        self._build_widgets_page(self.pages["widgets"])
        self._build_settings_home_page(self.pages["settings_home"])
        self._build_custom_page(self.pages["custom"])
        self._build_binds_page(self.pages["binds"])
        self._build_updates_page(self.pages["updates"])

    def _build_choice_card(self, parent, glyph, title, description, command, row, column=0):
        card = ctk.CTkFrame(parent, fg_color=self.c_card, corner_radius=17,
                            border_width=1, border_color=self.c_hover)
        card.grid(row=row, column=column, sticky="nsew", padx=7, pady=7)
        ctk.CTkLabel(card, text=glyph, font=ctk.CTkFont(size=25, weight="bold"),
                     text_color=self.c_accent).pack(anchor="w", padx=17, pady=(15, 4))
        ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=self.c_text).pack(anchor="w", padx=17, pady=(2, 3))
        ctk.CTkLabel(card, text=description, font=ctk.CTkFont(size=11),
                     text_color=self.c_muted, justify="left", wraplength=290
        ).pack(anchor="w", padx=17, pady=(0, 10))
        ctk.CTkButton(card, text="Открыть  →", height=34, corner_radius=10,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            command=command).pack(anchor="w", padx=17, pady=(0, 15))

    def _build_pc_home_page(self, page):
        ctk.CTkLabel(page, text="Компьютер", font=ctk.CTkFont(size=27, weight="bold"),
            text_color=self.c_text).pack(anchor="w", padx=8, pady=(8, 2))
        ctk.CTkLabel(page, text="Выбери инструмент, который хочешь открыть.",
            font=ctk.CTkFont(size=12), text_color=self.c_muted
        ).pack(anchor="w", padx=8, pady=(0, 18))
        grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="x", padx=2)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="pc")
        self._build_choice_card(grid, "◉", "Мониторинг ПК",
            "Загрузка CPU, использование RAM и состояние GPU.",
            lambda: self._show_page("monitor"), 0, 0)
        self._build_choice_card(grid, "▤", "Процессы и фильтр",
            "Просмотр запущенных процессов, поиск и фильтрация по памяти.",
            lambda: self._show_page("procs"), 0, 1)

    def _build_monitor_page(self, page):
        ctk.CTkLabel(page, text="Мониторинг ПК", font=ctk.CTkFont(size=25, weight="bold"),
            text_color=self.c_text).pack(anchor="w", padx=8, pady=(8, 2))
        ctk.CTkLabel(page, text="Основные показатели компьютера в одном месте.",
            font=ctk.CTkFont(size=12), text_color=self.c_muted
        ).pack(anchor="w", padx=8, pady=(0, 16))
        grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="x", padx=2)
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1, uniform="monitor")
        self.metric_cards = []
        self.cpu_val, self.cpu_bar = self._make_metric_card(grid, 0, "CPU")
        self.ram_val, self.ram_bar = self._make_metric_card(grid, 1, "RAM")
        self.gpu_val, self.gpu_bar = self._make_metric_card(grid, 2, "GPU")
        self.monitor_note = ctk.CTkLabel(page,
            text="GPU отображается через NVIDIA-SMI, если он установлен вместе с драйвером NVIDIA.",
            font=ctk.CTkFont(size=10), text_color=self.c_muted, justify="left")
        self.monitor_note.pack(anchor="w", padx=10, pady=(14, 0))

    def _build_settings_home_page(self, page):
        ctk.CTkLabel(page, text="Настройки", font=ctk.CTkFont(size=27, weight="bold"),
            text_color=self.c_text).pack(anchor="w", padx=8, pady=(8, 2))
        ctk.CTkLabel(page, text="Настрой внешний вид и поведение Nexus Deck.",
            font=ctk.CTkFont(size=12), text_color=self.c_muted
        ).pack(anchor="w", padx=8, pady=(0, 18))
        grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="x", padx=2)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="settings")
        self._build_choice_card(grid, "✦", "Темы и кнопки",
            "Цвета, оформление и управление кнопками Stream Deck.",
            lambda: self._show_page("custom"), 0, 0)
        self._build_choice_card(grid, "⌨", "Бинды клавиш",
            "Назначай сочетания клавиш для быстрого запуска.",
            lambda: self._show_page("binds"), 0, 1)
        self._build_choice_card(grid, "↻", "Обновления",
            "Проверка и установка новых версий приложения.",
            lambda: self._show_page("updates"), 1, 0)

    def _show_page(self, key):
        self.current_page = key
        for frame in self.pages.values():
            frame.pack_forget()
        self.pages[key].pack(fill="both", expand=True, padx=20, pady=20)
        active = key
        if key in ("monitor", "procs"):
            active = "pc_home"
        elif key in ("custom", "binds", "updates"):
            active = "settings_home"
        for nav_key, btn in self.nav_buttons.items():
            btn.configure(fg_color=self.c_accent if nav_key == active else "transparent",
                text_color="#ffffff" if nav_key == active else self.c_text)
        if key == "deck":
            self._render_buttons()
            self._update_metrics_once()
        elif key == "monitor":
            self._update_metrics_once()
        elif key == "procs":
            self.refresh_processes()
        elif key == "custom":
            self._refresh_manage_buttons_list()
        elif key == "binds":
            self._refresh_bind_targets()
            self._refresh_bindings_list()

    def _build_deck_page(self, page):
        # Keep the Stream Deck workspace clean: no oversized title banner or system metrics here.
        self.metric_cards = []
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.pack(fill="x", pady=(0, 9))
        ctk.CTkLabel(head, text="Быстрые кнопки",
            font=ctk.CTkFont(size=17, weight="bold"), text_color=self.c_text
        ).pack(side="left")
        ctk.CTkButton(head, text="+ Добавить кнопку", height=34, corner_radius=10,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: self._show_page("custom")).pack(side="right")
        self.deck_search = ctk.CTkEntry(page, height=38, corner_radius=11,
            placeholder_text="Поиск по кнопкам Stream Deck...")
        self.deck_search.pack(fill="x", pady=(0, 9))
        self.deck_search.bind("<KeyRelease>", self._schedule_render_buttons)
        self.deck_grid = ctk.CTkScrollableFrame(page, fg_color=self.c_panel, corner_radius=14)
        self.deck_grid.pack(fill="both", expand=True)
        for col in range(4):
            self.deck_grid.grid_columnconfigure(col, weight=1, uniform="deck")

    def _schedule_render_buttons(self, _event=None):
        if self._deck_search_job is not None:
            try:
                self.after_cancel(self._deck_search_job)
            except Exception:
                pass
        self._deck_search_job = self.after(160, self._render_buttons)

    def _render_buttons(self):
        self._deck_search_job = None
        for child in self.deck_grid.winfo_children():
            child.destroy()

        buttons = self.data.get("buttons", [])
        query = self.deck_search.get().strip().lower() if hasattr(self, "deck_search") else ""
        if query:
            buttons = [b for b in buttons if query in str(b.get("title", "")).lower() or query in str(b.get("sub", "")).lower()]
        if not buttons:
            ctk.CTkLabel(
                self.deck_grid, text="Кнопок пока нет. Добавь их во вкладке «Темы и кнопки».",
                text_color=self.c_muted, font=ctk.CTkFont(size=13)
            ).grid(row=0, column=0, columnspan=4, pady=30)
            return

        for idx, btn in enumerate(buttons):
            r, c = divmod(idx, 4)
            btn_color = btn.get("color") or self.c_accent
            card = ctk.CTkFrame(
                self.deck_grid, fg_color=self.c_card, corner_radius=14,
                border_width=2, border_color=btn_color
            )
            card.grid(row=r, column=c, sticky="nsew", padx=5, pady=5)

            del_btn = ctk.CTkButton(
                card, text="✕", width=24, height=24, corner_radius=7,
                fg_color=self.c_panel, hover_color="#dc2626", text_color=self.c_muted,
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda bid=btn["id"]: self.delete_button(bid)
            )
            del_btn.place(relx=1.0, rely=0.0, anchor="ne", x=-6, y=6)

            action_btn = ctk.CTkButton(
                card,
                text=f"{btn.get('icon', '⚡')}\n{btn.get('title', '')}\n{btn.get('sub', '')}",
                fg_color="transparent", hover_color=self.c_hover,
                text_color=self.c_text, font=ctk.CTkFont(size=13, weight="bold"),
                height=108, corner_radius=14,
                command=lambda b=btn: self.execute_button(b)
            )
            action_btn.pack(fill="both", expand=True, padx=3, pady=3)

    def _build_procs_page(self, page):
        filter_row = ctk.CTkFrame(page, fg_color="transparent")
        filter_row.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(filter_row, text="Фильтр слов (,):", text_color=self.c_text).pack(side="left", padx=(0, 6))
        self.custom_proc_filter = ctk.CTkEntry(filter_row, placeholder_text="chrome, python, code")
        self.custom_proc_filter.insert(0, self.data.get("proc_filter", ""))
        self.custom_proc_filter.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.custom_proc_filter.bind("<KeyRelease>", self._on_proc_filter_change)

        ctk.CTkLabel(filter_row, text="Мин. МБ:", text_color=self.c_text).pack(side="left", padx=(0, 4))
        self.min_mem_entry = ctk.CTkEntry(filter_row, width=72)
        self.min_mem_entry.insert(0, self.data.get("min_mem_mb", "0"))
        self.min_mem_entry.pack(side="left", padx=(0, 8))
        self.min_mem_entry.bind("<KeyRelease>", self._on_proc_filter_change)

        ctk.CTkButton(
            filter_row, text="Сброс", width=72, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=self._reset_proc_filter
        ).pack(side="left")

        action_row = ctk.CTkFrame(page, fg_color="transparent")
        action_row.pack(fill="x", pady=(0, 8))

        self.proc_search = ctk.CTkEntry(action_row, placeholder_text="Быстрый поиск по имени процесса...")
        self.proc_search.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.proc_search.bind("<KeyRelease>", lambda _e: self._schedule_process_refresh())

        ctk.CTkButton(
            action_row, text="Обновить", width=95, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=self.refresh_processes
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            action_row, text="Завершить", width=105, fg_color="#dc2626", hover_color="#b91c1c",
            text_color="#ffffff", command=self.kill_selected_process
        ).pack(side="left")

        self.proc_scroll = ctk.CTkScrollableFrame(page, fg_color=self.c_bg, corner_radius=12)
        self.proc_scroll.pack(fill="both", expand=True)

    def _build_clip_page(self, page):
        filter_row = ctk.CTkFrame(page, fg_color="transparent")
        filter_row.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(filter_row, text="Фильтр (,):", text_color=self.c_text).pack(side="left", padx=(0, 6))
        self.clip_filter_entry = ctk.CTkEntry(filter_row, placeholder_text="http://, https://, def ")
        self.clip_filter_entry.insert(0, self.data.get("clip_filter", ""))
        self.clip_filter_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.clip_filter_entry.bind("<KeyRelease>", self._on_clip_filter_change)

        ctk.CTkButton(
            filter_row, text="Ссылки", width=75, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=lambda: self._set_clip_preset("http://, https://")
        ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            filter_row, text="Все", width=60, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=lambda: self._set_clip_preset("")
        ).pack(side="left")

        action_row = ctk.CTkFrame(page, fg_color="transparent")
        action_row.pack(fill="x", pady=(0, 8))

        ctk.CTkButton(
            action_row, text="Копировать", width=110, fg_color=self.c_accent, hover_color=self.c_hover,
            text_color="#ffffff", command=self.copy_selected_clip
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            action_row, text="📌 Закрепить / Снять", width=155, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=self.toggle_pin_selected_clip
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            action_row, text="Очистить буфер", width=125, fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=self.clear_current_clipboard
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            action_row, text="Очистить историю", width=130, fg_color="#dc2626", hover_color="#b91c1c",
            text_color="#ffffff", command=self.clear_clipboard_history
        ).pack(side="left")

        self.clip_scroll = ctk.CTkScrollableFrame(page, fg_color=self.c_bg, corner_radius=12)
        self.clip_scroll.pack(fill="both", expand=True)

    def _build_power_page(self, page):
        row1 = ctk.CTkFrame(page, fg_color="transparent")
        row1.pack(fill="x", pady=(4, 12))

        ctk.CTkButton(
            row1, text="🔒 Блокировка (Win+L)", fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=lambda: subprocess.Popen("rundll32.exe user32.dll,LockWorkStation", shell=True)
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row1, text="💤 Сон", fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=lambda: subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row1, text="🔄 Перезагрузка", fg_color="#b45309", hover_color="#92400e",
            text_color="#ffffff", command=lambda: subprocess.Popen("shutdown /r /t 5", shell=True)
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row1, text="✖ Отменить таймер", fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=self.cancel_shutdown_timer
        ).pack(side="left")

        row2 = ctk.CTkFrame(page, fg_color="transparent")
        row2.pack(fill="x", pady=(0, 14))

        ctk.CTkLabel(row2, text="Таймер выключения (мин):", text_color=self.c_text).pack(side="left", padx=(0, 8))
        self.sleep_mins = ctk.CTkEntry(row2, width=75)
        self.sleep_mins.insert(0, "30")
        self.sleep_mins.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row2, text="Запустить таймер", fg_color="#dc2626", hover_color="#b91c1c",
            text_color="#ffffff", command=self.start_shutdown_timer
        ).pack(side="left")

        ctk.CTkLabel(
            page, text=self._get_network_summary(),
            font=ctk.CTkFont(family="Consolas", size=12), text_color=self.c_muted, anchor="w"
        ).pack(fill="x", pady=(4, 10))

        ctk.CTkButton(
            page, text="📂 Открыть папку настроек и данных", fg_color=self.c_card, hover_color=self.c_hover,
            text_color=self.c_text, command=lambda: subprocess.Popen(f'explorer "{os.path.expanduser("~")}"', shell=True)
        ).pack(anchor="w")

    def _build_diagnostics_page(self, page):
        ctk.CTkLabel(page, text="Диагностика компьютера", font=ctk.CTkFont(size=16, weight="bold"), text_color=self.c_text).pack(anchor="w", pady=(0, 8))
        self.diag_text = ctk.CTkTextbox(page, height=210, fg_color=self.c_bg, text_color=self.c_text, corner_radius=10, font=ctk.CTkFont(family="Consolas", size=12))
        self.diag_text.pack(fill="both", expand=True, pady=(0, 10))
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        ctk.CTkButton(row, text="Обновить сведения", command=self.refresh_diagnostics, fg_color=self.c_accent, text_color="#ffffff").pack(side="left", padx=(0, 6))
        ctk.CTkButton(row, text="Проверить интернет", command=self.check_internet, fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text).pack(side="left", padx=6)
        ctk.CTkButton(row, text="Скопировать отчёт", command=self.copy_diagnostic_report, fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text).pack(side="left", padx=6)
        ctk.CTkButton(row, text="Параметры сети", command=lambda: os.startfile("ms-settings:network-status") if os.name == "nt" else None, fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text).pack(side="left", padx=6)

    def _diagnostic_report(self):
        try:
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            cpu = psutil.cpu_percent(interval=None)
            battery = psutil.sensors_battery()
            try:
                ip = socket.gethostbyname(socket.gethostname())
            except Exception:
                ip = "не определён"
            bat = f"{battery.percent}% ({'зарядка' if battery.power_plugged else 'от батареи'})" if battery else "стационарный ПК / не обнаружена"
            return (f"NEXUS DECK DIAGNOSTIC REPORT\nВерсия приложения: {APP_VERSION}\nWindows: {os.environ.get('OS', 'неизвестно')}\nИмя ПК: {socket.gethostname()}\nPython: {sys.version.split()[0]}\n\nCPU: {cpu:.0f}%\nRAM: {mem.percent:.0f}% ({mem.used // (1024**3)} / {mem.total // (1024**3)} ГБ)\nСистемный диск: {disk.percent:.0f}% занято, свободно {disk.free // (1024**3)} ГБ\nБатарея: {bat}\nЛокальный IP: {ip}\nФайл настроек: {DATA_FILE}\n")
        except Exception as e:
            return f"Не удалось собрать полный отчёт: {e}"

    def refresh_diagnostics(self):
        if not hasattr(self, "diag_text"):
            return
        self.diag_text.delete("1.0", "end")
        self.diag_text.insert("1.0", self._diagnostic_report())

    def check_internet(self):
        self._notify("Проверяю подключение к интернету...")
        def worker():
            import urllib.request
            try:
                started = time.monotonic()
                req = urllib.request.Request("https://www.google.com/generate_204", headers={"User-Agent": "NexusDeck"})
                with urllib.request.urlopen(req, timeout=5) as response:
                    result = f"Интернет доступен. Ответ сервера: HTTP {response.status}. Задержка: {(time.monotonic()-started)*1000:.0f} мс."
            except Exception as exc:
                result = f"Не удалось подключиться к тестовому серверу: {exc}"
            self.after(0, lambda: self._notify(result))
            self.after(0, self.refresh_diagnostics)
        threading.Thread(target=worker, daemon=True).start()

    def copy_diagnostic_report(self):
        try:
            pyperclip.copy(self._diagnostic_report())
            self._notify("Отчёт скопирован в буфер обмена")
        except Exception as exc:
            self._notify(f"Не удалось скопировать: {exc}")


    def _show_whats_new_once(self):
        if self.data.get("last_seen_version") == APP_VERSION:
            return
        self.data["last_seen_version"] = APP_VERSION
        self._save_data()
        popup = ctk.CTkToplevel(self)
        popup.title("Nexus Deck обновлён")
        popup.geometry("440x290")
        popup.resizable(False, False)
        popup.transient(self)
        popup.attributes("-topmost", True)
        popup.configure(fg_color=self.c_bg)
        head = ctk.CTkFrame(popup, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(16, 4))
        ctk.CTkLabel(head, text=f"Nexus Deck {APP_VERSION}", font=ctk.CTkFont(size=20, weight="bold"), text_color=self.c_text).pack(side="left")
        ctk.CTkButton(head, text="✕", width=30, height=28, fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text, command=popup.destroy).pack(side="right")
        ctk.CTkLabel(popup, text="Обновление установлено!", font=ctk.CTkFont(size=15, weight="bold"), text_color=self.c_accent).pack(anchor="w", padx=18, pady=(8, 8))
        ctk.CTkLabel(popup, text="Что нового:\n• Ускорена отрисовка Stream Deck и поиск кнопок.\n• Светлая тема: белая область кнопок.\n• Удалён устаревший пункт «Блокнот».\n• Исправлена упаковка DLL и обновление.", justify="left", text_color=self.c_text).pack(anchor="w", padx=18, pady=8)
        ctk.CTkButton(popup, text="Понятно", fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff", command=popup.destroy).pack(anchor="e", padx=18, pady=12)
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)
        popup.grab_set()

    def _handle_global_click(self, event):
        if not self.drawer_open:
            return
        try:
            target = self.winfo_containing(event.x_root, event.y_root)
            if target is None:
                return
            path = str(target)
            drawer_path = str(self.drawer)
            menu_path = str(self.menu_btn)
            if path == menu_path or path.startswith(menu_path + ".") or path == drawer_path or path.startswith(drawer_path + "."):
                return
            self.toggle_drawer()
        except Exception:
            pass

    def _register_quick_launcher(self):
        try:
            if self._quick_launcher_hotkey is not None:
                keyboard.remove_hotkey(self._quick_launcher_hotkey)
            self._quick_launcher_hotkey = keyboard.add_hotkey("ctrl+space", self._schedule_quick_launcher, suppress=False)
        except Exception as exc:
            self._quick_launcher_hotkey = None
            self.after(500, lambda err=exc: self._notify(f"Быстрый запуск: {err}"))

    def _schedule_quick_launcher(self):
        try:
            self.after(0, self._open_quick_launcher)
        except Exception:
            pass

    def _open_quick_launcher(self):
        if getattr(self, "_quick_launcher", None) is not None:
            try:
                if self._quick_launcher.winfo_exists():
                    self._quick_launcher.lift()
                    self._quick_search.focus_set()
                    return
            except Exception:
                pass
        win = ctk.CTkToplevel(self)
        self._quick_launcher = win
        win.title("Nexus Deck — Быстрый запуск")
        win.geometry("460x400")
        win.transient(self)
        win.attributes("-topmost", True)
        win.configure(fg_color=self.c_bg)
        ctk.CTkLabel(win, text="Быстрый запуск", font=ctk.CTkFont(size=18, weight="bold"), text_color=self.c_text).pack(anchor="w", padx=16, pady=(16, 8))
        self._quick_search = ctk.CTkEntry(win, placeholder_text="Название приложения или кнопки...")
        self._quick_search.pack(fill="x", padx=16, pady=(0, 10))
        self._quick_results = ctk.CTkScrollableFrame(win, fg_color=self.c_panel)
        self._quick_results.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self._quick_search.bind("<KeyRelease>", lambda _e: self._render_quick_results())
        win.bind("<Escape>", lambda _e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        self._render_quick_results()
        self._quick_search.focus_set()

    def _render_quick_results(self):
        if not hasattr(self, "_quick_results"):
            return
        for child in self._quick_results.winfo_children():
            child.destroy()
        query = self._quick_search.get().strip().lower()
        items = [b for b in self.data.get("buttons", []) if not query or query in str(b.get("title", "")).lower() or query in str(b.get("sub", "")).lower()]
        for btn in items[:40]:
            ctk.CTkButton(self._quick_results, text=f"{btn.get('icon', '⚡')}  {btn.get('title', '')}", anchor="w", fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text, command=lambda b=btn: self._launch_quick_item(b)).pack(fill="x", padx=4, pady=3)
        if not items:
            ctk.CTkLabel(self._quick_results, text="Ничего не найдено", text_color=self.c_muted).pack(pady=20)

    def _launch_quick_item(self, btn):
        try:
            if self._quick_launcher.winfo_exists():
                self._quick_launcher.destroy()
        except Exception:
            pass
        self.execute_button(btn)

    def _build_widgets_page(self, page):
        ctk.CTkLabel(page, text="Виджеты", font=ctk.CTkFont(size=17, weight="bold"), text_color=self.c_text).pack(anchor="w", pady=(0, 10))
        grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="both", expand=True)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="widget")
        clock = ctk.CTkFrame(grid, fg_color=self.c_card, corner_radius=12)
        clock.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=6)
        ctk.CTkLabel(clock, text="ЧАСЫ", text_color=self.c_muted).pack(anchor="w", padx=14, pady=(12, 2))
        self.widget_clock = ctk.CTkLabel(clock, text="--:--:--", font=ctk.CTkFont(size=30, weight="bold"), text_color=self.c_text)
        self.widget_clock.pack(anchor="w", padx=14)
        self.widget_date = ctk.CTkLabel(clock, text="", text_color=self.c_muted)
        self.widget_date.pack(anchor="w", padx=14, pady=(0, 12))
        weather = ctk.CTkFrame(grid, fg_color=self.c_card, corner_radius=12)
        weather.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=6)
        ctk.CTkLabel(weather, text="ПОГОДА", text_color=self.c_muted).pack(anchor="w", padx=14, pady=(12, 4))
        wr = ctk.CTkFrame(weather, fg_color="transparent")
        wr.pack(fill="x", padx=12)
        self.weather_city = ctk.CTkEntry(wr, placeholder_text="Город", width=145)
        self.weather_city.insert(0, self.data.get("weather_city", "Киев"))
        self.weather_city.pack(side="left", padx=(0, 6))
        ctk.CTkButton(wr, text="Обновить", width=84, fg_color=self.c_accent, text_color="#ffffff", command=self._refresh_weather).pack(side="left")
        self.weather_result = ctk.CTkLabel(weather, text=self._weather_status, text_color=self.c_text, justify="left", wraplength=270)
        self.weather_result.pack(anchor="w", padx=14, pady=10)
        cal = ctk.CTkFrame(grid, fg_color=self.c_card, corner_radius=12)
        cal.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(cal, text="КАЛЕНДАРЬ", text_color=self.c_muted).pack(anchor="w", padx=14, pady=(12, 4))
        self.calendar_view = ctk.CTkLabel(cal, text="", font=ctk.CTkFont(family="Consolas", size=12), text_color=self.c_text, justify="left")
        self.calendar_view.pack(anchor="w", padx=14)
        eventrow = ctk.CTkFrame(cal, fg_color="transparent")
        eventrow.pack(fill="x", padx=14, pady=10)
        self.calendar_event_entry = ctk.CTkEntry(eventrow, placeholder_text="Событие на сегодня")
        self.calendar_event_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(eventrow, text="Добавить", width=90, fg_color=self.c_accent, text_color="#ffffff", command=self._add_calendar_event).pack(side="left")
        self._refresh_calendar()
        self._tick_widgets_clock()

    def _tick_widgets_clock(self):
        if not self.winfo_exists():
            return
        if self.current_page == "widgets" and hasattr(self, "widget_clock"):
            now = datetime.now()
            self.widget_clock.configure(text=now.strftime("%H:%M:%S"))
            self.widget_date.configure(text=now.strftime("%d.%m.%Y"))
        self.after(1000, self._tick_widgets_clock)

    def _refresh_calendar(self):
        if not hasattr(self, "calendar_view"):
            return
        today = date.today()
        text = f"{calendar.month_name[today.month]} {today.year}\n{calendar.month(today.year, today.month)}"
        events = [e.get("title", "") for e in self.data.get("calendar_events", []) if e.get("date") == today.isoformat()]
        if events:
            text += "\nСегодня:\n" + "\n".join("• " + e for e in events)
        self.calendar_view.configure(text=text)

    def _add_calendar_event(self):
        title = self.calendar_event_entry.get().strip()
        if not title:
            self._notify("Введи название события")
            return
        self.data.setdefault("calendar_events", []).append({"date": date.today().isoformat(), "title": title})
        self._save_data()
        self.calendar_event_entry.delete(0, "end")
        self._refresh_calendar()
        self._notify("Событие добавлено")

    def _refresh_weather(self):
        city = self.weather_city.get().strip()
        if not city:
            self._notify("Укажи город")
            return
        self.data["weather_city"] = city
        self._save_data()
        self.weather_result.configure(text="Загружаю погоду...")
        def worker():
            try:
                url = "https://geocoding-api.open-meteo.com/v1/search?name=" + urllib.parse.quote(city) + "&count=1&language=ru&format=json"
                with urllib.request.urlopen(url, timeout=8) as response:
                    geo = json.loads(response.read().decode("utf-8"))
                places = geo.get("results") or []
                if not places:
                    raise ValueError("Город не найден")
                place = places[0]
                api = f"https://api.open-meteo.com/v1/forecast?latitude={place['latitude']}&longitude={place['longitude']}&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m&timezone=auto"
                with urllib.request.urlopen(api, timeout=8) as response:
                    current = json.loads(response.read().decode("utf-8")).get("current", {})
                codes = {0:"Ясно",1:"Преимущественно ясно",2:"Переменная облачность",3:"Пасмурно",45:"Туман",48:"Туман",51:"Морось",61:"Небольшой дождь",63:"Дождь",65:"Сильный дождь",71:"Снег",80:"Ливень",95:"Гроза"}
                desc = codes.get(current.get("weather_code"), "Погодные условия")
                result = f"{place.get('name', city)}\n{current.get('temperature_2m', '—')}°C · {desc}\nОщущается как {current.get('apparent_temperature', '—')}°C\nВлажность: {current.get('relative_humidity_2m', '—')}%"
            except Exception as exc:
                result = f"Не удалось загрузить погоду: {exc}"
            self._weather_status = result
            try:
                self.after(0, lambda: self.weather_result.configure(text=result))
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _build_history_page(self, page):
        ctk.CTkLabel(page, text="История запусков", font=ctk.CTkFont(size=17, weight="bold"), text_color=self.c_text).pack(anchor="w", pady=(0, 8))
        ctk.CTkButton(page, text="Очистить историю", fg_color="#dc2626", hover_color="#b91c1c", text_color="#ffffff", command=self._clear_action_history).pack(anchor="w", pady=(0, 8))
        self.history_scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.history_scroll.pack(fill="both", expand=True)
        self._refresh_history_page()

    def _refresh_history_page(self):
        if not hasattr(self, "history_scroll"):
            return
        for child in self.history_scroll.winfo_children():
            child.destroy()
        if not self.action_history:
            ctk.CTkLabel(self.history_scroll, text="Пока действий нет", text_color=self.c_muted).pack(pady=18)
        for item in self.action_history:
            ctk.CTkLabel(self.history_scroll, text=f"{item.get('time', '')}  ·  {item.get('title', '')}", text_color=self.c_text, anchor="w").pack(fill="x", padx=8, pady=4)

    def _record_action(self, title):
        self.action_history.insert(0, {"time": datetime.now().strftime("%d.%m %H:%M:%S"), "title": str(title)})
        self.action_history = self.action_history[:50]
        self.data["action_history"] = self.action_history
        self._save_data()
        if self.current_page == "history":
            self._refresh_history_page()

    def _clear_action_history(self):
        self.action_history.clear()
        self.data["action_history"] = []
        self._save_data()
        self._refresh_history_page()
        self._notify("История очищена")

    def _build_notes_page(self, page):
        self.note_text = ctk.CTkTextbox(
            page, fg_color=self.c_bg, text_color=self.c_text, corner_radius=12,
            font=ctk.CTkFont(family="Consolas", size=12)
        )
        self.note_text.pack(fill="both", expand=True)
        self.note_text.insert("1.0", self.data.get("note", ""))
        self.note_text.bind("<KeyRelease>", self._on_note_change)

    def _build_custom_page(self, page):
        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        theme_box = ctk.CTkFrame(scroll, fg_color=self.c_card, corner_radius=12)
        theme_box.pack(fill="x", pady=(0, 12))

        t_row = ctk.CTkFrame(theme_box, fg_color="transparent")
        t_row.pack(fill="x", padx=12, pady=(12, 8))

        ctk.CTkLabel(t_row, text="Тема оформления:", font=ctk.CTkFont(weight="bold"), text_color=self.c_text).pack(side="left", padx=(0, 10))
        ctk.CTkButton(
            t_row, text="🌙 Тёмная", width=110,
            fg_color=self.c_accent if self.data.get("theme") == "dark" else self.c_panel,
            text_color="#ffffff" if self.data.get("theme") == "dark" else self.c_text,
            command=lambda: self.set_theme("dark")
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            t_row, text="☀️ Светлая", width=110,
            fg_color=self.c_accent if self.data.get("theme") == "light" else self.c_panel,
            text_color="#ffffff" if self.data.get("theme") == "light" else self.c_text,
            command=lambda: self.set_theme("light")
        ).pack(side="left")

        c_add_row = ctk.CTkFrame(theme_box, fg_color="transparent")
        c_add_row.pack(fill="x", padx=12, pady=(0, 8))

        ctk.CTkLabel(c_add_row, text="Добавить свой цвет (HEX):", text_color=self.c_text).pack(side="left", padx=(0, 8))
        self.custom_hex_entry = ctk.CTkEntry(c_add_row, width=120, placeholder_text="#e11d48")
        self.custom_hex_entry.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            c_add_row, text="+ Добавить цвет", width=130,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            command=self.add_custom_color
        ).pack(side="left")

        self.palette_row = ctk.CTkFrame(theme_box, fg_color="transparent")
        self.palette_row.pack(fill="x", padx=12, pady=(0, 12))
        self._render_color_swatches()

        add_box = ctk.CTkFrame(scroll, fg_color=self.c_card, corner_radius=12)
        add_box.pack(fill="x", pady=(0, 12))

        r1 = ctk.CTkFrame(add_box, fg_color="transparent")
        r1.pack(fill="x", padx=12, pady=(12, 8))

        ctk.CTkLabel(r1, text="Иконка:", text_color=self.c_text).pack(side="left", padx=(0, 4))
        self.new_icon = ctk.CTkEntry(r1, width=55)
        self.new_icon.insert(0, "🚀")
        self.new_icon.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(r1, text="Название:", text_color=self.c_text).pack(side="left", padx=(0, 4))
        self.new_title = ctk.CTkEntry(r1, width=160, placeholder_text="Название кнопки")
        self.new_title.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(r1, text="Тип:", text_color=self.c_text).pack(side="left", padx=(0, 4))
        self.new_type = ctk.CTkOptionMenu(r1, values=["cmd", "url", "hotkey"], width=95)
        self.new_type.set("cmd")
        self.new_type.pack(side="left")

        r2 = ctk.CTkFrame(add_box, fg_color="transparent")
        r2.pack(fill="x", padx=12, pady=(0, 12))

        self.new_val = ctk.CTkEntry(r2, placeholder_text="Команда / URL / Хоткей (например: win+d или https://...)")
        self.new_val.pack(side="left", fill="x", expand=True, padx=(0, 10))

        ctk.CTkButton(
            r2, text="Создать кнопку", width=130,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            command=self.add_button
        ).pack(side="left")

        mgr_box = ctk.CTkFrame(scroll, fg_color=self.c_card, corner_radius=12)
        mgr_box.pack(fill="x")

        m_head = ctk.CTkFrame(mgr_box, fg_color="transparent")
        m_head.pack(fill="x", padx=12, pady=(12, 6))
        ctk.CTkLabel(m_head, text="Управление кнопками", font=ctk.CTkFont(weight="bold"), text_color=self.c_text).pack(side="left")
        ctk.CTkButton(
            m_head, text="Вернуть стандартные", width=150,
            fg_color=self.c_panel, hover_color=self.c_hover, text_color=self.c_muted,
            command=self.reset_default_buttons
        ).pack(side="right")

        self.manage_btns_list = ctk.CTkFrame(mgr_box, fg_color="transparent")
        self.manage_btns_list.pack(fill="x", padx=12, pady=(0, 12))
        self._refresh_manage_buttons_list()

    def _build_binds_page(self, page):
        box = ctk.CTkFrame(page, fg_color=self.c_card, corner_radius=12)
        box.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(
            box, text="Назначение горячих клавиш",
            font=ctk.CTkFont(size=15, weight="bold"), text_color=self.c_text
        ).pack(anchor="w", padx=14, pady=(14, 4))
        ctk.CTkLabel(
            box, text="Выбери любую кнопку из Stream Deck и задай сочетание. Оно будет работать, даже когда Nexus Deck свёрнут.",
            text_color=self.c_muted, justify="left", wraplength=650
        ).pack(anchor="w", padx=14, pady=(0, 12))

        self.bind_target = ctk.CTkOptionMenu(
            box, values=["Нет кнопок"], width=260,
            fg_color=self.c_panel, button_color=self.c_accent,
            text_color=self.c_text, command=lambda _v: self._load_selected_binding()
        )
        self.bind_target.pack(anchor="w", padx=14, pady=(0, 8))

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.bind_shortcut_entry = ctk.CTkEntry(
            row, width=250, placeholder_text="Например: ctrl+alt+c"
        )
        self.bind_shortcut_entry.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Назначить / сохранить", width=165,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            command=self.save_button_binding
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Снять бинт", width=100,
            fg_color=self.c_panel, hover_color=self.c_hover, text_color=self.c_text,
            command=self.clear_button_binding
        ).pack(side="left")

        ctk.CTkLabel(
            box, text="Формат: ctrl+alt+c, ctrl+shift+1, alt+f10. Ctrl+Alt+T зарезервировано для показа Nexus Deck.",
            text_color=self.c_muted, wraplength=650, justify="left"
        ).pack(anchor="w", padx=14, pady=(0, 14))

        list_box = ctk.CTkFrame(page, fg_color=self.c_card, corner_radius=12)
        list_box.pack(fill="both", expand=True)
        ctk.CTkLabel(
            list_box, text="Назначенные сочетания",
            font=ctk.CTkFont(size=14, weight="bold"), text_color=self.c_text
        ).pack(anchor="w", padx=14, pady=(12, 6))
        self.bindings_list = ctk.CTkScrollableFrame(list_box, fg_color="transparent")
        self.bindings_list.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _refresh_bind_targets(self):
        buttons = self.data.get("buttons", [])
        self._bind_button_map = {
            f"{b.get('icon', '⚡')} {b.get('title', 'Без названия')}": b.get("id")
            for b in buttons
        }
        values = list(self._bind_button_map.keys()) or ["Нет кнопок"]
        current = self.bind_target.get() if hasattr(self, "bind_target") else ""
        self.bind_target.configure(values=values)
        if current not in values:
            self.bind_target.set(values[0])
        self._load_selected_binding()

    def _selected_bind_button(self):
        bid = getattr(self, "_bind_button_map", {}).get(self.bind_target.get())
        return next((b for b in self.data.get("buttons", []) if b.get("id") == bid), None)

    def _load_selected_binding(self):
        if not hasattr(self, "bind_shortcut_entry"):
            return
        btn = self._selected_bind_button()
        self.bind_shortcut_entry.delete(0, "end")
        if btn and btn.get("shortcut"):
            self.bind_shortcut_entry.insert(0, btn.get("shortcut"))

    def _normalise_shortcut(self, value):
        return "+".join(part.strip().lower() for part in value.replace(" ", "").split("+") if part.strip())

    def save_button_binding(self):
        btn = self._selected_bind_button()
        if not btn:
            self._notify("Сначала создай кнопку во вкладке «Темы и кнопки»")
            return
        shortcut = self._normalise_shortcut(self.bind_shortcut_entry.get())
        if not shortcut or "+" not in shortcut:
            self._notify("Введи сочетание, например ctrl+alt+c")
            return
        if shortcut == self._normalise_shortcut(self.data.get("global_hotkey", "ctrl+alt+t")):
            self._notify("Это сочетание занято для показа Nexus Deck")
            return
        conflict = next((b for b in self.data.get("buttons", [])
                         if b.get("id") != btn.get("id") and
                         self._normalise_shortcut(b.get("shortcut", "")) == shortcut), None)
        if conflict:
            self._notify(f"Сочетание уже назначено: {conflict.get('title')}")
            return
        btn["shortcut"] = shortcut
        self._save_data()
        self._register_button_hotkeys()
        self._refresh_bindings_list()
        self._notify(f"Назначено: {shortcut.upper()} → {btn.get('title')}")

    def clear_button_binding(self):
        btn = self._selected_bind_button()
        if not btn:
            return
        btn.pop("shortcut", None)
        self._save_data()
        self._register_button_hotkeys()
        self._load_selected_binding()
        self._refresh_bindings_list()
        self._notify("Сочетание снято")

    def _refresh_bindings_list(self):
        if not hasattr(self, "bindings_list"):
            return
        for w in self.bindings_list.winfo_children():
            w.destroy()
        assigned = [b for b in self.data.get("buttons", []) if b.get("shortcut")]
        if not assigned:
            ctk.CTkLabel(
                self.bindings_list, text="Пока нет назначенных сочетаний.",
                text_color=self.c_muted
            ).pack(anchor="w", padx=8, pady=8)
            return
        for btn in assigned:
            row = ctk.CTkFrame(self.bindings_list, fg_color=self.c_panel, corner_radius=8)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(
                row, text=f"{btn.get('shortcut', '').upper()}   →   {btn.get('icon', '⚡')} {btn.get('title', '')}",
                text_color=self.c_text, font=ctk.CTkFont(size=12, weight="bold")
            ).pack(side="left", padx=10, pady=7)
            ctk.CTkButton(
                row, text="Изменить", width=82, height=26,
                fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
                command=lambda bid=btn["id"]: self._select_binding_for_edit(bid)
            ).pack(side="right", padx=(4, 8), pady=5)
            ctk.CTkButton(
                row, text="Удалить", width=76, height=26,
                fg_color="#dc2626", hover_color="#b91c1c", text_color="#ffffff",
                command=lambda bid=btn["id"]: self._remove_button_binding(bid)
            ).pack(side="right", pady=5)

    def _select_binding_for_edit(self, bid):
        btn = next((b for b in self.data.get("buttons", []) if b.get("id") == bid), None)
        if not btn:
            return
        for label, value in self._bind_button_map.items():
            if value == bid:
                self.bind_target.set(label)
                break
        self._load_selected_binding()

    def _remove_button_binding(self, bid):
        btn = next((b for b in self.data.get("buttons", []) if b.get("id") == bid), None)
        if not btn:
            return
        btn.pop("shortcut", None)
        self._save_data()
        self._register_button_hotkeys()
        self._refresh_bindings_list()
        self._load_selected_binding()
        self._notify(f"Бинд удалён: {btn.get('title')}")

    def _schedule_execute_button(self, bid):
        try:
            self.after(0, lambda: self._execute_button_by_id(bid))
        except Exception:
            pass

    def _execute_button_by_id(self, bid):
        btn = next((b for b in self.data.get("buttons", []) if b.get("id") == bid), None)
        if btn:
            self.execute_button(btn)

    def _register_button_hotkeys(self):
        for handle in getattr(self, "_button_hotkey_handles", []):
            try:
                keyboard.remove_hotkey(handle)
            except Exception:
                pass
        self._button_hotkey_handles = []
        reserved = self._normalise_shortcut(self.data.get("global_hotkey", "ctrl+alt+t"))
        seen = set()
        errors = []
        for btn in self.data.get("buttons", []):
            shortcut = self._normalise_shortcut(btn.get("shortcut", ""))
            if not shortcut:
                continue
            if shortcut == reserved:
                errors.append(f"{btn.get('title')}: сочетание занято меню приложения")
                continue
            if shortcut in seen:
                errors.append(f"{btn.get('title')}: повторяется {shortcut}")
                continue
            try:
                handle = keyboard.add_hotkey(shortcut, lambda bid=btn.get("id"): self._schedule_execute_button(bid), suppress=False)
                self._button_hotkey_handles.append(handle)
                seen.add(shortcut)
            except Exception as exc:
                errors.append(f"{btn.get('title')}: {exc}")
        if errors:
            self.after(0, lambda msg="; ".join(errors[:2]): self._notify("Ошибка бинда: " + msg[:140]))

    def _build_updates_page(self, page):
        box = ctk.CTkFrame(page, fg_color=self.c_card, corner_radius=12)
        box.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            box, text=f"Текущая версия: v{APP_VERSION}",
            font=ctk.CTkFont(size=14, weight="bold"), text_color=self.c_text
        ).pack(anchor="w", padx=14, pady=(14, 4))

        ctk.CTkLabel(
            box, text="Nexus Deck проверяет официальный GitHub-репозиторий. При обновлении заменит текущий EXE и запустит уже обновлённую программу. Отдельно устанавливать новую копию не нужно.\nФормат репозитория: владелец/репозиторий.",
            font=ctk.CTkFont(size=12), text_color=self.c_muted, justify="left", wraplength=650
        ).pack(anchor="w", padx=14, pady=(0, 10))

        repo_row = ctk.CTkFrame(box, fg_color="transparent")
        repo_row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkLabel(repo_row, text="GitHub (user/repo):", text_color=self.c_text).pack(side="left", padx=(0, 8))
        self.repo_entry = ctk.CTkEntry(repo_row, width=240)
        self.repo_entry.insert(0, self.data.get("github_repo", DEFAULT_GITHUB_REPO))
        self.repo_entry.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            repo_row, text="Сохранить", width=95,
            fg_color=self.c_panel, hover_color=self.c_hover, text_color=self.c_text,
            command=self._save_repo_setting
        ).pack(side="left")

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 14))

        ctk.CTkButton(
            btn_row, text="🔍 Проверить обновления", width=180,
            fg_color=self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
            command=self.check_for_updates
        ).pack(side="left", padx=(0, 10))

        self.install_upd_btn = ctk.CTkButton(
            btn_row, text="⚡ Установить обновление", width=190,
            fg_color="#059669", hover_color="#047857", text_color="#ffffff",
            state="disabled", command=self.install_update_and_restart
        )
        self.install_upd_btn.pack(side="left")
        self.cancel_upd_btn = ctk.CTkButton(btn_row, text="Отмена", width=90, fg_color="#64748b", hover_color="#475569", text_color="#ffffff", command=self.cancel_update_download, state="disabled")
        self.cancel_upd_btn.pack(side="left", padx=(8, 0))

        self.upd_status_lbl = ctk.CTkLabel(
            page, text="Статус: нажмите «Проверить обновления».",
            font=ctk.CTkFont(family="Consolas", size=12), text_color=self.c_muted, anchor="w"
        )
        self.upd_status_lbl.pack(fill="x", padx=4, pady=(4, 8))
        self.download_progress = ctk.CTkProgressBar(page, height=10, progress_color=self.c_accent)
        self.download_progress.set(0)
        self.download_info_lbl = ctk.CTkLabel(page, text="", text_color=self.c_muted, anchor="w")
        self._download_ui_visible = False

        ctk.CTkLabel(page, text="Что нового в 1.3.0", font=ctk.CTkFont(size=13, weight="bold"), text_color=self.c_text).pack(anchor="w", padx=4, pady=(8, 3))
        ctk.CTkLabel(page, text="• Исправлена упаковка приложения и библиотек.\n• Ускорена работа интерфейса и Stream Deck.\n• Сохранены проверка обновлений и индикатор загрузки.", justify="left", text_color=self.c_muted, anchor="w").pack(fill="x", padx=4, pady=(0, 10))

        ctk.CTkButton(
            page, text="🌐 Открыть страницу релизов GitHub", height=32,
            fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text,
            command=lambda: webbrowser.open(f"https://github.com/{self.data.get('github_repo', DEFAULT_GITHUB_REPO)}/releases")
        ).pack(anchor="w", padx=4, pady=(0, 8))

    def _save_repo_setting(self):
        self.data["github_repo"] = self.repo_entry.get().strip()
        self._save_data()
        self._notify("Репозиторий сохранён")

    def check_for_updates(self):
        repo = self.repo_entry.get().strip()
        self.data["github_repo"] = repo
        self._save_data()
        parts = repo.split("/")
        if len(parts) != 2 or not all(part.strip() for part in parts) or "github.com" in repo.lower():
            self.upd_status_lbl.configure(text="Введи только логин/репозиторий, например pavegglvolkovskyi-jpg/Nexus-Deck.")
            return

        self.upd_status_lbl.configure(text="Проверяю последний релиз на GitHub...")

        def worker():
            try:
                api_url = f"https://api.github.com/repos/{repo}/releases/latest"
                req = urllib.request.Request(api_url, headers={"User-Agent": "NexusDeck-Updater"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    info = json.loads(resp.read().decode("utf-8"))

                tag = info.get("tag_name", "0.0.0")
                exe_url = None
                for asset in info.get("assets", []):
                    name = asset.get("name", "").lower()
                    if name.endswith(".exe"):
                        exe_url = asset.get("browser_download_url")
                        break

                def update_ui():
                    if not exe_url:
                        self.upd_status_lbl.configure(text=f"Релиз {tag} найден, но в нём нет .exe файла.")
                        return
                    if parse_version(tag) > parse_version(APP_VERSION):
                        self._latest_version_str = tag
                        self._latest_download_url = exe_url
                        self.install_upd_btn.configure(state="normal", text=f"⚡ Обновить до {tag}")
                        self.upd_status_lbl.configure(text=f"Доступна новая версия {tag}! Нажми «Обновить до {tag}».")
                    else:
                        self.install_upd_btn.configure(state="disabled")
                        self.upd_status_lbl.configure(text=f"Установлена актуальная версия ({APP_VERSION}, на сервере {tag}).")

                self.after(0, update_ui)
            except Exception as e:
                self.after(0, lambda err=e: self._set_update_status(f"Ошибка проверки: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _automatic_update_check(self):
        """Silently check GitHub on startup and install a newer release automatically."""
        if not getattr(sys, "frozen", False) or os.name != "nt":
            return
        repo = self.data.get("github_repo", DEFAULT_GITHUB_REPO).strip()
        parts = repo.split("/")
        if len(parts) != 2 or not all(parts):
            return

        def worker():
            try:
                api_url = f"https://api.github.com/repos/{repo}/releases/latest"
                req = urllib.request.Request(api_url, headers={"User-Agent": "NexusDeck-Updater"})
                with urllib.request.urlopen(req, timeout=12) as resp:
                    info = json.loads(resp.read().decode("utf-8"))
                tag = info.get("tag_name", "0.0.0")
                exe_url = next((a.get("browser_download_url") for a in info.get("assets", [])
                                if a.get("name", "").lower().endswith(".exe")), None)
                if exe_url and parse_version(tag) > parse_version(APP_VERSION):
                    self._latest_version_str = tag
                    self._latest_download_url = exe_url
                    def ready_ui():
                        self._latest_version_str = tag
                        self._latest_download_url = exe_url
                        self.install_upd_btn.configure(state="normal", text=f"⚡ Обновить до {tag}")
                        self._set_update_status(f"Доступна версия {tag}. Нажми «Обновить» — появится прогресс загрузки.")
                    self.after(0, ready_ui)
                else:
                    self.after(0, lambda: self._set_update_status(
                        f"Nexus Deck актуален: {APP_VERSION}"))
            except Exception as exc:
                self.after(0, lambda err=exc: self._set_update_status(
                    f"Не удалось проверить обновления: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _set_update_status(self, message):
        if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
            self.upd_status_lbl.configure(text=message)

    def install_update_and_restart(self):
        """Download, validate, and replace the running EXE using a detached helper."""
        if not self._latest_download_url:
            self.upd_status_lbl.configure(text="Сначала проверь наличие обновлений.")
            return
        if not getattr(sys, "frozen", False):
            self.upd_status_lbl.configure(text="Автообновление работает только в установленной EXE-версии.")
            return
        if os.name != "nt":
            self.upd_status_lbl.configure(text="Автообновление поддерживается только в Windows.")
            return

        current_exe = os.path.abspath(sys.executable)
        app_dir = os.path.dirname(current_exe)
        temp_dir = os.path.join(
            os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
            "NexusDeck", "updates"
        )
        os.makedirs(temp_dir, exist_ok=True)
        new_exe = os.path.join(temp_dir, "NexusDeck_new.exe")
        ps1_path = os.path.join(temp_dir, "apply_nexus_update.ps1")
        backup_exe = current_exe + ".nexus-backup"
        log_path = os.path.join(temp_dir, "update.log")
        url = self._latest_download_url
        version = self._latest_version_str or "новой версии"

        if hasattr(self, "install_upd_btn") and self.install_upd_btn.winfo_exists():
            self.install_upd_btn.configure(state="disabled")
        self._download_cancel_event = threading.Event()
        cancel_event = self._download_cancel_event
        self.cancel_upd_btn.configure(state="normal")
        if not self._download_ui_visible:
            self.download_progress.pack(fill="x", padx=4, pady=(0, 5))
            self.download_info_lbl.pack(fill="x", padx=4, pady=(0, 8))
            self._download_ui_visible = True
        self.download_progress.set(0)
        self.download_info_lbl.configure(text=f"Подготовка загрузки {version}...")
        self._set_update_status(f"Скачиваю Nexus Deck {version}...")

        def worker():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "NexusDeck-Updater"})
                with urllib.request.urlopen(req, timeout=120) as response:
                    total = int(response.headers.get("Content-Length") or 0)
                    received = 0
                    started = time.monotonic()
                    with open(new_exe, "wb") as output:
                        while True:
                            if cancel_event.is_set():
                                raise InterruptedError("Загрузка отменена.")
                            chunk = response.read(128 * 1024)
                            if not chunk:
                                break
                            output.write(chunk)
                            received += len(chunk)
                            elapsed = max(time.monotonic() - started, 0.1)
                            speed = received / elapsed / (1024 * 1024)
                            percent = received / total if total else 0
                            done_mb = received / (1024 * 1024)
                            total_mb = total / (1024 * 1024) if total else 0
                            def show_progress(p=percent, d=done_mb, t=total_mb, sp=speed):
                                if self.winfo_exists():
                                    self.download_progress.set(min(max(p, 0), 1))
                                    total_label = f"{t:.1f} МБ" if t else "размер неизвестен"
                                    self.download_info_lbl.configure(text=f"{p*100:.0f}%  •  {d:.1f} / {total_label}  •  {sp:.2f} МБ/с")
                            self.after(0, show_progress)

                if not os.path.isfile(new_exe) or os.path.getsize(new_exe) < 1024 * 1024:
                    raise RuntimeError("Скачанный EXE пустой или слишком маленький.")
                with open(new_exe, "rb") as downloaded:
                    if downloaded.read(2) != b"MZ":
                        raise RuntimeError("GitHub вернул файл, который не является EXE.")

                ps_script = r'''
param(
    [int]$ProcessId,
    [string]$CurrentExe,
    [string]$NewExe,
    [string]$BackupExe,
    [string]$LogPath
)
$ErrorActionPreference = "Stop"
function Write-Log([string]$Message) {
    Add-Content -LiteralPath $LogPath -Value ("{0} {1}" -f (Get-Date -Format o), $Message)
}
try {
    Write-Log "Updater started. Waiting for old process $ProcessId."
    $deadline = (Get-Date).AddSeconds(120)
    while (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -gt $deadline) { throw "Старая программа не закрылась за 120 секунд." }
        Start-Sleep -Milliseconds 400
    }
    if (!(Test-Path -LiteralPath $NewExe)) { throw "Новый EXE не найден." }
    if ((Get-Item -LiteralPath $NewExe).Length -lt 1MB) { throw "Новый EXE повреждён." }

    if (Test-Path -LiteralPath $BackupExe) {
        Remove-Item -LiteralPath $BackupExe -Force
    }
    if (!(Test-Path -LiteralPath $CurrentExe)) { throw "Не найден исходный EXE: $CurrentExe" }

    # Windows may briefly deny access while Defender or the shell releases the EXE.
    # Preserve the original until a verified replacement is ready; retry transient locks.
    $moved = $false
    for ($attempt = 1; $attempt -le 15; $attempt++) {
        try {
            Copy-Item -LiteralPath $CurrentExe -Destination $BackupExe -Force
            [System.IO.File]::Replace($NewExe, $CurrentExe, $BackupExe, $true)
            $moved = $true
            Write-Log ("Replacement completed on attempt " + $attempt)
            break
        }
        catch {
            Write-Log ("Replacement attempt " + $attempt + " failed. Current=" + $CurrentExe + "; New=" + $NewExe + "; Error=" + $_.Exception.Message)
            Start-Sleep -Milliseconds 1200
        }
    }
    if (!$moved) { throw "Windows не разрешила заменить EXE после 15 попыток. Проверьте, не заблокирован ли файл антивирусом или правами папки." }
    try {
        $started = Start-Process -FilePath $CurrentExe -WorkingDirectory (Split-Path -Parent $CurrentExe) -PassThru
        Start-Sleep -Seconds 4
        if ($started.HasExited) { throw "Обновлённая программа сразу закрылась." }
        Write-Log "Update installed and new process started."
        # Retry cleanup in case Windows Defender or the filesystem briefly holds the backup.
        for ($attempt = 0; $attempt -lt 10; $attempt++) {
            try {
                if (Test-Path -LiteralPath $BackupExe) {
                    Remove-Item -LiteralPath $BackupExe -Force -ErrorAction Stop
                }
                if (!(Test-Path -LiteralPath $BackupExe)) {
                    Write-Log "Old executable backup removed."
                    break
                }
            }
            catch {
                Write-Log ("Backup cleanup attempt " + ($attempt + 1) + ": " + $_.Exception.Message)
            }
            Start-Sleep -Seconds 2
        }
    }
    catch {
        Write-Log ("Install failed: " + $_.Exception.Message)
        if (Test-Path -LiteralPath $CurrentExe) {
            Remove-Item -LiteralPath $CurrentExe -Force -ErrorAction SilentlyContinue
        }
        if (Test-Path -LiteralPath $BackupExe) {
            Move-Item -LiteralPath $BackupExe -Destination $CurrentExe -Force
        }
        if (Test-Path -LiteralPath $CurrentExe) {
            Start-Process -FilePath $CurrentExe -WorkingDirectory (Split-Path -Parent $CurrentExe)
        }
        throw
    }
}
catch {
    Write-Log ("Updater error: " + $_.Exception.Message)
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        ("Не удалось установить обновление. Старая версия восстановлена, если это было возможно." + [Environment]::NewLine + [Environment]::NewLine + "Причина: " + $_.Exception.Message + [Environment]::NewLine + "Журнал: " + $LogPath),
        "Nexus Deck — обновление", "OK", "Error"
    ) | Out-Null
}
'''
                with open(ps1_path, "w", encoding="utf-8-sig") as script_file:
                    script_file.write(ps_script)

                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [
                        "powershell.exe", "-NoProfile", "-NonInteractive",
                        "-ExecutionPolicy", "Bypass", "-File", ps1_path,
                        str(os.getpid()), current_exe, new_exe, backup_exe, log_path
                    ],
                    cwd=app_dir,
                    creationflags=flags,
                    close_fds=True
                )
                self.after(0, lambda: self.download_info_lbl.configure(text="Загрузка завершена • устанавливаю обновление..."))
                self.after(500, self.destroy)

            except Exception as error:
                try:
                    if os.path.exists(new_exe):
                        os.remove(new_exe)
                except OSError:
                    pass
                message = str(error)
                if isinstance(error, InterruptedError):
                    self.after(0, lambda: self._set_update_status("Загрузка отменена. Текущая версия не изменена."))
                    self.after(0, lambda: self.download_info_lbl.configure(text="Загрузка отменена"))
                else:
                    self.after(0, lambda m=message: self._set_update_status(f"Ошибка обновления: {m}"))
                    self.after(0, lambda: self.download_info_lbl.configure(text="Ошибка загрузки"))
                def restore_update_button():
                    if hasattr(self, "install_upd_btn") and self.install_upd_btn.winfo_exists():
                        self.install_upd_btn.configure(state="normal")
                    if hasattr(self, "cancel_upd_btn") and self.cancel_upd_btn.winfo_exists():
                        self.cancel_upd_btn.configure(state="disabled")
                self.after(0, restore_update_button)

        threading.Thread(target=worker, daemon=True).start()

    def cancel_update_download(self):
        if self._download_cancel_event is not None:
            self._download_cancel_event.set()
            self.cancel_upd_btn.configure(state="disabled")
            self._set_update_status("Отменяю загрузку...")

    def _render_color_swatches(self):
        for w in self.palette_row.winfo_children():
            w.destroy()

        ctk.CTkLabel(self.palette_row, text="Палитра:", text_color=self.c_muted).pack(side="left", padx=(0, 8))
        for col in self.data.get("custom_colors", []):
            is_sel = col.lower() == str(self._selected_btn_color).lower()
            swatch = ctk.CTkButton(
                self.palette_row,
                text="✓" if is_sel else "",
                width=30, height=30, corner_radius=8,
                fg_color=col, hover_color=col, text_color="#ffffff",
                border_width=2 if is_sel else 0, border_color="#ffffff",
                command=lambda c=col: self._pick_color(c)
            )
            swatch.pack(side="left", padx=3)

    def _pick_color(self, hex_color):
        self._selected_btn_color = hex_color
        self.data["accent"] = hex_color
        self._save_data()
        self._render_color_swatches()
        self._notify(f"Выбран цвет {hex_color}")

    def add_custom_color(self):
        raw = self.custom_hex_entry.get().strip()
        if not raw.startswith("#"):
            raw = "#" + raw
        valid_hex = len(raw) in (4, 7) and all(ch in "0123456789abcdefABCDEF" for ch in raw[1:])
        if not valid_hex:
            self._notify("Введи HEX-цвет, например #8b5cf6")
            return
        colors = self.data.setdefault("custom_colors", [])
        if raw.lower() not in [c.lower() for c in colors]:
            colors.append(raw)
        self._selected_btn_color = raw
        self.data["accent"] = raw
        self._save_data()
        self.custom_hex_entry.delete(0, "end")
        self._render_color_swatches()
        self._notify(f"Цвет {raw} добавлен")

    def _refresh_manage_buttons_list(self):
        for w in self.manage_btns_list.winfo_children():
            w.destroy()

        for btn in self.data.get("buttons", []):
            row = ctk.CTkFrame(self.manage_btns_list, fg_color=self.c_panel, corner_radius=8)
            row.pack(fill="x", pady=3)

            ctk.CTkLabel(
                row, text=f"{btn.get('icon', '⚡')}  {btn.get('title', '')}  ({btn.get('type', '')})",
                text_color=self.c_text, font=ctk.CTkFont(size=12, weight="bold")
            ).pack(side="left", padx=10, pady=6)

            ctk.CTkButton(
                row, text="Покрасить", width=85, height=26,
                fg_color=btn.get("color") or self.c_accent, hover_color=self.c_hover, text_color="#ffffff",
                command=lambda bid=btn["id"]: self._recolor_button(bid)
            ).pack(side="right", padx=(4, 8), pady=5)

            ctk.CTkButton(
                row, text="Удалить", width=78, height=26,
                fg_color="#dc2626", hover_color="#b91c1c", text_color="#ffffff",
                command=lambda bid=btn["id"]: self.delete_button(bid)
            ).pack(side="right", pady=5)

    def _recolor_button(self, bid):
        for b in self.data.get("buttons", []):
            if b["id"] == bid:
                b["color"] = self._selected_btn_color
                break
        self._save_data()
        self._refresh_manage_buttons_list()
        self._notify("Цвет кнопки обновлён")

    def reset_default_buttons(self):
        self.data["buttons"] = [dict(b) for b in DEFAULT_BUTTONS]
        self._save_data()
        self._register_button_hotkeys()
        self._refresh_manage_buttons_list()
        if self.current_page == "binds":
            self._refresh_bind_targets()
            self._refresh_bindings_list()
        self._notify("Стандартные кнопки восстановлены")

    def set_theme(self, mode):
        self.data["theme"] = mode
        self._save_data()
        ctk.set_appearance_mode(mode)
        self._apply_palette()
        self.after(10, self._restyle_shell)

    def toggle_theme(self):
        next_mode = "light" if self.data.get("theme", "dark") == "dark" else "dark"
        self.set_theme(next_mode)

    def _notify(self, msg):
        self.status_lbl.configure(text=msg)
        self.after(2200, lambda: self.status_lbl.configure(text=""))

    def execute_button(self, btn):
        self._record_action(btn.get("title", "Запуск"))
        t = btn.get("type")
        val = btn.get("value", "")
        try:
            if t == "url":
                webbrowser.open(val)
            elif t == "hotkey":
                self.withdraw()
                self.is_visible = False
                self.after(150, lambda k=val: keyboard.send(k))
            elif t == "cmd":
                subprocess.Popen(val, shell=True)
            self._notify(f"Запущено: {btn.get('title')}")
        except Exception as e:
            self._notify(f"Ошибка: {e}")

    def add_button(self):
        title = self.new_title.get().strip()
        val = self.new_val.get().strip()
        if not title or not val:
            self._notify("Заполни название и команду")
            return
        new_btn = {
            "id": int(time.time() * 1000),
            "icon": self.new_icon.get().strip() or "⚡",
            "title": title,
            "sub": self.new_type.get(),
            "type": self.new_type.get(),
            "value": val,
            "color": self._selected_btn_color,
        }
        self.data["buttons"].append(new_btn)
        self._save_data()
        self.new_title.delete(0, "end")
        self.new_val.delete(0, "end")
        self._refresh_manage_buttons_list()
        self._notify("Кнопка добавлена")

    def delete_button(self, bid):
        self.data["buttons"] = [b for b in self.data.get("buttons", []) if b["id"] != bid]
        self._save_data()
        self._register_button_hotkeys()
        if self.current_page == "deck":
            self._render_buttons()
        elif self.current_page == "custom":
            self._refresh_manage_buttons_list()
        elif self.current_page == "binds":
            self._refresh_bind_targets()
            self._refresh_bindings_list()
        self._notify("Кнопка удалена")

    def _update_metrics_once(self):
        try:
            if self.current_page != "monitor" or not hasattr(self, "cpu_val"):
                return
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory()
            self.cpu_val.configure(text=f"{round(cpu)}%")
            self.cpu_bar.set(min(max(cpu / 100.0, 0.0), 1.0))
            self.ram_val.configure(
                text=f"{round(ram.percent)}%  ·  {round(ram.used / (1024**3), 1)} / {round(ram.total / (1024**3), 1)} ГБ"
            )
            self.ram_bar.set(min(max(ram.percent / 100.0, 0.0), 1.0))

            # NVIDIA GPU usage is optional; other GPU vendors remain clearly marked as unavailable.
            gpu_usage = None
            try:
                result = subprocess.run(
                    ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
                if result.returncode == 0 and result.stdout.strip():
                    gpu_usage = float(result.stdout.strip().splitlines()[0].strip())
            except Exception:
                pass
            if gpu_usage is None:
                self.gpu_val.configure(text="Н/Д")
                self.gpu_bar.set(0)
            else:
                self.gpu_val.configure(text=f"{round(gpu_usage)}%")
                self.gpu_bar.set(min(max(gpu_usage / 100.0, 0.0), 1.0))
        except Exception:
            pass

    def _update_metrics_loop(self):
        # Sample system metrics less often to reduce background work.
        if self.is_visible and self.current_page == "monitor":
            self._update_metrics_once()
        self.after(8000, self._update_metrics_loop)

    def _on_proc_filter_change(self, _event=None):
        self.data["proc_filter"] = self.custom_proc_filter.get()
        self.data["min_mem_mb"] = self.min_mem_entry.get()
        if self._proc_refresh_job is not None:
            try: self.after_cancel(self._proc_refresh_job)
            except Exception: pass
        self._proc_refresh_job = self.after(450, self.refresh_processes)
        if getattr(self, "_proc_save_job", None) is not None:
            try: self.after_cancel(self._proc_save_job)
            except Exception: pass
        self._proc_save_job = self.after(900, self._save_proc_filters)

    def _save_proc_filters(self):
        self._proc_save_job = None
        self._save_data()

    def _reset_proc_filter(self):
        self.custom_proc_filter.delete(0, "end")
        self.min_mem_entry.delete(0, "end")
        self.min_mem_entry.insert(0, "0")
        self.proc_search.delete(0, "end")
        self._on_proc_filter_change()

    def _schedule_process_refresh(self):
        if self._proc_refresh_job is not None:
            try: self.after_cancel(self._proc_refresh_job)
            except Exception: pass
        self._proc_refresh_job = self.after(450, self.refresh_processes)

    def refresh_processes(self):
        self._proc_refresh_job = None
        if self.current_page != "procs":
            return
        query = self.proc_search.get().strip().lower()
        custom_terms = [t.strip().lower() for t in self.custom_proc_filter.get().split(",") if t.strip()]
        try:
            min_mem = float(self.min_mem_entry.get().strip() or 0)
        except ValueError:
            min_mem = 0.0
        self.proc_scroll.configure(label_text="Сканирую процессы...")
        def worker():
            items = []
            for proc in psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    info = proc.info
                    name = info.get("name") or ""
                    name_l = name.lower()
                    mem_info = info.get("memory_info")
                    mem = round((mem_info.rss if mem_info else 0) / (1024 * 1024), 1)
                    if mem < min_mem or (query and query not in name_l):
                        continue
                    if custom_terms and not any(term in name_l for term in custom_terms):
                        continue
                    items.append((mem, info.get("pid"), name))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            items.sort(reverse=True)
            def draw():
                if not self.winfo_exists() or self.current_page != "procs":
                    return
                for w in self.proc_scroll.winfo_children(): w.destroy()
                self._proc_pids = []
                self._selected_proc_idx = None
                self.proc_scroll.configure(label_text="")
                for idx, (mem, pid, name) in enumerate(items[:35]):
                    self._proc_pids.append(pid)
                    ctk.CTkButton(self.proc_scroll, text=f"{name:<30} PID: {pid:<7} {mem:>7} МБ", anchor="w", fg_color=self.c_card, hover_color=self.c_hover, text_color=self.c_text, font=ctk.CTkFont(family="Consolas", size=12), height=30, command=lambda i=idx: self._select_proc(i)).pack(fill="x", pady=2)
                if not items:
                    ctk.CTkLabel(self.proc_scroll, text="Процессы не найдены", text_color=self.c_muted).pack(pady=20)
            self.after(0, draw)
        threading.Thread(target=worker, daemon=True).start()

    def _select_proc(self, idx):
        self._selected_proc_idx = idx
        for i, child in enumerate(self.proc_scroll.winfo_children()):
            child.configure(fg_color=self.c_accent if i == idx else self.c_card)

    def kill_selected_process(self):
        if self._selected_proc_idx is None or self._selected_proc_idx >= len(self._proc_pids):
            self._notify("Выбери процесс в списке")
            return
        pid = self._proc_pids[self._selected_proc_idx]
        try:
            psutil.Process(pid).terminate()
            self._notify(f"Завершён PID {pid}")
            self.after(300, self.refresh_processes)
        except Exception as e:
            self._notify(f"Ошибка: {e}")

    def _clipboard_watcher(self):
        last = ""
        while True:
            try:
                txt = pyperclip.paste()
                if txt and txt.strip() and txt != last:
                    last = txt
                    if txt in self.clipboard_history:
                        self.clipboard_history.remove(txt)
                    self.clipboard_history.insert(0, txt)
                    self.clipboard_history = self.clipboard_history[:30]
                    if self.current_page == "clip":
                        self.after(0, self.refresh_clipboard_list)
            except Exception:
                pass
            # Pause clipboard polling while the app is hidden.
            time.sleep(4.0 if self.is_visible else 7.0)

    def _on_clip_filter_change(self, _event=None):
        self.data["clip_filter"] = self.clip_filter_entry.get()
        self._save_data()
        self.refresh_clipboard_list()

    def _set_clip_preset(self, preset):
        self.clip_filter_entry.delete(0, "end")
        self.clip_filter_entry.insert(0, preset)
        self._on_clip_filter_change()

    def refresh_clipboard_list(self):
        for w in self.clip_scroll.winfo_children():
            w.destroy()
        self._filtered_clip_items = []
        self._selected_clip_idx = None

        terms = [t.strip().lower() for t in self.clip_filter_entry.get().split(",") if t.strip()]
        pinned = self.data.get("pinned_clips", [])
        combined = [("📌 " + p, p) for p in pinned] + [(item, item) for item in self.clipboard_history if item not in pinned]

        for display_txt, raw_txt in combined:
            if terms and not any(t in raw_txt.lower() for t in terms):
                continue
            idx = len(self._filtered_clip_items)
            self._filtered_clip_items.append(raw_txt)
            clean = display_txt.replace("\n", " ").replace("\r", " ")[:110]
            btn = ctk.CTkButton(
                self.clip_scroll, text=clean, anchor="w",
                fg_color=self.c_card, hover_color=self.c_hover,
                text_color=self.c_text, font=ctk.CTkFont(family="Consolas", size=12), height=30,
                command=lambda i=idx: self._select_clip(i)
            )
            btn.pack(fill="x", pady=2)

    def _select_clip(self, idx):
        self._selected_clip_idx = idx
        for i, child in enumerate(self.clip_scroll.winfo_children()):
            child.configure(fg_color=self.c_accent if i == idx else self.c_card)

    def copy_selected_clip(self):
        if self._selected_clip_idx is None or self._selected_clip_idx >= len(self._filtered_clip_items):
            self._notify("Выбери запись из буфера")
            return
        pyperclip.copy(self._filtered_clip_items[self._selected_clip_idx])
        self._notify("Скопировано в буфер")

    def toggle_pin_selected_clip(self):
        if self._selected_clip_idx is None or self._selected_clip_idx >= len(self._filtered_clip_items):
            self._notify("Выбери запись для закрепления")
            return
        item = self._filtered_clip_items[self._selected_clip_idx]
        pinned = self.data.setdefault("pinned_clips", [])
        if item in pinned:
            pinned.remove(item)
            self._notify("Откреплено")
        else:
            pinned.insert(0, item)
            self.data["pinned_clips"] = pinned[:15]
            self._notify("Закреплено вверху")
        self._save_data()
        self.refresh_clipboard_list()

    def clear_current_clipboard(self):
        pyperclip.copy("")
        self._notify("Буфер обмена очищен")

    def clear_clipboard_history(self):
        self.clipboard_history.clear()
        self.refresh_clipboard_list()

    def _get_network_summary(self):
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            local_ip = "неизвестен"
        return f"Локальный IP: {local_ip}  |  Файл данных: {DATA_FILE}"

    def start_shutdown_timer(self):
        try:
            mins = int(self.sleep_mins.get().strip())
            if mins <= 0:
                raise ValueError
            subprocess.Popen(f"shutdown /s /t {mins * 60}", shell=True)
            self._notify(f"Выключение через {mins} мин")
        except Exception:
            self._notify("Укажи число минут > 0")

    def cancel_shutdown_timer(self):
        subprocess.Popen("shutdown /a", shell=True)
        self._notify("Таймер отменён")

    def _on_note_change(self, _event=None):
        if self._note_save_job is not None:
            try: self.after_cancel(self._note_save_job)
            except Exception: pass
        self._note_save_job = self.after(700, self._save_note_now)

    def _save_note_now(self):
        self._note_save_job = None
        self.data["note"] = self.note_text.get("1.0", "end-1c")
        self._save_data()

    def _on_close(self):
        try:
            self.data["clipboard_history"] = self.clipboard_history[:30]
            self._save_data()
            if self._note_save_job is not None:
                self._save_note_now()
            if self._hotkey_handle is not None:
                keyboard.remove_hotkey(self._hotkey_handle)
            for handle in self._button_hotkey_handles:
                try:
                    keyboard.remove_hotkey(handle)
                except Exception:
                    pass
        except Exception:
            pass
        self.destroy()


def main():
    app = NexusDeckCTk()
    app.mainloop()


if __name__ == "__main__":
    _ensure_user_install()
    main()