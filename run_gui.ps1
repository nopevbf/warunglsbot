$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
Start-Process -FilePath pythonw -ArgumentList 'gui.py' -WorkingDirectory $PSScriptRoot
