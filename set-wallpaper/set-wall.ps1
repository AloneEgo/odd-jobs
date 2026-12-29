param(
    [Parameter(Mandatory=$true, Position=0)]
    [string]$Path,
    [int]$Style = -1
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    Write-Output ("missing: " + $Path)
    exit 1
}
$full = (Resolve-Path -LiteralPath $Path).Path

if ($Style -ge 0) {
    Set-ItemProperty 'HKCU:\Control Panel\Desktop' -Name WallpaperStyle -Value ([string]$Style)
    $tile = if ($Style -eq 1) { "1" } else { "0" }
    Set-ItemProperty 'HKCU:\Control Panel\Desktop' -Name TileWallpaper -Value $tile
    # -Style: 0 center, 1 tile, 2 fit, 6 fill, 10 span
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class Wall {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern bool SystemParametersInfo(int uAction, int uParam, string lpvParam, int fuWinIni);
}
"@

$ok = [Wall]::SystemParametersInfo(20, 0, $full, 3)
Write-Output ("set: " + $ok)
Write-Output ("file: " + $full)
