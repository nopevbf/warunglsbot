# Changelog

All notable changes to **Warung Life Simulator Auto-Bot** are documented in this file.

This project adheres to [Semantic Versioning 2.0.0](https://semver.org/).

## [0.6.5] - 2027-01-01

### Fixed
- Use a 5-second-cached `PrintWindow(..., PW_RENDERFULLCONTENT)` probe in `grab_game_viewport()` (`warung_bot/win32_io.py`) to measure Google Play Games' title bar (`45px`) and left/right sidebar (`81px`) offsets directly from the game's compositor buffer—completely immune to the always-on-top `gui.py` window overlapping the left sidebar (which previously broke `left_bar` detection and shifted all shelf, Konter Pulsa, stock-badge, and `STOK` clicks 40px to the left).
- Parse OCR denominator glitches like `0/:`, `0/!`, and `0/i` as `0/1` in `warung_bot/order_parser.py` (fixes `2 GB 0/:` being skipped).
- Log `[VIEWPORT]` alignment once per session/resize in `warung_bot/bot.py`, use `grab_client_image(win)` directly for post-click verification on the already-aligned viewport, and display the live `VERSION` file in `gui.py`'s window title.

## [0.6.4] - 2027-01-01

### Fixed
- Skip the 1–2px bright Windows 11 active-window focus border (`range(3, ...)`) when scanning `top_bar`, `left_bar`, and `right_bar` in `compute_game_viewport()` (`warung_bot/win32_io.py`), preventing foreground captures from aborting bar detection at row/col `0` (which left the `44px` title bar and `81px` sidebar unstripped and shifted `BELANJA ONLINE` detection + shelf clicks upward/leftward).
- Add a `0.9s` retry wait and slightly wider tab tolerance in `RestockManager.is_belanja_online_open()` so `BELANJA ONLINE` is reliably detected even if the HP modal finishes animating slightly slowly.

## [0.6.3] - 2027-01-01

### Fixed
- Fix off-center shelf clicks, misread stock badges (e.g., `Telur` stock `11` misread as `5`), false red-badge alerts (`Sayuran`, `Ciki`, `Biskuit`, `Roti`, `Soda`), and missed `STOK` clicks when Google Play Games' collapsible left sidebar (`~81px`) is open: `compute_game_viewport()` in `warung_bot/win32_io.py` now strips dark neutral bars on the top, left, and right edges instead of assuming excess width is centered symmetrically.
- Add an `is_belanja_online_open()` visual guard in `RestockManager.run_restock()` so the bot aborts cleanly instead of clicking `+5`/checkout on the Warung screen if the HP `BELANJA ONLINE` modal fails to open.

## [0.6.2] - 2027-01-01

### Fixed
- Fix auto-restock when stock is `< 2` (or empty/`0`): detect the yellow **`Lengkapi stok (min. 2 tiap barang)`** banner in `BELANJA ONLINE`, click it first before clicking **`+5` x2**, and dynamically shift `shop_cards` / `+5` Y-coordinates (`+0.061`) whenever the banner remains visible so product cards and `+5` buttons are never missed.

## [0.6.1] - 2027-01-01

### Fixed
- Bypass the global 25s restock cooldown (with a `4s` safety floor via `RestockManager.is_on_cooldown(override_sec=4.0)`) when an item is confirmed stuck/empty (`_stuck_repeats >= 2`), preventing Mode Warung from repeatedly clicking out-of-stock items like `Mie rebus` / `Kopi sachet` / `Permen` after a prior restock.
- Use `crop_dynamic_order_note()` + `crop_order_text()` (with RGB + high-contrast fallback) in post-click stuck verification instead of the static short-note crop.
- Restrict the `1.0x` OCR fallback (`Pass 2a`) to frames with missing/no-pending/no-real-counter results instead of running on every 1-item order.
- Route `RestockManager.run_restock()` messages through `log_cb` so full `[RESTOK]` details are recorded in `debug/bot.log`.

## [0.6.0] - 2027-01-01

### Added
- Add **`Pesanan Giska`** (`PesananGiskaHandler`, `--minigame pesanan_giska`) to the **Mode Mini Game** dropdown for **Packing Pesanan Mba Giska**:
  - Reads the white product name inside the left dark-navy pill (e.g., `MINYAK GORENG`), classifies it via the configurable cheat sheet in `config.json` (`kecil`: kopi sachet, rinso, sunlight, obat, permen; `sedang`: minyak goreng, sirup, biskuit; `besar`: gas melon, galon, beras), and clicks the fixed right-side **`KECIL` / `SEDANG` / `BESAR`** button immediately with zero right-side OCR overhead.

## [0.5.2] - 2027-01-01

### Changed
- Update Mode Warung auto-restock (`warung_bot/restock.py`, `config.json`) to click **`+5` twice** (`plus5_clicks: 2`, adding `+10` units per restocked item with `0.35s` delay between clicks).
- Document known auto-restock issue in `README.md` (when stock is empty/`0` or `= 2`, auto-restock currently does not trigger reliably).

## [0.5.1] - 2027-01-01

### Added
- Add **`terima_borongan`** popup rule in Mode Warung (`config.json`) to automatically click **`Terima`** when a **PESANAN BORONGAN** modal (`Tolak halus` / `Terima`) appears.

### Fixed
- Support **2-column yellow `PESANAN` sticky notes** (e.g., 6-item grid where counters `✓ 1/1` / `0/1` sit directly below each item name in left & right columns) via automatic 2-column detection in `OrderParser._parse_from_words()`, compact `011`/`111` counter parsing, wider left text crop (`16%`), and a fast `1.0x` OCR fallback pass in `WarungBot`.
- Suppress noisy gibberish OCR logs (such as `'O,) e <öoeü.•• oogg'`) via `WarungBot._is_garbage_ocr()`.

## [0.5.0] - 2027-01-01

### Added
- Add **`Pesanan Asep`** (`PesananAsepHandler`, `--minigame pesanan_asep`) to the **Mode Mini Game** dropdown for **Antar Pesanan Kang Asep**:
  - Detects the left yellow `UNTUK: <NAMA>` banner + 4 fixed right-side house/recipient cards (`BU IDA`, `NENEK SUMI`, `ABAH KARTA`, `PAK RT`, etc.).
  - Scans and caches the 4 fixed right-side buttons once per round so every subsequent click only runs 1 tiny OCR pass on the left yellow banner (~46ms) with turbo timings (`0.03s` loop, `0.02s` click delay, `0.09s` cooldown).

## [0.4.0] - 2026-12-31

### Added
- Add **`Sembako`** (`SembakoHandler`, `--minigame sembako`) to the **Mode Mini Game** dropdown for **Bagi Sembako Bareng Pak RT**: reads the changing recipient name on the left `KARTU SEMBAKO RT 05` card (e.g., `ABAH KARTA`), scans all 4 shuffled right-side checklist buttons (`MBA GISKA`, `ABAH KARTA`, `NENEK SUMI`, `BU IDA`, etc.) in a single OCR pass, and clicks the matching recipient automatically.

## [0.3.0] - 2026-12-31

### Added
- Add **Mode Mini Game** (`--mode minigame`) in the GUI dropdown (`gui.py`) and CLI (`main.py`), with a conditional second dropdown (**MINI GAME**) that appears only when Mode Mini Game is selected.
- Add the first mini-game handler **`Nasi Kotak`** (`warung_bot/minigames.py`, `NasiKotakHandler`) for **Siapkan Nasi Kotak Jumat Berkah**: reads the changing target item + quantity on the left white receipt (e.g., `1x TELUR`), reads all 4 shuffled right-side option buttons (`SAYUR`, `MI GORENG`, `TELUR`, `NASI`) in a single OCR pass, and clicks the matching button automatically.

## [0.2.3] - 2026-12-31

### Fixed
- Expand Mode Laris `order_card.max_y2` to `0.900` (and `x2` to `0.518`) so 5–6 item **BORONGAN** orders are never cut off at the bottom row.
- Fix premature downward-scan cutoff on wide Mode Laris rows (such as `Granita Cappucino 1/1 ✓`) by checking white left/right card margins (`left_cov` + `right_cov`) alongside relaxed `0.25` row coverage.

## [0.2.2] - 2026-12-31

### Fixed
- Erase completed green `1/1 ✓` rows on the Mode Laris white `PESANAN` card before OCR (`crop_laris_order_card`), eliminating repeated clicks on already-completed items and preventing green checkmark icons from interfering with pending rows like `Gula 1/4`.
- Skip speech-bubble fallback when no dark-navy pending pixels remain inside the Mode Laris card core (all rows already completed).
- Fix false Mode Laris shelf re-scans during single-card click animations by requiring at least 4 of 20 slots to change simultaneously before re-scanning.

## [0.2.1] - 2026-12-31

### Changed
- Replace GUI mode radio buttons with a compact readonly dropdown (`ttk.Combobox`) to switch between **Mode Warung (Default)** and **Mode Laris (Cepat)**.
- Add automatic 2-panel shelf OCR scanner (`scan_laris_shelves`) with visual fingerprint caching (`compute_laris_shelf_signature`) so Mode Laris dynamically maps all 20 shuffled shelf slots once per match (~0.8s) and reuses the cached live coordinates at zero OCR overhead for the rest of the round.

## [0.2.0] - 2026-12-31

### Added
- Add **Mode Laris (Cepat / Turbo)** (`--mode laris`) for the 1-minute speed-battle layout with all 20 Mode Laris shelf coordinates (`DAPUR` & `MINUMAN & JAJAN`, including `Minyak Goreng` and `Es Krim`), dynamic white `PESANAN` card detector, speech-bubble fallback, and ultra-fast click delays (`0.03s` click delay, `0.05s` loop interval, zero restock/popup overhead).
- Add 2-mode selector directly in the floating GUI (`gui.py`) to switch between **Mode Warung (Default)** and **Mode Laris (Cepat)**.

## [0.1.0] - 2026-12-31

### Added
- Add modular Windows desktop automation bot (`warung_bot/`) for **Warung Life Simulator** on Google Play Games PC (`crosvm`) using Win32 `SendInput`, Pillow, NumPy, RapidFuzz, and built-in Windows 11 `Windows.Media.Ocr`.
- Add compact floating ON/OFF desktop GUI (`gui.py`, `run_gui.bat`, `run_gui.ps1`) with live log viewer, order counter, and toggles for Auto-Restok, Popup Handler, Dry-Run, and Auto-Focus.
- Add Google Play Games (`crosvm`) 16:9 HUD viewport auto-alignment that strips the black title bar so clicks remain accurate when moving or resizing the game window.
- Add sticky-note `PESANAN` order parser with 2-line wrapped name support, customer dialogue fallback for Konter Pulsa (`Top-up DANA 50 ribu`, `2 GB`, `5 GB`, `10 GB`), dynamic downward expansion for long orders (4–8+ items), and configurable `0.5s` delay between order clicks.
- Add HP Auto-Restok workflow (`STOK` -> `Belanja lewat HP` -> `+5` -> `Checkout` -> `Lanjut: Pilih Kurir` -> `Reguler` default or keep pre-selected `Instan` -> `Bayar` -> `neobank` -> `Ya, bayar` -> `TUTUP HP`) with relaxed per-step transition delays.
- Add shelf stock badge OCR with inner circular disc masking to prevent white outer ring false `0` reads, excluding `konter_pulsa` items, and prioritizing restock before serving when ordered item stock is `< 6`.
- Add shift-proof popup auto-handler prioritizing `CICIL 0%` (dynamic blue-button bounding-box detection), `Kasih utang`, and `Nanti saja`.
- Add calibration CLI (`calibrate.py`) and automated self-test suite (`test_self.py`).
