# Warung Life Simulator Auto-Bot (`warunglsbot`)

**Version:** `0.6.4` | **Repository:** https://github.com/nopevbf/warunglsbot

Bot otomasi desktop Windows untuk **Warung Life Simulator** di **Google Play Games PC (`crosvm`)** menggunakan OCR bawaan Windows 11 (`Windows.Media.Ocr`), `RapidFuzz`, `Pillow`, `NumPy`, dan Win32 `SendInput`.

## Fitur Utama

- **GUI Mini ON/OFF + Dropdown Pemilih Mode (`gui.py`)**: Jendela kontrol ringkas *always-on-top* dengan dropdown pemilih mode:
  1. **Mode Warung (Default)**: Auto layani pesanan (1–8+ item), auto-restok HP (`neobank`), dan auto-handler popup.
  2. **Mode Laris (Cepat)**: Mode turbo khusus adu cepat 1 menit — otomatis memindai & memetakan 20 slot etalase **DAPUR** & **MINUMAN & JAJAN** yang diacak tiap ronde (~0.8 detik sekali di awal ronde lalu di-cache), baca kartu putih `PESANAN` (plus fallback balon dialog), dan klik secepat mungkin (`0.03s` delay klik, tanpa overhead restok/popup).
  3. **Mode Mini Game**: Saat dipilih, memunculkan dropdown kedua (**MINI GAME**) untuk memilih mini game yang ingin dijalankan:
     - **Nasi Kotak** (*Siapkan Nasi Kotak Jumat Berkah*): membaca target + jumlah di kertas kiri (mis. `1x TELUR`) dan 4 tombol kanan yang urutannya selalu diacak (`SAYUR`, `MI GORENG`, `TELUR`, `NASI`), lalu otomatis mengklik tombol yang cocok.
     - **Sembako** (*Bagi Sembako Bareng Pak RT*): membaca nama penerima di `KARTU SEMBAKO RT 05` kiri (mis. `ABAH KARTA`) dan 4 tombol daftar kanan yang urutannya diacak, lalu otomatis mengklik nama yang cocok.
     - **Pesanan Asep** (*Antar Pesanan Kang Asep*): mode turbo — 4 tombol kanan yang urutannya tetap di-cache sekali di awal ronde, lalu tiap pesanan hanya membaca banner kuning `UNTUK:` di kiri (~46ms) dan langsung klik secepat mungkin.
     - **Pesanan Giska** (*Packing Pesanan Mba Giska*): membaca nama produk pada label gelap di kiri (mis. `MINYAK GORENG`), mengklasifikasikan ke **KECIL** (`kopi sachet`, `rinso`, `sunlight`, `obat`, `permen`), **SEDANG** (`minyak goreng`, `sirup`, `biskuit`), atau **BESAR** (`gas melon`, `galon`, `beras`), lalu langsung mengklik tombol ukuran kanan yang sesuai.
- **Auto Layani Pesanan (1–8+ Item)**:
  - Mendeteksi sticky note kuning `PESANAN` secara dinamis ke bawah (mendukung pesanan pendek maupun panjang 4–8+ item seperti 7 macam).
  - Mendukung nama barang 2 baris (mis. `Makanan kucing`, `Granita Teh Tarik`) dan fallback baca dialog pembeli untuk **Konter Pulsa** (`Top-up DANA 50 ribu`, `2 GB`, `5 GB`, `10 GB`).
  - Jeda terukur (`0.5 detik`) antar klik pesanan agar stabil di emulator.
- **Auto-Restok via HP (`neobank`) — Prioritas Stok `< 6`**:
  - Membaca badge stok aktual etalase (dengan masker lingkaran dalam agar tepi putih badge tidak salah terbaca `0`) dan mengecualikan etalase **Konter Pulsa** (stok tak terbatas).
  - Jika stok barang pesanan `< 6`, bot mengutamakan restok **terlebih dahulu** sebelum melayani pesanan.
  - Alur lengkap dengan delay santai antar transisi: `STOK` → `Belanja lewat HP` → **`+5` (2x = `+10`)** → `Checkout` → `Lanjut: Pilih Kurir` → `Reguler` (atau lanjut langsung bila `Instan` sudah terpilih) → `Bayar` → `neobank` → `Ya, bayar` → `TUTUP HP`.
