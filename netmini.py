from __future__ import annotations

import ctypes
import json
import os
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

import pystray
from PIL import Image, ImageDraw


APP_NAME = "Net Mini"
BG = "#11151b"
PANEL = "#181e27"
FG = "#f4f7fb"
MUTED = "#8d99aa"
DOWN = "#49d6a0"
UP = "#70a8ff"
WINDOW_W = 350
WINDOW_H = 209
EDGE_GAP = 16
CONFIG = Path.home() / ".net-mini.json"
HWND_BOTTOM = 1
HWND_TOP = 0
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_ulonglong), ("InterfaceIndex", ctypes.c_ulong),
        ("InterfaceGuid", GUID), ("Alias", ctypes.c_wchar * 257),
        ("Description", ctypes.c_wchar * 257), ("PhysicalAddressLength", ctypes.c_ulong),
        ("PhysicalAddress", ctypes.c_ubyte * 32), ("PermanentPhysicalAddress", ctypes.c_ubyte * 32),
        ("Mtu", ctypes.c_ulong), ("Type", ctypes.c_ulong), ("TunnelType", ctypes.c_ulong),
        ("MediaType", ctypes.c_ulong), ("PhysicalMediumType", ctypes.c_ulong),
        ("AccessType", ctypes.c_ulong), ("DirectionType", ctypes.c_ulong),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte), ("OperStatus", ctypes.c_ulong),
        ("AdminStatus", ctypes.c_ulong), ("MediaConnectState", ctypes.c_ulong),
        ("NetworkGuid", GUID), ("ConnectionType", ctypes.c_ulong),
        ("TransmitLinkSpeed", ctypes.c_ulonglong), ("ReceiveLinkSpeed", ctypes.c_ulonglong),
        ("InOctets", ctypes.c_ulonglong), ("InUcastPkts", ctypes.c_ulonglong),
        ("InNUcastPkts", ctypes.c_ulonglong), ("InDiscards", ctypes.c_ulonglong),
        ("InErrors", ctypes.c_ulonglong), ("InUnknownProtos", ctypes.c_ulonglong),
        ("InUcastOctets", ctypes.c_ulonglong), ("InMulticastOctets", ctypes.c_ulonglong),
        ("InBroadcastOctets", ctypes.c_ulonglong), ("OutOctets", ctypes.c_ulonglong),
        ("OutUcastPkts", ctypes.c_ulonglong), ("OutNUcastPkts", ctypes.c_ulonglong),
        ("OutDiscards", ctypes.c_ulonglong), ("OutErrors", ctypes.c_ulonglong),
        ("OutUcastOctets", ctypes.c_ulonglong), ("OutMulticastOctets", ctypes.c_ulonglong),
        ("OutBroadcastOctets", ctypes.c_ulonglong), ("OutQLen", ctypes.c_ulonglong),
    ]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def network_bytes() -> tuple[int, int]:
    """Return received/sent bytes for active, non-loopback Windows interfaces."""
    table = ctypes.c_void_p()
    iphlpapi = ctypes.WinDLL("iphlpapi")
    if iphlpapi.GetIfTable2(ctypes.byref(table)) != 0:
        raise OSError("GetIfTable2 failed")
    try:
        count = ctypes.c_ulong.from_address(table.value).value
        offset = (ctypes.sizeof(ctypes.c_ulong) + 7) & ~7
        received = sent = 0
        for i in range(count):
            addr = table.value + offset + i * ctypes.sizeof(MIB_IF_ROW2)
            row = MIB_IF_ROW2.from_address(addr)
            if row.OperStatus == 1 and row.Type != 24:  # up, not loopback
                received += row.InOctets
                sent += row.OutOctets
        return received, sent
    finally:
        iphlpapi.FreeMibTable(table)


def human_rate(value: float) -> str:
    units = ("Б/с", "КБ/с", "МБ/с", "ГБ/с")
    for unit in units:
        if value < 1000 or unit == units[-1]:
            return f"{value:.0f} {unit}" if value >= 100 else f"{value:.1f} {unit}"
        value /= 1000
    return "0 Б/с"


def human_bytes(value: float) -> str:
    units = ("Б", "КБ", "МБ", "ГБ", "ТБ")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if value >= 100 else f"{value:.1f} {unit}"
        value /= 1024
    return "0 Б"


