"""Otter's Sims Center — Floating Always-On-Top Overlay HUD (100% auto-managed by the Sims 4 mod).

Features:
- Auto-launched silently by Otter's Sims Center when you load into a lot in The Sims 4.
- Single-instance Windows mutex guard (never opens duplicate HUDs).
- Auto-closes cleanly the instant The Sims 4 exits (via --parent-pid monitoring).
- Defaults to AUTO mode (only visible while The Sims 4 is focused; click AUTO -> PIN to keep always visible).
- Reads live telemetry from Mods\\OttersSimsCenter\\hud_state.json and writes actions to hud_commands.json.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
import tkinter as tk
from typing import Any, Dict, Optional

DATA_DIR = os.path.join(
    os.path.expanduser("~"),
    "Documents",
    "Electronic Arts",
    "The Sims 4",
    "Mods",
    "OttersSimsCenter",
)
STATE_PATH = os.path.join(DATA_DIR, "hud_state.json")
CMD_PATH = os.path.join(DATA_DIR, "hud_commands.json")
PREFS_PATH = os.path.join(DATA_DIR, "hud_prefs.json")
PID_PATH = os.path.join(DATA_DIR, "hud.pid")

# Color palette — Sims-inspired dark frosted slate + Plumbob emerald
BG = "#0F172A"
CARD_BG = "#1E293B"
BORDER = "#334155"
TEXT_MAIN = "#F8FAFC"
TEXT_SUB = "#94A3B8"
ACCENT_GREEN = "#22C55E"
ACCENT_CYAN = "#38BDF8"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"
BTN_BG = "#263549"
BTN_HOVER = "#334863"

_MUTEX_HANDLE = None


def _acquire_single_instance_mutex() -> bool:
    """Prevent duplicate HUD windows using a Windows named mutex."""
    global _MUTEX_HANDLE
    try:
        kernel32 = ctypes.windll.kernel32
        ERROR_ALREADY_EXISTS = 183
        handle = kernel32.CreateMutexW(None, False, "Local\\OttersSimsCenterHUD_Mutex_v1")
        if not handle:
            return True
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def _is_process_alive(pid: int) -> bool:
    """Check whether a Windows process ID is still running."""
    if pid <= 0:
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            # Access denied means the process exists (higher integrity/protected), NOT dead!
            return kernel32.GetLastError() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            if not ok:
                return True
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return True


def _is_sims4_foreground(parent_pid: int = 0) -> bool:
    """Check whether The Sims 4 (or this HUD itself) is currently the active Windows foreground app."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return True

        # Exact PID match (immune to "The Sims™ 4" trademark symbol or localized titles!)
        fg_pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(fg_pid))
        if fg_pid.value == os.getpid():
            return True
        if parent_pid > 0 and fg_pid.value == parent_pid:
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return False
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.lower().replace("™", "")
        return ("sims 4" in title) or ("the sims" in title) or ("otter's sims center" in title)
    except Exception:
        return True


def _get_top_hwnd(root: tk.Tk) -> int:
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        return hwnd if hwnd else root.winfo_id()
    except Exception:
        return 0


def _configure_win32_overlay(root: tk.Tk) -> None:
    """Apply Win32 WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE + Win11 rounded corners.

    WS_EX_NOACTIVATE lets you click HUD buttons without stealing focus or minimizing fullscreen Sims 4.
    """
    try:
        root.update_idletasks()
        hwnd = _get_top_hwnd(root)
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000

        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_style = ex_style | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)

        _force_topmost(root)

        # Subtle Windows 11 rounded corners (safe no-op on Windows 10)
        try:
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            DWMWCP_ROUND = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(DWMWCP_ROUND),
                ctypes.sizeof(DWMWCP_ROUND),
            )
        except Exception:
            pass
    except Exception:
        pass


def _force_topmost(root: tk.Tk) -> None:
    """Re-assert Win32 HWND_TOPMOST without stealing focus from The Sims 4."""
    try:
        hwnd = _get_top_hwnd(root)
        if not hwnd:
            return
        HWND_TOPMOST = -1
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        ctypes.windll.user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
    except Exception:
        pass


