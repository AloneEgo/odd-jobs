# bt-audio

Reconnects a paired Bluetooth speaker or headphones on Windows — after sleep, after a
reboot, after the lock screen — so you never have to open Settings and press
"Connect" again.

![bt-audio — real output on Windows 11](../docs/screenshot.png)

Windows often leaves the A2DP endpoint of a paired speaker in state `unplugged`
(registry `DeviceState=8`) after a resume, even though the speaker is on and in
range. `bt-audio` sends the same request to the Bluetooth audio driver that the
"Connect" button in Windows Settings sends, and the link stays up on its own after
the program exits.

- No administrator rights.
- No resident process: the exe runs on a trigger, does its job and exits.
- ~0.1 s and a few kilobytes of I/O when the speaker is already connected.
- Device name is never matched (so Cyrillic/Unicode names are not a problem): the
  tool works from the Bluetooth address found in the Windows registry.

## Requirements

- Windows 10 or 11, .NET Framework 4.x (present on every stock Windows).
- The speaker/headphones are already paired ("Подключить" works by hand at least once).

## Install

```powershell
git clone https://github.com/AloneEgo/odd-jobs.git
powershell -ExecutionPolicy Bypass -File odd-jobs\bt-audio\install.ps1
```

What `install.ps1` does:

1. copies `bt-audio.exe` to `%USERPROFILE%\bin\bt-audio\`;
2. registers the Scheduled Task `bt-audio-autoconnect` for the current user with
   three triggers — logon (+8 s), resume from sleep (`Microsoft-Windows-Power-Troubleshooter`
   event id 1, +5 s), unlock (+3 s);
3. retries a failed run every minute, up to 8 times (the speaker may still be
   switched off at the moment of resume);
4. prints the current state.

Options:

```powershell
# only one device (its Bluetooth address, no colons needed)
powershell -ExecutionPolicy Bypass -File install.ps1 -Mac AABBCCDDEEFF
# remove the task and the installed exe
powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
```

Without `-Mac` the task reconnects every paired Bluetooth audio device that is not
connected at that moment. With several speakers, pass `-Mac` so only your usual one
is woken up.

## Usage

```
bt-audio.exe [--action auto|status|connect|disconnect] [--mac XXXXXXXXXXXX] [--verbose] [--no-log]
```

| Command | Result |
|---|---|
| `bt-audio.exe` | connect all paired Bluetooth audio devices that are not connected, wait up to 14 s |
| `bt-audio.exe --action status` | list devices and endpoint states; exit code 0 = something is active |
| `bt-audio.exe --action disconnect` | ask the driver to drop the link |
| `bt-audio.exe --verbose` | print each step (the task runs silently without it) |
| `bt-audio.exe --no-log` | do not append to `bt-audio.log` next to the exe |

Exit codes: `0` connected / ok, `1` device found but not connected, `2` unexpected
error, `3` no paired Bluetooth audio endpoint in the registry, `4` the driver
rejected the request.

Typical output:

```
> bt-audio.exe --action status
AABBCCDDEEFF a2dp state=1 (active) {00000000-0000-0000-0000-000000000000}

> bt-audio.exe --verbose
... AABBCCDDEEFF: reconnect request accepted by 1 filter(s)
... AABBCCDDEEFF connected after 1,4s
```

The log lives next to the exe: `%USERPROFILE%\bin\bt-audio\bt-audio.log`. After a
resume look there for `connected after ...` or `already connected`.

## How it works

1. Windows keeps one registry key per audio endpoint under
   `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\{guid}`.
   Its `Properties` contain the device interface path of the Bluetooth audio driver
   behind the endpoint: `{2}.\\?\bthenum#{0000110b-...}_vid&..._pid&...#...{{6994ad04-...}}\src`.
   The Bluetooth address sits in that string, and `{0000110b-...}` marks the A2DP
   (media) endpoint; `DeviceState` bit 1 means "active".
2. The tool opens that interface with `IMMDeviceEnumerator.GetDevice`, asks for
   `IKsControl` and sends a `KSPROPERTY` of set `KSPROPSETID_BtAudio`
   (`7FA06C40-B8F6-4C7E-8556-E8C33A12E54D`), id `0` — `KSPROPERTY_ONESHOT_RECONNECT`
   (id `1` is `KSPROPERTY_ONESHOT_DISCONNECT`).
3. Then it polls `DeviceState` until the endpoint turns active or 14 s pass.

This is what `docs/technical-notes.md` in [Nikoxx99/earshot](https://github.com/Nikoxx99/earshot)
describes; the interop definitions here are written from scratch, only the call
sequence comes from there.

What does **not** work for A2DP on Windows 11 (tried, don't spend time on it):
`BluetoothSetServiceState` (returns error 87, `ERROR_INVALID_PARAMETER` — audio belongs
to the audio stack, not to the legacy service-state API), restarting `BTAGService`,
and disabling/enabling the `BTHENUM` PnP nodes.

## Limits

- Only A2DP (music) is reconnected; the Hands-Free endpoint used for a microphone is
  not touched.
- If the speaker is still off at resume, the task tries once a minute for ~8 minutes.
  Turn the speaker on inside that window, or run `schtasks /Run /TN bt-audio-autoconnect`
  (or `bt-audio.exe`) after switching it on.
- `disconnect` is honoured but the speaker itself may re-initiate the link a moment
  later — that is the device, not the tool.
- A dedicated Bluetooth adapter with a poor driver (some Qualcomm FastConnect
  installs) can fail the request silently; check `--verbose` for `hr=0x...`.

## Files

| File | Purpose |
|---|---|
| `bt-audio.cs` | source, C# 5 / .NET Framework 4, no dependencies |
| `bt-audio.exe` | compiled binary (x64-safe, runs on AnyCPU) |
| `install.ps1` | copies the exe and registers the Scheduled Task |

Build it yourself (no SDK needed, `csc.exe` ships with .NET Framework):

```
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" -nologo -optimize+ -target:exe -out:bt-audio.exe bt-audio.cs
```

## License

MIT — see [../LICENSE](../LICENSE).
