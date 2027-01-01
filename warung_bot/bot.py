"""Main automation loop for Warung Life Simulator."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PIL import ImageDraw

from .minigames import create_minigame_handler
from .ocr_worker import WinRTOcrWorker
from .order_parser import (
    OrderItem,
    OrderParser,
    compute_laris_shelf_signature,
    crop_dynamic_order_note,
    crop_laris_order_card,
    crop_order_text,
    crop_region,
    is_laris_order_visible,
    is_order_note_visible,
    scan_laris_shelves,
)
from .popups import PopupHandler
from .restock import RestockManager
from .win32_io import (
    WindowRect,
    click_norm,
    find_game_window,
    focus_window,
    grab_client_image,
    grab_game_viewport,
    is_key_pressed,
    is_window_foreground,
)


class WarungBot:
    def __init__(
        self,
        config_path: Path,
        dry_run: bool = False,
        debug: bool = False,
        enable_restock: bool = True,
        enable_popups: bool = True,
        auto_focus: bool = False,
        mode: str = "warung",
        minigame: str = "nasi_kotak",
        stop_event: Optional[threading.Event] = None,
        log_cb: Optional[Callable[[str], None]] = None,
        status_cb: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self.config_path = config_path
        self.cfg: Dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
        self.mode = mode if mode in ("warung", "laris", "minigame") else "warung"
        self.minigame_id = minigame
        self.minigame_handler = create_minigame_handler(minigame, self.cfg)
        self.dry_run = dry_run
        self.debug = debug
        self.auto_focus = auto_focus
        self.stop_event = stop_event
        self._log_cb = log_cb
        self._status_cb = status_cb

        self.parser = OrderParser(
            self.cfg["items"],
            threshold=int(self.cfg.get("fuzzy_match_threshold", 74)),
        )
        laris_cfg = self.cfg.get("laris", {})
        self.laris_cfg: Dict[str, Any] = laris_cfg
        self.laris_parser = OrderParser(
            laris_cfg.get("items", self.cfg["items"]),
            threshold=72,
        )
        self.popups = PopupHandler(self.cfg)
        if not enable_popups:
            self.popups.enabled = False
        self.restock = RestockManager(self.cfg)
        if not enable_restock:
            self.restock.enabled = False

        self.debug_dir = config_path.parent / "debug"
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self._log_file = self.debug_dir / "bot.log"

        self.paused = False
        self.loop_count = 0
        self.orders_served = 0
        self._last_failed_item: str | None = None
        self._stuck_repeats = 0
        self._last_unparsed_sig: str = ""
        self._last_vp_sig: tuple[int, int, int, int] | None = None
        self._laris_shelf_sig: Any = None
        self._laris_shelf_map: Dict[str, tuple[float, float]] = {}

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        try:
            with self._log_file.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] {msg}\n")
        except Exception:
            pass
        if self._log_cb:
            self._log_cb(msg)
        else:
            print(msg)

    def _notify_status(self, state: str) -> None:
        if self._status_cb:
            self._status_cb(state, self.orders_served)

    @staticmethod
    def _is_idle_note_text(raw_txt: str) -> bool:
        low = (raw_txt or "").lower()
        return any(tok in low for tok in ("nunggu", "unggu", "pembeli", "pembel", "belum ada"))

    @staticmethod
    def _is_garbage_ocr(raw_txt: str) -> bool:
        """Filter icon/transition OCR gibberish like 'O,) e <öoeü.•• oogg' from logs."""
        s = (raw_txt or "").strip()
        if not s:
            return True
        non_space = [c for c in s if not c.isspace()]
        if len(non_space) < 3:
            return True
        ascii_alnum = sum(1 for c in non_space if c.isascii() and (c.isalnum() or c == "/"))
        if (ascii_alnum / len(non_space)) < 0.60:
            return True
        if "/" in s and any(c.isdigit() for c in s):
            return False
        cur_run = 0
        max_run = 0
        for c in s:
            if c.isascii() and c.isalpha():
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
            else:
                cur_run = 0
        return max_run < 3

    def _maybe_idle_restock(self, win: WindowRect, client_img, ocr: WinRTOcrWorker) -> bool:
        """Check red stock badges (< 5) immediately when idle and trigger HP auto-restock."""
        if not self.restock.enabled or not self.restock.is_calibrated():
            return False
        if self.restock.is_on_cooldown():
            return False

        red_items = self.restock.find_red_badge_items(client_img)
        if red_items:
            summary = ", ".join(red_items)
            self._log(f"[STOK<5] Terdeteksi badge merah pada: {summary}")
            self.restock.run_restock(
                win,
                ocr,
                target_items=red_items,
                dry_run=self.dry_run,
                reason=f"badge merah (<5): {summary}",
                log_cb=self._log,
            )
            return True
        return False

    def _save_debug_overlay(self, client_img, orders: List[OrderItem], note_crop) -> None:
        ts = time.strftime("%H%M%S")
        note_crop.save(self.debug_dir / f"note_{ts}.png")
        overlay = client_img.copy()
        draw = ImageDraw.Draw(overlay)
        w, h = overlay.size

        # Draw order note ROI
        reg = self.cfg["regions"]["order_note"]
        draw.rectangle(
            [reg["x1"] * w, reg["y1"] * h, reg["x2"] * w, reg["y2"] * h],
            outline=(255, 215, 0),
            width=3,
        )

        # Draw matched item targets
        for order in orders:
            cx, cy = int(order.pos[0] * w), int(order.pos[1] * h)
            r = 18
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(0, 255, 100), width=4)
            draw.text((cx - 25, cy - 32), f"{order.item_key} x{order.remaining}", fill=(0, 255, 100))

        overlay.save(self.debug_dir / f"overlay_{ts}.png")

    def process_once(self, ocr: WinRTOcrWorker) -> bool:
        win = find_game_window(self.cfg["window_title_contains"])
        if win is None:
            print(f"[WAIT] Jendela '{self.cfg['window_title_contains']}' tidak ditemukan...")
            return False

        if not self.dry_run and not is_window_foreground(win.hwnd):
            if self.auto_focus:
                focus_window(win.hwnd)
                if not is_window_foreground(win.hwnd):
                    if self.loop_count % 10 == 1:
                        self._log("[WAIT] Klik jendela Warung Life Simulator agar fokus.")
                    return False
            else:
                if self.loop_count % 10 == 1:
                    self._log("[WAIT] Jendela game belum aktif (klik game dulu).")
                return False

        raw_win = win
        win, client_img = grab_game_viewport(win)
        vp_sig = (win.left, win.top, win.width, win.height)
        if vp_sig != self._last_vp_sig:
            self._last_vp_sig = vp_sig
            self._log(
                f"[VIEWPORT] raw=({raw_win.left},{raw_win.top},{raw_win.width}x{raw_win.height}) "
                f"-> hud=({win.left},{win.top},{win.width}x{win.height})"
            )

        if self.mode == "laris":
            return self._process_laris_frame(win, client_img, ocr)

        if self.mode == "minigame":
            acted = self.minigame_handler.process_frame(
                win,
                client_img,
                ocr,
                dry_run=self.dry_run,
                log_cb=self._log,
            )
            if acted and not self.dry_run:
                self.orders_served += 1
            return acted

        # Prioritas 1: tutup popup pilihan (misal mini-game tip -> klik "Nanti saja")
        if self.popups.handle_if_present(client_img, win, ocr, dry_run=self.dry_run):
            return True

        note_cfg = self.cfg["regions"]["order_note"]
        visible, yellow_ratio = is_order_note_visible(client_img, note_cfg)

        if not visible:
            self._stuck_repeats = 0
            return self._maybe_idle_restock(win, client_img, ocr)

        note_crop = crop_dynamic_order_note(client_img, note_cfg)
        text_crop = crop_order_text(note_crop)
        deskew = float(note_cfg.get("deskew_deg", -2.0))

        # Pass 1: clean RGB upscaled (preserves orange 0/1 counters on yellow paper)
        ocr_res = ocr.recognize_image(
            text_crop,
            scale=2.6,
            deskew_deg=deskew,
            high_contrast=False,
        )
        raw_txt = (ocr_res.get("text") or "").strip()

        # Sticky note showing "Menunggu pembeli..." means IDLE (no active customer)
        if self._is_idle_note_text(raw_txt):
            self._stuck_repeats = 0
            self._last_unparsed_sig = ""
            return self._maybe_idle_restock(win, client_img, ocr)

        orders = self.parser.parse(ocr_res)

        # Pass 2 fallback: grayscale high-contrast on full sticky note + 1.1x scale for 2-column notes
        if not orders or self.parser.has_unmatched_pending_counter(ocr_res, orders):
            ocr_res2 = ocr.recognize_image(
                note_crop,
                scale=2.6,
                deskew_deg=deskew,
                high_contrast=True,
            )
            orders2 = self.parser.parse(ocr_res2)
            if len([o for o in orders2 if o.remaining > 0]) > len([o for o in orders if o.remaining > 0]):
                orders = orders2
                ocr_res = ocr_res2

        # Pass 2a: if no pending items or no real '/' counters were found, run a fast 1.0x pass
        # where Windows OCR preserves isolated 2-column '0/1' / '1/1' counters reliably.
        has_real_counters = any(
            o.done > 0 or o.total > 1 or "/" in o.raw_text for o in orders
        )
        has_pending = any(o.remaining > 0 for o in orders)
        if not orders or not has_pending or not has_real_counters:
            ocr_1x = ocr.recognize_image(
                text_crop,
                scale=1.0,
                deskew_deg=deskew,
                high_contrast=False,
            )
            orders_1x = self.parser.parse(ocr_1x)
            pending_1x = [o for o in orders_1x if o.remaining > 0]
            if orders_1x and (
                (not has_pending and len(pending_1x) > 0)
                or len(orders_1x) > len(orders)
                or (not has_real_counters and any(o.done > 0 for o in orders_1x))
            ):
                orders = orders_1x
                ocr_res = ocr_1x

        # Pass 2b: untuk pesanan panjang (4-8+ item), kertas kuning memanjang ke bawah;
        # baca bagian bawah kertas secara terpisah agar item #4 ke bawah tidak terlewat OCR.
        if note_crop.height > note_crop.width * 1.15:
            tw, th = text_crop.size
            bot_strip = text_crop.crop((0, int(th * 0.42), tw, th))
            ocr_bot = ocr.recognize_image(
                bot_strip,
                scale=2.4,
                deskew_deg=deskew,
                high_contrast=False,
            )
            bot_orders = self.parser.parse(ocr_bot)
            if not [o for o in bot_orders if o.remaining > 0]:
                nw, nh = note_crop.size
                bot_hc = ocr.recognize_image(
                    note_crop.crop((0, int(nh * 0.42), nw, nh)),
                    scale=2.4,
                    deskew_deg=deskew,
                    high_contrast=True,
                )
                bot_orders2 = self.parser.parse(bot_hc)
                if len([o for o in bot_orders2 if o.remaining > 0]) > len([o for o in bot_orders if o.remaining > 0]):
                    bot_orders = bot_orders2

            existing_keys = {o.item_key for o in orders}
            for bo in bot_orders:
                if bo.item_key not in existing_keys:
                    orders.append(bo)
                    existing_keys.add(bo.item_key)

        # Pass 3 fallback: jika masih ada 0/N yang tidak terbaca namanya (misal '2 GB'), baca dialog pembeli!
        if self.parser.has_unmatched_pending_counter(ocr_res, orders):
            dlg_cfg = self.cfg.get("regions", {}).get(
                "dialogue_box",
                {"x1": 0.400, "y1": 0.555, "x2": 0.600, "y2": 0.765},
            )
            dlg_crop = crop_region(client_img, dlg_cfg)
            dlg_ocr = ocr.recognize_image(dlg_crop, scale=2.0, deskew_deg=0.0, high_contrast=False)
            done_or_matched = {o.item_key for o in orders}
            dlg_orders = self.parser.parse_dialogue(dlg_ocr, exclude_keys=done_or_matched)
            if dlg_orders:
                self._log(
                    "[DIALOG] Fallback terbaca: "
                    + ", ".join(f"{o.item_key} x{o.remaining}" for o in dlg_orders)
                )
                orders.extend(dlg_orders)

        if self.debug:
            self._save_debug_overlay(client_img, orders, note_crop)
            self._log(f"[DEBUG] yellow={yellow_ratio:.2f} | raw OCR={ocr_res.get('text', '').splitlines()}")

        pending = [o for o in orders if o.remaining > 0]
        if not pending:
            raw_txt = (ocr_res.get("text") or "").strip()
            if self._is_idle_note_text(raw_txt):
                self._stuck_repeats = 0
                self._last_unparsed_sig = ""
                return self._maybe_idle_restock(win, client_img, ocr)
            if "PERMAINAN" in raw_txt.upper() or "DIJEDA" in raw_txt.upper():
                if self._last_unparsed_sig != "PAUSED":
                    self._log("[PAUSED] Game sedang dijeda (PERMAINAN DIJEDA). Klik Lanjutkan di game.")
                    self._last_unparsed_sig = "PAUSED"
            elif raw_txt and raw_txt != self._last_unparsed_sig:
                if not self._is_garbage_ocr(raw_txt):
                    self._log(f"[OCR] Terbaca di PESANAN tapi belum cocok: {raw_txt!r}")
                self._last_unparsed_sig = raw_txt
            return False

        self._last_unparsed_sig = ""

        # Baca stok aktual (sisa) di etalase untuk setiap item pesanan
        shelf_stocks: Dict[str, Optional[int]] = {}
        low_after_order: List[str] = []
        restock_below = self.restock.restock_below

        summary_parts: List[str] = []
        for o in pending:
            if o.category == "konter_pulsa":
                # Konter Pulsa (Top-up DANA, 2 GB, 5 GB, 10 GB) selalu tersedia & tidak punya stok
                summary_parts.append(f"{o.item_key} ({o.done}/{o.total})")
                continue
            stock = self.restock.read_item_stock(client_img, ocr, o.item_key)
            shelf_stocks[o.item_key] = stock
            if stock is not None:
                summary_parts.append(f"{o.item_key} ({o.done}/{o.total}, sisa {stock})")
                est_after = max(0, stock - o.remaining)
                if stock < restock_below or est_after < restock_below:
                    low_after_order.append(o.item_key)
            else:
                summary_parts.append(f"{o.item_key} ({o.done}/{o.total})")

        self._log("[PESANAN] " + ", ".join(summary_parts))

        # Prioritas: bila stok barang pesanan < 6, utamakan RESTOK DAHULU sebelum melayani pesanan!
        if (
            low_after_order
            and self.restock.enabled
            and self.restock.is_calibrated()
            and not self.restock.is_on_cooldown()
        ):
            low_keys = list(dict.fromkeys(low_after_order))
            low_str = ", ".join(f"{k}(sisa {shelf_stocks.get(k)})" for k in low_keys)
            self._log(f"[STOK<{restock_below}] Utamakan restok dulu sebelum layani pesanan: {low_str}")
            self.restock.run_restock(
                win,
                ocr,
                target_items=low_keys,
                dry_run=self.dry_run,
                reason=f"stok<{restock_below}: {low_str}",
                log_cb=self._log,
            )
            return True

        click_delay = float(self.cfg.get("click_delay_sec", 0.50))
        between_items_delay = float(self.cfg.get("between_items_delay_sec", 0.50))
        for idx, order in enumerate(pending):
            sx, sy = win.norm_to_screen(*order.pos)
            if self.dry_run:
                self._log(
                    f"  [DRY-RUN] Akan klik '{order.item_key}' [{order.category}] "
                    f"sebanyak {order.remaining}x di ({sx}, {sy}) [match={order.score:.0f}%]"
                )
            else:
                self._log(f"  -> Klik {order.item_key} x{order.remaining} di ({sx}, {sy})")
                click_norm(win, order.pos[0], order.pos[1], clicks=order.remaining, delay_sec=click_delay)
                if idx + 1 < len(pending):
                    time.sleep(between_items_delay)

        if self.dry_run:
            return True

        time.sleep(float(self.cfg.get("post_order_cooldown_sec", 0.8)))

        # Verify whether an item failed to decrease (usually means stock == 0)
        after_img = grab_client_image(win)
        still_visible, _ = is_order_note_visible(after_img, note_cfg)
        if not still_visible:
            self.orders_served += 1
            self._stuck_repeats = 0
            self._log(f"[OK] Pesanan selesai! Total dilayani sesi ini: {self.orders_served}")
            return True

        # Order still open — check if same item is stuck (empty stock)
        after_note = crop_dynamic_order_note(after_img, note_cfg)
        after_ocr = ocr.recognize_image(
            crop_order_text(after_note),
            scale=2.6,
            deskew_deg=float(note_cfg.get("deskew_deg", -2.0)),
            high_contrast=False,
        )
        after_pending = [o for o in self.parser.parse(after_ocr) if o.remaining > 0]
        if not after_pending:
            after_ocr2 = ocr.recognize_image(
                after_note,
                scale=2.6,
                deskew_deg=float(note_cfg.get("deskew_deg", -2.0)),
                high_contrast=True,
            )
            after_pending = [o for o in self.parser.parse(after_ocr2) if o.remaining > 0]
        if after_pending:
            stuck_sig = "|".join(f"{o.item_key}:{o.remaining}" for o in after_pending)
            if stuck_sig == self._last_failed_item:
                self._stuck_repeats += 1
            else:
                self._last_failed_item = stuck_sig
                self._stuck_repeats = 1

            if self._stuck_repeats >= 2:
                # Kecualikan item konter_pulsa (Top-up DANA, 2/5/10 GB) karena selalu tersedia
                missing_keys = [o.item_key for o in after_pending if o.category != "konter_pulsa"]
                if missing_keys:
                    missing_names = ", ".join(missing_keys)
                    self._log(f"[WARN] Item tidak berkurang (kemungkinan stok habis): {missing_names}")
                    # Bypass global 25s cooldown for confirmed stuck/empty items (keep 4s safety floor)
                    if self.restock.enabled and not self.restock.is_on_cooldown(override_sec=4.0):
                        self.restock.run_restock(
                            win,
                            ocr,
                            target_items=missing_keys,
                            dry_run=self.dry_run,
                            reason=f"habis: {missing_names}",
                            log_cb=self._log,
                        )
                self._stuck_repeats = 0
        return True

    def _ensure_laris_shelf_map(self, client_img, ocr: WinRTOcrWorker, force: bool = False) -> None:
        """Auto-map all 20 shuffled Mode Laris shelf slots once per match (cached via per-slot signature)."""
        sig = compute_laris_shelf_signature(client_img)
        need_scan = force or not self._laris_shelf_map or self._laris_shelf_sig is None
        if not need_scan and self._laris_shelf_sig is not None:
            # Only re-scan if >= 4 out of 20 slots changed simultaneously (ignores 1-2 clicked card animations!)
            slot_diffs = abs(sig - self._laris_shelf_sig).mean(axis=1)
            if int((slot_diffs >= 16.0).sum()) >= 4:
                need_scan = True
        if not need_scan:
            return

        mapped = scan_laris_shelves(client_img, ocr, self.laris_parser)
        if len(mapped) >= 6:
            self._laris_shelf_map = mapped
            self._laris_shelf_sig = sig
            self._log(f"[LARIS] Etalase acak dipetakan otomatis ({len(mapped)}/20 item terdeteksi).")

    def _process_laris_frame(self, win: WindowRect, client_img, ocr: WinRTOcrWorker) -> bool:
        """Turbo order-click loop for Mode Laris (zero restock/popup overhead, auto-maps shuffled shelves)."""
        visible, _ = is_laris_order_visible(client_img, self.laris_cfg)
        if not visible:
            self._last_unparsed_sig = ""
            return False

        # Auto-detect shuffled shelves once per match (~0.8s first time, cached thereafter)
        self._ensure_laris_shelf_map(client_img, ocr)

        card_crop = crop_laris_order_card(client_img, self.laris_cfg)
        # If no dark-navy pending text pixels remain inside the card's inner text core
        # after erasing green '1/1 ✓' rows, the order is already 100% done!
        import numpy as np
        carr = np.asarray(card_crop, dtype=np.int16)
        core = carr[2:max(3, carr.shape[0] - 4), 2:max(3, carr.shape[1] - 8)]
        dark_px = int(((core[:, :, 0] < 145) & (core[:, :, 1] < 145) & (core[:, :, 2] < 165)).sum())
        if dark_px < 25:
            self._last_unparsed_sig = ""
            return False

        ocr_res = ocr.recognize_image(
            card_crop,
            scale=2.2,
            deskew_deg=0.0,
            high_contrast=False,
        )
        orders = self.laris_parser.parse(ocr_res)
        pending = [o for o in orders if o.remaining > 0]

        # Fast fallback: speech bubble next to customer portrait (ONLY if dark pending rows exist on card)
        if not pending or self.laris_parser.has_unmatched_pending_counter(ocr_res, orders):
            sb_cfg = self.laris_cfg.get(
                "speech_bubble",
                {"x1": 0.555, "y1": 0.215, "x2": 0.725, "y2": 0.335},
            )
            sb_ocr = ocr.recognize_image(
                crop_region(client_img, sb_cfg),
                scale=2.0,
                deskew_deg=0.0,
                high_contrast=False,
            )
            done_or_matched = {o.item_key for o in orders}
            sb_orders = self.laris_parser.parse_dialogue(sb_ocr, exclude_keys=done_or_matched)
            if sb_orders:
                orders.extend(sb_orders)
                pending = [o for o in orders if o.remaining > 0]

        if not pending:
            raw_txt = (ocr_res.get("text") or "").strip()
            if raw_txt and raw_txt != self._last_unparsed_sig:
                self._log(f"[LARIS:OCR] Belum cocok: {raw_txt!r}")
                self._last_unparsed_sig = raw_txt
            return False

        # If any ordered item wasn't in our cached shelf map yet, force 1 quick re-scan
        if any(o.item_key not in self._laris_shelf_map for o in pending):
            self._ensure_laris_shelf_map(client_img, ocr, force=True)

        self._last_unparsed_sig = ""
        summary = ", ".join(f"{o.item_key} ({o.done}/{o.total})" for o in pending)
        self._log(f"[LARIS] {summary}")

        click_delay = float(self.laris_cfg.get("click_delay_sec", 0.03))
        between_delay = float(self.laris_cfg.get("between_items_delay_sec", 0.02))
        for idx, order in enumerate(pending):
            target_pos = self._laris_shelf_map.get(order.item_key, order.pos)
            sx, sy = win.norm_to_screen(*target_pos)
            if self.dry_run:
                self._log(f"  [DRY-RUN] Klik {order.item_key} x{order.remaining} di ({sx}, {sy})")
            else:
                click_norm(win, target_pos[0], target_pos[1], clicks=order.remaining, delay_sec=click_delay)
                if idx + 1 < len(pending) and between_delay > 0:
                    time.sleep(between_delay)

        if self.dry_run:
            return True

        self.orders_served += 1
        time.sleep(float(self.laris_cfg.get("post_order_cooldown_sec", 0.08)))
        return True

    def run(self, once: bool = False) -> None:
        hotkeys = self.cfg.get("hotkeys", {})
        pause_vk = int(hotkeys.get("pause_vk", 119))  # F8
        stop_vk = int(hotkeys.get("stop_vk", 120))  # F9
        pause_lbl = hotkeys.get("pause_label", "F8")
        stop_lbl = hotkeys.get("stop_label", "F9")
        if self.mode == "laris":
            interval = float(self.laris_cfg.get("loop_interval_sec", 0.05))
            mode_label = "MODE LARIS (TURBO)"
        elif self.mode == "minigame":
            interval = float(self.minigame_handler.loop_interval_sec)
            mode_label = f"MODE MINI GAME ({self.minigame_id})"
        else:
            interval = float(self.cfg.get("loop_interval_sec", 0.45))
            mode_label = "MODE WARUNG (DEFAULT)"
        print("=" * 60)
        print("  Warung Life Simulator Auto-Bot")
        print(f"  Mode Game  : {mode_label}")
        print(f"  Eksekusi   : {'DRY-RUN (tanpa klik)' if self.dry_run else 'LIVE AUTO-CLICK'}")
        if self.mode == "warung":
            print(f"  Auto-Restok: {'AKTIF' if self.restock.enabled else 'NONAKTIF'}")
        print(f"  Hotkey     : [{pause_lbl}] Pause/Resume | [{stop_lbl}] Stop | Ctrl+C Stop")
        print("=" * 60)

        with WinRTOcrWorker(language=self.cfg.get("ocr_language", "en-US")) as ocr:
            self._log("[READY] Windows OCR siap. Menunggu jendela Warung Life Simulator...")
            self._notify_status("AKTIF")
            try:
                while True:
                    if self.stop_event is not None and self.stop_event.is_set():
                        self._log("[STOP] Bot dimatikan dari GUI.")
                        break

                    if is_key_pressed(stop_vk):
                        self._log(f"[STOP] Tombol {stop_lbl} ditekan. Bot berhenti.")
                        break

                    if is_key_pressed(pause_vk):
                        self.paused = not self.paused
                        state = "PAUSE" if self.paused else "AKTIF"
                        self._log(f"[{state}] Bot di-{state.lower()} (tekan {pause_lbl} lagi untuk toggle).")
                        self._notify_status(state)
                        time.sleep(0.4)

                    if not self.paused:
                        self.loop_count += 1
                        self.process_once(ocr)
                        self._notify_status("AKTIF")
                        if once:
                            break

                    time.sleep(interval)
            except KeyboardInterrupt:
                self._log("[STOP] Dihentikan lewat Ctrl+C.")
            finally:
                self._notify_status("OFF")
