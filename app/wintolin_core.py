#!/usr/bin/env python3
"""
WinToLin Core Backend

Cross-platform scan, storage calculation, selective Windows export, and
installed-app selection helpers shared by the desktop GUI (wintolin_gui.py)
and tests. Zero external dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if os.name == "nt":
    import winreg


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent if (HERE.parent / "mappings.json").is_file() else HERE
LINUX_DIR = (REPO_ROOT / "linux") if (REPO_ROOT / "linux").is_dir() else HERE
for _p in (str(HERE), str(LINUX_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import install_game_drivers  # noqa: E402
import migrate_apps  # noqa: E402
import restore_arch  # noqa: E402


IGNORED_FILENAMES = {"desktop.ini", "thumbs.db"}


def format_bytes(num_bytes: int) -> str:
    """Format byte count into human-readable units."""
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(val)} B"
            return f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"


def normalize_key(path: Path | str) -> str:
    """Normalize a filesystem path for deduplication comparisons."""
    return str(Path(path).resolve(strict=False)).rstrip("\\/").lower()


def _entry_is_junction(entry: Any) -> bool:
    """Detect Windows directory junctions without following them."""
    checker = getattr(entry, "is_junction", None)
    if callable(checker):
        try:
            if checker():
                return True
        except OSError:
            pass
    if os.name == "nt":
        try:
            if entry.is_dir(follow_symlinks=False):
                attrs = entry.stat(follow_symlinks=False).st_file_attributes
                return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
        except (AttributeError, OSError):
            pass
    return False


def is_under_any(candidate_norm: str, claimed: set[str]) -> bool:
    """Return True if candidate_norm equals or is nested inside any claimed path."""
    if candidate_norm in claimed:
        return True
    for base in claimed:
        if candidate_norm.startswith(base + os.sep.lower()) or candidate_norm.startswith(base + "/"):
            return True
    return False


def get_fixed_drives() -> list[dict[str, Any]]:
    """Return ready drives with total/free space info."""
    drives: list[dict[str, Any]] = []
    if os.name == "nt":
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if not (bitmask & (1 << idx)):
                continue
            root = f"{letter}:\\"
            drive_type = ctypes.windll.kernel32.GetDriveTypeW(root)
            # 2 = Removable, 3 = Fixed
            if drive_type not in (2, 3):
                continue
            try:
                usage = shutil.disk_usage(root)
                drives.append(
                    {
                        "letter": letter,
                        "root": root,
                        "is_removable": (drive_type == 2),
                        "total_bytes": usage.total,
                        "free_bytes": usage.free,
                    }
                )
            except OSError:
                continue
    else:
        usage = shutil.disk_usage(str(Path.home()))
        drives.append(
            {
                "letter": "/",
                "root": "/",
                "is_removable": False,
                "total_bytes": usage.total,
                "free_bytes": usage.free,
            }
        )
    return drives


def get_windows_folder_map(profile_override: Path | None = None) -> dict[str, Path]:
    """Resolve Windows user folders (respecting OneDrive / moved Shell Folders)."""
    if profile_override is not None:
        base = profile_override.resolve()
        return {
            "USERPROFILE": base,
            "LOCAL_DOCUMENTS": base / "Documents",
            "PUBLIC": base / "Public",
            "Desktop": base / "Desktop",
            "MyDocuments": base / "Documents",
            "Downloads": base / "Downloads",
            "MyMusic": base / "Music",
            "MyPictures": base / "Pictures",
            "MyVideos": base / "Videos",
            "APPDATA": base / "AppData" / "Roaming",
            "LOCALAPPDATA": base / "AppData" / "Local",
            "LOCALLOW": base / "AppData" / "LocalLow",
            "SAVEDGAMES": base / "Saved Games",
            "PROGRAMFILES(X86)": base / "Program Files (x86)",
            "PROGRAMFILES": base / "Program Files",
        }

    user_profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
    local_app_data = Path(os.environ.get("LOCALAPPDATA", str(user_profile / "AppData" / "Local")))
    app_data = Path(os.environ.get("APPDATA", str(user_profile / "AppData" / "Roaming")))
    local_low = local_app_data.parent / "LocalLow"
    public_dir = Path(os.environ.get("PUBLIC", "C:\\Users\\Public"))

    folder_map: dict[str, Path] = {
        "USERPROFILE": user_profile,
        "LOCAL_DOCUMENTS": user_profile / "Documents",
        "PUBLIC": public_dir,
        "Desktop": user_profile / "Desktop",
        "MyDocuments": user_profile / "Documents",
        "Downloads": user_profile / "Downloads",
        "MyMusic": user_profile / "Music",
        "MyPictures": user_profile / "Pictures",
        "MyVideos": user_profile / "Videos",
        "APPDATA": app_data,
        "LOCALAPPDATA": local_app_data,
        "LOCALLOW": local_low,
        "SAVEDGAMES": user_profile / "Saved Games",
        "PROGRAMFILES(X86)": Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")),
        "PROGRAMFILES": Path(os.environ.get("ProgramFiles", "C:\\Program Files")),
    }

    if os.name == "nt":
        reg_key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        reg_to_key = {
            "Desktop": "Desktop",
            "Personal": "MyDocuments",
            "My Music": "MyMusic",
            "My Pictures": "MyPictures",
            "My Video": "MyVideos",
            "{374DE290-123F-4565-9164-39C4925E467B}": "Downloads",
            "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}": "SAVEDGAMES",
        }
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_key_path) as key:
                for reg_name, map_name in reg_to_key.items():
                    try:
                        val, _ = winreg.QueryValueEx(key, reg_name)
                        if isinstance(val, str) and val.strip():
                            expanded = os.path.expandvars(val.strip())
                            folder_map[map_name] = Path(expanded)
                    except OSError:
                        pass
        except OSError:
            pass

    return folder_map


def expand_windows_template(template: str, folder_map: dict[str, Path]) -> Path:
    """Expand %USERPROFILE%, %DOCUMENTS%, %APPDATA%, etc."""
    result = template
    tokens = {
        "%USERPROFILE%": str(folder_map["USERPROFILE"]),
        "%PUBLIC%": str(folder_map["PUBLIC"]),
        "%APPDATA%": str(folder_map["APPDATA"]),
        "%LOCALAPPDATA%": str(folder_map["LOCALAPPDATA"]),
        "%LOCALLOW%": str(folder_map["LOCALLOW"]),
        "%DOCUMENTS%": str(folder_map["MyDocuments"]),
        "%SAVEDGAMES%": str(folder_map["SAVEDGAMES"]),
        "%PROGRAMFILES(X86)%": str(folder_map["PROGRAMFILES(X86)"]),
        "%PROGRAMFILES%": str(folder_map["PROGRAMFILES"]),
    }
    for token, val in tokens.items():
        result = re.sub(re.escape(token), lambda _m, v=val: v, result, flags=re.IGNORECASE)
    return Path(os.path.expandvars(result))


@dataclass
class BackupItem:
    """One selectable item/group discovered for backup."""

    id: str
    category: str  # Personal, Dotfiles, Game Saves, Steam Userdata, Drive Data
    kind: str      # xdg_dir, dotfile, known_game, auto_save, custom_save, steam_userdata, drive_data
    name: str
    windows_source: Path
    bundle_rel_root: str
    linux_target: str
    is_single_file: bool = False
    xdg_env: str | None = None
    linux_rel_home: str | None = None
    permissions: str = "default"
    steam_appid: str | None = None
    proton_rel_user: str | None = None
    linux_native_path: str | None = None
    hash_files: bool = True
    selected: bool = True
    files: list[tuple[Path, str, int, str]] = field(default_factory=list)
    total_bytes: int = 0

    @property
    def file_count(self) -> int:
        return len(self.files)


def collect_files(
    source_path: Path,
    exclude_dirs: list[str] | None = None,
    claimed_paths: set[str] | None = None,
    warnings: list[str] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[tuple[Path, str, int, str]], int]:
    """Walk source_path safely without following symlinks/junctions."""
    files: list[tuple[Path, str, int, str]] = []
    total_bytes = 0
    if _entry_is_junction(source_path):
        return (files, 0)
    if progress_cb:
        progress_cb(f"Scanning {source_path.name or source_path}...")
    try:
        source_path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return (files, 0)
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"Cannot inspect {source_path}: {exc}")
        return (files, 0)

    exclude_set = {d.lower() for d in (exclude_dirs or []) if d}

    try:
        if source_path.is_file():
            if source_path.name.lower() in IGNORED_FILENAMES:
                return (files, 0)
            st = source_path.stat()
            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
            files.append((source_path, source_path.name, st.st_size, mtime))
            return (files, st.st_size)
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"Cannot read {source_path}: {exc}")
        return (files, 0)

    root_norm = normalize_key(source_path)
    stack = [source_path]
    while stack:
        cur = stack.pop()
        cur_norm = normalize_key(cur)
        if claimed_paths and cur_norm != root_norm and is_under_any(cur_norm, claimed_paths):
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink() or _entry_is_junction(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            rel_dir = os.path.relpath(entry.path, source_path).lower()
                            if entry.name.lower() in exclude_set or rel_dir in exclude_set:
                                continue
                            child_norm = normalize_key(entry.path)
                            if claimed_paths and is_under_any(child_norm, claimed_paths):
                                continue
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            if entry.name.lower() in IGNORED_FILENAMES:
                                continue
                            st = entry.stat(follow_symlinks=False)
                            rel = os.path.relpath(entry.path, source_path).replace("\\", "/")
                            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
                            files.append((Path(entry.path), rel, st.st_size, mtime))
                            total_bytes += st.st_size
                            if progress_cb and len(files) % 250 == 0:
                                progress_cb(
                                    f"Scanning {source_path.name or source_path}: "
                                    f"{len(files):,} files found ({format_bytes(total_bytes)})"
                                )
                    except OSError as exc:
                        if warnings is not None:
                            warnings.append(f"Cannot read {entry.path}: {exc}")
                        continue
        except OSError as exc:
            if warnings is not None:
                warnings.append(f"Cannot scan {cur}: {exc}")
            continue

    return (files, total_bytes)


def folder_looks_like_game_save(folder: Path, heuristics: dict[str, Any]) -> bool:
    """Heuristic check for game save folders sitting directly inside Documents."""
    known_names = {n.lower() for n in heuristics.get("known_folder_names", [])}
    if folder.name.lower() in known_names:
        return True

    ext_set = {e.lower() for e in heuristics.get("save_file_extensions", [])}
    kw_set = {k.lower() for k in heuristics.get("save_subfolder_keywords", [])}

    try:
        for entry in os.scandir(folder):
            if entry.is_dir(follow_symlinks=False) and entry.name.lower() in kw_set:
                return True
    except OSError:
        return False

    queue: list[tuple[Path, int]] = [(folder, 0)]
    while queue:
        cur, depth = queue.pop(0)
        try:
            for entry in os.scandir(cur):
                if entry.is_dir(follow_symlinks=False):
                    if depth < 2:
                        queue.append((Path(entry.path), depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    if Path(entry.name).suffix.lower() in ext_set:
                        return True
        except OSError:
            continue
    return False


def resolve_drive_linux_target(drive_tag: str, folder_name: str) -> str:
    low = folder_name.lower()
    if low in {"photos", "pictures", "wallpapers"}:
        return f"$XDG_PICTURES_DIR/From_{drive_tag}_{folder_name}"
    if low in {"videos", "recordings"}:
        return f"$XDG_VIDEOS_DIR/From_{drive_tag}_{folder_name}"
    if low in {"music", "audio"}:
        return f"$XDG_MUSIC_DIR/From_{drive_tag}_{folder_name}"
    if low in {"projects", "github", "hackathons", "pygame", "sfml", "learning"}:
        return f"$HOME/Projects/{drive_tag}_{folder_name}"
    return f"$HOME/MigratedDrives/{drive_tag}/{folder_name}"


def load_mappings(mappings_path: Path | None = None) -> dict[str, Any]:
    path = mappings_path or (REPO_ROOT / "mappings.json")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_catalog(catalog_path: Path | None = None) -> dict[str, Any]:
    path = catalog_path or (REPO_ROOT / "app_catalog.json")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def scan_backup_items(
    mappings_path: Path | None = None,
    profile_override: Path | None = None,
    extra_drive_roots: list[Path] | None = None,
    keep_other_drives_unchecked: bool = True,
    custom_paths: list[Path] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[BackupItem], dict[str, Any]]:
    """
    Scan Windows user directories, dotfiles, game saves, Steam userdata, and
    fixed drives, returning selectable BackupItem objects plus drive metadata.
    """
    mappings = load_mappings(mappings_path)
    folder_map = get_windows_folder_map(profile_override)
    items: list[BackupItem] = []
    claimed: set[str] = set()
    scan_warnings: list[str] = []

    def report(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    # 1. Dotfiles & app configs
    report("Scanning dotfiles & app configs...")
    for df in mappings.get("dotfiles_and_configs", []):
        src = expand_windows_template(df["windows_path"], folder_map)
        files, total = collect_files(src, df.get("exclude_dirs"), warnings=scan_warnings, progress_cb=report)
        if files:
            claimed.add(normalize_key(src))
            items.append(
                BackupItem(
                    id=f"dotfile_{df['id']}",
                    category="Dotfiles & Configs",
                    kind="dotfile",
                    name=df["id"],
                    windows_source=src,
                    bundle_rel_root=f"payload/dotfiles/{df['id']}",
                    linux_target=df["linux_target"],
                    is_single_file=src.is_file(),
                    permissions=df.get("permissions", "default"),
                    hash_files=True,
                    selected=True,
                    files=files,
                    total_bytes=total,
                )
            )

    # 2. Known game saves
    report("Scanning known game saves...")
    for game in mappings.get("known_games", []):
        src = expand_windows_template(game["windows_path"], folder_map)
        files, total = collect_files(src, warnings=scan_warnings, progress_cb=report)
        if files:
            claimed.add(normalize_key(src))
            items.append(
                BackupItem(
                    id=f"game_{game['id']}",
                    category="Game Saves",
                    kind="known_game",
                    name=game["name"],
                    windows_source=src,
                    bundle_rel_root=f"payload/games/known/{game['id']}",
                    linux_target=f"$XDG_DATA_HOME/game-saves/known/{game['id']}",
                    is_single_file=src.is_file(),
                    steam_appid=game.get("steam_appid"),
                    proton_rel_user=game.get("proton_rel_user"),
                    linux_native_path=game.get("linux_native_path"),
                    hash_files=True,
                    selected=True,
                    files=files,
                    total_bytes=total,
                )
            )

    # 3. Auto save roots (Saved Games, My Games, LocalLow, Public Docs)
    report("Scanning Saved Games, My Games, LocalLow, and Public Documents...")
    for root_cfg in mappings.get("auto_save_roots", []):
        root_path = expand_windows_template(root_cfg["windows_path"], folder_map)
        try:
            if not root_path.is_dir():
                continue
            entries = list(os.scandir(root_path))
        except OSError as exc:
            scan_warnings.append(f"Cannot scan save root {root_path}: {exc}")
            continue

        exclude_dirs = root_cfg.get("exclude_dirs", [])
        exclude_set = {e.lower() for e in exclude_dirs}
        include_only = {e.lower() for e in root_cfg.get("include_only_dirs", [])}

        for entry in entries:
            try:
                if entry.is_symlink() or _entry_is_junction(entry):
                    continue
                if include_only and (not entry.is_dir(follow_symlinks=False) or entry.name.lower() not in include_only):
                    continue
                if entry.is_dir(follow_symlinks=False) and entry.name.lower() in exclude_set:
                    continue
                entry_path = Path(entry.path)
                entry_norm = normalize_key(entry_path)
                if is_under_any(entry_norm, claimed):
                    continue
                files, total = collect_files(entry_path, exclude_dirs, claimed, scan_warnings, report)
                if files:
                    claimed.add(entry_norm)
                    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", entry.name)
                    proton_rel = f"{root_cfg['proton_rel_user']}/{entry.name}" if root_cfg.get("proton_rel_user") else None
                    items.append(
                        BackupItem(
                            id=f"auto_{root_cfg['id']}_{safe_name}",
                            category="Game Saves",
                            kind="auto_save",
                            name=entry.name,
                            windows_source=entry_path,
                            bundle_rel_root=f"payload/games/auto/{root_cfg['category']}/{entry.name}",
                            linux_target=f"$XDG_DATA_HOME/game-saves/{root_cfg['category']}/{entry.name}",
                            is_single_file=entry.is_file(follow_symlinks=False),
                            proton_rel_user=proton_rel,
                            hash_files=True,
                            selected=True,
                            files=files,
                            total_bytes=total,
                        )
                    )
            except OSError as exc:
                scan_warnings.append(f"Cannot inspect {entry.path}: {exc}")
                continue

    # 4. Heuristic Documents game save detector
    report("Scanning Documents for additional game saves...")
    heuristics = mappings.get("documents_save_heuristics", {})
    non_game_set = {n.lower() for n in heuristics.get("non_game_exclude_names", [])}
    doc_roots: list[Path] = []
    for k in ("MyDocuments", "LOCAL_DOCUMENTS"):
        p = folder_map.get(k)
        if p and p.is_dir() and normalize_key(p) not in {normalize_key(d) for d in doc_roots}:
            doc_roots.append(p)
    for doc_root in doc_roots:
        try:
            for entry in os.scandir(doc_root):
                if not entry.is_dir(follow_symlinks=False) or entry.is_symlink() or _entry_is_junction(entry):
                    continue
                if entry.name.lower() in non_game_set:
                    continue
                ep = Path(entry.path)
                ep_norm = normalize_key(ep)
                if is_under_any(ep_norm, claimed):
                    continue
                if folder_looks_like_game_save(ep, heuristics):
                    files, total = collect_files(ep, None, claimed, scan_warnings, report)
                    if files:
                        claimed.add(ep_norm)
                        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", entry.name)
                        items.append(
                            BackupItem(
                                id=f"docs_save_{safe_name}",
                                category="Game Saves",
                                kind="auto_save",
                                name=f"{entry.name} (from Documents)",
                                windows_source=ep,
                                bundle_rel_root=f"payload/games/auto/documents/{entry.name}",
                                linux_target=f"$XDG_DATA_HOME/game-saves/documents/{entry.name}",
                                proton_rel_user=f"Documents/{entry.name}",
                                hash_files=True,
                                selected=True,
                                files=files,
                                total_bytes=total,
                            )
                        )
        except OSError as exc:
            scan_warnings.append(f"Cannot scan Documents folder {doc_root}: {exc}")
            continue

    # 5. Steam userdata
    for cand in mappings.get("steam", {}).get("windows_userdata_candidates", []):
        sp = expand_windows_template(cand, folder_map)
        files, total = collect_files(sp, warnings=scan_warnings, progress_cb=report)
        if files:
            items.append(
                BackupItem(
                    id="steam_userdata",
                    category="Game Saves",
                    kind="steam_userdata",
                    name="Steam userdata",
                    windows_source=sp,
                    bundle_rel_root="payload/steam_userdata",
                    linux_target=mappings["steam"]["linux_userdata_target"],
                    hash_files=True,
                    selected=True,
                    files=files,
                    total_bytes=total,
                )
            )
            break

    # 6. Custom user folders
    for idx, cpath in enumerate(custom_paths or [], start=1):
        files, total = collect_files(cpath, warnings=scan_warnings, progress_cb=report)
        if files:
            claimed.add(normalize_key(cpath))
            safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", cpath.name)
            items.append(
                BackupItem(
                    id=f"custom_{idx}_{safe_name}",
                    category="Game Saves",
                    kind="custom_save",
                    name=cpath.name,
                    windows_source=cpath,
                    bundle_rel_root=f"payload/games/custom/{idx}_{cpath.name}",
                    linux_target=f"$XDG_DATA_HOME/game-saves/custom/{idx}_{cpath.name}",
                    is_single_file=cpath.is_file(),
                    hash_files=True,
                    selected=True,
                    files=files,
                    total_bytes=total,
                )
            )

    # 7. XDG personal folders (Desktop, Documents, Downloads, Music, Pictures, Videos)
    report("Scanning personal folders (Desktop, Documents, Downloads, Media)...")
    for xdg in mappings.get("xdg_user_dirs", []):
        src = folder_map.get(xdg["windows_known_folder"])
        if not src:
            continue
        files, total = collect_files(src, xdg.get("exclude_dirs"), claimed, scan_warnings, report)
        if files:
            items.append(
                BackupItem(
                    id=f"xdg_{xdg['id']}",
                    category="Personal Files",
                    kind="xdg_dir",
                    name=xdg["linux_rel_home"],
                    windows_source=src,
                    bundle_rel_root=f"payload/xdg/{xdg['id']}",
                    linux_target=f"$HOME/{xdg['linux_rel_home']}",
                    xdg_env=xdg["xdg_env"],
                    linux_rel_home=xdg["linux_rel_home"],
                    hash_files=False,
                    selected=True,
                    files=files,
                    total_bytes=total,
                )
            )

    # 8. Fixed drives scan
    report("Scanning fixed drives...")
    drive_cfg = mappings.get("drive_scan", {})
    sys_skip = {s.lower() for s in drive_cfg.get("system_skip_dirs", [])}
    win_apps = {w.lower() for w in drive_cfg.get("windows_app_dirs", [])}
    steam_names = {s.lower() for s in drive_cfg.get("steam_library_dir_names", [])}
    game_names = {g.lower() for g in drive_cfg.get("game_dir_names", [])}

    drive_inventory: list[dict[str, Any]] = []
    steam_games: list[dict[str, str]] = []

    roots: list[tuple[Path, str]] = []
    if extra_drive_roots is not None:
        for idx, r in enumerate(extra_drive_roots, start=1):
            if r.is_dir():
                tag = re.sub(r"[^a-zA-Z0-9]", "", r.name) or f"Drive{idx}"
                roots.append((r, tag))
    elif profile_override is None:
        for drv in get_fixed_drives():
            if not drv["is_removable"]:
                roots.append((Path(drv["root"]), drv["letter"]))

    for root_path, drv_tag in roots:
        try:
            entries = list(os.scandir(root_path))
        except OSError as exc:
            scan_warnings.append(f"Cannot scan drive {root_path}: {exc}")
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or _entry_is_junction(entry):
                    continue
                ep = Path(entry.path)
                ep_norm = normalize_key(ep)
                if is_under_any(ep_norm, claimed):
                    continue
                low = entry.name.lower()
                if entry.is_dir(follow_symlinks=False):
                    if low in sys_skip:
                        drive_inventory.append({"drive": drv_tag, "name": entry.name, "path": str(ep), "classification": "system_skipped"})
                        continue
                    if low in steam_names or (ep / "steamapps").is_dir():
                        steam_apps_dir = ep / "steamapps"
                        count = 0
                        if steam_apps_dir.is_dir():
                            for acf in steam_apps_dir.glob("appmanifest_*.acf"):
                                raw = acf.read_text(encoding="utf-8", errors="replace")
                                m_id = re.search(r'"appid"\s+"(\d+)"', raw)
                                m_nm = re.search(r'"name"\s+"([^"]+)"', raw)
                                if m_id:
                                    count += 1
                                    steam_games.append({"appid": m_id.group(1), "name": m_nm.group(1) if m_nm else m_id.group(1), "source": str(ep)})
                        drive_inventory.append({"drive": drv_tag, "name": entry.name, "path": str(ep), "classification": "steam_library", "app_count": count})
                        continue
                    if low in win_apps:
                        drive_inventory.append({"drive": drv_tag, "name": entry.name, "path": str(ep), "classification": "windows_app_replaced_on_arch"})
                        continue
                    if low in game_names:
                        drive_inventory.append({"drive": drv_tag, "name": entry.name, "path": str(ep), "classification": "standalone_games_dir"})
                        # Extract portable save subdirs inside game folder
                        save_kws = {"save", "saves", "savedata", "saved", "profile", "profiles", "steam_settings"}
                        for game_sub in os.scandir(ep):
                            if not game_sub.is_dir(follow_symlinks=False):
                                continue
                            for dirpath, dirnames, _ in os.walk(game_sub.path):
                                rel_depth = len(Path(dirpath).relative_to(game_sub.path).parts)
                                if rel_depth > 2:
                                    dirnames[:] = []
                                    continue
                                for dname in list(dirnames):
                                    if dname.lower() in save_kws:
                                        csd = Path(dirpath) / dname
                                        files, total = collect_files(csd, None, claimed, scan_warnings, report)
                                        if files:
                                            claimed.add(normalize_key(csd))
                                            safe_g = re.sub(r"[^a-zA-Z0-9._-]", "_", f"{game_sub.name}_{dname}")
                                            items.append(
                                                BackupItem(
                                                    id=f"drive_gamesave_{drv_tag}_{safe_g}",
                                                    category="Game Saves",
                                                    kind="auto_save",
                                                    name=f"{game_sub.name} ({dname})",
                                                    windows_source=csd,
                                                    bundle_rel_root=f"payload/games/auto/portable_game_dirs/{game_sub.name}/{dname}",
                                                    linux_target=f"$XDG_DATA_HOME/game-saves/portable_game_dirs/{game_sub.name}/{dname}",
                                                    hash_files=True,
                                                    selected=True,
                                                    files=files,
                                                    total_bytes=total,
                                                )
                                            )
                                        dirnames.remove(dname)
                        continue

                    # User folder on drive
                    files, total = collect_files(ep, None, claimed, scan_warnings, report)
                    if files:
                        is_c = drv_tag.upper() == "C"
                        selected_default = True if is_c else (not keep_other_drives_unchecked)
                        linux_dest = resolve_drive_linux_target(drv_tag, entry.name)
                        drive_inventory.append(
                            {
                                "drive": drv_tag,
                                "name": entry.name,
                                "path": str(ep),
                                "classification": "user_data",
                                "linux_target": linux_dest,
                            }
                        )
                        safe_f = re.sub(r"[^a-zA-Z0-9._-]", "_", entry.name)
                        items.append(
                            BackupItem(
                                id=f"drive_{drv_tag}_{safe_f}",
                                category=f"Drive {drv_tag}: Data",
                                kind="drive_data",
                                name=f"{drv_tag}:\\{entry.name}",
                                windows_source=ep,
                                bundle_rel_root=f"payload/drives/{drv_tag}/{entry.name}",
                                linux_target=linux_dest,
                                hash_files=False,
                                selected=selected_default,
                                files=files,
                                total_bytes=total,
                            )
                        )
            except OSError as exc:
                scan_warnings.append(f"Cannot inspect {entry.path}: {exc}")
                continue

    scan_warnings = list(dict.fromkeys(scan_warnings))
    report(f"Scan complete with {len(scan_warnings)} access warning(s)." if scan_warnings else "Scan complete.")
    return (
        items,
        {
            "drive_items": drive_inventory,
            "discovered_steam_games": steam_games,
            "warnings": scan_warnings,
        },
    )


def scan_installed_apps(
    catalog_path: Path | None = None,
    mock_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Scan installed Windows apps and classify them using app_catalog.json."""
    catalog = load_catalog(catalog_path)
    raw_apps: list[dict[str, str]] = []

    if mock_apps is not None:
        raw_apps = list(mock_apps)
    elif os.name == "nt":
        seen_names: set[str] = set()
        reg_roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, subkey in reg_roots:
            try:
                with winreg.OpenKey(hive, subkey) as root_k:
                    count = winreg.QueryInfoKey(root_k)[0]
                    for idx in range(count):
                        try:
                            child_name = winreg.EnumKey(root_k, idx)
                            with winreg.OpenKey(root_k, child_name) as app_k:
                                try:
                                    sys_comp, _ = winreg.QueryValueEx(app_k, "SystemComponent")
                                    if sys_comp == 1:
                                        continue
                                except OSError:
                                    pass
                                try:
                                    dname, _ = winreg.QueryValueEx(app_k, "DisplayName")
                                except OSError:
                                    continue
                                if not isinstance(dname, str) or not dname.strip():
                                    continue
                                dname = dname.strip()
                                if dname.lower() in seen_names:
                                    continue
                                seen_names.add(dname.lower())

                                def qstr(val_name: str) -> str:
                                    try:
                                        v, _ = winreg.QueryValueEx(app_k, val_name)
                                        return str(v) if v else ""
                                    except OSError:
                                        return ""

                                raw_apps.append(
                                    {
                                        "name": dname,
                                        "version": qstr("DisplayVersion"),
                                        "install_location": qstr("InstallLocation"),
                                        "uninstall_string": qstr("QuietUninstallString") or qstr("UninstallString"),
                                        "source": "registry",
                                    }
                                )
                        except OSError:
                            continue
            except OSError:
                continue

        fmap = get_windows_folder_map()
        probes = [
            ("Blender", fmap["APPDATA"] / "Blender Foundation" / "Blender"),
            ("Kdenlive", fmap["APPDATA"] / "kdenlive"),
            ("Visual Studio Code", fmap["APPDATA"] / "Code"),
            ("Discord", fmap["APPDATA"] / "discord"),
            ("Spotify", fmap["LOCALAPPDATA"] / "Spotify"),
            ("Telegram Desktop", fmap["APPDATA"] / "Telegram Desktop"),
            ("Stremio", fmap["APPDATA"] / "stremio"),
            ("Opera", fmap["APPDATA"] / "Opera Software"),
            ("Google Chrome", fmap["LOCALAPPDATA"] / "Google" / "Chrome"),
            ("OBS Studio", fmap["APPDATA"] / "obs-studio"),
            ("qBittorrent", fmap["APPDATA"] / "qBittorrent"),
            ("Paint.NET", fmap["LOCALAPPDATA"] / "Paint.NET"),
            ("Rufus", fmap["LOCALAPPDATA"] / "Rufus"),
            ("GitHub Desktop", fmap["LOCALAPPDATA"] / "GitHubDesktop"),
            ("Epic Games Launcher", fmap["LOCALAPPDATA"] / "EpicGamesLauncher"),
            ("GOG Galaxy", fmap["LOCALAPPDATA"] / "GOG.com"),
            ("Cloudflare WARP", fmap["APPDATA"] / "com.cloudflare"),
            ("PCSX2", fmap["MyDocuments"] / "PCSX2"),
            ("VALORANT", fmap["LOCALAPPDATA"] / "VALORANT"),
        ]
        for pname, ppath in probes:
            try:
                if ppath.exists() and pname.lower() not in seen_names:
                    seen_names.add(pname.lower())
                    raw_apps.append(
                        {
                            "name": pname,
                            "version": "",
                            "install_location": str(ppath),
                            "uninstall_string": "",
                            "source": "portable_or_appdata",
                        }
                    )
            except OSError:
                continue

    classified: list[dict[str, Any]] = []
    matched_rule_ids: set[str] = set()
    rules = catalog.get("rules", [])

    for app in raw_apps:
        name = app["name"]
        loc = app.get("install_location", "")
        matched = None
        for rule in rules:
            # Strip PowerShell inline (?i) if needed, python supports (?i) at start
            if re.search(rule["match_regex"], name):
                matched = rule
                break
        if matched:
            rid = matched["id"]
            if rid in matched_rule_ids and rid not in {"windows_redist", "nvidia_windows"}:
                continue
            matched_rule_ids.add(rid)
            strategy = matched["strategy"]
            classified.append(
                {
                    "id": rid,
                    "windows_name": name,
                    "version": app.get("version", ""),
                    "install_location": loc,
                    "uninstall_string": app.get("uninstall_string", ""),
                    "source": app.get("source", "unknown"),
                    "strategy": strategy,
                    "arch_pacman": list(matched.get("arch_pacman", [])),
                    "arch_aur": list(matched.get("arch_aur", [])),
                    "arch_flatpak": matched.get("arch_flatpak"),
                    "notes": matched.get("notes", ""),
                    "selected": strategy in {"convert_and_install", "replace_with_linux"},
                }
            )
        elif loc and re.search(r"\\(SteamLibrary|Games|Cracked Games)\\", loc, re.IGNORECASE):
            classified.append(
                {
                    "id": "game_" + re.sub(r"[^a-zA-Z0-9._-]", "_", name),
                    "windows_name": name,
                    "version": app.get("version", ""),
                    "install_location": loc,
                    "uninstall_string": app.get("uninstall_string", ""),
                    "source": app.get("source", "unknown"),
                    "strategy": "wine_or_proton",
                    "arch_pacman": [],
                    "arch_aur": [],
                    "arch_flatpak": None,
                    "notes": "Windows game; run on Arch via Steam Proton or Heroic/Wine.",
                    "selected": False,
                }
            )
        else:
            classified.append(
                {
                    "id": "unclassified_" + re.sub(r"[^a-zA-Z0-9._-]", "_", name),
                    "windows_name": name,
                    "version": app.get("version", ""),
                    "install_location": loc,
                    "uninstall_string": app.get("uninstall_string", ""),
                    "source": app.get("source", "unknown"),
                    "strategy": "unclassified_review",
                    "arch_pacman": [],
                    "arch_aur": [],
                    "arch_flatpak": None,
                    "notes": "Review manually: check pacman/AUR or run via Wine/Bottles.",
                    "selected": False,
                }
            )

    return {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "total_apps": len(classified),
        "apps": classified,
    }


