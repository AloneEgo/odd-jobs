# set-wallpaper

Set the Windows desktop wallpaper to one image file from the command line — no Settings window, no admin rights.

## Usage

```powershell
powershell -ExecutionPolicy Bypass -File set-wall.ps1 "C:\pictures\my-wallpaper.png"
```

Optional style (0 = center, 1 = tile, 2 = fit, 6 = fill, 10 = span — same numbers as `WallpaperStyle` in the registry; default keeps the current Windows setting):

```powershell
powershell -ExecutionPolicy Bypass -File set-wall.ps1 "C:\pictures\my-wallpaper.png" -Style 6
```

Prints `set: True` and the path the registry now holds. Run with `powershell -NoProfile` if you call it from a script and want it to stay quiet.

## How it works

Calls `SystemParametersInfo(SPI_SETDESKWALLPAPER = 20, ..., SPIF_UPDATEINIFILE | SPIF_SENDCHANGE = 3)`, the same call Windows Settings makes: the image is applied immediately and stays after a reboot. `-Style` writes `HKCU:\Control Panel\Desktop\WallpaperStyle` + `TileWallpaper` before the call.

## Limits

- Windows 10/11 only.
- The path is passed as a Unicode string, so Cyrillic folder and file names work.
- Wallpaper slideshow (shuffle) is turned off by the call — it becomes a single static picture.
