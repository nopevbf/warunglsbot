"""Interactive calibration and visual verification helper for Warung Life Auto-Bot."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Tuple

from PIL import ImageDraw

from warung_bot.win32_io import (
    WindowRect,
    find_game_window,
    focus_window,
    get_cursor_pos,
    grab_game_viewport,
)

CONFIG_PATH = Path(__file__).parent / "config.json"


def _load_cfg() -> Dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _save_cfg(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _capture_point(win: WindowRect, prompt: str) -> Tuple[float, float]:
    input(f"\n>> {prompt}\n   Arahkan kursor mouse ke target, lalu tekan [ENTER] di terminal ini...")
    mx, my = get_cursor_pos()
    rx, ry = win.screen_to_norm(mx, my)
    print(f"   Tersimpan: screen=({mx}, {my}) -> norm=({rx}, {ry})")
    return rx, ry


def cmd_preview(cfg: Dict[str, Any]) -> None:
    win = find_game_window(cfg["window_title_contains"])
    if not win:
        raise SystemExit(f"Jendela '{cfg['window_title_contains']}' tidak ditemukan.")
    focus_window(win.hwnd)
    win, img = grab_game_viewport(win)
    draw = ImageDraw.Draw(img)
    w, h = img.size

    # Draw order note ROI
    reg = cfg["regions"]["order_note"]
    draw.rectangle(
        [reg["x1"] * w, reg["y1"] * h, reg["x2"] * w, reg["y2"] * h],
        outline=(255, 215, 0),
        width=3,
    )

    # Draw all shelf + pulsa items
    colors = {
        "dapur": (0, 255, 128),
        "minuman_camilan": (0, 200, 255),
        "konter_pulsa": (255, 100, 255),
    }
    for name, meta in cfg["items"].items():
        rx, ry = meta["pos"]
        cx, cy = int(rx * w), int(ry * h)
        col = colors.get(meta["category"], (255, 255, 255))
        draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], fill=col, outline=(0, 0, 0), width=2)
        draw.text((cx - 20, cy + 10), name[:10], fill=col)

    # Draw UI buttons
    for btn_name, (rx, ry) in cfg["ui_buttons"].items():
        cx, cy = int(rx * w), int(ry * h)
        draw.rectangle([cx - 10, cy - 10, cx + 10, cy + 10], outline=(255, 80, 80), width=3)
        draw.text((cx - 18, cy - 22), btn_name, fill=(255, 80, 80))

    out_dir = CONFIG_PATH.parent / "debug"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "calibration_preview.png"
    img.save(out_path)
    print(f"[OK] Preview kalibrasi disimpan di: {out_path}")


def cmd_restock(cfg: Dict[str, Any]) -> None:
    win = find_game_window(cfg["window_title_contains"])
    if not win:
        raise SystemExit(f"Jendela '{cfg['window_title_contains']}' tidak ditemukan.")

    print("=== Kalibrasi Menu STOK (Auto-Restok) ===")
    print("Buka dulu menu STOK di dalam game Warung Life Simulator.")
    btn_restock = _capture_point(win, "Arahkan mouse ke tombol 'Restok Semua' / 'Beli' di menu STOK")
    btn_close = _capture_point(win, "Arahkan mouse ke tombol 'Tutup (X)' menu STOK")

    cfg["restock"]["restock_all_button"] = [btn_restock[0], btn_restock[1]]
    cfg["restock"]["close_stok_button"] = [btn_close[0], btn_close[1]]
    _save_cfg(cfg)
    print("[OK] Koordinat auto-restok berhasil disimpan ke config.json!")


def cmd_add_item(cfg: Dict[str, Any], name: str, category: str) -> None:
    win = find_game_window(cfg["window_title_contains"])
    if not win:
        raise SystemExit(f"Jendela '{cfg['window_title_contains']}' tidak ditemukan.")
    pos = _capture_point(win, f"Arahkan mouse ke ikon item baru '{name}'")
    cfg["items"][name] = {
        "category": category,
        "pos": [pos[0], pos[1]],
        "aliases": [name.lower()],
    }
    _save_cfg(cfg)
    print(f"[OK] Item '{name}' ({category}) berhasil ditambahkan di {pos}!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tool kalibrasi Warung Life Auto-Bot")
    parser.add_argument("--preview", action="store_true", help="Simpan overlay preview semua titik koordinat.")
    parser.add_argument("--restock", action="store_true", help="Kalibrasi tombol di dalam menu STOK.")
    parser.add_argument("--add-item", type=str, help="Tambahkan item baru (misal saat naik level warung).")
    parser.add_argument(
        "--category",
        type=str,
        default="dapur",
        choices=["dapur", "minuman_camilan", "konter_pulsa"],
        help="Kategori untuk --add-item.",
    )
    args = parser.parse_args()
    cfg = _load_cfg()

    if args.preview:
        cmd_preview(cfg)
    elif args.restock:
        cmd_restock(cfg)
    elif args.add_item:
        cmd_add_item(cfg, args.add_item, args.category)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
