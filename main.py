"""CLI entrypoint for Warung Life Simulator Auto-Bot."""

from __future__ import annotations

import argparse
from pathlib import Path

from warung_bot.bot import WarungBot


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bot otomatis Warung Life Simulator (Pesanan, Konter Pulsa & DANA, Auto Restok)."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).parent / "config.json",
        help="Path ke file config.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Hanya baca PESANAN dan tampilkan rencana klik tanpa menggerakkan mouse.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Jalankan 1 kali deteksi lalu keluar.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Simpan crop sticky note dan overlay debug ke folder debug/.",
    )
    parser.add_argument(
        "--no-restock",
        action="store_true",
        help="Matikan fitur auto-restok.",
    )
    parser.add_argument(
        "--auto-focus",
        action="store_true",
        help="Otomatis fokuskan jendela game sebelum klik.",
    )
    parser.add_argument(
        "--mode",
        choices=["warung", "laris", "minigame"],
        default="warung",
        help="Pilih mode: 'warung' (default), 'laris' (klik cepat), atau 'minigame'.",
    )
    parser.add_argument(
        "--minigame",
        choices=["nasi_kotak", "sembako", "pesanan_asep", "pesanan_giska"],
        default="nasi_kotak",
        help="Pilih mini game saat --mode minigame (default: nasi_kotak).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    bot = WarungBot(
        config_path=args.config,
        dry_run=args.dry_run,
        debug=args.debug,
        enable_restock=not args.no_restock,
        auto_focus=args.auto_focus,
        mode=args.mode,
        minigame=args.minigame,
    )
    bot.run(once=args.once)


if __name__ == "__main__":
    main()