class OtterOverlayHUD:
    def __init__(self, parent_pid: int = 0) -> None:
        self.parent_pid = parent_pid
        self.root = tk.Tk()
        self.root.title("Otter's Sims Center HUD")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.92)
        self.root.configure(bg=BORDER)

        self.prefs = self._load_prefs()
        self.compact = bool(self.prefs.get("compact", False))
        # Default to AUTO mode when launched by Sims 4 so it behaves like a native game HUD
        default_autohide = True if parent_pid > 0 else False
        self.auto_hide = bool(self.prefs.get("auto_hide", default_autohide))
        self.last_state: Dict[str, Any] = {}
        self._drag_x = 0
        self._drag_y = 0
        self._hidden_by_autohide = False

        x = int(self.prefs.get("x", 28))
        y = int(self.prefs.get("y", 28))
        self.root.geometry(f"+{x}+{y}")

        self._write_pid_file()

        # Outer 1px border frame
        self.container = tk.Frame(self.root, bg=BG, padx=12, pady=10)
        self.container.pack(fill="both", expand=True, padx=1, pady=1)

        self._build_ui()
        self._bind_drag(self.container)
        self._apply_compact_state()
        self.root.after(150, lambda: _configure_win32_overlay(self.root))
        self.root.after(200, self._poll_loop)

    def _write_pid_file(self) -> None:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(PID_PATH, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except Exception:
            pass

    def _clear_pid_file(self) -> None:
        try:
            if os.path.isfile(PID_PATH):
                os.remove(PID_PATH)
        except Exception:
            pass

    def _load_prefs(self) -> Dict[str, Any]:
        try:
            if os.path.isfile(PREFS_PATH):
                with open(PREFS_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _save_prefs(self) -> None:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            data = {
                "x": self.root.winfo_x(),
                "y": self.root.winfo_y(),
                "compact": self.compact,
                "auto_hide": self.auto_hide,
            }
            with open(PREFS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def _bind_drag(self, widget: tk.Widget) -> None:
        widget.bind("<Button-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._do_drag)
        widget.bind("<ButtonRelease-1>", lambda _e: self._save_prefs())

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _do_drag(self, event: tk.Event) -> None:
        nx = event.x_root - self._drag_x
        ny = event.y_root - self._drag_y
        self.root.geometry(f"+{nx}+{ny}")

    def _make_btn(
        self,
        parent: tk.Widget,
        text: str,
        cmd,
        fg: str = TEXT_MAIN,
        padx: int = 8,
        pady: int = 2,
        font=("Segoe UI", 9, "bold"),
    ) -> tk.Label:
        btn = tk.Label(
            parent,
            text=text,
            bg=BTN_BG,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=BTN_HOVER))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=BTN_BG))
        btn.bind("<Button-1>", lambda _e: cmd())
        return btn

    def _build_ui(self) -> None:
        # --- Header row ---
        header = tk.Frame(self.container, bg=BG)
        header.pack(fill="x")
        self._bind_drag(header)

        self.dot_lbl = tk.Label(
            header, text="◆", bg=BG, fg=ACCENT_AMBER, font=("Segoe UI", 11, "bold")
        )
        self.dot_lbl.pack(side="left", padx=(0, 5))
        self._bind_drag(self.dot_lbl)

        self.title_lbl = tk.Label(
            header,
            text="OTTER'S CENTER",
            bg=BG,
            fg=TEXT_MAIN,
            font=("Segoe UI", 9, "bold"),
        )
        self.title_lbl.pack(side="left")
        self._bind_drag(self.title_lbl)

        self.badge_lbl = tk.Label(
            header,
            text="WAITING",
            bg="#334155",
            fg=ACCENT_AMBER,
            font=("Segoe UI", 7, "bold"),
            padx=6,
            pady=1,
        )
        self.badge_lbl.pack(side="left", padx=(8, 0))
        self._bind_drag(self.badge_lbl)

        # Top-right mini controls
        ctrl_frame = tk.Frame(header, bg=BG)
        ctrl_frame.pack(side="right", padx=(14, 0))

        self.autohide_btn = self._make_btn(
            ctrl_frame,
            "AUTO",
            self._toggle_autohide,
            fg=ACCENT_CYAN,
            padx=5,
            pady=1,
            font=("Segoe UI", 7, "bold"),
        )
        self.autohide_btn.pack(side="left", padx=(0, 4))

        self.compact_btn = self._make_btn(
            ctrl_frame,
            "▴",
            self._toggle_compact,
            fg=TEXT_SUB,
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
        )
        self.compact_btn.pack(side="left", padx=(0, 4))

        close_btn = self._make_btn(
            ctrl_frame,
            "✕",
            self._close_user,
            fg=ACCENT_RED,
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
        )
        close_btn.pack(side="left")

        # --- Compact 1-line summary (shown only in compact mode) ---
        self.compact_lbl = tk.Label(
            self.container,
            text="Waiting for Sims 4...",
            bg=BG,
            fg=TEXT_SUB,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self._bind_drag(self.compact_lbl)

        # --- Expanded Body ---
        self.body = tk.Frame(self.container, bg=BG)
        self.body.pack(fill="both", expand=True, pady=(6, 0))
        self._bind_drag(self.body)

        # Lot / Clock subtitle
        sub_row = tk.Frame(self.body, bg=BG)
        sub_row.pack(fill="x", pady=(0, 8))
        self._bind_drag(sub_row)

        self.lot_lbl = tk.Label(
            sub_row,
            text="Loading lot...",
            bg=BG,
            fg=TEXT_SUB,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.lot_lbl.pack(side="left")
        self._bind_drag(self.lot_lbl)

        self.clock_lbl = tk.Label(
            sub_row,
            text="",
            bg=BG,
            fg=TEXT_SUB,
            font=("Segoe UI", 8),
            anchor="e",
        )
        self.clock_lbl.pack(side="right")
        self._bind_drag(self.clock_lbl)

        # 3 Stat Cards Row
        cards = tk.Frame(self.body, bg=BG)
        cards.pack(fill="x", pady=(0, 8))

        self.cust_title, self.cust_val, self.cust_sub = self._make_stat_card(
            cards, "CUSTOMERS", "0 / 0", "Base: 0", ACCENT_GREEN
        )
        self.emp_title, self.emp_val, self.emp_sub = self._make_stat_card(
            cards, "EMPLOYEES", "0", "0 hired", ACCENT_CYAN
        )
        self.lot_title, self.lot_val, self.lot_sub = self._make_stat_card(
            cards, "LOT SIMS", "0 / 20", "0 HH • 0 NPC", TEXT_MAIN
        )

        # Customer fill progress bar
        bar_wrap = tk.Frame(self.body, bg=CARD_BG, height=5)
        bar_wrap.pack(fill="x", pady=(0, 8))
        bar_wrap.pack_propagate(False)
        self.bar_fill = tk.Frame(bar_wrap, bg=ACCENT_GREEN, height=5, width=0)
        self.bar_fill.pack(side="left", fill="y")

        # Business Financials Row (shown only on business lots)
        self.fin_frame = tk.Frame(self.body, bg=CARD_BG, padx=8, pady=5)
        self.fin_lbl = tk.Label(
            self.fin_frame,
            text="",
            bg=CARD_BG,
            fg=TEXT_SUB,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.fin_lbl.pack(fill="x")
        self._bind_drag(self.fin_frame)
        self._bind_drag(self.fin_lbl)

        # Live Quick Controls Row
        ctrl_card = tk.Frame(self.body, bg=CARD_BG, padx=8, pady=6)
        ctrl_card.pack(fill="x", pady=(4, 0))

        tk.Label(
            ctrl_card,
            text="MULTIPLIER",
            bg=CARD_BG,
            fg=TEXT_SUB,
            font=("Segoe UI", 7, "bold"),
        ).pack(side="left", padx=(0, 6))

        self._make_btn(
            ctrl_card,
            "−",
            lambda: self._send_cmd({"action": "delta_multiplier", "delta": -0.5}),
            padx=7,
        ).pack(side="left", padx=2)

        self.mult_val_lbl = tk.Label(
            ctrl_card,
            text="1.00x",
            bg=CARD_BG,
            fg=ACCENT_GREEN,
            font=("Segoe UI", 10, "bold"),
            width=6,
        )
        self.mult_val_lbl.pack(side="left", padx=2)

        self._make_btn(
            ctrl_card,
            "+",
            lambda: self._send_cmd({"action": "delta_multiplier", "delta": 0.5}),
            padx=7,
        ).pack(side="left", padx=2)

        self._make_btn(
            ctrl_card,
            "1x",
            lambda: self._send_cmd({"action": "set_multiplier", "value": 1.0}),
            fg=TEXT_SUB,
            padx=6,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(4, 8))

        self._make_btn(
            ctrl_card,
            "+1 Sim",
            lambda: self._send_cmd({"action": "force_spawn", "count": 1}),
            fg=ACCENT_CYAN,
            padx=7,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")

    def _make_stat_card(self, parent: tk.Widget, title: str, val: str, sub: str, color: str):
        card = tk.Frame(parent, bg=CARD_BG, padx=9, pady=6, width=96)
        card.pack(side="left", fill="both", expand=True, padx=3)
        self._bind_drag(card)

        t_lbl = tk.Label(
            card, text=title, bg=CARD_BG, fg=TEXT_SUB, font=("Segoe UI", 7, "bold")
        )
        t_lbl.pack(anchor="w")
        self._bind_drag(t_lbl)

        v_lbl = tk.Label(
            card, text=val, bg=CARD_BG, fg=color, font=("Segoe UI", 13, "bold")
        )
        v_lbl.pack(anchor="w", pady=(1, 0))
        self._bind_drag(v_lbl)

        s_lbl = tk.Label(
            card, text=sub, bg=CARD_BG, fg=TEXT_SUB, font=("Segoe UI", 7)
        )
        s_lbl.pack(anchor="w")
        self._bind_drag(s_lbl)

        return t_lbl, v_lbl, s_lbl

    def _toggle_compact(self) -> None:
        self.compact = not self.compact
        self._apply_compact_state()
        self._save_prefs()

    def _apply_compact_state(self) -> None:
        if self.compact:
            self.body.pack_forget()
            self.compact_lbl.pack(fill="x", pady=(4, 0))
            self.compact_btn.configure(text="▾")
        else:
            self.compact_lbl.pack_forget()
            self.body.pack(fill="both", expand=True, pady=(6, 0))
            self.compact_btn.configure(text="▴")

        if self.auto_hide:
            self.autohide_btn.configure(text="AUTO", fg=ACCENT_CYAN)
        else:
            self.autohide_btn.configure(text="PIN", fg=TEXT_SUB)

    def _toggle_autohide(self) -> None:
        self.auto_hide = not self.auto_hide
        self._apply_compact_state()
        self._save_prefs()

    def _close_user(self) -> None:
        # Tell the mod the user closed the HUD so it doesn't immediately re-spawn on next lot load
        self._send_cmd({"action": "set_hud_enabled", "value": False})
        self._close_clean()

    def _close_clean(self) -> None:
        self._save_prefs()
        self._clear_pid_file()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _send_cmd(self, payload: Dict[str, Any]) -> None:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = CMD_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp, CMD_PATH)
        except Exception:
            pass

    def _read_state(self) -> Optional[Dict[str, Any]]:
        try:
            if not os.path.isfile(STATE_PATH):
                return None
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _render_state(self, state: Optional[Dict[str, Any]]) -> None:
        if state is None:
            self.dot_lbl.configure(fg=ACCENT_AMBER)
            self.badge_lbl.configure(text="WAITING", fg=ACCENT_AMBER, bg="#334155")
            self.lot_lbl.configure(text="Loading into lot...")
            self.compact_lbl.configure(text="Waiting for Sims 4 telemetry...")
            return

        age = time.time() - float(state.get("timestamp", 0))
        live = bool(state.get("in_live_mode", False)) and age < 12.0

        if not live:
            self.dot_lbl.configure(fg=ACCENT_AMBER)
            self.badge_lbl.configure(text="PAUSED / MENU", fg=ACCENT_AMBER, bg="#334155")
        else:
            self.dot_lbl.configure(fg=ACCENT_GREEN)
            if state.get("is_business"):
                if state.get("is_open"):
                    self.badge_lbl.configure(text="OPEN", fg="#052E16", bg=ACCENT_GREEN)
                else:
                    self.badge_lbl.configure(text="CLOSED", fg="#FEF2F2", bg=ACCENT_RED)
            else:
                vlabel = (state.get("venue_name") or "VENUE").upper()[:14]
                self.badge_lbl.configure(text=vlabel, fg="#082F49", bg=ACCENT_CYAN)

        lot_name = state.get("business_name") or state.get("lot_name") or "Unknown Lot"
        btype = state.get("business_type", "")
        vname = state.get("venue_name", "")
        subtitle = lot_name
        if state.get("is_business") and btype:
            subtitle = f"{lot_name}  •  {btype.replace('_', ' ').title()}"
        elif vname:
            subtitle = f"{lot_name}  •  {vname}"
        self.lot_lbl.configure(text=subtitle)
        self.clock_lbl.configure(text=state.get("sim_time", ""))

        cust_act = int(state.get("customers_active", 0))
        cust_tgt = int(state.get("customers_target", 0))
        cust_base = int(state.get("customers_base_target", 0))
        served = int(state.get("customers_served_session", 0))

        emp_duty = int(state.get("employees_on_duty", 0))
        emp_hired = int(state.get("employees_hired", 0))

        tot_sims = int(state.get("total_sims_on_lot", 0))
        lot_cap = int(state.get("lot_sim_cap", 20))
        hh_sims = int(state.get("household_on_lot", 0))
        npc_sims = int(state.get("npcs_on_lot", 0))
        mult = float(state.get("customer_multiplier", 1.0))

        if state.get("is_business"):
            self.cust_title.configure(text="CUSTOMERS")
            self.cust_sub.configure(text=f"Served: {served}  •  Base: {cust_base}")
            self.emp_title.configure(text="EMPLOYEES")
            self.emp_val.configure(text=f"{emp_duty} / {emp_hired}")
            self.emp_sub.configure(text="on duty / hired")
        else:
            self.cust_title.configure(text="VISITORS")
            self.cust_sub.configure(text=f"Base target: {cust_base}")
            self.emp_title.configure(text="STAFF")
            self.emp_val.configure(text=f"{emp_duty}")
            self.emp_sub.configure(text="on lot")

        self.cust_val.configure(text=f"{cust_act} / {cust_tgt}")
        self.lot_val.configure(text=f"{tot_sims} / {lot_cap}")
        self.lot_sub.configure(text=f"{hh_sims} HH  •  {npc_sims} NPC")

        if lot_cap > 0 and tot_sims >= lot_cap:
            self.lot_val.configure(fg=ACCENT_RED)
        elif lot_cap > 0 and tot_sims >= int(lot_cap * 0.85):
            self.lot_val.configure(fg=ACCENT_AMBER)
        else:
            self.lot_val.configure(fg=TEXT_MAIN)

        pct = min(1.0, float(cust_act) / float(cust_tgt)) if cust_tgt > 0 else 0.0
        bar_total_w = max(1, self.body.winfo_width())
        self.bar_fill.configure(width=int(bar_total_w * pct))

        if state.get("is_business"):
            rev = int(state.get("daily_revenue", 0))
            prof = int(state.get("daily_profit", 0))
            funds = int(state.get("business_funds", 0))
            mins = int(state.get("minutes_open", 0))
            hrs_str = f"{mins // 60}h {mins % 60:02d}m" if mins > 0 else "0m"
            self.fin_lbl.configure(
                text=f"Open: {hrs_str}   •   Rev: ${rev:,}   •   Profit: ${prof:,}   •   Funds: ${funds:,}"
            )
            if not self.fin_frame.winfo_ismapped():
                self.fin_frame.pack(fill="x", pady=(0, 4), before=self.body.winfo_children()[-1])
        else:
            if self.fin_frame.winfo_ismapped():
                self.fin_frame.pack_forget()

        self.mult_val_lbl.configure(
            text=f"{mult:.2f}x",
            fg=ACCENT_AMBER if mult == 0 else (ACCENT_CYAN if mult > 1.0 else ACCENT_GREEN),
        )

        role_word = "Cust" if state.get("is_business") else "Vis"
        emp_word = "Emp" if state.get("is_business") else "Staff"
        self.compact_lbl.configure(
            text=f"{role_word}: {cust_act}/{cust_tgt}  |  {emp_word}: {emp_duty}  |  Lot: {tot_sims}/{lot_cap}  |  {mult:.2f}x",
            fg=TEXT_MAIN if live else TEXT_SUB,
        )

    def _poll_loop(self) -> None:
        try:
            # 1. Auto-close the instant Sims 4 exits
            if self.parent_pid > 0 and not _is_process_alive(self.parent_pid):
                self._close_clean()
                return

            state = self._read_state()

            # 2. Close cleanly if user toggled HUD OFF inside Otter's Center in-game
            if state is not None and state.get("hud_should_close", False):
                self._close_clean()
                return

            # 3. Auto-hide when Sims 4 isn't focused (in AUTO mode) + keep forced on top
            if self.auto_hide:
                should_show = _is_sims4_foreground(self.parent_pid)
                if should_show:
                    if self._hidden_by_autohide:
                        self.root.deiconify()
                        self._hidden_by_autohide = False
                    _force_topmost(self.root)
                elif not self._hidden_by_autohide:
                    self.root.withdraw()
                    self._hidden_by_autohide = True
            else:
                if self._hidden_by_autohide:
                    self.root.deiconify()
                    self._hidden_by_autohide = False
                _force_topmost(self.root)

            self._render_state(state)
        except Exception:
            pass
        self.root.after(500, self._poll_loop)

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Otter's Sims Center Overlay HUD")
    parser.add_argument("--parent-pid", type=int, default=0, help="Sims 4 PID for auto-exit")
    args = parser.parse_args()

    if not _acquire_single_instance_mutex():
        sys.exit(0)

    OtterOverlayHUD(parent_pid=args.parent_pid).run()


if __name__ == "__main__":
    main()