def codex_quota() -> str:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    latest = None
    now = time.time()
    for path in sorted((home / "sessions").glob("*/*/*/*.jsonl"),
                       key=lambda item: item.stat().st_mtime, reverse=True)[:16]:
        with path.open("rb") as log:
            size = log.seek(0, 2)
            log.seek(max(0, size - 524288))
            if size > 524288:
                log.readline()
            lines = log.read(524288).splitlines()
        for line in reversed(lines):
            if b'"rate_limits"' not in line:
                continue
            try:
                event = json.loads(line)
                limits = event["payload"]["rate_limits"]
                if limits["limit_id"] != "codex":
                    continue
                stamp = event["timestamp"]
                if latest is None or stamp > latest[0]:
                    latest = stamp, limits
                break
            except (ValueError, KeyError, TypeError):
                continue
    if latest is None:
        return "нет данных"
    labels = []
    for key, title in (("primary", "5 ч"), ("secondary", "7 д")):
        window = latest[1].get(key)
        if not window:
            continue
        if (window.get("resets_at") or 0) <= now:
            labels.append(f"{title}: ждёт обновления")
        else:
            remaining = min(100, max(0, 100 - float(window["used_percent"])))
            labels.append(f"{title}: {remaining:.0f}%")
    return "  ·  ".join(labels) or "нет данных"


