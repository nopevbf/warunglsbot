# AGENTS.md — Warung Life Simulator Auto-Bot (`warunglsbot`)

> **WAJIB DIBACA AGENT SEBELUM MENGUBAH KODE ATAU `config.json`.**
> Dokumen ini menyimpan baseline stabil terbaru, aturan koordinat/viewport yang sudah terverifikasi, serta batasan agar perubahan baru tidak merusak fitur yang sudah jalan.

- **Versi baseline stabil:** `v0.6.5` (commit `91e7738`, branch `main`)
- **Repo:** `https://github.com/nopevbf/warunglsbot.git`
- **Lokasi lokal:** `D:\Project\2026\warunglife`
- **Target game:** Warung Life Simulator - Exoverlord di **Google Play Games PC (`crosvm`)**
- **Layar / DPI:** Windows 11, `2560×1440` (per-monitor DPI awareness `2` wajib aktif di `win32_io.py`)

---

## 1. Aturan Wajib Sebelum & Sesudah Edit

1. **Baca file ini + `CHANGELOG.md` + `git log -n 5`** sebelum menyentuh kode.
2. **Jangan mengubah koordinat `config.json` secara tebak-tebakan** — setiap perubahan posisi wajib diverifikasi via overlay/PrintWindow terhadap viewport HUD ter-align (`16:9`).
3. **Verifikasi sebelum commit:**
   - Jalankan `python test_self.py` dan pastikan keluar `SELF-TEST PASSED!`.
   - Jika mengubah `win32_io.py`, pastikan viewport yang dihasilkan tepat di area game `16:9` (tanpa title bar & tanpa sidebar kiri/kanan).
4. **Versioning (SemVer 2.0.0):**
   - Setiap rilis wajib memperbarui `VERSION`, `CHANGELOG.md`, `README.md`, dan dokumen ini bila ada aturan/settingan inti yang berubah.
   - Commit + annotated tag (`vX.Y.Z`) + `git push origin main --follow-tags`.
5. **GUI Title:** `gui.py` membaca `VERSION` otomatis — jangan di-hardcode.
6. **Restart GUI setelah edit:** proses `pythonw gui.py` yang masih berjalan tetap memakai kode lama di memori sampai di-restart.

---

## 2. Viewport & Koordinat (Kritis — Jangan Diacak-acak)

Google Play Games PC memiliki:
- **Title bar hitam atas:** `~44–45 px`
- **Sidebar kiri (bisa dibuka/ditutup):** `~81 px` (`RGB ~19, 19, 20`)
- **Garis border fokus Windows 11 (aktif):** `1–2 px` terang di `y=0..1`, `x=0..1`, dan tepi kanan

**Solusi aktif (`warung_bot/win32_io.py`):**
- `compute_game_viewport()` memindai mulai indeks `3` (`range(3, ...)`) agar garis fokus 1–2 px Windows 11 dilewati, lalu memotong bar gelap netral di **atas, kiri, dan kanan** sebelum menyelaraskan rasio `16:9`.
- `grab_game_viewport()` menggunakan probe **`PrintWindow(..., PW_RENDERFULLCONTENT)`** (di-cache `5.0s` per `(hwnd, width, height)`) untuk mengukur offset viewport langsung dari buffer jendela game — sehingga **kebal** terhadap jendela `gui.py` *always-on-top* yang menutupi sidebar kiri.
- Contoh terverifikasi saat jendela `1775×996` di `(499, 230)`:
  - `viewport` HUD = **`(left=580, top=275, width=1694, height=951)`**
  - Akurasi etalase: `dx ≤ 0.003` (2–5 px)
- Untuk pengecekan pasca-klik di `bot.py` pada `win` yang sudah ter-align, gunakan `grab_client_image(win)` langsung (bukan `grab_game_viewport(win)` ulang).
- Log `[VIEWPORT] raw=... -> hud=...` dicatat sekali per sesi/resize di `debug/bot.log` untuk memantau alignment.

---

## 3. Settingan Aktif `config.json` (Baseline `v0.6.5`)

- **Hotkeys:** `F8` (`119`) Pause/Resume, `F9` (`120`) Stop
- **Timing Mode Warung:**
  - `loop_interval_sec`: `0.45`
  - `click_delay_sec`: `0.50`
  - `between_items_delay_sec`: `0.50`
  - `post_order_cooldown_sec`: `0.8`
  - `fuzzy_match_threshold`: `74`
