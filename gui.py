"""Compact dark-themed floating ON/OFF GUI controller for Warung Life Auto-Bot."""

from __future__ import annotations

import io
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import scrolledtext, ttk

from warung_bot.bot import WarungBot

CONFIG_PATH = Path(__file__).parent / "config.json"

BG_DARK = "#161E2E"
BG_CARD = "#1F2A40"
BG_LOG = "#0F1521"
FG_TEXT = "#F1F5F9"
FG_MUTED = "#94A3B8"
ACCENT_GREEN = "#22C55E"
ACCENT_GREEN_HOVER = "#16A34A"
ACCENT_RED = "#EF4444"
ACCENT_RED_HOVER = "#DC2626"
ACCENT_YELLOW = "#FACC15"


class _QueueWriter(io.TextIOBase):
    """Captures print() output from the bot thread into a thread-safe queue."""

    def __init__(self, log_queue: queue.Queue[str]) -> None:
        self._q = log_queue
        self._buf = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if line:
                self._q.put(line)
        return len(s)

    def flush(self) -> None:
        if self._buf.strip():
            self._q.put(self._buf.strip())
            self._buf = ""


class WarungBotGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        ver_file = Path(__file__).parent / "VERSION"
        ver = ver_file.read_text(encoding="utf-8").strip() if ver_file.exists() else "0.6.5"
        self.root.title(f"Warung Life Bot v{ver}")
        self.root.geometry("360x530")
        self.root.minsize(330, 480)
        self.root.configure(bg=BG_DARK)
        self.root.attributes("-topmost", True)

        self._running = False
        self._stop_event: threading.Event | None = None
        self._worker_thread: threading.Thread | None = None
        self._log_queue: queue.Queue[str] = queue.Queue()
        self._status_queue: queue.Queue[tuple[str, int]] = queue.Queue()

        self._mode_labels = {
            "Mode Warung (Default)": "warung",
            "Mode Laris (Cepat)": "laris",
            "Mode Mini Game": "minigame",
        }
        self._minigame_labels = {
            "Nasi Kotak": "nasi_kotak",
            "Sembako": "sembako",
            "Pesanan Asep": "pesanan_asep",
            "Pesanan Giska": "pesanan_giska",
        }
        self.var_mode_label = tk.StringVar(value="Mode Warung (Default)")
        self.var_minigame_label = tk.StringVar(value="Nasi Kotak")
        self.var_restock = tk.BooleanVar(value=True)
        self.var_popups = tk.BooleanVar(value=True)
        self.var_autofocus = tk.BooleanVar(value=True)
        self.var_dryrun = tk.BooleanVar(value=False)
        self.var_topmost = tk.BooleanVar(value=True)

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_queues()

    def _build_ui(self) -> None:
        # Header
        header = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=10)
        header.pack(fill=tk.X)

        tk.Label(
            header,
            text="WARUNG LIFE BOT",
            bg=BG_DARK,
            fg=ACCENT_YELLOW,
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT)

        self.lbl_status = tk.Label(
            header,
            text="● OFF",
            bg="#334155",
            fg=FG_TEXT,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=3,
        )
        self.lbl_status.pack(side=tk.RIGHT)

        # Big ON / OFF Button
        btn_wrap = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=4)
        btn_wrap.pack(fill=tk.X)

        self.btn_toggle = tk.Button(
            btn_wrap,
            text="▶  MULAI BOT (ON)",
            command=self.toggle_bot,
            bg=ACCENT_GREEN,
            fg="#052E16",
            activebackground=ACCENT_GREEN_HOVER,
            activeforeground="#FFFFFF",
            font=("Segoe UI", 11, "bold"),
            relief=tk.FLAT,
            cursor="hand2",
            pady=10,
        )
        self.btn_toggle.pack(fill=tk.X)

        # Mode selector card (dropdown: Mode Warung vs Mode Laris vs Mode Mini Game)
        mode_card = tk.Frame(self.root, bg=BG_CARD, padx=12, pady=8)
        mode_card.pack(fill=tk.X, padx=14, pady=(6, 0))

        row_mode = tk.Frame(mode_card, bg=BG_CARD)
        row_mode.pack(fill=tk.X)

        tk.Label(
            row_mode,
            text="MODE BOT",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Segoe UI", 8, "bold"),
            width=10,
            anchor="w",
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.cmb_mode = ttk.Combobox(
            row_mode,
            textvariable=self.var_mode_label,
            values=list(self._mode_labels.keys()),
            state="readonly",
            font=("Segoe UI", 9, "bold"),
        )
        self.cmb_mode.pack(side=tk.RIGHT, fill=tk.X, expand=True)
        self.cmb_mode.bind("<<ComboboxSelected>>", lambda _e: self._on_mode_change())

        # Second dropdown (only shown when 'Mode Mini Game' is selected)
        self.row_minigame = tk.Frame(mode_card, bg=BG_CARD)
        tk.Label(
            self.row_minigame,
            text="MINI GAME",
            bg=BG_CARD,
            fg="#38BDF8",
            font=("Segoe UI", 8, "bold"),
            width=10,
            anchor="w",
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.cmb_minigame = ttk.Combobox(
            self.row_minigame,
            textvariable=self.var_minigame_label,
            values=list(self._minigame_labels.keys()),
            state="readonly",
            font=("Segoe UI", 9, "bold"),
        )
        self.cmb_minigame.pack(side=tk.RIGHT, fill=tk.X, expand=True)
        self.cmb_minigame.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._append_log(f"Mini Game dipilih: {self.var_minigame_label.get()}."),
        )

        # Options card
        opts = tk.Frame(self.root, bg=BG_CARD, padx=12, pady=8)
        opts.pack(fill=tk.X, padx=14, pady=8)

        def add_chk(text: str, var: tk.BooleanVar, cmd=None) -> tk.Checkbutton:
            cb = tk.Checkbutton(
                opts,
                text=text,
                variable=var,
                command=cmd,
                bg=BG_CARD,
                fg=FG_TEXT,
                selectcolor=BG_DARK,
                activebackground=BG_CARD,
                activeforeground=FG_TEXT,
                font=("Segoe UI", 9),
                anchor="w",
                cursor="hand2",
            )
            cb.pack(fill=tk.X, pady=1)
            return cb

        self.chk_restock = add_chk("Auto Restok via HP (neobank)", self.var_restock)
        self.chk_popups = add_chk("Auto Popup (Cicil 0% / Utang / Nanti)", self.var_popups)
        self.chk_autofocus = add_chk("Auto Focus jendela game", self.var_autofocus)
        self.chk_dryrun = add_chk("Mode Dry-Run (tes baca tanpa klik)", self.var_dryrun)
        self.chk_topmost = add_chk("Selalu di atas (Always on top)", self.var_topmost, cmd=self._toggle_topmost)

        # Stats + Hotkey bar
        info = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=2)
        info.pack(fill=tk.X)

        self.lbl_orders = tk.Label(
            info,
            text="Pesanan dilayani: 0",
            bg=BG_DARK,
            fg=FG_TEXT,
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_orders.pack(side=tk.LEFT)

        tk.Label(
            info,
            text="F8 Pause | F9 Stop",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
        ).pack(side=tk.RIGHT)

        # Live Log box
        log_wrap = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=6)
        log_wrap.pack(fill=tk.BOTH, expand=True)

        self.txt_log = scrolledtext.ScrolledText(
            log_wrap,
            bg=BG_LOG,
            fg="#CBD5E1",
            insertbackground=FG_TEXT,
            font=("Consolas", 8),
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD,
            height=9,
        )
        self.txt_log.pack(fill=tk.BOTH, expand=True)
        self._append_log("Siap. Klik MULAI BOT untuk jalan.")

    def _toggle_topmost(self) -> None:
        self.root.attributes("-topmost", bool(self.var_topmost.get()))

    def _current_mode(self) -> str:
        return self._mode_labels.get(self.var_mode_label.get(), "warung")

    def _current_minigame(self) -> str:
        return self._minigame_labels.get(self.var_minigame_label.get(), "nasi_kotak")

    def _on_mode_change(self) -> None:
        if self._running:
            return
        mode = self._current_mode()
        if mode == "minigame":
            self.row_minigame.pack(fill=tk.X, pady=(6, 0))
        else:
            self.row_minigame.pack_forget()

        warung_state = tk.NORMAL if mode == "warung" else tk.DISABLED
        self.chk_restock.configure(state=warung_state)
        self.chk_popups.configure(state=warung_state)
        if mode == "laris":
            self._append_log("Mode dipilih: MODE LARIS (klik cepat + auto-scan etalase acak).")
        elif mode == "minigame":
            self._append_log(f"Mode dipilih: MODE MINI GAME ({self.var_minigame_label.get()}).")
        else:
            self._append_log("Mode dipilih: MODE WARUNG (default).")

    def _set_options_state(self, state: str) -> None:
        cmb_state = "disabled" if state == tk.DISABLED else "readonly"
        self.cmb_mode.configure(state=cmb_state)
        self.cmb_minigame.configure(state=cmb_state)
        for w in (self.chk_autofocus, self.chk_dryrun):
            w.configure(state=state)
        if state == tk.NORMAL and self._current_mode() != "warung":
            self.chk_restock.configure(state=tk.DISABLED)
            self.chk_popups.configure(state=tk.DISABLED)
        else:
            self.chk_restock.configure(state=state)
            self.chk_popups.configure(state=state)

    def _append_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, f"[{ts}] {msg}\n")
        self.txt_log.see(tk.END)
        # Keep log compact (max ~300 lines)
        if int(self.txt_log.index("end-1c").split(".")[0]) > 300:
            self.txt_log.delete("1.0", "50.0")
        self.txt_log.configure(state=tk.DISABLED)

    def _set_status_badge(self, state: str, orders: int) -> None:
        self.lbl_orders.configure(text=f"Pesanan dilayani: {orders}")
        if state == "AKTIF":
            self.lbl_status.configure(text="● AKTIF", bg="#166534", fg="#DCFCE7")
        elif state == "PAUSE":
            self.lbl_status.configure(text="● PAUSE", bg="#854D0E", fg="#FEF9C3")
        else:
            self.lbl_status.configure(text="● OFF", bg="#334155", fg=FG_TEXT)
            if self._running:
                self._finish_stopped_ui()

    def _finish_stopped_ui(self) -> None:
        self._running = False
        self.btn_toggle.configure(
            text="▶  MULAI BOT (ON)",
            bg=ACCENT_GREEN,
            fg="#052E16",
            activebackground=ACCENT_GREEN_HOVER,
        )
        self._set_options_state(tk.NORMAL)

    def toggle_bot(self) -> None:
        if not self._running:
            self._start_bot()
        else:
            self._stop_bot()

    def _start_bot(self) -> None:
        self._running = True
        self._stop_event = threading.Event()
        self._set_options_state(tk.DISABLED)
        self.btn_toggle.configure(
            text="■  MATIKAN BOT (OFF)",
            bg=ACCENT_RED,
            fg="#FFFFFF",
            activebackground=ACCENT_RED_HOVER,
        )
        selected_mode = self._current_mode()
        selected_minigame = self._current_minigame()
        if selected_mode == "laris":
            mode_tag = "MODE LARIS (CEPAT)"
        elif selected_mode == "minigame":
            mode_tag = f"MODE MINI GAME - {self.var_minigame_label.get().upper()}"
        else:
            mode_tag = "MODE WARUNG"
        self.lbl_status.configure(text="● STARTING", bg="#1D4ED8", fg="#DBEAFE")
        self._append_log(f"Menyalakan bot [{mode_tag}] & Windows OCR...")

        bot = WarungBot(
            config_path=CONFIG_PATH,
            dry_run=bool(self.var_dryrun.get()),
            debug=False,
            enable_restock=bool(self.var_restock.get()),
            enable_popups=bool(self.var_popups.get()),
            auto_focus=bool(self.var_autofocus.get()),
            mode=selected_mode,
            minigame=selected_minigame,
            stop_event=self._stop_event,
            log_cb=self._log_queue.put,
            status_cb=lambda st, cnt: self._status_queue.put((st, cnt)),
        )

        def runner() -> None:
            orig_stdout = sys.stdout
            writer = _QueueWriter(self._log_queue)
            sys.stdout = writer
            try:
                bot.run(once=False)
            except Exception as exc:
                self._log_queue.put(f"[ERROR] {exc}")
            finally:
                writer.flush()
                sys.stdout = orig_stdout
                self._status_queue.put(("OFF", bot.orders_served))

        self._worker_thread = threading.Thread(target=runner, daemon=True)
        self._worker_thread.start()

    def _stop_bot(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        self._append_log("Menghentikan bot...")
        self._finish_stopped_ui()
        self.lbl_status.configure(text="● OFF", bg="#334155", fg=FG_TEXT)

    def _poll_queues(self) -> None:
        try:
            while True:
                line = self._log_queue.get_nowait()
                self._append_log(line)
        except queue.Empty:
            pass

        try:
            while True:
                st, cnt = self._status_queue.get_nowait()
                self._set_status_badge(st, cnt)
        except queue.Empty:
            pass

        self.root.after(120, self._poll_queues)

    def _on_close(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    WarungBotGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
