import queue
import re
import threading
import time
import io
import webbrowser
import json
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser
from urllib.parse import urlparse

import requests
from PIL import Image, ImageTk

from core.site_registry import load_sites, identify_site
from core.scraper import SiteScraper
from core.library import DATA_DIR, Library
from core.library_view import (LIBRARY_PAGE_SIZE, build_novel_search_index,
                               find_next_novel_match, page_bounds)
from core.library_audit import audit_library
from core.library_repair import repair_selected_count_mismatches
from core.library_backup import create_library_backup, list_library_backups, restore_library_backup
from core.downloader import download_chapters
from core.translator import translate_chapters


class NovelReaderApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NovelReader2")
        self.minsize(400, 400)
        self._window_state_path = DATA_DIR / "ui_state.json"
        # Follow Windows light/dark preference by default; allow explicit overrides.
        self.theme_mode = "system"  # system, light, dark
        self.dark_mode = self._windows_prefers_dark()
        self.style = ttk.Style(self)
        self._appearance_path = DATA_DIR / "appearance_settings.json"
        self._restore_window_geometry()
        self.appearance = self._load_appearance_settings()
        self.protocol("WM_DELETE_WINDOW", self._close_app)
        self.library = Library()
        self.sites = load_sites()
        self.active_folder = None
        self.download_selected_folder = None
        self.library_page = 0
        self._novel_entries = []
        self._last_search_folder = None
        self._last_search_query = None
        self.active_site = None
        self.active_chapters = []
        # The reader owns a separate novel/chapter context. List selections and
        # background download/translation tasks must never retarget an open reader.
        self.reader_folder = None
        self.reader_site = None
        self.reader_chapters = []
        self.current_reading_key = None
        self.current_reading_folder = None
        self.events = queue.Queue()
        self.webnovel_login_complete_event = threading.Event()
        self.webnovel_login_running = False
        self.download_stop_event = threading.Event()
        self.translate_stop_event = threading.Event()
        self.download_running = False
        self.translate_running = False
        self.download_folder = None
        self.cover_bytes_cache = {}
        self.cover_photo = None
        self.cover_request_token = 0
        self._build_ui()
        self.refresh_novels()
        self.after(150, self._poll_events)
        self.after(2000, self._check_system_theme)

    def _restore_window_geometry(self):
        """Restore the last normal window size without touching novel data."""
        import json
        from pathlib import Path

        default_geometry = "1120x760"
        geometry = default_geometry
        saved_state = "normal"
        try:
            path = Path(self._window_state_path)
            if path.exists():
                saved = json.loads(path.read_text(encoding="utf-8"))
                width = int(saved.get("width", 1120))
                height = int(saved.get("height", 760))
                if width >= 850 and height >= 560:
                    geometry = f"{width}x{height}"
                if saved.get("state") == "zoomed":
                    saved_state = "zoomed"
                saved_mode = saved.get("theme_mode")
                if saved_mode in ("system", "light", "dark"):
                    self.theme_mode = saved_mode
                else:
                    # Older settings files used a manual dark_mode boolean. Prefer
                    # Windows integration when migrating from those versions.
                    self.theme_mode = "system"
                self.dark_mode = self._resolve_dark_mode()
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
        self.geometry(geometry)
        if saved_state == "zoomed":
            try:
                self.state("zoomed")
            except tk.TclError:
                pass

    def _save_window_geometry(self):
        """Persist window dimensions in a separate UI settings file."""
        import json
        from pathlib import Path

        try:
            path = Path(self._window_state_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            state = self.state()
            # When maximized, retain the last normal size from the existing file.
            if state == "zoomed":
                old = {}
                try:
                    old = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    pass
                width = int(old.get("width", 1120))
                height = int(old.get("height", 760))
            else:
                width = max(850, int(self.winfo_width()))
                height = max(560, int(self.winfo_height()))
            path.write_text(
                json.dumps({"width": width, "height": height, "state": state, "theme_mode": self.theme_mode, "dark_mode": self.dark_mode}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except (OSError, ValueError, tk.TclError):
            pass

    def _close_app(self):
        self._save_reading_progress_position()
        self._save_window_geometry()
        self.destroy()

    def _build_ui(self):
        self.url_var = tk.StringVar()
        self.add_btn = None

        self.status_var = tk.StringVar(value="Hazır")
        ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w", padding=5).pack(side="bottom", fill="x")
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.download_tab = ttk.Frame(self.tabs, padding=8)
        self.novel_tab = ttk.Frame(self.tabs, padding=8)
        self.chapter_tab = ttk.Frame(self.tabs, padding=8)
        self.reader_tab = ttk.Frame(self.tabs, padding=8)
        self.filter_tab = ttk.Frame(self.tabs, padding=8)
        self.appearance_tab = ttk.Frame(self.tabs, padding=0)
        self.tabs.add(self.download_tab, text="Downloads")
        self.tabs.add(self.novel_tab, text="Novel List")
        self.tabs.add(self.chapter_tab, text="Chapters")
        self.tabs.add(self.reader_tab, text="Reader")
        self.tabs.add(self.filter_tab, text="Words Filter")
        self.tabs.add(self.appearance_tab, text="Ayarlar")
        self._build_download_tab()
        self._build_novel_tab()
        self._build_chapter_tab()
        self._build_reader_tab()
        self._build_filter_tab()

        # Keep the settings page vertically scrollable as its sections grow.
        settings_shell = ttk.Frame(self.appearance_tab)
        settings_shell.pack(fill="both", expand=True)
        self.settings_canvas = tk.Canvas(settings_shell, highlightthickness=0, borderwidth=0)
        settings_scrollbar = ttk.Scrollbar(settings_shell, orient="vertical", command=self.settings_canvas.yview)
        self.settings_canvas.configure(yscrollcommand=settings_scrollbar.set)
        settings_scrollbar.pack(side="right", fill="y")
        self.settings_canvas.pack(side="left", fill="both", expand=True)
        self.settings_content = ttk.Frame(self.settings_canvas, padding=8)
        self._settings_canvas_window = self.settings_canvas.create_window(
            (0, 0), window=self.settings_content, anchor="nw")
        self.settings_content.bind(
            "<Configure>",
            lambda _event: self.settings_canvas.configure(scrollregion=self.settings_canvas.bbox("all")))
        self.settings_canvas.bind(
            "<Configure>",
            lambda event: self.settings_canvas.itemconfigure(self._settings_canvas_window, width=event.width))
        self._build_backup_section()
        self._build_appearance_tab()
        self._apply_theme()

    def _default_appearance_settings(self):
        dark = bool(getattr(self, "dark_mode", self._windows_prefers_dark()))
        if dark:
            palette = {"background": "#242629", "panel": "#33363A", "button": "#3A3D42", "text": "#EEEEEE", "accent": "#465D78"}
        else:
            palette = {"background": "#F0F0F0", "panel": "#FFFFFF", "button": "#E6E6E6", "text": "#202020", "accent": "#C7DDF5"}
        palette.update({"font_family": "Segoe UI", "font_size": 11, "line_spacing": 4})
        return palette

    def _load_appearance_settings(self):
        from pathlib import Path
        defaults = self._default_appearance_settings()
        try:
            path = Path(self._appearance_path)
            if path.exists():
                saved = json.loads(path.read_text(encoding="utf-8"))
                for key in defaults:
                    if key in saved:
                        defaults[key] = saved[key]
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
        return defaults

    def _save_appearance_settings(self):
        try:
            self._appearance_path.parent.mkdir(parents=True, exist_ok=True)
            self._appearance_path.write_text(json.dumps(self.appearance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Ayarlar kaydedilemedi", str(exc))

    @staticmethod
    def _valid_color(value):
        value = str(value).strip()
        if not value.startswith("#"):
            value = "#" + value
        if len(value) != 7 or any(ch not in "0123456789abcdefABCDEF" for ch in value[1:]):
            raise ValueError("Renk kodu #RRGGBB biçiminde olmalı. Örn. #27374D")
        return value.upper()

    def _build_appearance_tab(self):
        parent = self.settings_content
        intro = ttk.Label(parent, text="Arayüz renklerini ve okuma metnini kişiselleştirin. Değişiklikleri uygulayabilir, önizleyebilir ve sonraki açılışlar için kaydedebilirsiniz.", wraplength=900, justify="left")
        intro.pack(anchor="w", fill="x", pady=(0, 12))
        colors_frame = ttk.LabelFrame(parent, text="Renk ayarları", padding=10)
        colors_frame.pack(fill="x", pady=(0, 10))
        self.appearance_color_vars = {}
        color_fields = [("background", "Ana arka plan"), ("panel", "Paneller / metin alanları"), ("button", "Düğmeler"), ("text", "Yazı rengi"), ("accent", "Seçili alanlar / vurgu")]
        for row, (key, label) in enumerate(color_fields):
            ttk.Label(colors_frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            var = tk.StringVar(value=str(self.appearance.get(key, "#FFFFFF")))
            self.appearance_color_vars[key] = var
            entry = ttk.Entry(colors_frame, textvariable=var, width=14)
            entry.grid(row=row, column=1, sticky="w", pady=4)
            entry.bind("<Return>", lambda _e: self._apply_appearance_from_controls())
            entry.bind("<FocusOut>", lambda _e: self._apply_appearance_from_controls())
            ttk.Button(colors_frame, text="Renk seç…", command=lambda k=key: self._choose_appearance_color(k)).grid(row=row, column=2, padx=8, pady=4)
        colors_frame.columnconfigure(3, weight=1)

        text_frame = ttk.LabelFrame(parent, text="Okuma metni", padding=10)
        text_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(text_frame, text="Yazı tipi:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        self.appearance_font_var = tk.StringVar(value=str(self.appearance.get("font_family", "Segoe UI")))
        font_combo = ttk.Combobox(text_frame, textvariable=self.appearance_font_var, values=("Segoe UI", "Arial", "Verdana", "Georgia", "Times New Roman", "Consolas"), width=22)
        font_combo.grid(row=0, column=1, sticky="w", pady=4)
        font_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_appearance_from_controls())
        ttk.Label(text_frame, text="Boyut:").grid(row=0, column=2, sticky="w", padx=(18, 8), pady=4)
        self.appearance_size_var = tk.IntVar(value=int(self.appearance.get("font_size", 11)))
        size_spin = ttk.Spinbox(text_frame, from_=9, to=32, textvariable=self.appearance_size_var, width=5, command=self._apply_appearance_from_controls)
        size_spin.grid(row=0, column=3, sticky="w", pady=4)
        size_spin.bind("<Return>", lambda _e: self._apply_appearance_from_controls())
        size_spin.bind("<FocusOut>", lambda _e: self._apply_appearance_from_controls())
        ttk.Label(text_frame, text="Satır aralığı:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        self.appearance_spacing_var = tk.IntVar(value=int(self.appearance.get("line_spacing", 4)))
        spacing_spin = ttk.Spinbox(text_frame, from_=0, to=16, textvariable=self.appearance_spacing_var, width=5, command=self._apply_appearance_from_controls)
        spacing_spin.grid(row=1, column=1, sticky="w", pady=4)
        spacing_spin.bind("<Return>", lambda _e: self._apply_appearance_from_controls())
        spacing_spin.bind("<FocusOut>", lambda _e: self._apply_appearance_from_controls())

        preview_frame = ttk.LabelFrame(parent, text="Canlı önizleme", padding=8)
        preview_frame.pack(fill="both", expand=True, pady=(0, 10))
        self.appearance_preview = tk.Text(preview_frame, height=5, wrap="word", padx=10, pady=8, state="normal")
        self.appearance_preview.insert("1.0", "NovelReader2 — Okuma görünümü\nBu örnek metin, seçtiğiniz renk ve yazı ayarlarını gösterir. Değişiklikleri uyguladıkça önizleme güncellenir.")
        self.appearance_preview.configure(state="disabled")
        self.appearance_preview.pack(fill="both", expand=True)
        actions = ttk.Frame(parent)
        actions.pack(fill="x")
        self.theme_btn = ttk.Button(actions, text="Tema: Windows", command=self._toggle_theme)
        self.theme_btn.pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Uygula ve kaydet", command=self._apply_appearance_from_controls).pack(side="left")
        ttk.Button(actions, text="Varsayılanlara dön", command=self._reset_appearance_settings).pack(side="left", padx=8)

    def _choose_appearance_color(self, key):
        current = self.appearance_color_vars[key].get().strip()
        try:
            current = self._valid_color(current)
        except ValueError:
            current = "#242629"
        _rgb, hex_value = colorchooser.askcolor(color=current, parent=self, title="Renk seç")
        if hex_value:
            self.appearance_color_vars[key].set(hex_value.upper())
            self._apply_appearance_from_controls()

    def _apply_appearance_from_controls(self):
        try:
            for key, var in self.appearance_color_vars.items():
                self.appearance[key] = self._valid_color(var.get())
                var.set(self.appearance[key])
            self.appearance["font_family"] = self.appearance_font_var.get().strip() or "Segoe UI"
            self.appearance["font_size"] = max(9, min(32, int(self.appearance_size_var.get())))
            self.appearance["line_spacing"] = max(0, min(16, int(self.appearance_spacing_var.get())))
        except (ValueError, tk.TclError) as exc:
            messagebox.showwarning("Geçersiz ayar", str(exc))
            return
        self._save_appearance_settings()
        self._apply_theme()
        self._apply_reader_font()
        self.status_var.set("Görünüm ayarları uygulandı ve kaydedildi.")

    def _apply_reader_font(self):
        family = str(self.appearance.get("font_family", "Segoe UI"))
        size = int(self.appearance.get("font_size", 11))
        spacing = int(self.appearance.get("line_spacing", 4))
        for name in ("reader_text", "reader_window_text", "preview_text", "filter_text", "log", "appearance_preview"):
            widget = getattr(self, name, None)
            if widget is not None:
                try:
                    widget.configure(font=(family, size), spacing1=spacing, spacing3=spacing)
                except tk.TclError:
                    pass
        if hasattr(self, "reader_title"):
            # Keep headings visually stronger while using the chosen font family.
            try:
                self.style.configure("ReaderTitle.TLabel", font=(family, max(12, size + 1), "bold"))
            except tk.TclError:
                pass

    def _reset_appearance_settings(self):
        self.appearance = self._default_appearance_settings()
        for key, var in self.appearance_color_vars.items():
            var.set(self.appearance[key])
        self.appearance_font_var.set(self.appearance["font_family"])
        self.appearance_size_var.set(self.appearance["font_size"])
        self.appearance_spacing_var.set(self.appearance["line_spacing"])
        self._apply_appearance_from_controls()

    def _build_download_tab(self):
        url_row = ttk.Frame(self.download_tab)
        url_row.pack(fill="x", pady=(0, 8))
        ttk.Label(url_row, text="İlk bölüm adresi:").pack(side="left")
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.url_entry.bind("<Return>", lambda _e: self.add_novel())
        self._attach_paste_menu(self.url_entry)
        self.add_btn = ttk.Button(url_row, text="Romanı Ekle / Bilgileri Yenile", command=self.add_novel)
        self.add_btn.pack(side="left")
        actions = ttk.Frame(self.download_tab)
        actions.pack(fill="x", pady=(0, 8))
        ttk.Label(actions, text="Bölüm sayısı (0 = tümü):").pack(side="left", padx=(12, 3))
        self.download_limit_var = tk.StringVar(value="10")
        ttk.Entry(actions, textvariable=self.download_limit_var, width=7).pack(side="left")
        self.download_btn = ttk.Button(actions, text="İndirmeyi başlat", command=self.download_selected)
        self.download_btn.pack(side="left", padx=(8, 0))
        self.download_stop_btn = ttk.Button(actions, text="İndirmeyi durdur", command=self.download_stop_event.set, state="disabled")
        self.download_stop_btn.pack(side="left", padx=6)
        self.download_progress_var = tk.StringVar(value="İndirme: hazır")
        ttk.Label(actions, textvariable=self.download_progress_var).pack(side="left", padx=6)
        ttk.Button(actions, text="Listeyi yenile", command=self.refresh_novels).pack(side="left")
        login_row = ttk.Frame(self.download_tab)
        login_row.pack(fill="x", pady=(0, 8))
        ttk.Label(login_row, text="WebNovel hesabı:").pack(side="left")
        self.webnovel_login_btn = ttk.Button(
            login_row, text="Chrome oturumunu al", command=self.open_webnovel_login)
        self.webnovel_login_btn.pack(side="left", padx=(8, 4))
        self.webnovel_save_login_btn = ttk.Button(
            login_row, text="Girişi tamamla / kaydet",
            command=self.webnovel_login_complete_event.set, state="disabled")
        self.webnovel_save_login_btn.pack(side="left", padx=4)
        ttk.Label(
            login_row,
            text="Önce CDP bağlantısı denenir; olmazsa Chrome eklentisi kullanılır.",
        ).pack(side="left", padx=8)

        split = ttk.Panedwindow(self.download_tab, orient="vertical")
        split.pack(fill="both", expand=True)
        novel_frame = ttk.LabelFrame(split, text="Roman listesi — indirmek için bir roman seçin", padding=5)
        log_frame = ttk.LabelFrame(split, text="İndirme günlüğü", padding=5)
        split.add(novel_frame, weight=2)
        split.add(log_frame, weight=3)

        self.download_tree = ttk.Treeview(novel_frame, columns=("total", "downloaded", "status", "site"), show="tree headings")
        self.download_tree.heading("#0", text="Roman")
        self.download_tree.heading("site", text="Site")
        self.download_tree.heading("total", text="Sitedeki bölüm")
        self.download_tree.heading("downloaded", text="İndirilen")
        self.download_tree.heading("status", text="Durum")
        self.download_tree.column("#0", width=430, minwidth=180, stretch=False)
        self.download_tree.column("site", width=140, minwidth=90, anchor="center", stretch=False)
        self.download_tree.column("total", width=120, minwidth=90, anchor="center", stretch=False)
        self.download_tree.column("downloaded", width=100, minwidth=80, anchor="center", stretch=False)
        self.download_tree.column("status", width=105, minwidth=85, anchor="center", stretch=False)
        self.download_tree.grid(row=0, column=0, sticky="nsew")
        download_y = ttk.Scrollbar(novel_frame, orient="vertical", command=self.download_tree.yview)
        download_x = ttk.Scrollbar(novel_frame, orient="horizontal", command=self.download_tree.xview)
        self.download_tree.configure(yscrollcommand=download_y.set, xscrollcommand=download_x.set)
        download_y.grid(row=0, column=1, sticky="ns")
        download_x.grid(row=1, column=0, sticky="ew")
        download_pager = ttk.Frame(novel_frame)
        download_pager.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        self.download_prev_button = ttk.Button(download_pager, text="‹ Önceki", command=lambda: self.change_library_page(-1))
        self.download_prev_button.pack(side="left")
        self.download_page_label = ttk.Label(download_pager, text="Sayfa 1 / 1")
        self.download_page_label.pack(side="left", padx=8)
        self.download_next_button = ttk.Button(download_pager, text="Sonraki ›", command=lambda: self.change_library_page(1))
        self.download_next_button.pack(side="left")
        novel_frame.rowconfigure(0, weight=1)
        novel_frame.columnconfigure(0, weight=1)
        self.download_tree.bind("<<TreeviewSelect>>", lambda _e: self._select_download_novel())
        self.download_tree.bind("<Double-1>", lambda _e: self.download_selected())

        log_inner = ttk.Frame(log_frame)
        log_inner.pack(fill="both", expand=True)
        self.log = tk.Text(log_inner, wrap="word", height=10, state="disabled")
        log_y = ttk.Scrollbar(log_inner, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=log_y.set)
        self.log.pack(side="left", fill="both", expand=True)
        log_y.pack(side="right", fill="y")

    def _build_novel_tab(self):
        bar = ttk.Frame(self.novel_tab)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Button(bar, text="Yenile", command=self.refresh_novels).pack(side="left")
        ttk.Button(bar, text="Bölümleri Aç", command=self.show_selected_chapters).pack(side="left", padx=6)
        ttk.Button(bar, text="Son Okunanı Aç", command=self.open_novel_for_reading).pack(side="left", padx=6)
        ttk.Button(bar, text="Seçili romanı sil…", command=self.delete_selected_novel).pack(side="left", padx=6)
        self.library_audit_btn = ttk.Button(bar, text="Kütüphaneyi denetle", command=self.start_library_audit)
        self.library_audit_btn.pack(side="left", padx=6)

        translate_bar = ttk.Frame(self.novel_tab)
        translate_bar.pack(fill="x", pady=(0, 8))
        ttk.Label(translate_bar, text="Listeden bir Novel seçin.").pack(side="left", padx=(0, 3))
        ttk.Label(translate_bar, text="Bölüm sayısı (0 = tümü):").pack(side="left", padx=(8, 3))
        self.translate_limit_var = tk.StringVar(value="10")
        ttk.Entry(translate_bar, textvariable=self.translate_limit_var, width=6).pack(side="left")
        self.translate_btn = ttk.Button(translate_bar, text="Çeviriyi başlat", command=self.translate_selected)
        self.translate_btn.pack(side="left", padx=4)
        self.translate_stop_btn = ttk.Button(translate_bar, text="Çeviriyi durdur", command=self.translate_stop_event.set, state="disabled")
        self.translate_stop_btn.pack(side="left", padx=2)
        self.translate_progress_var = tk.StringVar(value="Çeviri: hazır")
        ttk.Label(translate_bar, textvariable=self.translate_progress_var).pack(side="left", padx=5)
        retry_bar = ttk.Frame(self.novel_tab)
        retry_bar.pack(fill="x", pady=(0, 8))
        self.translate_missing_btn = ttk.Button(retry_bar, text="Eksik Bölümleri Çevir", command=self.translate_missing)
        self.translate_missing_btn.pack(side="left")
        self.fallback_original_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(retry_bar, text="3 deneme başarısızsa orijinali yedekle ve devam et", variable=self.fallback_original_var).pack(side="left", padx=8)
        body = ttk.Panedwindow(self.novel_tab, orient="horizontal")
        body.pack(fill="both", expand=True)
        list_frame = ttk.LabelFrame(body, text="Romanlar", padding=5)
        preview_frame = ttk.LabelFrame(body, text="Roman ön izlemesi", padding=8)
        body.add(list_frame, weight=3)
        body.add(preview_frame, weight=2)

        search_bar = ttk.Frame(list_frame)
        search_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(search_bar, text="Roman ara:").pack(side="left")
        self.novel_search_var = tk.StringVar()
        search_entry = ttk.Entry(search_bar, textvariable=self.novel_search_var, width=28)
        search_entry.pack(side="left", padx=5)
        search_entry.bind("<Return>", lambda _event: self.find_novel())
        ttk.Button(search_bar, text="Sonraki eşleşme", command=self.find_novel).pack(side="left")
        ttk.Button(search_bar, text="Temizle", command=lambda: self.novel_search_var.set("")).pack(side="left", padx=4)

        novel_pager = ttk.Frame(list_frame)
        novel_pager.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        self.novel_prev_button = ttk.Button(novel_pager, text="‹ Önceki", command=lambda: self.change_library_page(-1))
        self.novel_prev_button.pack(side="left")
        self.novel_page_label = ttk.Label(novel_pager, text="Sayfa 1 / 1")
        self.novel_page_label.pack(side="left", padx=8)
        self.novel_next_button = ttk.Button(novel_pager, text="Sonraki ›", command=lambda: self.change_library_page(1))
        self.novel_next_button.pack(side="left")

        self.novel_tree = ttk.Treeview(list_frame, columns=("total", "downloaded", "translated", "author", "status", "site"), show="tree headings")
        self.novel_tree.heading("#0", text="Roman")
        self.novel_tree.heading("total", text="Sitedeki bölüm")
        self.novel_tree.heading("downloaded", text="İndirilen")
        self.novel_tree.heading("translated", text="Çevrilen")
        self.novel_tree.heading("author", text="Yazar")
        self.novel_tree.heading("status", text="Yayın durumu")
        self.novel_tree.heading("site", text="Site")
        # Disable automatic stretching so user-adjusted widths remain stable.
        self.novel_tree.column("#0", width=260, minwidth=150, stretch=False)
        self.novel_tree.column("total", width=95, minwidth=70, anchor="center", stretch=False)
        self.novel_tree.column("downloaded", width=75, minwidth=60, anchor="center", stretch=False)
        self.novel_tree.column("translated", width=75, minwidth=60, anchor="center", stretch=False)
        self.novel_tree.column("author", width=130, minwidth=90, stretch=False)
        self.novel_tree.column("status", width=110, minwidth=90, anchor="center", stretch=False)
        self.novel_tree.column("site", width=105, minwidth=80, stretch=False)
        self.novel_tree.grid(row=2, column=0, sticky="nsew")
        novel_y = ttk.Scrollbar(list_frame, orient="vertical", command=self.novel_tree.yview)
        novel_x = ttk.Scrollbar(list_frame, orient="horizontal", command=self.novel_tree.xview)
        self.novel_tree.configure(yscrollcommand=novel_y.set, xscrollcommand=novel_x.set)
        novel_y.grid(row=2, column=1, sticky="ns")
        novel_x.grid(row=3, column=0, sticky="ew")
        list_frame.rowconfigure(2, weight=1)
        list_frame.columnconfigure(0, weight=1)

        total_row = ttk.Frame(preview_frame)
        total_row.pack(fill="x", pady=(0, 6))
        ttk.Label(total_row, text="Toplam bölüm:").pack(side="left")
        self.manual_total_var = tk.StringVar()
        self.manual_total_entry = ttk.Entry(total_row, textvariable=self.manual_total_var, width=8)
        self.manual_total_entry.pack(side="left", padx=5)
        self.publication_completed_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            total_row,
            text="Bitti (işaretli) / Devam ediyor",
            variable=self.publication_completed_var,
        ).pack(side="left", padx=(5, 4))
        ttk.Button(total_row, text="Kaydet", command=self.save_manual_total).pack(side="left")
        # Cover and all novel details share one scrollable preview surface.
        preview_shell = ttk.Frame(preview_frame)
        preview_shell.pack(fill="both", expand=True)
        self.preview_canvas = tk.Canvas(preview_shell, highlightthickness=0, borderwidth=0)
        preview_y = ttk.Scrollbar(preview_shell, orient="vertical", command=self.preview_canvas.yview)
        self.preview_canvas.configure(yscrollcommand=preview_y.set)
        preview_y.pack(side="right", fill="y")
        self.preview_canvas.pack(side="left", fill="both", expand=True)
        self.preview_content = ttk.Frame(self.preview_canvas)
        self._preview_canvas_window = self.preview_canvas.create_window(
            (0, 0), window=self.preview_content, anchor="nw")
        self.preview_content.bind(
            "<Configure>",
            lambda _event: self.preview_canvas.configure(
                scrollregion=self.preview_canvas.bbox("all")))
        self.preview_canvas.bind(
            "<Configure>",
            lambda event: self.preview_canvas.itemconfigure(
                self._preview_canvas_window, width=event.width))
        self.preview_title = tk.StringVar(value="Soldan bir roman seçin")
        ttk.Label(
            self.preview_content, textvariable=self.preview_title,
            font=("Segoe UI", 12, "bold"), wraplength=330,
        ).pack(anchor="w", fill="x", pady=(0, 8))
        self.cover_label = ttk.Label(self.preview_content, text="", anchor="center")
        self.cover_label.pack(fill="x", pady=(0, 8))
        self.preview_text = tk.Text(
            self.preview_content, wrap="word", height=18,
            state="disabled", padx=8, pady=8,
        )
        self.preview_text.pack(fill="x", expand=True)
        for widget in (self.preview_canvas, self.preview_content, self.cover_label, self.preview_text):
            widget.bind("<MouseWheel>", self._scroll_novel_preview, add="+")
        self.novel_tree.bind("<<TreeviewSelect>>", lambda _e: self._select_novel() if self.novel_tree.selection() else None)
        self.novel_tree.bind("<Double-1>", self.open_novel_for_reading)

    def _build_backup_section(self):
        """Place backup and restore controls at the top of the scrollable settings page."""
        section = ttk.LabelFrame(self.settings_content, text="Kütüphane yedekleme ve geri yükleme", padding=10)
        section.pack(fill="x", pady=(0, 12))
        ttk.Label(
            section,
            text=("Kayıt yedekleri küçüktür ve sık alınabilir. Roman içerikleri ayrı yedeklenir. "
                  "Geri yükleme öncesinde aynı türden güvenlik yedeği alınır."),
            wraplength=900, justify="left",
        ).pack(anchor="w", fill="x", pady=(0, 8))

        table_frame = ttk.Frame(section)
        table_frame.pack(fill="both", expand=True)
        columns = ("type", "created", "size", "state")
        tree = ttk.Treeview(table_frame, columns=columns, show="tree headings", selectmode="browse", height=6)
        tree.heading("#0", text="Yedek dosyası")
        tree.heading("type", text="Tür")
        tree.heading("created", text="Oluşturulma tarihi")
        tree.heading("size", text="Boyut")
        tree.heading("state", text="Durum")
        tree.column("#0", width=250)
        tree.column("type", width=110)
        tree.column("created", width=210)
        tree.column("size", width=90, anchor="e")
        tree.column("state", width=150)
        backup_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=backup_scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        backup_scroll.pack(side="right", fill="y")
        self._backup_tree = tree
        self._backup_items = {}
        self._backup_window = self.appearance_tab

        buttons = ttk.Frame(section)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Listeyi yenile", command=self.refresh_backup_list).pack(side="left")
        self.library_backup_btn = ttk.Button(
            buttons, text="Kayıtları yedekle",
            command=lambda: self.start_library_backup("records"))
        self.library_backup_btn.pack(side="left", padx=6)
        ttk.Button(
            buttons, text="Roman içeriklerini yedekle",
            command=lambda: self.start_library_backup("content")).pack(side="left", padx=6)
        self.library_restore_btn = ttk.Button(
            buttons, text="Seçili yedeği geri yükle",
            command=self.restore_selected_library_backup)
        self.library_restore_btn.pack(side="left", padx=6)
        self.refresh_backup_list()

    def refresh_backup_list(self):
        tree = getattr(self, "_backup_tree", None)
        if not tree or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        self._backup_items = {}
        try:
            backups = list_library_backups()
        except Exception as exc:
            messagebox.showerror("Yedek listesi", str(exc))
            return
        for item in backups:
            status = "Manifest OK" if item["valid"] else "Bozuk: " + item["error"]
            size = f"{item['size'] / (1024 * 1024):.2f} MB"
            kind = "Kayıtlar" if item["backup_type"] == "records" else "Roman içerikleri"
            iid = tree.insert("", "end", text=item["name"], values=(kind, item["created_at"], size, status))
            self._backup_items[iid] = item

    def _library_operation_blocked(self):
        if self.download_running or self.translate_running:
            messagebox.showwarning("İşlem devam ediyor",
                "İndirme veya çeviri çalışırken kütüphane yedekleme/geri yükleme yapılmamalı. Önce işlemi tamamlayın veya durdurun.")
            return True
        if (getattr(self, "_library_backup_running", False) or getattr(self, "_library_restore_running", False)
                or getattr(self, "_library_repair_running", False)):
            messagebox.showwarning("Kütüphane işlemi devam ediyor",
                "Yedekleme veya geri yükleme sürerken indirme/çeviri başlatılamaz. İşlemin tamamlanmasını bekleyin.")
            return True
        return False

    def start_library_backup(self, backup_type="records"):
        if self._library_operation_blocked():
            return
        if getattr(self, "_library_backup_running", False):
            return
        self._library_backup_running = True
        self.library_backup_btn.configure(state="disabled")
        self.status_var.set("Kütüphane yedekleniyor…")

        def worker():
            try:
                self.events.put(("library_backup_done", create_library_backup(backup_type)))
            except Exception as exc:
                self.events.put(("library_backup_error", f"Yedek oluşturulamadı: {exc}"))
            finally:
                self._library_backup_running = False

        threading.Thread(target=worker, daemon=True, name="NovelReader-Library-Backup").start()

    def restore_selected_library_backup(self):
        if self._library_operation_blocked():
            return
        tree = getattr(self, "_backup_tree", None)
        selection = tree.selection() if tree and tree.winfo_exists() else ()
        if not selection:
            messagebox.showinfo("Yedek seçilmedi", "Önce listeden geri yüklenecek yedeği seçin.")
            return
        item = self._backup_items.get(selection[0])
        if not item or not item["valid"]:
            messagebox.showerror("Yedek kullanılamıyor", "Seçilen yedeğin manifest bilgisi geçersiz.")
            return
        if getattr(self, "_library_restore_running", False):
            return
        confirm = messagebox.askyesno("Geri yüklemeyi onayla",
            f"Şu yedek kütüphaneye geri yüklenecek:\n\n{item['name']}\n{item['created_at']}\n\n"
            "Mevcut kütüphane önce ayrı bir güvenlik yedeğine alınacak. Devam edilsin mi?")
        if not confirm:
            return
        self._library_restore_running = True
        self.library_restore_btn.configure(state="disabled")
        self.library_backup_btn.configure(state="disabled")
        self.status_var.set("Yedek doğrulanıyor ve kütüphane geri yükleniyor…")

        def worker():
            try:
                self.events.put(("library_restore_done", restore_library_backup(item["path"])))
            except Exception as exc:
                self.events.put(("library_restore_error", f"Geri yükleme başarısız: {exc}"))
            finally:
                self._library_restore_running = False

        threading.Thread(target=worker, daemon=True, name="NovelReader-Library-Restore").start()

    def start_library_audit(self):
        """Run the non-mutating library audit off the Tk main thread."""
        if getattr(self, "_library_audit_running", False):
            return
        self._library_audit_running = True
        self.library_audit_btn.configure(state="disabled")
        self.status_var.set("Kütüphane denetleniyor…")

        def worker():
            try:
                report = audit_library()
                self.events.put(("library_audit_done", report))
            except Exception as exc:
                self.events.put(("library_audit_error", f"Kütüphane denetimi başarısız: {exc}"))
            finally:
                self._library_audit_running = False

        threading.Thread(target=worker, daemon=True).start()

    def _show_library_audit_report(self, report):
        window = tk.Toplevel(self)
        window.title("Kütüphane denetim raporu")
        window.geometry("900x600")
        summary = (
            f"Denetlenen roman: {report['novels_checked']}    "
            f"Bulunan sorun: {report['issue_count']}\n"
            "Denetim salt okunurdur. Yalnızca seçilen sayaçlar ve doğrulanmış indirme işaretleri onarılabilir.\n"
            "Eksik dosya, sahipsiz dosya ve belirsiz kayıtlar otomatik değiştirilmez."
        )
        ttk.Label(window, text=summary, justify="left", wraplength=860).pack(
            anchor="w", padx=10, pady=10)
        columns = ("folder", "detail", "path")
        tree = ttk.Treeview(window, columns=columns, show="tree headings", selectmode="extended")
        tree.heading("#0", text="Sorun")
        tree.heading("folder", text="Roman")
        tree.heading("detail", text="Açıklama")
        tree.heading("path", text="Dosya")
        tree.column("#0", width=205, stretch=False)
        tree.column("folder", width=150, stretch=False)
        tree.column("detail", width=330)
        tree.column("path", width=210)
        tree.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self._audit_issue_items = {}
        for index, issue in enumerate(report["issues"]):
            iid = f"issue_{index}"
            detail = issue.get("detail", "")
            if issue.get("field") in ("downloaded_chapter_count", "translated_chapter_count"):
                detail = f"{issue['field']}: kayıt={issue.get('saved')}, hesaplanan={issue.get('actual')}"
            elif issue.get("code") == "FILE_WITHOUT_DOWNLOADED_FLAG":
                detail = "Dosya mevcut ve dolu; indirilmiş işareti kapalı"
            tree.insert("", "end", iid=iid, text=issue["code"],
                        values=(issue.get("folder", ""), detail, issue.get("path", "")))
            self._audit_issue_items[iid] = issue
        self._audit_issue_tree = tree
        buttons = ttk.Frame(window)
        buttons.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(buttons, text="Seçili güvenli sorunları onar",
                   command=self.start_selected_library_repairs).pack(side="left")
        ttk.Button(buttons, text="Kapat", command=window.destroy).pack(side="right")

    def start_selected_library_repairs(self):
        if self._library_operation_blocked():
            return
        tree = getattr(self, "_audit_issue_tree", None)
        selection = tree.selection() if tree and tree.winfo_exists() else ()
        selected = [self._audit_issue_items[iid] for iid in selection
                    if iid in self._audit_issue_items
                    and self._audit_issue_items[iid].get("code") in
                    ("COUNT_MISMATCH_METADATA", "COUNT_MISMATCH_INDEX", "FILE_WITHOUT_DOWNLOADED_FLAG")]
        if not selected:
            messagebox.showinfo("Onarılabilir sorun seçilmedi",
                "Sayaç uyuşmazlıklarını veya dosyası mevcut olduğu hâlde indirilmiş işareti kapalı olan bölümleri seçin.")
            return
        lines = [
            (f"{item['folder']} — {item['field']}: {item.get('saved')} → {item.get('actual')}"
             if item.get("field") else
             f"{item['folder']} — {item.get('chapter')}: dosya mevcut, indirildi işareti açılacak")
            for item in selected]
        if not messagebox.askyesno("Sayaç onarımını onayla",
                "Yalnızca seçtiğiniz sayaç alanları ve doğrulanmış indirme işaretleri değiştirilecek.\n"
                "Sayaçlar eşitlenecek; işlemden önce küçük bir kayıt güvenlik yedeği alınacak.\n\n"
                + "\n".join(lines) + "\n\nDevam edilsin mi?"):
            return
        if getattr(self, "_library_repair_running", False):
            return
        self._library_repair_running = True
        self.status_var.set("Seçilen sayaç uyuşmazlıkları onarılıyor…")
        def worker():
            try:
                result = repair_selected_count_mismatches(selected)
                self.events.put(("library_repair_done", result))
            except Exception as exc:
                self.events.put(("library_repair_error", f"Onarım başarısız: {exc}"))
            finally:
                self._library_repair_running = False
        threading.Thread(target=worker, daemon=True, name="NovelReader-Library-Repair").start()

    def _build_chapter_tab(self):
        bar = ttk.Frame(self.chapter_tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="Orijinali oku", command=self.read_selected_original).pack(side="left")
        ttk.Button(bar, text="Eksik bölümleri indir", command=self.download_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="Çeviriyi oku", command=self.read_selected_translation).pack(side="left", padx=6)

        # The Treeview must be created with the frame that actually contains it.
        # Using grid(in_=...) with a widget whose parent is another frame can leave it invisible.
        chapter_tree_frame = ttk.Frame(self.chapter_tab)
        chapter_tree_frame.pack(fill="both", expand=True)
        self.chapter_tree = ttk.Treeview(chapter_tree_frame, columns=("state",), show="tree headings")
        self.chapter_tree.heading("#0", text="Bölüm adı")
        self.chapter_tree.heading("state", text="Durum")
        self.chapter_tree.column("#0", width=700, minwidth=260, stretch=True)
        self.chapter_tree.column("state", width=140, anchor="center", stretch=False)
        self.chapter_tree.grid(row=0, column=0, sticky="nsew")
        chapter_y = ttk.Scrollbar(chapter_tree_frame, orient="vertical", command=self.chapter_tree.yview)
        chapter_x = ttk.Scrollbar(chapter_tree_frame, orient="horizontal", command=self.chapter_tree.xview)
        self.chapter_tree.configure(yscrollcommand=chapter_y.set, xscrollcommand=chapter_x.set)
        chapter_y.grid(row=0, column=1, sticky="ns")
        chapter_x.grid(row=1, column=0, sticky="ew")
        chapter_tree_frame.rowconfigure(0, weight=1)
        chapter_tree_frame.columnconfigure(0, weight=1)
        self.chapter_tree.bind("<Double-1>", lambda _e: self.read_selected_chapter())

    def _build_filter_tab(self):
        """Edit literal advertising words/phrases independently for each site."""
        intro = ttk.Label(
            self.filter_tab,
            text=("Siteye özel reklam kelimeleri/cümleleri. Her satıra bir ifade yazın. "
                  "Eşleşme büyük-küçük harf duyarsızdır ve ifade metnin içinde de silinir. "
                  "Kurallar indirme sırasında ve çeviri öncesinde uygulanır."),
            wraplength=900, justify="left")
        intro.pack(anchor="w", fill="x", pady=(0, 10))
        row = ttk.Frame(self.filter_tab)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="Site:").pack(side="left")
        self.filter_site_var = tk.StringVar()
        labels = [f"{site.get('name', site['id'])} [{site['id']}]" for site in self.sites]
        self.filter_site_combo = ttk.Combobox(row, textvariable=self.filter_site_var, values=labels, state="readonly", width=35)
        self.filter_site_combo.pack(side="left", padx=8)
        self.filter_site_by_label = {f"{site.get('name', site['id'])} [{site['id']}]": site for site in self.sites}
        self.filter_site_combo.bind("<<ComboboxSelected>>", lambda _e: self._load_site_word_filters())
        ttk.Button(row, text="Kaydet", command=self._save_site_word_filters).pack(side="left", padx=4)
        ttk.Button(row, text="Listeyi temizle", command=lambda: self.filter_text.delete("1.0", "end")).pack(side="left", padx=4)
        self.filter_text = tk.Text(self.filter_tab, wrap="word", height=20, undo=True)
        self.filter_text.pack(fill="both", expand=True)
        ttk.Label(self.filter_tab, text="Not: Yalnızca eklediğiniz tam ifadeler silinir; regex kullanılmaz. Örn. 'Read more at example.com'.", wraplength=900).pack(anchor="w", pady=(8, 0))
        if labels:
            self.filter_site_combo.current(0)
            self._load_site_word_filters()

    def _load_site_word_filters(self):
        site = self.filter_site_by_label.get(self.filter_site_var.get())
        if not site:
            return
        cleanup = site.get("content_cleanup", {})
        phrases = cleanup.get("remove_phrases", [])
        self.filter_text.delete("1.0", "end")
        self.filter_text.insert("1.0", "\n".join(str(x) for x in phrases))

    def _save_site_word_filters(self):
        site = self.filter_site_by_label.get(self.filter_site_var.get())
        if not site:
            messagebox.showinfo("Site seçilmedi", "Önce bir site seçin.")
            return
        phrases = []
        seen = set()
        for line in self.filter_text.get("1.0", "end").splitlines():
            phrase = line.strip()
            if phrase and phrase.casefold() not in seen:
                phrases.append(phrase)
                seen.add(phrase.casefold())
        try:
            config_path = site.get("config_path")
            if not config_path:
                raise ValueError("Site yapılandırma dosyasının yolu bulunamadı.")
            import json
            from pathlib import Path
            path = Path(config_path)
            config = json.loads(path.read_text(encoding="utf-8"))
            cleanup = config.setdefault("content_cleanup", {})
            cleanup["remove_phrases"] = phrases
            path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            site["content_cleanup"] = cleanup
            self.status_var.set(f"Words Filter kaydedildi: {site.get('name', site['id'])} — {len(phrases)} ifade")
            messagebox.showinfo("Kaydedildi", f"{len(phrases)} ifade kaydedildi. Yeni indirmelerde ve çeviri öncesinde uygulanacak.")
        except Exception as exc:
            messagebox.showerror("Kaydetme hatası", str(exc))

    def _build_reader_tab(self):
        self.reader_title = tk.StringVar(value="Okumak için bir bölüm seçin")
        reader_header = ttk.Frame(self.reader_tab)
        reader_header.pack(fill="x", pady=(0, 8))
        ttk.Label(reader_header, textvariable=self.reader_title, font=("Segoe UI", 12, "bold")).pack(side="left", anchor="w", fill="x", expand=True)
        ttk.Button(reader_header, text="Ayrı Pencerede Oku", command=self._open_reader_window).pack(side="right")
        self.reader_window = None
        self.reader_window_text = None
        self.reader_window_title = None
        self.reader_window_scrollbar = None
        self.reader_window_prev_btn = None
        self.reader_window_next_btn = None
        # Pack the fixed navigation bar BEFORE the expanding text widget. If the
        # text widget is packed first, Tk can place the buttons in a side strip.
        nav = ttk.Frame(self.reader_tab)
        nav.pack(side="bottom", fill="x", pady=(8, 0))
        self.prev_chapter_btn = ttk.Button(nav, text="← Önceki", command=lambda: self.navigate_chapter(-1))
        self.prev_chapter_btn.pack(side="left")
        self.reader_status_var = tk.StringVar(value="Çeviri varsa Türkçe metin gösterilir")
        ttk.Label(nav, textvariable=self.reader_status_var, anchor="center").pack(side="left", fill="x", expand=True, padx=8)
        self.next_chapter_btn = ttk.Button(nav, text="Sonraki →", command=lambda: self.navigate_chapter(1))
        self.next_chapter_btn.pack(side="right")

        reader_area = ttk.Frame(self.reader_tab)
        reader_area.pack(side="top", fill="both", expand=True)
        self._reader_scroll_save_job = None
        self._reader_restore_in_progress = False
        self.reader_text = tk.Text(reader_area, wrap="word", font=("Segoe UI", 11), padx=14, pady=12)
        self.reader_scrollbar = ttk.Scrollbar(reader_area, orient="vertical", command=self.reader_text.yview)
        self.reader_text.configure(yscrollcommand=self._reader_scroll_changed)
        self.reader_scrollbar.pack(side="right", fill="y")
        self.reader_text.pack(side="left", fill="both", expand=True)
        self.reader_text.bind("<Left>", lambda _e: self._reader_key_navigate(-1))
        self.reader_text.bind("<Right>", lambda _e: self._reader_key_navigate(1))
        self.reader_tab.bind_all("<Left>", lambda _e: self._reader_key_navigate(-1), add="+")
        self.reader_tab.bind_all("<Right>", lambda _e: self._reader_key_navigate(1), add="+")

    def _open_reader_window(self):
        """Open one reusable reading window and keep it synchronized with the main reader."""
        if self.reader_window is not None:
            try:
                if self.reader_window.winfo_exists():
                    self._sync_reader_window()
                    self.reader_window.deiconify()
                    self.reader_window.lift()
                    self.reader_window.focus_force()
                    return
            except tk.TclError:
                pass

        window = tk.Toplevel(self)
        self.reader_window = window
        window.title("NovelReader2 — Reader")
        window.geometry("900x700")
        window.protocol("WM_DELETE_WINDOW", self._close_reader_window)

        header = ttk.Frame(window, padding=(10, 8))
        header.pack(fill="x")
        self.reader_window_title = tk.StringVar(value=self.reader_title.get())
        ttk.Label(header, textvariable=self.reader_window_title, font=("Segoe UI", 12, "bold")).pack(anchor="w")

        nav = ttk.Frame(window, padding=(10, 4))
        nav.pack(side="bottom", fill="x")
        self.reader_window_prev_btn = ttk.Button(nav, text="← Önceki", command=lambda: self.navigate_chapter(-1, from_popup=True))
        self.reader_window_prev_btn.pack(side="left")
        self.reader_window_next_btn = ttk.Button(nav, text="Sonraki →", command=lambda: self.navigate_chapter(1, from_popup=True))
        self.reader_window_next_btn.pack(side="right")

        area = ttk.Frame(window, padding=(10, 0, 10, 10))
        area.pack(fill="both", expand=True)
        self.reader_window_text = tk.Text(area, wrap="word", padx=14, pady=12)
        scroll = ttk.Scrollbar(area, orient="vertical", command=self.reader_window_text.yview)
        self.reader_window_scrollbar = scroll
        self.reader_window_text.configure(yscrollcommand=self._reader_window_scroll_changed)
        scroll.pack(side="right", fill="y")
        self.reader_window_text.pack(side="left", fill="both", expand=True)

        self._sync_reader_window()
        self._apply_theme()
        self._apply_reader_font()

    def _reader_scroll_changed(self, first, last):
        try:
            self.reader_scrollbar.set(first, last)
        except tk.TclError:
            pass
        self._sync_reader_scroll(float(first), source="main")

    def _reader_window_scroll_changed(self, first, last):
        if self.reader_window_scrollbar is not None:
            try:
                self.reader_window_scrollbar.set(first, last)
            except tk.TclError:
                pass
        self._sync_reader_scroll(float(first), source="popup")

    def _sync_reader_scroll(self, fraction, source):
        if self._reader_restore_in_progress:
            return
        fraction = max(0.0, min(1.0, fraction))
        other = self.reader_window_text if source == "main" else self.reader_text
        if other is not None:
            try:
                if abs(float(other.yview()[0]) - fraction) > 0.015:
                    other.yview_moveto(fraction)
            except tk.TclError:
                pass
        self._schedule_reading_progress_save()

    def _schedule_reading_progress_save(self):
        if not self.current_reading_folder or self.current_reading_key is None or self._reader_restore_in_progress:
            return
        if self._reader_scroll_save_job is not None:
            try:
                self.after_cancel(self._reader_scroll_save_job)
            except tk.TclError:
                pass
        self._reader_scroll_save_job = self.after(500, self._save_reading_progress_position)

    def _save_reading_progress_position(self):
        pending_job = self._reader_scroll_save_job
        self._reader_scroll_save_job = None
        if pending_job is not None:
            try:
                self.after_cancel(pending_job)
            except tk.TclError:
                pass
        if not self.current_reading_folder or self.current_reading_key is None:
            return
        try:
            fraction = float(self.reader_text.yview()[0])
            if self.reader_window_text is not None and self.reader_window.winfo_exists():
                fraction = float(self.reader_window_text.yview()[0])
            chapter = next((c for c in self.reader_chapters if self._chapter_identity(c) == self.current_reading_key), None)
            if chapter:
                self.library.save_reading_progress(self.current_reading_folder, chapter, scroll_fraction=fraction)
        except (OSError, tk.TclError, TypeError, ValueError, AttributeError) as exc:
            self._write_log(f"[UYARI] Okuma konumu kaydedilemedi: {exc}")

    def _sync_reader_window(self):
        window = self.reader_window
        if window is None:
            return
        try:
            if not window.winfo_exists():
                return
            if self.reader_window_title is not None:
                self.reader_window_title.set(self.reader_title.get())
            if self.reader_window_text is not None:
                self.reader_window_text.delete("1.0", "end")
                self.reader_window_text.insert("1.0", self.reader_text.get("1.0", "end-1c"))
        except tk.TclError:
            pass

    def _close_reader_window(self):
        self._save_reading_progress_position()
        window = self.reader_window
        self.reader_window = None
        self.reader_window_text = None
        self.reader_window_title = None
        self.reader_window_scrollbar = None
        self.reader_window_prev_btn = None
        self.reader_window_next_btn = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _attach_paste_menu(self, widget):
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="Kes", command=lambda: widget.event_generate("<<Cut>>"))
        menu.add_command(label="Kopyala", command=lambda: widget.event_generate("<<Copy>>"))
        menu.add_command(label="Yapıştır", command=lambda: widget.event_generate("<<Paste>>"))
        menu.add_separator()
        menu.add_command(label="Tümünü seç", command=lambda: (widget.select_range(0, "end") if hasattr(widget, "select_range") else widget.event_generate("<<SelectAll>>")))
        def popup(event):
            try:
                widget.focus_set()
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
        widget.bind("<Button-3>", popup)
        widget.bind("<Shift-F10>", lambda event: popup(event))

    @staticmethod
    def _windows_prefers_dark():
        """Read Windows' app theme preference; fall back to light on other OSes."""
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
        except (ImportError, OSError, ValueError, TypeError):
            return False

    def _resolve_dark_mode(self):
        if self.theme_mode == "dark":
            return True
        if self.theme_mode == "light":
            return False
        return self._windows_prefers_dark()

    def _toggle_theme(self):
        # Cycle through automatic Windows matching and explicit overrides.
        self.theme_mode = {"system": "light", "light": "dark", "dark": "system"}[self.theme_mode]
        self.dark_mode = self._resolve_dark_mode()
        self._apply_theme()
        self._save_window_geometry()

    def _check_system_theme(self):
        if self.winfo_exists():
            if self.theme_mode == "system":
                detected = self._resolve_dark_mode()
                if detected != self.dark_mode:
                    self.dark_mode = detected
                    self._apply_theme()
            self.after(2000, self._check_system_theme)

    def _apply_theme(self):
        dark = bool(self.dark_mode)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass
        # NovelReader2 v1.5 palette restored for dark mode.
        # Keep the existing light palette and Windows theme detection.
        if dark:
            bg = "#242629"
            fg = "#eeeeee"
            field = "#33363a"
            button_bg = "#3a3d42"
            tab_bg = "#34373b"
            active_bg = "#50555b"
            select_bg = "#465d78"
            border = "#3a3d42"
            selected_fg = "#ffffff"
        else:
            bg = "#f0f0f0"
            fg = "#202020"
            field = "#ffffff"
            button_bg = "#e6e6e6"
            tab_bg = "#e2e2e2"
            active_bg = "#d6d6d6"
            select_bg = "#c7ddf5"
            border = "#d0d0d0"
            selected_fg = "#111111"
        # User-defined palette overrides the built-in v1.5 light/dark palette.
        custom = getattr(self, "appearance", {})
        bg = custom.get("background", bg)
        field = custom.get("panel", field)
        button_bg = custom.get("button", button_bg)
        fg = custom.get("text", fg)
        select_bg = custom.get("accent", select_bg)
        active_bg = select_bg
        border = button_bg
        selected_fg = fg
        self.configure(background=bg)
        self.style.configure(".", background=bg, foreground=fg)
        self.style.configure("TFrame", background=bg)
        self.style.configure("TLabel", background=bg, foreground=fg)
        self.style.configure("TButton", background=button_bg, foreground=fg, bordercolor=border)
        self.style.map("TButton", background=[("active", active_bg), ("pressed", active_bg)])
        self.style.configure("TEntry", fieldbackground=field, foreground=fg, insertcolor=fg)
        self.style.configure("TCombobox", fieldbackground=field, foreground=fg, background=button_bg, arrowcolor=fg)
        self.style.map("TCombobox", fieldbackground=[("readonly", field)], foreground=[("readonly", fg)])
        self.style.configure("TNotebook", background=bg, borderwidth=0)
        self.style.configure("TNotebook.Tab", background=tab_bg, foreground=fg, padding=(8, 4))
        self.style.map("TNotebook.Tab", background=[("selected", field), ("active", active_bg)])
        self.style.configure("TLabelframe", background=bg, foreground=fg)
        self.style.configure("TLabelframe.Label", background=bg, foreground=fg)
        self.style.configure("Treeview", background=field, fieldbackground=field, foreground=fg, rowheight=24)
        self.style.map("Treeview", background=[("selected", select_bg)], foreground=[("selected", selected_fg)])
        text_bg = field
        for name in ("log", "preview_text", "filter_text", "reader_text", "reader_window_text", "appearance_preview"):
            widget = getattr(self, name, None)
            if widget is not None:
                try:
                    widget.configure(background=text_bg, foreground=fg, insertbackground=fg, selectbackground=select_bg)
                except tk.TclError:
                    pass
        if getattr(self, "theme_btn", None):
            mode_label = {"system": "Windows", "light": "Açık", "dark": "Koyu"}[self.theme_mode]
            self.theme_btn.configure(text=f"Tema: {mode_label}")
        self._apply_reader_font()

    def _write_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def add_novel(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showinfo("Adres gerekli", "İlk bölümün adresini girin. İsterseniz roman ana sayfasını da girebilirsiniz.")
            return
        if not urlparse(url).scheme:
            url = "https://" + url
            self.url_var.set(url)
        try:
            site = identify_site(url, self.sites)
        except ValueError as exc:
            messagebox.showerror("Desteklenmeyen site", str(exc))
            return
        self.add_btn.configure(state="disabled")
        self.status_var.set(f"{site['name']} roman bilgileri alınıyor; bölüm zinciri başlangıç adresinden taranıyor…")
        self._write_log(f"[TARAMA] {url}")
        def worker():
            try:
                scraper = SiteScraper(site)
                metadata, chapters = scraper.fetch_novel(url)
                folder = self.library.add_or_update_novel(metadata, chapters)
                self.events.put(("novel_added", {"site": site, "metadata": metadata, "chapters": chapters, "folder": folder.name}))
            except Exception as exc:
                self.events.put(("error", f"Roman eklenemedi: {exc}"))
        threading.Thread(target=worker, daemon=True).start()

    def refresh_novels(self):
        selected_novel = self.novel_tree.selection()[0] if self.novel_tree.selection() else self.active_folder
        selected_download = (self.download_tree.selection()[0] if self.download_tree.selection()
                             else self.download_selected_folder)
        # Read the compact index only. Loading every novel's chapters.json here caused
        # O(total chapters) disk I/O and rewrote metadata/index files on each refresh.
        # Legacy records are normalized lazily when the user opens that novel.
        self._novel_entries = self.library.list_novels()
        self._novel_search_index = build_novel_search_index(self._novel_entries)
        selected = selected_novel or selected_download
        if selected:
            selected_index = next((i for i, item in enumerate(self._novel_entries)
                                   if item.get("folder") == selected), None)
            if selected_index is not None:
                self.library_page = selected_index // LIBRARY_PAGE_SIZE
        self._render_library_page()
        if selected_novel and self.novel_tree.exists(selected_novel):
            self.novel_tree.selection_set(selected_novel)
            self.novel_tree.focus(selected_novel)
        if selected_download and self.download_tree.exists(selected_download):
            self.download_tree.selection_set(selected_download)
            self.download_tree.focus(selected_download)
        self.status_var.set(f"Kütüphane: {len(self._novel_entries)} roman")

    def _render_library_page(self):
        """Render only the current slice in both library lists."""
        self.library_page, start, end, page_count = page_bounds(
            len(self._novel_entries), self.library_page, LIBRARY_PAGE_SIZE
        )
        for tree in (self.novel_tree, self.download_tree):
            for item in tree.get_children():
                tree.delete(item)

        status_labels = {
            "completed": "Tamamlandı", "ongoing": "Devam ediyor",
            "hiatus": "Ara verdi", "dropped": "Bırakıldı", "unknown": "Bilinmiyor",
        }
        for novel in self._novel_entries[start:end]:
            folder = novel.get("folder")
            if not folder:
                continue
            title = novel.get("title") or "İsimsiz roman"
            site_name = novel.get("site_name") or novel.get("site_id", "")
            total = novel.get("site_chapter_count", 0)
            downloaded = novel.get("downloaded_chapter_count", 0)
            translated = novel.get("translated_chapter_count", 0)
            publication_status = status_labels.get(novel.get("publication_status", "unknown"), "Bilinmiyor")
            self.novel_tree.insert("", "end", iid=folder, text=title,
                values=(total, downloaded, translated, novel.get("author", ""), publication_status, site_name))
            self.download_tree.insert("", "end", iid=folder, text=title,
                values=(total, downloaded, publication_status, site_name))

        label = f"Sayfa {self.library_page + 1} / {page_count}  ·  {len(self._novel_entries)} roman"
        self.novel_page_label.configure(text=label)
        self.download_page_label.configure(text=label)
        for button in (self.novel_prev_button, self.download_prev_button):
            button.configure(state=("normal" if self.library_page > 0 else "disabled"))
        for button in (self.novel_next_button, self.download_next_button):
            button.configure(state=("normal" if self.library_page + 1 < page_count else "disabled"))

    def change_library_page(self, delta):
        """Move both library lists to the adjacent page."""
        next_page = self.library_page + int(delta)
        page, _start, _end, _count = page_bounds(
            len(self._novel_entries), next_page, LIBRARY_PAGE_SIZE
        )
        if page == self.library_page:
            return
        self.library_page = page
        self._render_library_page()

    def _refresh_novel_row(self, folder):
        """Refresh one visible row from the compact index after lazy chapter migration."""
        novel = next((item for item in self.library.list_novels()
                      if item.get("folder") == folder), None)
        if not novel:
            return
        total = novel.get("site_chapter_count", 0)
        downloaded = novel.get("downloaded_chapter_count", 0)
        translated = novel.get("translated_chapter_count", 0)
        status_labels = {"completed": "Tamamlandı", "ongoing": "Devam ediyor",
                         "hiatus": "Ara verdi", "dropped": "Bırakıldı",
                         "unknown": "Bilinmiyor"}
        status = status_labels.get(novel.get("publication_status", "unknown"), "Bilinmiyor")
        site = novel.get("site_name") or novel.get("site_id", "")
        if self.novel_tree.exists(folder):
            self.novel_tree.item(folder, values=(total, downloaded, translated,
                novel.get("author", ""), status, site))
        if self.download_tree.exists(folder):
            self.download_tree.item(folder, values=(total, downloaded, status, site))
        self._novel_search_index[folder] = " ".join(str(novel.get(key) or "") for key in
            ("title", "author", "site_name", "site_id", "folder")).casefold()
        for index, item in enumerate(self._novel_entries):
            if item.get("folder") == folder:
                self._novel_entries[index] = novel
                break

    def find_novel(self):
        """Find the next match across the full library, not only the visible page."""
        query = self.novel_search_var.get().strip().casefold()
        if not query:
            return
        current = self.novel_tree.selection()
        if current:
            current_folder = current[0]
        elif query == self._last_search_query:
            current_folder = self._last_search_folder
        else:
            current_folder = None
        match = find_next_novel_match(
            self._novel_entries, self._novel_search_index, query, current_folder
        )
        if match is None:
            messagebox.showinfo("Roman bulunamadı", f"'{self.novel_search_var.get()}' için eşleşme bulunamadı.")
            return
        match_index = next(
            index for index, item in enumerate(self._novel_entries)
            if item.get("folder") == match
        )
        self.library_page = match_index // LIBRARY_PAGE_SIZE
        self._render_library_page()
        self.novel_tree.selection_set(match)
        self.novel_tree.focus(match)
        self.novel_tree.see(match)
        self._last_search_folder = match
        self._last_search_query = query

    def _selected_folder(self):
        if self.tabs.select() == str(self.download_tab):
            selection = self.download_tree.selection()
            return selection[0] if selection else self.download_selected_folder
        selection = self.novel_tree.selection()
        return selection[0] if selection else self.active_folder

    def _select_download_novel(self):
        selection = self.download_tree.selection()
        if not selection:
            return
        folder = selection[0]
        self.download_selected_folder = folder
        metadata = self.library.get_metadata(folder)
        self.status_var.set(f"İndirme için seçildi: {metadata.get('title') or folder}")

    def _select_novel(self):
        selection = self.novel_tree.selection()
        folder = selection[0] if selection else self.active_folder
        if not folder:
            return
        self.active_folder = folder
        metadata = self.library.get_metadata(folder)
        self.active_site = next((s for s in self.sites if s["id"] == metadata.get("site_id")), None)
        self.active_chapters = self.library.get_chapters(folder)
        self._refresh_novel_row(folder)
        self._populate_chapters()
        self._restore_current_chapter_selection()
        self._update_novel_preview(metadata, folder)
        self._update_reader_navigation()

    def _update_novel_preview(self, metadata, folder):
        self._load_cover_preview(metadata.get("cover_url") or "", folder)
        title = metadata.get("title") or folder
        self.preview_title.set(title)
        genres = metadata.get("genres") or []
        if isinstance(genres, str):
            genres = [genres]
        total = metadata.get("site_chapter_count", "Bilinmiyor")
        self.manual_total_var.set(str(total if total is not None else ""))
        self.publication_completed_var.set(metadata.get("publication_status") == "completed")
        downloaded = sum(1 for ch in self.active_chapters if ch.get("downloaded"))
        translated = sum(1 for ch in self.active_chapters if ch.get("translated"))
        description = metadata.get("description") or "Özet bilgisi bulunamadı."
        status_labels = {"completed": "Tamamlandı", "ongoing": "Devam ediyor", "hiatus": "Ara verdi", "dropped": "Bırakıldı", "unknown": "Bilinmiyor"}
        publication_status = status_labels.get(metadata.get("publication_status", "unknown"), "Bilinmiyor")
        lines = [
            f"Site: {metadata.get('site_name') or metadata.get('site_id', 'Bilinmiyor')}",
            f"Yazar: {metadata.get('author') or 'Bilinmiyor'}",
            f"Türler: {', '.join(str(g) for g in genres) if genres else 'Bilinmiyor'}",
            f"Sitedeki bölüm sayısı: {total}",
            f"Yayın durumu: {publication_status}",
            f"Durum metni: {metadata.get('publication_status_text') or 'Sayfada bulunamadı'}",
            (f"Başlangıç bölüm adresi: Hazır" if any(site.get("id") == metadata.get("site_id") and site.get("chapter_discovery", {}).get("strategy") == "next_chain" for site in self.sites)
             else f"Bulunan bölüm bağlantısı: {len([c for c in self.active_chapters if not c.get('is_info_page')])}"),
            f"İndirilen bölüm: {downloaded}",
            f"Türkçeye çevrilen bölüm: {translated}",
            f"Kapak adresi: {metadata.get('cover_url') or 'Bulunamadı'}",
            f"Roman adresi: {metadata.get('source_url') or 'Bilinmiyor'}",
            "",
            "KONU ÖZETİ",
            description,
        ]
        preview_content = "\n".join(lines)
        info_chapter = next((ch for ch in self.active_chapters if ch.get("is_info_page") or ch.get("chapter_number") == 0), None)
        if info_chapter and info_chapter.get("translated") and info_chapter.get("translated_file"):
            translated_path = self.library.novel_dir(metadata) / info_chapter["translated_file"]
            try:
                translated_info = translated_path.read_text(encoding="utf-8").strip()
                if translated_info:
                    preview_content = translated_info
            except OSError:
                pass

        # Keep the original source URL visible and clickable even when the preview
        # body is replaced with the translated Chapter 0 text.
        source_url = str(metadata.get("source_url") or "").strip()
        if source_url.startswith(("http://", "https://")):
            source_line = f"Kaynak sayfa: {source_url}\n\n"
            preview_content = source_line + preview_content
        else:
            source_url = ""

        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", preview_content)
        self.preview_text.tag_configure("source_link", foreground="#1683d8", underline=True)
        self.preview_text.tag_bind("source_link", "<Enter>", lambda _e: self.preview_text.configure(cursor="hand2"))
        self.preview_text.tag_bind("source_link", "<Leave>", lambda _e: self.preview_text.configure(cursor=""))
        self.preview_text.tag_bind("source_link", "<Button-1>", lambda _e, url=source_url: self._open_source_url(url))
        if source_url:
            start = len("Kaynak sayfa: ")
            end = start + len(source_url)
            self.preview_text.tag_add("source_link", f"1.0 + {start} chars", f"1.0 + {end} chars")
        self.preview_text.configure(state="normal")
        display_lines = self.preview_text.count("1.0", "end-1c", "displaylines")
        self.preview_text.configure(height=max(8, min(80, (display_lines or (18,))[0] + 1)))
        self.preview_text.configure(state="disabled")
        self.preview_canvas.configure(scrollregion=self.preview_canvas.bbox("all"))
        self.preview_canvas.yview_moveto(0)

    def _scroll_novel_preview(self, event):
        if getattr(event, "delta", 0):
            self.preview_canvas.yview_scroll(int(-event.delta / 120), "units")
        elif getattr(event, "num", None) == 4:
            self.preview_canvas.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            self.preview_canvas.yview_scroll(3, "units")
        return "break"

    @staticmethod
    def _open_source_url(url):
        if url and url.startswith(("http://", "https://")):
            webbrowser.open(url)

    def save_manual_total(self):
        folder = self.active_folder
        raw = self.manual_total_var.get().strip()
        if not folder:
            messagebox.showinfo("Roman seçilmedi", "Önce Novel List içinden bir roman seçin.")
            return
        if not raw.isdigit():
            messagebox.showerror("Geçersiz sayı", "Toplam bölüm sayısı 0 veya pozitif bir tam sayı olmalı.")
            return
        try:
            self.library.update_site_chapter_count(folder, int(raw))
            self.library.update_manual_publication_status(
                folder, "completed" if self.publication_completed_var.get() else "ongoing"
            )
            self.refresh_novels()
            if self.novel_tree.exists(folder):
                self.novel_tree.selection_set(folder)
            self._select_novel()
            status_text = "bitti" if self.publication_completed_var.get() else "devam ediyor"
            self.status_var.set(f"Toplam bölüm sayısı ve yayın durumu kaydedildi: {raw} bölüm — {status_text}")
        except Exception as exc:
            messagebox.showerror("Kaydetme hatası", str(exc))

    def _load_cover_preview(self, cover_url, folder):
        """Load a novel cover only when online; failures leave the preview text-only."""
        self.cover_request_token += 1
        token = self.cover_request_token
        self.cover_photo = None
        self.cover_label.configure(image="", text="")
        cover_url = str(cover_url or "").strip()
        if not cover_url.startswith(("http://", "https://")):
            return
        cached = self.cover_bytes_cache.get(cover_url)
        if cached:
            self.events.put(("cover_loaded", {"token": token, "folder": folder, "url": cover_url, "content": cached}))
            return

        def worker():
            try:
                response = requests.get(cover_url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").lower()
                if "image" not in content_type and not response.content.startswith((b"\x89PNG", b"\xff\xd8", b"GIF8", b"RIFF")):
                    raise ValueError("Kapak adresi resim döndürmedi")
                if len(response.content) > 12 * 1024 * 1024:
                    raise ValueError("Kapak resmi çok büyük")
                self.events.put(("cover_loaded", {"token": token, "folder": folder, "url": cover_url, "content": response.content}))
            except Exception:
                # Offline, blocked or missing cover: no placeholder or broken-image icon.
                self.events.put(("cover_failed", {"token": token, "folder": folder, "url": cover_url}))
        threading.Thread(target=worker, daemon=True, name="NovelReader-Cover").start()

    def _show_cover_preview(self, payload):
        if payload.get("token") != self.cover_request_token or payload.get("folder") != self.active_folder:
            return
        try:
            content = payload["content"]
            image = Image.open(io.BytesIO(content)).convert("RGB")
            image.thumbnail((220, 280), Image.Resampling.LANCZOS)
            self.cover_photo = ImageTk.PhotoImage(image)
            self.cover_bytes_cache[payload["url"]] = content
            self.cover_label.configure(image=self.cover_photo, text="")
        except Exception:
            self.cover_photo = None
            self.cover_label.configure(image="", text="")

    def delete_selected_novel(self):
        selection = self.novel_tree.selection()
        if not selection:
            messagebox.showinfo("Roman seçilmedi", "Silmek için önce Novel List sekmesinden bir roman seçin.")
            return
        folder = selection[0]
        metadata = self.library.get_metadata(folder)
        title = metadata.get("title") or folder
        answer = messagebox.askyesno(
            "Romanı ve dosyalarını sil?",
            f"'{title}' romanını ve indirilen tüm bölüm dosyalarını bilgisayardan silmek istediğinize emin misiniz?\n\nBu işlem geri alınamaz.",
            icon="warning"
        )
        if not answer:
            return
        try:
            self.library.delete_novel(folder)
        except Exception as exc:
            messagebox.showerror("Silinemedi", f"Roman silinemedi: {exc}")
            return
        if self.download_selected_folder == folder:
            self.download_selected_folder = None
        if self.active_folder == folder:
            self.active_folder = None
            self.active_site = None
            self.active_chapters = []
            for item in self.chapter_tree.get_children():
                self.chapter_tree.delete(item)
        if self.reader_folder == folder:
            self.reader_folder = None
            self.reader_site = None
            self.reader_chapters = []
            self.current_reading_key = None
            self.current_reading_folder = None
            self.reader_title.set("Okumak için bir bölüm seçin")
            self.reader_text.delete("1.0", "end")
            self._sync_reader_window()
            self._update_reader_navigation()
        self.refresh_novels()
        self.preview_title.set("Soldan bir roman seçin")
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.configure(state="disabled")
        self._write_log(f"[SİLİNDİ] {title} ve yerel bölüm dosyaları silindi.")
        self.status_var.set(f"Silindi: {title}")

    def show_selected_chapters(self):
        folder = self._selected_folder()
        if not folder:
            messagebox.showinfo("Roman seçilmedi", "Önce listeden bir roman seçin.")
            return
        self.active_folder = folder
        self._select_novel()
        # Always reload from disk so the chapter list cannot remain stale after
        # a download/refresh or when switching between novels.
        self.active_chapters = self.library.get_chapters(folder)
        self._refresh_novel_row(folder)
        self._populate_chapters()
        self.tabs.select(self.chapter_tab)

    def open_novel_for_reading(self, _event=None):
        """Open Chapter 0 on first read, otherwise resume the last opened chapter."""
        selection = self.novel_tree.selection()
        if not selection:
            return
        folder = selection[0]
        self.active_folder = folder
        self._select_novel()
        self.active_chapters = self.library.get_chapters(folder)
        self._refresh_novel_row(folder)
        self._populate_chapters()
        if not self.active_chapters:
            messagebox.showinfo("Bölüm bulunamadı", "Bu roman için bölüm kaydı bulunamadı. Roman bilgilerini yenilemeyi deneyin.")
            self.tabs.select(self.chapter_tab)
            return

        metadata = self.library.get_metadata(folder)
        last_id = metadata.get("last_read_chapter_id")
        last_url = metadata.get("last_read_source_url")
        chapter = next((c for c in self.active_chapters if last_id and c.get("chapter_id") == last_id), None)
        if chapter is None and last_url:
            chapter = next((c for c in self.active_chapters if c.get("source_url") == last_url), None)
        if chapter is None:
            chapter = next((c for c in self.active_chapters if c.get("is_info_page") or c.get("chapter_number") == 0), self.active_chapters[0])
        try:
            index = self.active_chapters.index(chapter)
            self.chapter_tree.selection_set(str(index))
            self.chapter_tree.focus(str(index))
            self.chapter_tree.see(str(index))
        except (ValueError, tk.TclError):
            pass
        self.read_chapter(chapter, remember=True)

    def _populate_chapters(self):
        for item in self.chapter_tree.get_children():
            self.chapter_tree.delete(item)
        if not self.active_chapters:
            self.chapter_tree.insert("", "end", iid="__empty__", text="Bölüm kaydı bulunamadı — roman bilgilerini yenileyin", values=("Boş", ""))
            return
        novel_title = self.library.get_metadata(self.active_folder).get("title", "") if self.active_folder else ""
        for index, chapter in enumerate(self.active_chapters):
            if not isinstance(chapter, dict):
                continue
            if chapter.get("translation_status") == "fallback_original":
                state = "Orijinal yedek"
            elif chapter.get("translation_status") == "failed":
                state = "Çeviri eksik"
            else:
                state = ("Çevrildi" if chapter.get("translated") else ("İndirildi" if chapter.get("downloaded") else "Bekliyor"))
            title = self._chapter_display_name(chapter, index, novel_title)
            self.chapter_tree.insert("", "end", iid=str(index), text=title, values=(state,))

    def _chapter_display_name(self, chapter, index=None, novel_title="", site=None):
        """Build a display-only chapter title; never alter chapter identity or file paths."""
        source_url = str(chapter.get("source_url") or "")
        site = site if site is not None else self.active_site
        if site and site.get("id") == "freewebnovel":
            match = re.search(r"/chapter-(\d+)(?:-[^/]+)?(?:\.html)?/?$", urlparse(source_url).path, flags=re.I)
            if match:
                return f"Chapter {match.group(1)}"
        title = chapter.get("resolved_title") or chapter.get("title") or ""
        title = SiteScraper._clean_chapter_title(str(title), novel_title)
        if title:
            return title

        source_url = str(chapter.get("source_url") or "")
        match = re.search(r"/chapter-(\d+)(?:\.html)?/?$", source_url, flags=re.I)
        number = match.group(1) if match else chapter.get("chapter_number")
        if number is None:
            number = index if index is not None else ""
        return f"Bölüm {number}" if number != "" else "Bölüm"

    def _selected_chapter(self):
        selection = self.chapter_tree.selection()
        if not selection:
            return None
        try:
            return self.active_chapters[int(selection[0])]
        except (ValueError, IndexError):
            return None

    def read_selected_original(self):
        chapter = self._selected_chapter()
        if not chapter or not self.active_folder:
            messagebox.showinfo("Bölüm seçilmedi", "Önce Chapters sekmesinden bir bölüm seçin.")
            return
        if not chapter.get("downloaded") and not chapter.get("is_info_page"):
            messagebox.showinfo("Orijinal yok", "Bu bölüm henüz indirilmedi.")
            return
        self.read_chapter(chapter, remember=True, force_original=True)

    def read_selected_chapter(self):
        chapter = self._selected_chapter()
        if not chapter or not self.active_folder:
            messagebox.showinfo("Bölüm seçilmedi", "Önce bir bölüm seçin.")
            return
        self.read_chapter(chapter, remember=True)

    def read_chapter(self, chapter, remember=True, force_translation=False, force_original=False,
                     select_main_reader=True, folder=None):
        folder = folder or self.active_folder
        if not folder:
            return
        if self.current_reading_key is not None:
            self._save_reading_progress_position()
        self.reader_folder = folder
        self.reader_chapters = self.library.get_chapters(folder)
        metadata = self.library.get_metadata(folder)
        self.reader_site = next((site for site in self.sites
                                 if site.get("id") == metadata.get("site_id")), None)
        chapter_key = self._chapter_identity(chapter)
        chapter = next((item for item in self.reader_chapters
                        if self._chapter_identity(item) == chapter_key), chapter)
        title = self._chapter_display_name(chapter, site=self.reader_site)
        translated = bool(chapter.get("translated") and chapter.get("translated_file"))
        if force_translation and not translated:
            messagebox.showinfo("Çeviri yok", "Bu bölüm henüz Türkçeye çevrilmedi.")
            return
        # Prefer Turkish by default; the explicit original button bypasses translation.
        if translated and not force_original:
            content = self.library.read_translation(folder, chapter)
            display_title = title + " — Türkçe"
            self.reader_status_var.set("Türkçe çeviri gösteriliyor")
        else:
            content = self.library.read_chapter(folder, chapter)
            display_title = title + (" — Orijinal" if force_original and translated else " — Kaynak metin (çeviri yok)")
            self.reader_status_var.set("Orijinal kaynak metin gösteriliyor" if force_original else "Bu bölümün Türkçe çevirisi henüz yok; kaynak metin gösteriliyor")
        metadata_before = self.library.get_metadata(folder)
        same_last_chapter = (metadata_before.get("last_read_chapter_id") == chapter.get("chapter_id") or
                             metadata_before.get("last_read_source_url") == chapter.get("source_url"))
        saved_scroll = float(metadata_before.get("last_read_scroll", 0.0) or 0.0) if same_last_chapter else 0.0
        self.reader_title.set(display_title)
        self.current_reading_key = self._chapter_identity(chapter)
        self.current_reading_folder = folder
        self._reader_restore_in_progress = True
        self.reader_text.delete("1.0", "end")
        self.reader_text.insert("1.0", content)
        self._sync_reader_window()
        def restore_position():
            try:
                fraction = max(0.0, min(1.0, saved_scroll))
                self.reader_text.yview_moveto(fraction)
                if self.reader_window_text is not None and self.reader_window.winfo_exists():
                    self.reader_window_text.yview_moveto(fraction)
            except (tk.TclError, AttributeError):
                pass
            finally:
                self._reader_restore_in_progress = False
        self.after_idle(restore_position)
        if remember:
            try:
                self.library.save_reading_progress(folder, chapter)
            except Exception as exc:
                self._write_log(f"[UYARI] Okuma konumu kaydedilemedi: {exc}")
        if select_main_reader:
            self.tabs.select(self.reader_tab)
            self.reader_text.focus_set()
        self._update_reader_navigation()

    @staticmethod
    def _chapter_identity(chapter):
        """Return a stable key that survives chapter-list rebuilding and reordering."""
        if not isinstance(chapter, dict):
            return None
        for field in ("source_url", "url", "chapter_url"):
            value = str(chapter.get(field) or "").strip()
            if value:
                return ("url", value.rstrip("/"))
        chapter_id = str(chapter.get("chapter_id") or "").strip()
        if chapter_id:
            return ("id", chapter_id)
        number = chapter.get("chapter_number")
        if number is not None and str(number).strip():
            return ("number", str(number).strip())
        title = chapter.get("resolved_title") or chapter.get("title")
        return ("title", str(title).strip().casefold()) if title else None

    def _restore_current_chapter_selection(self):
        if self.current_reading_folder != self.active_folder or self.current_reading_key is None:
            return
        match = next(
            (i for i, chapter in enumerate(self.active_chapters)
             if self._chapter_identity(chapter) == self.current_reading_key),
            None,
        )
        if match is None:
            return
        try:
            item_id = str(match)
            self.chapter_tree.selection_set(item_id)
            self.chapter_tree.focus(item_id)
            self.chapter_tree.see(item_id)
        except tk.TclError:
            pass

    def _current_chapter_index(self):
        if self.current_reading_key is None or self.current_reading_folder != self.reader_folder:
            return -1
        for i, chapter in enumerate(self.reader_chapters):
            if self._chapter_identity(chapter) == self.current_reading_key:
                return i
        # The open chapter is no longer in its own refreshed list. Never jump to row 0.
        return -1

    def _update_reader_navigation(self):
        index = self._current_chapter_index()
        if index < 0:
            prev_state = next_state = "disabled"
        else:
            readable = [i for i, c in enumerate(self.reader_chapters) if c.get("downloaded") or c.get("translated") or c.get("is_info_page")]
            prev_state = "normal" if any(i < index for i in readable) else "disabled"
            next_state = "normal" if any(i > index for i in readable) else "disabled"
        self.prev_chapter_btn.configure(state=prev_state)
        self.next_chapter_btn.configure(state=next_state)
        if self.reader_window_prev_btn is not None:
            try:
                self.reader_window_prev_btn.configure(state=prev_state)
                self.reader_window_next_btn.configure(state=next_state)
            except tk.TclError:
                pass

    def _reader_key_navigate(self, delta):
        if self.tabs.select() != str(self.reader_tab):
            return None
        self.navigate_chapter(delta)
        return "break"

    def navigate_chapter(self, delta, from_popup=False):
        if not self.reader_chapters or not self.reader_folder:
            return
        current = self._current_chapter_index()
        if current < 0:
            return
        candidates = [i for i, c in enumerate(self.reader_chapters)
                      if c.get("downloaded") or c.get("translated") or c.get("is_info_page")]
        target = next((i for i in (candidates if delta > 0 else reversed(candidates))
                       if (i > current if delta > 0 else i < current)), None)
        if target is None:
            return
        chapter = self.reader_chapters[target]
        # The Chapters tree belongs to the currently selected novel, not necessarily
        # the novel being read. Synchronize it only when both contexts are the same.
        if self.active_folder == self.reader_folder:
            self.chapter_tree.selection_set(str(target))
            self.chapter_tree.focus(str(target))
            self.chapter_tree.see(str(target))
        self.read_chapter(chapter, remember=True, select_main_reader=not from_popup,
                          folder=self.reader_folder)

    @staticmethod
    def _parse_limit(value, label):
        try:
            limit = int(value.strip())
        except (AttributeError, ValueError):
            raise ValueError(f"{label} için 0 veya pozitif bir tam sayı girin.")
        if limit < 0:
            raise ValueError(f"{label} negatif olamaz. 0 tüm uygun bölümler demektir.")
        return limit

    def download_selected(self):
        selection = self.download_tree.selection()
        folder = selection[0] if selection else self.download_selected_folder
        if not folder:
            messagebox.showinfo("Roman seçilmedi", "Downloads sekmesindeki listeden indirilecek romanı seçin.")
            return
        if self.download_running:
            messagebox.showinfo("İndirme sürüyor", "Bir indirme görevi zaten çalışıyor. Önce onu bitirin veya durdurun.")
            return
        if self._library_operation_blocked():
            return
        try:
            limit = self._parse_limit(self.download_limit_var.get(), "İndirme miktarı")
        except ValueError as exc:
            messagebox.showerror("Geçersiz bölüm sayısı", str(exc)); return
        metadata = self.library.get_metadata(folder)
        site = next((s for s in self.sites if s["id"] == metadata.get("site_id")), None)
        if not site:
            messagebox.showerror("Site bulunamadı", "Bu roman için etkin site yapılandırması yok."); return
        chapters = self.library.get_chapters(folder)
        pending = [x for x in chapters if not x.get("is_info_page") and not x.get("downloaded")]
        # The downloader follows each chapter's Next link at runtime. Do not cap
        # the batch to homepage-discovered links: the list may be incomplete.
        if not pending and not any(x.get("downloaded") and x.get("source_url") and not x.get("is_info_page") for x in chapters):
            messagebox.showinfo("Başlangıç adresi eksik", "Önce ilk bölüm adresini girip roman bilgilerini yenileyin."); return
        self.download_selected_folder = folder
        self.download_folder = folder
        self.download_stop_event.clear()
        self.download_running = True
        self.download_btn.configure(state="disabled")
        self.download_stop_btn.configure(state="normal")
        self.tabs.select(self.download_tab)
        limit_label = "tümü" if limit == 0 else str(limit)
        self._write_log(f"[İNDİRME BAŞLADI] {metadata.get('title')} — sıralı Next zinciriyle indirme (limit: {limit_label}; ana sayfadaki bölüm sayısı: {metadata.get('site_chapter_count', 'Bilinmiyor')})")
        def progress(index, total, title, state):
            self.events.put(("download_progress", {"index": index, "total": total, "title": title, "state": state, "folder": folder}))
        def worker():
            try:
                errors = download_chapters(site, folder, chapters, progress, self.download_stop_event, limit=limit)
                self.events.put(("download_done", {"errors": errors, "folder": folder, "stopped": self.download_stop_event.is_set()}))
            except Exception as exc:
                self.events.put(("download_done", {"errors": [str(exc)], "folder": folder, "stopped": self.download_stop_event.is_set()}))
        threading.Thread(target=worker, daemon=True, name="NovelReader-Download").start()

    def open_webnovel_login(self):
        """Open a dedicated Chrome profile for WebNovel sign-in and cookie capture."""
        if self.webnovel_login_running:
            return
        self.webnovel_login_complete_event.clear()
        self.webnovel_login_running = True
        self.webnovel_login_btn.configure(state="disabled")
        self.webnovel_save_login_btn.configure(state="disabled")
        self.status_var.set("WebNovel giriş penceresi açılıyor…")

        def worker():
            try:
                from core.webnovel_auth import run_login_browser
                run_login_browser(
                    self.webnovel_login_complete_event,
                    lambda info: self.events.put(("webnovel_login_ready", info)),
                )
                self.events.put(("webnovel_login_done", {"ok": True}))
            except Exception as exc:
                self.events.put(("webnovel_login_done", {"ok": False, "error": str(exc)}))

        threading.Thread(target=worker, daemon=True, name="NovelReader-WebNovel-Login").start()

    def _selected_novel_for_translation(self):
        selection = self.novel_tree.selection()
        return selection[0] if selection else self.active_folder

    def translate_selected(self):
        folder = self._selected_novel_for_translation()
        if not folder:
            messagebox.showinfo("Roman seçilmedi", "Çeviri için Novel List içinden bir roman seçin."); return
        if self.translate_running:
            messagebox.showinfo("Çeviri sürüyor", "Bir çeviri görevi zaten çalışıyor. Önce onu bitirin veya durdurun."); return
        if self._library_operation_blocked():
            return
        try:
            limit = self._parse_limit(self.translate_limit_var.get(), "Çeviri miktarı")
        except ValueError as exc:
            messagebox.showerror("Geçersiz bölüm sayısı", str(exc)); return
        chapters = self.library.get_chapters(folder)
        # Normal mode resumes after the latest translated/attempted chapter. This
        # also keeps older unmarked gaps behind the cursor out of the normal queue.
        attempted_states = {"failed", "fallback_original"}
        resume_index = max((i for i, item in enumerate(chapters)
                            if item.get("translated") or item.get("translation_status") in attempted_states),
                           default=-1)
        pending = [x for i, x in enumerate(chapters) if i > resume_index and x.get("downloaded")
                   and not x.get("translated") and x.get("translation_status") not in attempted_states]
        batch = pending if limit == 0 else pending[:limit]
        if not batch:
            messagebox.showinfo("Çeviri yok", "Çevrilecek indirilmiş bölüm bulunamadı."); return
        self.translate_stop_event.clear()
        self.translate_running = True
        self.translate_btn.configure(state="disabled")
        self.translate_missing_btn.configure(state="disabled")
        self.translate_stop_btn.configure(state="normal")
        metadata = self.library.get_metadata(folder)
        fallback_original = self.fallback_original_var.get()
        limit_label = "tümü" if limit == 0 else str(limit)
        self._write_log(f"[ÇEVİRİ BAŞLADI] {metadata.get('title')} — bu turda {len(batch)} / {len(pending)} bölüm (limit: {limit_label})")
        def progress(index, total, title, state):
            self.events.put(("translate_progress", {"index": index, "total": total, "title": title, "state": state, "folder": folder}))
        def worker():
            try:
                errors = []
                if limit != 0:
                    errors = translate_chapters(folder, batch, progress, self.translate_stop_event,
                                                fallback_original=fallback_original)
                else:
                    # Unlimited mode follows the queue while a download of this same novel is still active.
                    attempted = set()
                    completed = 0
                    worker_library = Library()
                    while not self.translate_stop_event.is_set():
                        current = worker_library.get_chapters(folder)
                        attempted_states = {"failed", "fallback_original"}
                        resume_index = max((i for i, item in enumerate(current)
                                            if item.get("translated") or item.get("translation_status") in attempted_states),
                                           default=-1)
                        remaining = [x for i, x in enumerate(current) if i > resume_index and x.get("downloaded")
                                     and not x.get("translated") and x.get("translation_status") not in attempted_states
                                     and x.get("source_url") not in attempted]
                        if not remaining:
                            if self.download_running and self.download_folder == folder and not self.translate_stop_event.is_set():
                                time.sleep(0.5)
                                continue
                            break
                        chapter = remaining[0]
                        attempted.add(chapter.get("source_url"))
                        def one_progress(_index, _total, title, state):
                            progress(completed + 1, completed + len(remaining), title, state)
                        chapter_errors = translate_chapters(folder, [chapter], one_progress, self.translate_stop_event,
                                                            fallback_original=fallback_original)
                        errors.extend(chapter_errors)
                        completed += 1
                self.events.put(("translate_done", {"errors": errors, "folder": folder, "stopped": self.translate_stop_event.is_set()}))
            except Exception as exc:
                self.events.put(("translate_done", {"errors": [str(exc)], "folder": folder, "stopped": self.translate_stop_event.is_set()}))
        threading.Thread(target=worker, daemon=True, name="NovelReader-Translate").start()

    def translate_missing(self):
        if self._library_operation_blocked():
            return
        """Retry only older chapters marked failed or served as original fallback."""
        folder = self._selected_novel_for_translation()
        if not folder:
            messagebox.showinfo("Roman seçilmedi", "Eksik bölümleri çevirmek için Novel List içinden roman seçin.")
            return
        if self.translate_running:
            messagebox.showinfo("Çeviri sürüyor", "Önce çalışan çeviri görevini bitirin veya durdurun.")
            return
        try:
            limit = self._parse_limit(self.translate_limit_var.get(), "Çeviri miktarı")
        except ValueError as exc:
            messagebox.showerror("Geçersiz bölüm sayısı", str(exc))
            return
        chapters = self.library.get_chapters(folder)
        missing = []
        for index, chapter in enumerate(chapters):
            if not chapter.get("downloaded"):
                continue
            state = chapter.get("translation_status")
            if state in {"failed", "fallback_original"}:
                missing.append(chapter)
                continue
            # Backward compatibility: older versions did not record failure
            # states. An untranslated chapter before a later successful translation
            # is an in-between gap; trailing chapters remain for normal continuation.
            if not chapter.get("translated") and any(
                    later.get("translated") and later.get("translation_status", "translated") == "translated"
                    for later in chapters[index + 1:]):
                missing.append(chapter)
        batch = missing if limit == 0 else missing[:limit]
        if not batch:
            messagebox.showinfo("Eksik bölüm yok", "Daha önce başarısız olmuş veya orijinali yedeklenmiş bölüm bulunamadı.")
            return
        self.translate_stop_event.clear()
        self.translate_running = True
        self.translate_btn.configure(state="disabled")
        self.translate_missing_btn.configure(state="disabled")
        self.translate_stop_btn.configure(state="normal")
        metadata = self.library.get_metadata(folder)
        fallback_original = self.fallback_original_var.get()
        self._write_log(f"[EKSİK ÇEVİRİ BAŞLADI] {metadata.get('title')} — {len(batch)} / {len(missing)} eski eksik bölüm")
        def progress(index, total, title, state):
            self.events.put(("translate_progress", {"index": index, "total": total, "title": title, "state": state, "folder": folder}))
        def worker():
            try:
                errors = translate_chapters(folder, batch, progress, self.translate_stop_event,
                                            retry_failed=True, fallback_original=fallback_original)
                self.events.put(("translate_done", {"errors": errors, "folder": folder,
                                                     "stopped": self.translate_stop_event.is_set(), "missing_retry": True}))
            except Exception as exc:
                self.events.put(("translate_done", {"errors": [str(exc)], "folder": folder,
                                                     "stopped": self.translate_stop_event.is_set(), "missing_retry": True}))
        threading.Thread(target=worker, daemon=True, name="NovelReader-Retry-Missing").start()

    def read_selected_translation(self):
        chapter = self._selected_chapter()
        if not chapter or not self.active_folder:
            messagebox.showinfo("Bölüm seçilmedi", "Önce Chapters sekmesinden bir bölüm seçin.")
            return
        if not chapter.get("translated"):
            messagebox.showinfo("Çeviri yok", "Bu bölüm henüz çevrilmedi.")
            return
        title = chapter.get("resolved_title") or chapter.get("title", "Bölüm")
        self.read_chapter(chapter, remember=True, force_translation=True)

    def _poll_events(self):
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == "library_audit_done":
                    self.library_audit_btn.configure(state="normal")
                    report = payload
                    self.status_var.set(f"Kütüphane denetimi tamamlandı: {report['issue_count']} sorun")
                    self._show_library_audit_report(report)
                elif event == "library_audit_error":
                    self.library_audit_btn.configure(state="normal")
                    self.status_var.set("Kütüphane denetimi başarısız")
                    messagebox.showerror("Kütüphane denetimi", payload)
                elif event == "library_repair_done":
                    self.status_var.set(f"Kütüphane onarımı tamamlandı: {payload['repaired']} değişiklik")
                    self.refresh_novels()
                    messagebox.showinfo("Onarım tamamlandı",
                        f"{payload['repaired']} değişiklik uygulandı.\n\n"
                        f"Güvenlik yedeği:\n{payload['safety_backup']}\n\n"
                        f"İşlem geçmişi:\n{payload['history_file']}")
                    if getattr(self, "_audit_issue_tree", None) and self._audit_issue_tree.winfo_exists():
                        self._audit_issue_tree.winfo_toplevel().destroy()
                elif event == "library_repair_error":
                    self.status_var.set("Kütüphane onarımı başarısız")
                    messagebox.showerror("Kütüphane onarımı", payload)
                elif event == "library_backup_done":
                    self.library_backup_btn.configure(state="normal")
                    self.status_var.set("Kütüphane yedeği oluşturuldu")
                    messagebox.showinfo("Kütüphane yedeği", f"Yedek oluşturuldu:\n{payload['path']}")
                    if getattr(self, "_backup_window", None) and self._backup_window.winfo_exists():
                        self.refresh_backup_list()
                elif event == "library_backup_error":
                    self.library_backup_btn.configure(state="normal")
                    self.status_var.set("Kütüphane yedeklemesi başarısız")
                    messagebox.showerror("Kütüphane yedeği", payload)
                elif event == "library_restore_done":
                    if getattr(self, "library_restore_btn", None) and self.library_restore_btn.winfo_exists():
                        self.library_restore_btn.configure(state="normal")
                    self.library_backup_btn.configure(state="normal")
                    self.active_folder = None
                    self.active_site = None
                    self.active_chapters = []
                    self.current_reading_key = None
                    self.current_reading_folder = None
                    self.reader_folder = None
                    self.reader_site = None
                    self.reader_chapters = []
                    self.reader_title.set("Okumak için bir bölüm seçin")
                    self.reader_text.delete("1.0", "end")
                    self._sync_reader_window()
                    self.refresh_novels()
                    self.status_var.set("Kütüphane seçilen yedekten geri yüklendi")
                    messagebox.showinfo("Geri yükleme tamamlandı",
                        f"Seçilen yedek geri yüklendi.\n\nGeri yükleme öncesi güvenlik yedeği:\n{payload['safety_backup']}")
                    if getattr(self, "_backup_window", None) and self._backup_window.winfo_exists():
                        self.refresh_backup_list()
                elif event == "library_restore_error":
                    if getattr(self, "library_restore_btn", None) and self.library_restore_btn.winfo_exists():
                        self.library_restore_btn.configure(state="normal")
                    self.library_backup_btn.configure(state="normal")
                    self.status_var.set("Kütüphane geri yüklemesi başarısız")
                    messagebox.showerror("Kütüphane geri yükleme", payload)
                elif event == "webnovel_login_ready":
                    self.webnovel_save_login_btn.configure(state="normal")
                    if payload and payload.get("mode") == "extension":
                        self.webnovel_save_login_btn.configure(state="disabled")
                        bridge_text = f'{payload["port"]}\\n{payload["token"]}'
                        self.clipboard_clear()
                        self.clipboard_append(bridge_text)
                        self.status_var.set(
                            "Chrome CDP bulunamadı. NovelReader WebNovel eklentisini açıp "
                            "panodaki bağlantı bilgisini yapıştırın ve 'Oturumu aktar' deyin."
                        )
                        messagebox.showinfo(
                            "Chrome eklentisiyle oturum aktarımı",
                            "Açık Chrome'da WebNovel hesabınız giriş yapılmış olmalı.\\n\\n"
                            "NovelReader eklentisini açın, panoya kopyalanan bağlantı bilgisini "
                            "alanına yapıştırın ve 'Oturumu aktar' düğmesine basın.\\n\\n"
                            "Bağlantı bilgisi panoya kopyalandı."
                        )
                    else:
                        self.status_var.set(
                            "Açık Chrome oturumu bulundu. WebNovel sekmesi giriş yapılmış olmalı; "
                            "'Girişi tamamla / kaydet' düğmesine basın."
                        )
                elif event == "webnovel_login_done":
                    self.webnovel_login_running = False
                    self.webnovel_login_btn.configure(state="normal")
                    self.webnovel_save_login_btn.configure(state="disabled")
                    if payload.get("ok"):
                        self.status_var.set("WebNovel oturumu kaydedildi. Yeni indirmeler bu oturumu kullanacak.")
                        messagebox.showinfo("WebNovel oturumu", "WebNovel oturum çerezleri işletim sisteminin güvenli kimlik bilgisi deposuna kaydedildi.")
                    else:
                        self.status_var.set("WebNovel oturumu kaydedilemedi")
                        messagebox.showerror("WebNovel giriş hatası", payload.get("error", "Bilinmeyen hata"))
                elif event == "error":
                    self.add_btn.configure(state="normal")
                    self.status_var.set("İşlem başarısız")
                    self._write_log("[HATA] " + payload)
                    messagebox.showerror("Hata", payload)
                elif event == "novel_added":
                    self.add_btn.configure(state="normal")
                    self.active_folder = payload["folder"]
                    self.active_site = payload["site"]
                    is_next_chain = any(site.get("id") == payload['metadata'].get("site_id") and site.get("chapter_discovery", {}).get("strategy") == "next_chain" for site in self.sites)
                    if is_next_chain:
                        self.status_var.set(f"Eklendi: {payload['metadata'].get('title')} — başlangıç bölüm adresi kaydedildi; ilk indirme bu adresten başlayacak")
                        self._write_log(f"[TAMAM] {payload['metadata'].get('title')} — sitede {payload['metadata'].get('site_chapter_count')} bölüm; ilk indirme kaydedilen başlangıç URL’sinden yapılacak, sonra Next zinciri izlenecek. Chapter 0 bilgi sayfası hazır.")
                    else:
                        self.status_var.set(f"Eklendi: {payload['metadata'].get('title')} — {len(payload['chapters'])} bölüm bağlantısı bulundu")
                        self._write_log(f"[TAMAM] {payload['metadata'].get('title')} — sitede {payload['metadata'].get('site_chapter_count')} bölüm; {len(payload['chapters'])} bağlantı bulundu")
                    warning = payload['metadata'].get('chapter_discovery_warning')
                    if warning:
                        self._write_log("[UYARI] " + warning)
                    self.refresh_novels()
                    if self.novel_tree.exists(self.active_folder):
                        self.novel_tree.selection_set(self.active_folder)
                        self._select_novel()
                elif event == "cover_loaded":
                    self._show_cover_preview(payload)
                elif event == "cover_failed":
                    # Keep the panel clean when offline or when the site has no usable cover.
                    if payload.get("token") == self.cover_request_token and payload.get("folder") == self.active_folder:
                        self.cover_photo = None
                        self.cover_label.configure(image="", text="")
                elif event == "download_progress":
                    self._write_log(f"[İNDİRME {payload['index']}/{payload['total']}] {payload['state']} — {payload['title']}")
                    self.download_progress_var.set(f"İndirme: {payload['index']}/{payload['total']} — {payload['state']}")
                    self.status_var.set(f"İndirme: {payload['index']}/{payload['total']} — {payload['state']}")
                elif event == "translate_progress":
                    self._write_log(f"[ÇEVİRİ {payload['index']}/{payload['total']}] {payload['state']} — {payload['title']}")
                    self.translate_progress_var.set(f"Çeviri: {payload['index']}/{payload['total']} — {payload['state']}")
                    self.status_var.set(f"Çeviri: {payload['index']}/{payload['total']} — {payload['state']}")
                elif event == "translate_done":
                    self.translate_running = False
                    self.translate_btn.configure(state="normal")
                    self.translate_missing_btn.configure(state="normal")
                    self.translate_stop_btn.configure(state="disabled")
                    self.translate_progress_var.set("Çeviri: durduruldu" if payload["stopped"] else "Çeviri: tamamlandı")
                    if self.reader_folder == payload["folder"]:
                        self.reader_chapters = self.library.get_chapters(payload["folder"])
                        self._update_reader_navigation()
                    self.refresh_novels()
                    if self.active_folder == payload["folder"]:
                        self._select_novel()
                    task_label = "EKSİK ÇEVİRİ" if payload.get("missing_retry") else "ÇEVİRİ"
                    self._write_log(f"[{task_label} BİTTİ] Hata sayısı: {len(payload['errors'])}" + (" — kullanıcı durdurdu" if payload["stopped"] else ""))
                    if payload["errors"]:
                        self._write_log("İlk çeviri hatası: " + str(payload["errors"][0]))
                    self.status_var.set("Çeviri durdu" if payload["stopped"] else "Çeviri turu tamamlandı")
                elif event == "download_done":
                    self.download_running = False
                    self.download_btn.configure(state="normal")
                    self.download_stop_btn.configure(state="disabled")
                    self.download_progress_var.set("İndirme: durduruldu" if payload["stopped"] else "İndirme: tamamlandı")
                    if self.reader_folder == payload["folder"]:
                        self.reader_chapters = self.library.get_chapters(payload["folder"])
                        self._update_reader_navigation()
                    self.refresh_novels()
                    if self.active_folder == payload["folder"]:
                        self._select_novel()
                    self._write_log(f"[BİTTİ] Hata sayısı: {len(payload['errors'])}" + (" — kullanıcı durdurdu" if payload["stopped"] else ""))
                    if payload["errors"]:
                        self._write_log("İlk hata: " + str(payload["errors"][0]))
                    self.status_var.set("İndirme durdu" if payload["stopped"] else "İndirme işlemi tamamlandı")
        except queue.Empty:
            pass
        self.after(150, self._poll_events)


if __name__ == "__main__":
    NovelReaderApp().mainloop()
