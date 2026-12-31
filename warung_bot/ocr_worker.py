"""Fast persistent Windows 11 WinRT OCR worker (uses built-in Windows.Media.Ocr via powershell.exe)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image, ImageEnhance, ImageOps

PS_WORKER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$langTag = $env:WARUNG_OCR_LANG
if (-not $langTag) { $langTag = 'en-US' }
$lang = New-Object Windows.Globalization.Language($langTag)
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    throw "No Windows OCR engine available."
}

[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $path = $line.Trim()
    if ($path -eq "EXIT") { break }
    if (-not $path) { continue }

    try {
        $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $bitmap.Dispose()
        $stream.Dispose()

        $linesOut = @()
        foreach ($ol in $result.Lines) {
            $wordsOut = @()
            foreach ($w in $ol.Words) {
                $r = $w.BoundingRect
                $wordsOut += @{
                    text = $w.Text
                    x = [math]::Round($r.X, 1)
                    y = [math]::Round($r.Y, 1)
                    w = [math]::Round($r.Width, 1)
                    h = [math]::Round($r.Height, 1)
                }
            }
            $linesOut += @{
                text = $ol.Text
                words = $wordsOut
            }
        }

        $payload = @{
            ok = $true
            text = $result.Text
            lines = $linesOut
        } | ConvertTo-Json -Compress -Depth 6
        [Console]::Out.WriteLine($payload)
        [Console]::Out.Flush()
    }
    catch {
        $err = @{
            ok = $false
            error = $_.Exception.Message
            text = ""
            lines = @()
        } | ConvertTo-Json -Compress
        [Console]::Out.WriteLine($err)
        [Console]::Out.Flush()
    }
}
"""


class WinRTOcrWorker:
    """Persistent background PowerShell worker for fast Windows.Media.Ocr inference."""

    def __init__(self, language: str = "en-US") -> None:
        self.language = language
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="warung_ocr_"))
        self._ps_path = self._tmp_dir / "ocr_worker.ps1"
        self._ps_path.write_text(PS_WORKER_SCRIPT, encoding="utf-8")
        self._frame_seq = 0
        self._proc: subprocess.Popen[str] | None = None
        self._start()

    def _start(self) -> None:
        env = os.environ.copy()
        env["WARUNG_OCR_LANG"] = self.language
        self._proc = subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self._ps_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self._proc.stdout is not None
        ready = self._proc.stdout.readline().strip()
        if ready != "READY":
            stderr_out = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"OCR worker failed to initialize (got {ready!r}): {stderr_out}")

    def recognize_image(
        self,
        image: Image.Image,
        scale: float = 2.5,
        deskew_deg: float = 0.0,
        high_contrast: bool = True,
    ) -> Dict[str, Any]:
        """Preprocess PIL image and return WinRT OCR lines/words."""
        img = image.copy()
        if deskew_deg:
            img = img.rotate(deskew_deg, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 248, 175))
        if scale and scale != 1.0:
            w = max(1, int(img.width * scale))
            h = max(1, int(img.height * scale))
            img = img.resize((w, h), Image.Resampling.LANCZOS)
        if high_contrast:
            img = ImageOps.grayscale(img)
            img = ImageEnhance.Contrast(img).enhance(1.6)
        self._frame_seq = (self._frame_seq + 1) % 16
        img_path = self._tmp_dir / f"crop_{self._frame_seq}.png"
        img.save(img_path, format="PNG")
        return self.recognize_file(img_path)

    def recognize_file(self, image_path: Path | str) -> Dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self._start()
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(str(Path(image_path).resolve()) + "\n")
        self._proc.stdin.flush()
        raw = self._proc.stdout.readline().strip()
        if not raw:
            return {"ok": False, "text": "", "lines": [], "error": "Empty OCR response"}
        data = json.loads(raw)
        # PowerShell 5.1 ConvertTo-Json unwraps 1-element arrays into dicts; normalize to lists
        lines = data.get("lines") or []
        if isinstance(lines, dict):
            lines = [lines]
        for ln in lines:
            words = ln.get("words") or []
            if isinstance(words, dict):
                ln["words"] = [words]
        data["lines"] = lines
        return data

    def close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write("EXIT\n")
                self._proc.stdin.flush()
                self._proc.wait(timeout=2)
            except Exception:
                self._proc.kill()
        self._proc = None

    def __enter__(self) -> "WinRTOcrWorker":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