class Widget(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.settings = self._load_settings()
        self.overrideredirect(True)
        self.attributes("-topmost", self.settings["topmost"])
        self.attributes("-alpha", self.settings["opacity"])
        self.configure(bg=BG)
        self.geometry(self._bottom_right_geometry())
        self.resizable(False, False)
        self.drag_xy = (0, 0)
        self.last_in, self.last_out = network_bytes()
        self.start_in, self.start_out = self.last_in, self.last_out
        self.last_time = time.monotonic()
        self.public_ip = "определяется…"
        self.tray_icon = None
        self._build()
        self.after(100, self._refresh_quota)
        self._build_tray()
        self.bind("<ButtonPress-1>", self._drag_start)
        self.bind("<B1-Motion>", self._drag_move)
        self.bind("<Button-3>", self._menu)
        self.after(250, self._tick)
        self.dynamic_ip_job = None
        self._schedule_dynamic_ip()
        threading.Thread(target=self._fetch_ip, daemon=True).start()
        self.after(400, self._apply_desktop_mode)

    def _build(self) -> None:
        frame = tk.Frame(self, bg=BG, padx=14, pady=12)
        frame.pack(fill="both", expand=True)
        top = tk.Frame(frame, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="NET MINI", bg=BG, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(side="left")
        tk.Label(top, text="●", bg=BG, fg=DOWN,
                 font=("Segoe UI", 9)).pack(side="right")

        speed = tk.Frame(frame, bg=PANEL, padx=11, pady=9)
        speed.pack(fill="x", pady=(9, 8))
        tk.Label(speed, text="↓", bg=PANEL, fg=DOWN,
                 font=("Segoe UI Semibold", 14)).grid(row=0, column=0, padx=(0, 6))
        self.down_label = tk.Label(speed, text="0 Б/с", bg=PANEL, fg=FG,
                                   font=("Segoe UI Semibold", 13), width=10, anchor="w")
        self.down_label.grid(row=0, column=1)
        tk.Label(speed, text="↑", bg=PANEL, fg=UP,
                 font=("Segoe UI Semibold", 14)).grid(row=0, column=2, padx=(8, 6))
        self.up_label = tk.Label(speed, text="0 Б/с", bg=PANEL, fg=FG,
                                 font=("Segoe UI Semibold", 13), width=10, anchor="w")
        self.up_label.grid(row=0, column=3)

        info = tk.Frame(frame, bg=BG)
        info.pack(fill="x")
        tk.Label(info, text="ТРАФИК", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).grid(row=0, column=0, sticky="w")
        self.traffic_label = tk.Label(info, text="↓ 0 Б  ·  ↑ 0 Б", bg=BG, fg=FG,
                                      font=("Segoe UI", 9))
        self.traffic_label.grid(row=0, column=1, sticky="e")
        tk.Label(info, text="ВЫХОДНОЙ IP", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).grid(row=1, column=0, sticky="w", pady=(5, 0))
        self.ip_label = tk.Label(info, text=self.public_ip, bg=BG, fg=FG,
                                 font=("Consolas", 9), cursor="hand2")
        self.ip_label.grid(row=1, column=1, sticky="e", pady=(5, 0))
        self.ip_label.bind("<Button-1>", self._copy_ip)
        info.columnconfigure(1, weight=1)
        tk.Label(frame, text="CODEX · ОСТАТОК ПО ЖУРНАЛУ", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(7, 0))
        self.quota_label = tk.Label(frame, text="чтение…", bg=BG, fg=FG,
                                    font=("Segoe UI", 9))
        self.quota_label.pack(anchor="w")

    def _refresh_quota(self) -> None:
        def read_quota() -> None:
            try:
                result = codex_quota()
            except (OSError, ValueError, KeyError, TypeError):
                result = "нет данных"
            self.after(0, self.quota_label.config, {"text": result})

        threading.Thread(target=read_quota, daemon=True).start()
        self.after(60000, self._refresh_quota)

    def _tick(self) -> None:
        try:
            now_in, now_out = network_bytes()
            now = time.monotonic()
            elapsed = max(now - self.last_time, .1)
            self.down_label.config(text=human_rate(max(0, now_in - self.last_in) / elapsed))
            self.up_label.config(text=human_rate(max(0, now_out - self.last_out) / elapsed))
            self.traffic_label.config(
                text=f"↓ {human_bytes(max(0, now_in-self.start_in))}  ·  ↑ {human_bytes(max(0, now_out-self.start_out))}")
            self.last_in, self.last_out, self.last_time = now_in, now_out, now
        except Exception:
            self.down_label.config(text="нет данных")
            self.up_label.config(text="нет данных")
        self.after(1000, self._tick)

    def _fetch_ip(self) -> None:
        for url in ("https://api64.ipify.org", "https://checkip.amazonaws.com"):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
                with urllib.request.urlopen(req, timeout=5) as response:
                    value = response.read(80).decode().strip()
                if value:
                    self.public_ip = value
                    self.after(0, lambda: self.ip_label.config(text=self.public_ip))
                    return
            except Exception:
                continue
        self.public_ip = "недоступен"
        self.after(0, lambda: self.ip_label.config(text=self.public_ip))

    def _copy_ip(self, _event=None) -> None:
        if self.public_ip not in ("определяется…", "недоступен"):
            self.clipboard_clear()
            self.clipboard_append(self.public_ip)
            old = self.ip_label.cget("text")
            self.ip_label.config(text="скопировано")
            self.after(900, lambda: self.ip_label.config(text=old))

    def _menu(self, event) -> None:
        menu = tk.Menu(self, tearoff=False, bg=PANEL, fg=FG,
                       activebackground="#283241", activeforeground=FG)
        menu.add_command(label="Обновить внешний IP", command=lambda: threading.Thread(target=self._fetch_ip, daemon=True).start())
        menu.add_command(label="Сбросить счётчик трафика", command=self._reset_traffic)
        settings_menu = tk.Menu(menu, tearoff=False, bg=PANEL, fg=FG,
                                activebackground="#283241", activeforeground=FG)
        self.lock_var = tk.BooleanVar(value=self.settings["locked"])
        self.topmost_var = tk.BooleanVar(value=self.settings["topmost"])
        self.desktop_var = tk.BooleanVar(value=self.settings["desktop_mode"])
        self.dynamic_ip_var = tk.BooleanVar(value=self.settings["dynamic_ip"])
        self.ip_interval_var = tk.IntVar(value=self.settings["ip_interval"])
        self.opacity_var = tk.DoubleVar(value=self.settings["opacity"])
        settings_menu.add_checkbutton(label="Запретить перемещение", variable=self.lock_var,
                                      command=self._set_locked)
        settings_menu.add_checkbutton(label="Поверх всех окон", variable=self.topmost_var,
                                      command=self._set_topmost)
        settings_menu.add_checkbutton(label="Пропускать клики к значкам", variable=self.desktop_var,
                                      command=self._set_desktop_mode)
        settings_menu.add_checkbutton(label="Динамически определять IP", variable=self.dynamic_ip_var,
                                      command=self._set_dynamic_ip)
        interval_menu = tk.Menu(settings_menu, tearoff=False, bg=PANEL, fg=FG,
                                activebackground="#283241", activeforeground=FG)
        for label, seconds in (("15 секунд", 15), ("30 секунд", 30),
                               ("1 минута", 60), ("5 минут", 300),
                               ("10 минут", 600), ("30 минут", 1800)):
            interval_menu.add_radiobutton(label=label, variable=self.ip_interval_var,
                                          value=seconds, command=self._set_ip_interval)
        settings_menu.add_cascade(label="Интервал определения IP", menu=interval_menu)
        opacity_menu = tk.Menu(settings_menu, tearoff=False, bg=PANEL, fg=FG,
                               activebackground="#283241", activeforeground=FG)
        for label, value in (("100%", 1.0), ("90%", .9), ("86%", .86),
                             ("75%", .75), ("60%", .6)):
            opacity_menu.add_radiobutton(label=label, variable=self.opacity_var, value=value,
                                         command=self._set_opacity)
        settings_menu.add_cascade(label="Прозрачность", menu=opacity_menu)
        menu.add_cascade(label="Настройки", menu=settings_menu)
        menu.add_separator()
        menu.add_command(label="Закрыть", command=self._destroy_app)
        menu.tk_popup(event.x_root, event.y_root)

    def _build_tray(self) -> None:
        image = Image.new("RGBA", (64, 64), (17, 21, 27, 255))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((3, 3, 60, 60), radius=13, fill=(24, 30, 39, 255),
                               outline=(73, 214, 160, 255), width=3)
        draw.polygon(((19, 24), (27, 16), (35, 24), (30, 24), (30, 40),
                      (24, 40), (24, 24)), fill=(112, 168, 255, 255))
        draw.polygon(((45, 40), (37, 48), (29, 40), (34, 40), (34, 24),
                      (40, 24), (40, 40)), fill=(73, 214, 160, 255))

        def interval_action(value):
            def action(_icon, _item):
                self.after(0, lambda: self._tray_set_interval(value))
            return action

        def interval_checked(value):
            def checked(_item):
                return self.settings["ip_interval"] == value
            return checked

        def opacity_action(value):
            def action(_icon, _item):
                self.after(0, lambda: self._tray_set_opacity(value))
            return action

        def opacity_checked(value):
            def checked(_item):
                return self.settings["opacity"] == value
            return checked

        interval_menu = pystray.Menu(*[
            pystray.MenuItem(
                label,
                interval_action(seconds),
                checked=interval_checked(seconds),
                radio=True)
            for label, seconds in (("15 секунд", 15), ("30 секунд", 30),
                                   ("1 минута", 60), ("5 минут", 300),
                                   ("10 минут", 600), ("30 минут", 1800))
        ])
        opacity_menu = pystray.Menu(*[
            pystray.MenuItem(
                label,
                opacity_action(value),
                checked=opacity_checked(value),
                radio=True)
            for label, value in (("100%", 1.0), ("90%", .9), ("86%", .86),
                                 ("75%", .75), ("60%", .6))
        ])
        settings_menu = pystray.Menu(
            pystray.MenuItem("Запретить перемещение", self._tray_toggle_locked,
                             checked=lambda _item: self.settings["locked"]),
            pystray.MenuItem("Поверх всех окон", self._tray_toggle_topmost,
                             checked=lambda _item: self.settings["topmost"]),
            pystray.MenuItem("Пропускать клики к значкам", self._tray_desktop_mode,
                             checked=lambda _item: self.settings["desktop_mode"]),
            pystray.MenuItem("Динамически определять IP", self._tray_toggle_dynamic_ip,
                             checked=lambda _item: self.settings["dynamic_ip"]),
            pystray.MenuItem("Интервал определения IP", interval_menu),
            pystray.MenuItem("Прозрачность", opacity_menu),
        )
        menu = pystray.Menu(
            pystray.MenuItem("Показать / скрыть", self._tray_toggle, default=True),
            pystray.MenuItem("В правый нижний угол", self._tray_restore),
            pystray.MenuItem("Настройки", settings_menu),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", self._tray_exit),
        )
        self.tray_icon = pystray.Icon("NetMini", image, "Net Mini", menu)
        self.tray_icon.run_detached()

    def _tray_toggle(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_visibility)

    def _toggle_visibility(self) -> None:
        if self.state() == "withdrawn":
            self.deiconify()
            self.after(100, self._apply_desktop_mode)
        else:
            self.withdraw()

    def _tray_restore(self, _icon=None, _item=None) -> None:
        self.after(0, self._restore_corner)

    def _tray_desktop_mode(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_desktop_from_tray)

    def _tray_toggle_locked(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_locked_from_tray)

    def _toggle_locked_from_tray(self) -> None:
        self.settings["locked"] = not self.settings["locked"]
        self._save_settings()

    def _tray_toggle_topmost(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_topmost_from_tray)

    def _toggle_topmost_from_tray(self) -> None:
        new_value = not self.settings["topmost"]
        if new_value and self.settings["desktop_mode"]:
            self.settings["desktop_mode"] = False
            self._leave_desktop_layer()
        self.settings["topmost"] = new_value
        self.attributes("-topmost", new_value)
        self._save_settings()

    def _tray_toggle_dynamic_ip(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_dynamic_ip_from_tray)

    def _toggle_dynamic_ip_from_tray(self) -> None:
        self.settings["dynamic_ip"] = not self.settings["dynamic_ip"]
        if self.settings["dynamic_ip"]:
            threading.Thread(target=self._fetch_ip, daemon=True).start()
        self._schedule_dynamic_ip()
        self._save_settings()

    def _tray_set_interval(self, value: int) -> None:
        self.settings["ip_interval"] = value
        self._schedule_dynamic_ip()
        self._save_settings()

    def _tray_set_opacity(self, value: float) -> None:
        self.settings["opacity"] = value
        self.attributes("-alpha", value)
        self._save_settings()

    def _toggle_desktop_from_tray(self) -> None:
        self.settings["desktop_mode"] = not self.settings["desktop_mode"]
        if self.settings["desktop_mode"]:
            self.settings["topmost"] = False
            self.attributes("-topmost", False)
            self._apply_desktop_mode()
        else:
            self._leave_desktop_layer()
        self._save_settings()

    def _restore_corner(self) -> None:
        if self.state() == "withdrawn":
            self.deiconify()
        if self.settings["desktop_mode"]:
            self._leave_desktop_layer()
        self.geometry(self._bottom_right_geometry())
        if self.settings["desktop_mode"]:
            self.after(100, self._apply_desktop_mode)

    def _tray_exit(self, _icon=None, _item=None) -> None:
        self.after(0, self._destroy_app)

    def _destroy_app(self) -> None:
        if self.tray_icon is not None:
            self.tray_icon.stop()
        self.destroy()

    def _reset_traffic(self) -> None:
        self.start_in, self.start_out = self.last_in, self.last_out

    def _drag_start(self, event) -> None:
        if self.settings["locked"]:
            return
        self.drag_xy = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _drag_move(self, event) -> None:
        if self.settings["locked"]:
            return
        self.geometry(f"+{event.x_root-self.drag_xy[0]}+{event.y_root-self.drag_xy[1]}")

    def _load_settings(self) -> dict:
        defaults = {"locked": False, "topmost": True, "desktop_mode": False,
                    "dynamic_ip": False,
                    "ip_interval": 60, "opacity": .86}
        try:
            saved = json.loads(CONFIG.read_text(encoding="utf-8"))
            for key in defaults:
                if key in saved:
                    defaults[key] = saved[key]
        except Exception:
            pass
        defaults["locked"] = bool(defaults["locked"])
        defaults["topmost"] = bool(defaults["topmost"])
        defaults["desktop_mode"] = bool(defaults["desktop_mode"])
        defaults["dynamic_ip"] = bool(defaults["dynamic_ip"])
        try:
            defaults["ip_interval"] = int(defaults["ip_interval"])
        except (TypeError, ValueError):
            defaults["ip_interval"] = 60
        if defaults["ip_interval"] not in (15, 30, 60, 300, 600, 1800):
            defaults["ip_interval"] = 60
        try:
            defaults["opacity"] = min(1.0, max(.5, float(defaults["opacity"])))
        except (TypeError, ValueError):
            defaults["opacity"] = .86
        return defaults

    def _save_settings(self) -> None:
        try:
            CONFIG.write_text(json.dumps(self.settings, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _set_locked(self) -> None:
        self.settings["locked"] = self.lock_var.get()
        self._save_settings()

    def _set_topmost(self) -> None:
        if self.topmost_var.get() and self.settings["desktop_mode"]:
            self.desktop_var.set(False)
            self.settings["desktop_mode"] = False
            self._leave_desktop_layer()
        self.settings["topmost"] = self.topmost_var.get()
        self.attributes("-topmost", self.settings["topmost"])
        self._save_settings()

    def _set_desktop_mode(self) -> None:
        self.settings["desktop_mode"] = self.desktop_var.get()
        if self.settings["desktop_mode"]:
            self.settings["topmost"] = False
            self.topmost_var.set(False)
            self.attributes("-topmost", False)
        self._save_settings()
        if self.settings["desktop_mode"]:
            self._apply_desktop_mode()
        else:
            self._leave_desktop_layer()

    def _wallpaper_worker(self) -> int:
        user32 = ctypes.windll.user32
        progman = user32.FindWindowW("Progman", None)
        if progman:
            result = ctypes.c_ulong()
            # Ask Explorer to create its dedicated wallpaper WorkerW window.
            user32.SendMessageTimeoutW(
                progman, 0x052C, 0xD, 0, 0, 1000, ctypes.byref(result))
            user32.SendMessageTimeoutW(
                progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(result))
        found = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def visit(hwnd, _param):
            defview = user32.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None)
            if defview:
                worker = user32.FindWindowExW(0, hwnd, "WorkerW", None)
                if worker:
                    found.append(worker)
                    return False
            return True

        user32.EnumWindows(callback_type(visit), 0)
        if found:
            return found[0]
        return progman

    def _native_window_handle(self) -> int:
        """Return Tk's outer Windows wrapper, not its inner client HWND."""
        inner = self.winfo_id()
        outer = ctypes.windll.user32.GetParent(inner)
        return outer if outer else inner

    def _apply_desktop_mode(self) -> None:
        if not self.settings["desktop_mode"]:
            return
        self.update_idletasks()
        hwnd = self._native_window_handle()
        user32 = ctypes.windll.user32
        # Undo legacy WorkerW parenting from older builds, then make the
        # normal window mouse-transparent so desktop icons remain usable.
        if user32.GetParent(hwnd):
            user32.SetParent(hwnd, 0)
            self.geometry(self._bottom_right_geometry())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)

    def _leave_desktop_layer(self) -> None:
        self.update_idletasks()
        hwnd = self._native_window_handle()
        user32 = ctypes.windll.user32
        if user32.GetParent(hwnd):
            user32.SetParent(hwnd, 0)
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd, GWL_EXSTYLE, style & ~WS_EX_TRANSPARENT & ~WS_EX_NOACTIVATE)
        self.geometry(self._bottom_right_geometry())

    def _set_dynamic_ip(self) -> None:
        self.settings["dynamic_ip"] = self.dynamic_ip_var.get()
        self._save_settings()
        if self.settings["dynamic_ip"]:
            threading.Thread(target=self._fetch_ip, daemon=True).start()
        self._schedule_dynamic_ip()

    def _set_ip_interval(self) -> None:
        self.settings["ip_interval"] = self.ip_interval_var.get()
        self._save_settings()
        self._schedule_dynamic_ip()

    def _schedule_dynamic_ip(self) -> None:
        if self.dynamic_ip_job is not None:
            self.after_cancel(self.dynamic_ip_job)
        delay = self.settings["ip_interval"] * 1000
        self.dynamic_ip_job = self.after(delay, self._dynamic_ip_tick)

    def _dynamic_ip_tick(self) -> None:
        self.dynamic_ip_job = None
        if self.settings["dynamic_ip"]:
            threading.Thread(target=self._fetch_ip, daemon=True).start()
        self._schedule_dynamic_ip()

    def _set_opacity(self) -> None:
        self.settings["opacity"] = self.opacity_var.get()
        self.attributes("-alpha", self.settings["opacity"])
        self._save_settings()

    def _bottom_right_geometry(self) -> str:
        work = RECT()
        # SPI_GETWORKAREA excludes the taskbar and docked desktop toolbars.
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
        if ok:
            x = work.right - WINDOW_W - EDGE_GAP
            y = work.bottom - WINDOW_H - EDGE_GAP
        else:
            x = self.winfo_screenwidth() - WINDOW_W - EDGE_GAP
            y = self.winfo_screenheight() - WINDOW_H - EDGE_GAP
        return f"{WINDOW_W}x{WINDOW_H}+{max(0, x)}+{max(0, y)}"

if __name__ == "__main__":
    Widget().mainloop()