def _sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def export_selected_bundle(
    destination: Path,
    selected_items: list[BackupItem],
    drive_meta: dict[str, Any],
    apps_manifest: dict[str, Any] | None = None,
    driver_options: dict[str, Any] | None = None,
    progress_cb: Callable[[str, int, int], None] | None = None,
) -> Path:
    """
    Export only the user-selected BackupItems and app/driver selections into
    a self-contained WinToLinBackup directory.
    """
    dest = destination.resolve()
    active_items = [it for it in selected_items if it.selected]
    for item in active_items:
        source = item.windows_source.resolve(strict=False)
        if source == dest or source in dest.parents or dest in source.parents:
            raise ValueError(
                f"Backup destination overlaps a selected source folder: {source} and {dest}"
            )

    dest.mkdir(parents=True, exist_ok=True)
    # A failed refresh must not leave an older manifest claiming this bundle is current.
    (dest / "manifest.json").unlink(missing_ok=True)
    total_files = sum(it.file_count for it in active_items)
    total_bytes = 0
    processed = 0

    manifest_entries: list[dict[str, Any]] = []
    for item in active_items:
        bundle_root = dest / item.bundle_rel_root
        if not bundle_root.resolve(strict=False).is_relative_to(dest):
            raise ValueError(f"Unsafe bundle path: {item.bundle_rel_root}")
        bundle_root.mkdir(parents=True, exist_ok=True)

        files_meta: list[dict[str, Any]] = []
        for src_file, rel_path, size, mtime in item.files:
            target = bundle_root / rel_path
            if not target.resolve(strict=False).is_relative_to(dest):
                raise ValueError(f"Unsafe payload path: {rel_path}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, target)
            copied_stat = target.stat()
            source_stat = src_file.stat()
            if copied_stat.st_size != source_stat.st_size:
                raise OSError(f"Source changed or copy was incomplete: {src_file}")
            total_bytes += copied_stat.st_size
            copied_mtime = datetime.fromtimestamp(copied_stat.st_mtime, tz=timezone.utc).isoformat()
            sha = _sha256_path(target) if item.hash_files else None
            files_meta.append(
                {
                    "rel_path": rel_path,
                    "size": copied_stat.st_size,
                    "mtime_utc": copied_mtime,
                    "sha256": sha,
                }
            )
            processed += 1
            if progress_cb:
                progress_cb(f"Copied {item.name}: {rel_path}", processed, total_files)

        manifest_entries.append(
            {
                "id": item.id,
                "kind": item.kind,
                "name": item.name,
                "windows_source": str(item.windows_source),
                "bundle_rel_root": item.bundle_rel_root,
                "is_single_file": item.is_single_file,
                "xdg_env": item.xdg_env,
                "linux_rel_home": item.linux_rel_home,
                "linux_target": item.linux_target,
                "permissions": item.permissions,
                "steam_appid": item.steam_appid,
                "proton_rel_user": item.proton_rel_user,
                "linux_native_path": item.linux_native_path,
                "files": files_meta,
            }
        )

    manifest_obj = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_os": "Windows" if os.name == "nt" else os.name,
        "source_user": os.environ.get("USERNAME", os.environ.get("USER", "user")),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "entries": manifest_entries,
    }
    drives_obj = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "drive_items": drive_meta.get("drive_items", []),
        "discovered_steam_games": drive_meta.get("discovered_steam_games", []),
    }
    (dest / "drives-inventory.json").write_text(json.dumps(drives_obj, indent=2), encoding="utf-8")

    if apps_manifest is not None:
        # Store only the user's checked apps in apps-manifest.json (and keep full copy in apps-manifest-all.json)
        (dest / "apps-manifest-all.json").write_text(json.dumps(apps_manifest, indent=2), encoding="utf-8")
        filtered_apps = [a for a in apps_manifest.get("apps", []) if a.get("selected", False)]
        selected_manifest = {
            "schema_version": 1,
            "created_utc": apps_manifest.get("created_utc"),
            "total_apps": len(filtered_apps),
            "apps": filtered_apps,
            "driver_options": driver_options or {},
        }
        (dest / "apps-manifest.json").write_text(json.dumps(selected_manifest, indent=2), encoding="utf-8")

        # Export VS Code / pip / npm lists if present on host
        for cmd, args, out_name in (
            ("code", ["--list-extensions"], "vscode-extensions.txt"),
            ("pip", ["list", "--format=freeze"], "pip-requirements.txt"),
        ):
            if shutil.which(cmd):
                try:
                    proc = subprocess.run([cmd, *args], capture_output=True, text=True, check=False)
                    if proc.returncode == 0 and proc.stdout.strip():
                        (dest / out_name).write_text(proc.stdout, encoding="utf-8")
                except OSError:
                    pass

    # Copy config files, CLI scripts, AND the GUI app itself so Arch Linux runs the exact same app!
    for cfg in ("mappings.json", "app_catalog.json"):
        src_cfg = REPO_ROOT / cfg
        if src_cfg.is_file():
            shutil.copy2(src_cfg, dest / cfg)

    for script in (
        "restore-arch.sh",
        "restore_arch.py",
        "migrate-apps.sh",
        "migrate_apps.py",
        "install-game-drivers.sh",
        "install_game_drivers.py",
        "launch-wintolin-arch.sh",
    ):
        src_s = LINUX_DIR / script
        if src_s.is_file():
            shutil.copy2(src_s, dest / script)

    app_dir = REPO_ROOT / "app"
    for gui_file in ("wintolin_core.py", "wintolin_gui.py"):
        src_g = app_dir / gui_file
        if src_g.is_file():
            shutil.copy2(src_g, dest / gui_file)

    manifest_tmp = dest / ".manifest.json.tmp"
    manifest_tmp.write_text(json.dumps(manifest_obj, indent=2), encoding="utf-8")
    os.replace(manifest_tmp, dest / "manifest.json")

    return dest
