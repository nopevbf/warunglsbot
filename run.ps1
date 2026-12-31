param(
    [switch]$DryRun,
    [switch]$Once,
    [switch]$DebugMode,
    [switch]$NoRestock,
    [switch]$AutoFocus
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$argsList = @('main.py')
if ($DryRun)    { $argsList += '--dry-run' }
if ($Once)      { $argsList += '--once' }
if ($DebugMode) { $argsList += '--debug' }
if ($NoRestock) { $argsList += '--no-restock' }
if ($AutoFocus) { $argsList += '--auto-focus' }

python @argsList