- **Auto-Restok HP (`neobank`):**
  - `enabled`: `true`, `min_stock_threshold`: `5`, `restock_below`: `6`
  - `plus5_clicks`: `2` (`+10` per barang, jeda `0.35s` antar klik)
  - `cooldown_sec`: `25` (dilewati dengan floor `4.0s` bila item terbukti macet/habis `_stuck_repeats >= 2`)
  - `badge_offset`: `[0.030, -0.017]`, `badge_size`: `[0.026, 0.038]`
  - **Guard `is_belanja_online_open()`**: cek header gelap + tab kuning `Belanja` (retry `0.9s` sekali jika animasi belum selesai); batal aman bila modal tidak terbuka.
  - **Stok `< 2` (`Lengkapi stok`):** deteksi banner kuning **`Lengkapi stok (min. 2 tiap barang)`**, klik dulu di `[0.496, 0.267]`, dan geser `y_shift = +0.061` pada `shop_cards` / `+5` bila banner masih terlihat.
  - **Kurir:** default `Reguler`, skip jika `Instan` sudah terpilih (hijau).
  - **Pembayaran:** `neobank` → `Ya, bayar` (OCR dengan fallback `[0.592, 0.627]`) → `TUTUP HP`.
- **Popup Otomatis (`popups.rules`):**
  1. `cicil_0_persen` → klik kanan (`Cicil 0%`)
  2. `terima_borongan` → klik kanan (`Terima`, `min_color_ratio: 0.38`)
  3. `kasih_utang` → klik kanan (`Kasih utang`)
  4. `nanti_saja` → klik kiri (`Nanti saja`)
- **Konter Pulsa (tanpa stok, selalu tersedia):**
  - `Top-up DANA 50 ribu`: `[0.148, 0.875]`
  - `2 GB`: `[0.206, 0.875]`
  - `5 GB`: `[0.264, 0.875]`
  - `10 GB`: `[0.322, 0.875]`

---

## 4. Mode & Fitur yang Tidak Boleh Regresi

1. **Mode Warung (Default):** sticky note 1 & 2 kolom dinamis (1–8+ item), fallback dialog Konter Pulsa, filter log OCR sampah (`_is_garbage_ocr`), normalisasi counter OCR `0/:`, `0/!`, `0/i` → `0/1`.
2. **Mode Laris (Cepat):** turbo 1 menit, auto-map 20 slot etalase acak (cached per-slot signature).
3. **Mode Mini Game** (dropdown kedua di `gui.py`):
   - `nasi_kotak` (Siapkan Nasi Kotak Jumat Berkah)
   - `sembako` (Bagi Sembako Bareng Pak RT)
   - `pesanan_asep` (Antar Pesanan Kang Asep — turbo cached 4 tombol kanan)
   - `pesanan_giska` (Packing Pesanan Mba Giska — cheat sheet: `kecil`: kopi sachet, rinso, sunlight, obat, permen; `sedang`: minyak goreng, sirup, biskuit; `besar`: gas melon, galon, beras)

---

## 5. Riwayat Masalah yang Sudah Dipecahkan (Jangan Diulangi)

| Versi | Masalah | Solusi Permanen |
|---|---|---|
| `v0.6.1` | Item habis diklik terus karena cooldown restok 25s | `is_on_cooldown(override_sec=4.0)` untuk item macet |
| `v0.6.2` | Restok gagal saat stok `< 2` | Klik `Lengkapi stok (min. 2 tiap barang)` + `y_shift +0.061` |
| `v0.6.3` | Klik etalase geser kiri & `Telur` terbaca `5` saat sidebar terbuka | Potong `top_bar`, `left_bar`, `right_bar` di `compute_game_viewport()` |
| `v0.6.4` | Border fokus aktif Win11 1–2 px memutus deteksi bar | Mulai scan dari offset `3 px` (`range(3, ...)`) |
| `v0.6.5` | GUI `always-on-top` menutupi sidebar kiri saat `ImageGrab` + `0/:` terlewat | Probe `PrintWindow(PW_RENDERFULLCONTENT)` (cache 5s) + parse `0/:`, `0/!`, `0/i` |
