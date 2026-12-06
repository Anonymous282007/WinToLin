# WinToLin

Migrate your personal files, developer dotfiles, game save files (including saves inside `Documents`, `Public\Documents`, and extra drives), multi-drive data, and installed applications from **Windows** to a fresh **Arch Linux** installation.

## Desktop App (No Scripts Required)

- **On Windows**: Double-click [`Launch-WinToLin.bat`](Launch-WinToLin.bat) (or run `python app/wintolin_gui.py`).
  - **Tab 1 — Backup & Storage Calculator**: Scan your PC, check/uncheck folders and game saves, add custom folders, see the exact required storage vs. free space on `D:\` / `E:\` / USB in real time, and click **Start Backup Now**.
  - **Tab 2 — Linux Apps & Drivers**: Scan your installed Windows apps and check/uncheck exactly which Linux packages, replacements, and GPU/gaming drivers you want to reinstall on Arch.
- **On Arch Linux**: Mount your backup drive, `cd` into `WinToLinBackup`, and run:
  ```bash
  bash launch-wintolin-arch.sh
  ```
  The GUI opens in Arch mode with Windows-only tabs disabled. Use **Preview Restore**, **Preview Driver Plan**, and **Preview App Plan** before applying changes. Restore selected files, install drivers and selected apps, and link game saves to Steam Proton from the action buttons.

---

## Layout (CLI & App)

- [`Launch-WinToLin.bat`](Launch-WinToLin.bat), [`app/wintolin_gui.py`](app/wintolin_gui.py), [`app/wintolin_core.py`](app/wintolin_core.py), and [`linux/launch-wintolin-arch.sh`](linux/launch-wintolin-arch.sh) — Desktop GUI app and launchers for Windows & Arch Linux.

- [`mappings.json`](mappings.json) — Rules for XDG user directories, dotfiles/configs, `known_games`, `auto_save_roots` (`Saved Games`, `Documents\My Games`, `AppData\LocalLow`, `Public\Documents`), `documents_save_heuristics`, Steam `userdata`, and `drive_scan`.
- [`app_catalog.json`](app_catalog.json) — Maps installed Windows apps to Arch Linux `pacman` / AUR / Flatpak packages, Linux replacements, Wine/Proton notes, or incompatible drops.
- [`windows/export-windows.ps1`](windows/export-windows.ps1) — Scans all fixed drives (`C:\`, `D:\`, `E:\`, ...) and exports personal files, dotfiles, game saves, drive data, and app manifests into a self-contained transfer folder.
- [`windows/scan-apps.ps1`](windows/scan-apps.ps1) — Inventories installed Windows apps (Registry + portable/AppData apps + VS Code extensions + `pip`/`npm` lists) and builds `apps-manifest.json`.
- [`linux/restore-arch.sh`](linux/restore-arch.sh) & [`linux/restore_arch.py`](linux/restore_arch.py) — Restores personal files, dotfiles, drive data, and game saves (`~/.local/share/game-saves/` + native & Steam Proton symlinks).
- [`linux/migrate-apps.sh`](linux/migrate-apps.sh) & [`linux/migrate_apps.py`](linux/migrate_apps.py) — Installs Linux equivalents (`pacman`, `paru`/`yay`, optional Flatpak) and restores VS Code extensions / npm globals.
- [`linux/install-game-drivers.sh`](linux/install-game-drivers.sh) & [`linux/install_game_drivers.py`](linux/install_game_drivers.py) — Enables `[multilib]` in `/etc/pacman.conf`, detects your GPU(s) and kernel, and installs 64-bit + 32-bit Vulkan/OpenGL drivers, Steam, Wine/Proton dependencies, GameMode, MangoHud, and optional AUR tools (`protonup-qt`, `heroic-games-launcher-bin`, `asusctl`).

## Step 1: Preview Everything on Windows (All Drives + Apps)

```powershell
# Preview files, Documents saves, and multi-drive folders (no files copied)
.\windows\export-windows.ps1 -ScanOnly

# Preview installed apps and how they map to Arch Linux
.\windows\scan-apps.ps1 -OutputDir .\preview-apps
```

## Step 2: Export to Your Transfer Drive (or `D:\` / `E:\` With No External Drive)

If you have an external USB drive (e.g., `G:\WinToLinBackup`):
```powershell
.\windows\export-windows.ps1 -Destination "G:\WinToLinBackup"
```

If you **do not have an external drive** and want to back up `C:\` onto `D:\WinToLinBackup` or `E:\WinToLinBackup` (keeping `D:\` and `E:\` untouched when you install Arch onto `C:\`):
```powershell
.\windows\export-windows.ps1 -Destination "D:\WinToLinBackup" -KeepOtherDrives
```
*(When `-Destination` is on an internal non-`C:` drive like `D:\` or `E:\`, `-KeepOtherDrives` is also enabled automatically unless you pass `-IncludeAllDrives`. Before shutting down to install Arch, disable Windows Fast Startup with `powercfg /h off` in an elevated CMD or hold **Shift + Restart**, and in the Arch installer **only format `C:`** — leave `D:` and `E:` intact.)*

Useful flags:
- `-DryRun` — Simulate export without copying files.
- `-CustomSavePaths "$env:APPDATA\RetroArch\saves"` — Include extra save paths.
- `-IncludeGameBinaries` — Also copy SteamLibrary / standalone game binary directories (by default, saves and Steam AppID manifests are preserved without copying multi-hundred-GB game binaries).
- `-SkipExtraDrives` / `-SkipPersonal` / `-SkipDotfiles` / `-SkipGames` / `-SkipApps` — Exclude specific stages.
- `-HashAll` / `-NoHash` — Hash all files (including large media) or disable SHA-256 hashing.
- Optional Windows-only cleanup: `.\windows\scan-apps.ps1 -UninstallWindowsOnly` prompts before uninstalling Windows-only apps that cannot run natively on Linux.

## Step 3: Restore Files & Install Linux Apps on Arch Linux

Mount your transfer drive on Arch Linux, `cd` into `WinToLinBackup`, and run:

1. **Preview and restore files, configs, drive data, and game saves:**
   ```bash
   bash restore-arch.sh
   bash restore-arch.sh --apply
   ```
   Options: `--only personal|dotfiles|games|steam|drives`, `--conflict backup|skip|overwrite`, `--link-mode symlink|copy`.

2. **Install GPU & gaming drivers (enables `[multilib]`, Vulkan, 32-bit libs, Steam/Proton stack):**
   ```bash
   bash install-game-drivers.sh
   bash install-game-drivers.sh --apply
   ```
   Options: `--gpu auto|nvidia|amd|intel|nvidia,intel`, `--nvidia-driver open|proprietary`, `--drivers-only`, `--with-aur`.

3. **Preview and install Linux apps / replacements:**
   ```bash
   bash migrate-apps.sh
   bash migrate-apps.sh --apply
   ```
   Options: `--with-gpu`, `--with-game-drivers`, `--prefer-flatpak`, `--with-flatpak`, `--skip-dev-tools`.

4. **Link saves later after installing more Steam games:**
   ```bash
   python3 ~/.local/share/game-saves/restore_arch.py --link-saves --apply
   ```