- **Auto-Handler Popup Pilihan**:
  - `PESANAN BORONGAN` → klik **`Terima`**.
  - `MINTA NGUTANG` (3 tombol) → otomatis deteksi dinamis & klik **`CICIL 0%`**.
  - `MINTA NGUTANG` (2 tombol) → klik **`Kasih utang`**.
  - Popup mini-game / tip → klik **`Nanti saja`**.
- **Lock Viewport 16:9 Google Play Games**: Otomatis memotong title bar hitam Google Play Games (`crosvm`) dan memakai koordinat ternormalisasi (`0.0–1.0`) sehingga aman saat jendela game digeser.
- **Kontrol Aman**: Hotkey **F8** untuk Pause/Resume dan **F9** / **Ctrl+C** untuk Stop.

## Prasyarat

- Windows 11 (dengan Windows OCR `en-US` bawaan)
- Python 3.11+ (`pillow`, `numpy`, `rapidfuzz`)
- Google Play Games PC menjalankan **Warung Life Simulator**

## Cara Pakai

### 1. Mode GUI (Disarankan)
Klik dua kali **`run_gui.bat`** atau jalankan lewat PowerShell:
```powershell
.\run_gui.ps1
```

### 2. Mode CLI (PowerShell)
```powershell
# Tes tanpa klik (Dry-Run + Debug)
.\run.ps1 -DryRun -DebugMode

# Jalankan mode Live Auto-Click
.\run.ps1

# Jalankan tanpa auto-restok
.\run.ps1 -NoRestock
```

## Kalibrasi & Pengujian

```powershell
# Jalankan self-test otomatis (OCR, parser, popup, restok, badge)
python test_self.py

# Cek visual seluruh titik klik (tersimpan di debug\calibration_preview.png)
python calibrate.py --preview

# Kalibrasi ulang tombol di dalam menu STOK / HP
python calibrate.py --restock

# Tambah item baru saat level warung naik (dapur | minuman_camilan | konter_pulsa)
python calibrate.py --add-item "Nama Item" --category dapur
```

## Struktur Proyek

```text
warunglife/
├── gui.py                 # Floating ON/OFF GUI (Tkinter)
├── main.py                # CLI entry point
├── calibrate.py           # Utilitas kalibrasi koordinat & preview
├── test_self.py           # Suite pengujian otomatis
├── config.json            # Koordinat 16:9, daftar item, popup, dan delay restok
├── VERSION                # Versi SemVer 2.0.0 aktif
├── CHANGELOG.md           # Catatan perubahan rilis
├── run_gui.bat / .ps1     # Launcher GUI
├── run.bat / .ps1         # Launcher CLI
└── warung_bot/
    ├── bot.py             # Loop utama & prioritas restok/pesanan
    ├── minigames.py       # Handler Mode Mini Game (Nasi Kotak, Sembako, Pesanan Asep)
    ├── ocr_worker.py      # Worker persisten Windows.Media.Ocr
    ├── order_parser.py    # Deteksi & parsing sticky note 1/2 kolom + Mode Laris
    ├── popups.py          # Detektor popup (CICIL 0%, Borongan, Kasih utang, Nanti saja)
    ├── restock.py         # Pembaca badge stok & alur restok HP neobank (+5 x2)
    └── win32_io.py        # Lock jendela crosvm, viewport 16:9, & Win32 SendInput
```

## Bug yang Diketahui (Known Issues)

- *(Diperbaiki di `v0.6.2`)* Sebelumnya auto-restok gagal saat stok `< 2` / habis karena muncul banner **`Lengkapi stok (min. 2 tiap barang)`** yang menggeser posisi kartu belanja ke bawah. Kini bot otomatis mengklik **`Lengkapi stok`** terlebih dahulu dan menyesuaikan posisi kartu secara dinamis sebelum klik **`+5` x2**.

## Versi & Changelog

Proyek ini mengikuti [Semantic Versioning 2.0.0](https://semver.org/). Lihat [CHANGELOG.md](CHANGELOG.md) untuk riwayat perubahan lengkap.
