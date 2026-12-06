#!/usr/bin/env python3
"""
WinToLin Arch Linux Restore Tool

Restores a Windows export bundle (created by export-windows.ps1) into standard
Arch Linux XDG directories, dotfiles with proper POSIX permissions, and an
organized canonical game save archive ($XDG_DATA_HOME/game-saves) with
automatic linking to native Linux game paths and Steam Proton prefixes.

Defaults to dry-run mode; pass --apply to write changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def parse_user_dirs(home: Path, config_home: Path) -> dict[str, Path]:
    """Read XDG user directories from env, user-dirs.dirs, or Linux defaults."""
    defaults = {
        "XDG_DESKTOP_DIR": home / "Desktop",
        "XDG_DOCUMENTS_DIR": home / "Documents",
        "XDG_DOWNLOAD_DIR": home / "Downloads",
        "XDG_MUSIC_DIR": home / "Music",
        "XDG_PICTURES_DIR": home / "Pictures",
        "XDG_VIDEOS_DIR": home / "Videos",
    }

    resolved = dict(defaults)
    user_dirs_file = config_home / "user-dirs.dirs"
    if user_dirs_file.is_file():
        pattern = re.compile(r'^(XDG_[A-Z_]+_DIR)\s*=\s*"([^"]+)"\s*$')
        for line in user_dirs_file.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = pattern.match(stripped)
            if not match:
                continue
            key, raw_val = match.groups()
            if key in resolved:
                expanded = raw_val.replace("$HOME", str(home))
                if expanded.startswith("~/"):
                    expanded = str(home / expanded[2:])
                resolved[key] = Path(expanded)

    for key in list(resolved.keys()):
        env_val = os.environ.get(key)
        if env_val:
            resolved[key] = Path(env_val)

    return resolved


def get_linux_env(home_override: Path | None = None) -> dict[str, Any]:
    """Resolve HOME and XDG Base Directory paths for the current Linux user."""
    home = home_override.resolve() if home_override else Path.home().resolve()
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    state_home = Path(os.environ.get("XDG_STATE_HOME") or (home / ".local" / "state"))

    if home_override is not None:
        config_home = home / ".config"
        data_home = home / ".local" / "share"
        state_home = home / ".local" / "state"

    user_dirs = parse_user_dirs(home, config_home)
    return {
        "HOME": home,
        "XDG_CONFIG_HOME": config_home,
        "XDG_DATA_HOME": data_home,
        "XDG_STATE_HOME": state_home,
        "USER_DIRS": user_dirs,
    }


def expand_linux_target(template: str, env_map: dict[str, Any]) -> Path:
    """Expand $HOME, $XDG_*_HOME, and $XDG_*_DIR variables."""
    result = template
    replacements = {
        "$XDG_CONFIG_HOME": str(env_map["XDG_CONFIG_HOME"]),
        "$XDG_DATA_HOME": str(env_map["XDG_DATA_HOME"]),
        "$XDG_STATE_HOME": str(env_map["XDG_STATE_HOME"]),
        "$HOME": str(env_map["HOME"]),
    }
    for xdg_key, xdg_path in env_map.get("USER_DIRS", {}).items():
        replacements[f"${xdg_key}"] = str(xdg_path)
    for token, value in replacements.items():
        result = result.replace(token, value)
    return Path(result)


def resolve_entry_target(entry: dict[str, Any], env_map: dict[str, Any]) -> Path:
    """Determine the destination path on Arch Linux for a manifest entry."""
    xdg_env = entry.get("xdg_env")
    if entry.get("kind") == "xdg_dir" and xdg_env and xdg_env in env_map["USER_DIRS"]:
        return env_map["USER_DIRS"][xdg_env]
    linux_target = entry.get("linux_target")
    if linux_target:
        target = expand_linux_target(linux_target, env_map).resolve()
        # Export bundles are data, not instructions to write arbitrary system paths.
        # XDG directories may legitimately live outside HOME, so allow only those
        # configured roots in addition to HOME.
        allowed_roots = {Path(env_map["HOME"]).resolve()}
        allowed_roots.update(
            Path(value).resolve()
            for key, value in env_map.items()
            if key.startswith("XDG_") and isinstance(value, (str, Path))
        )
        allowed_roots.update(Path(value).resolve() for value in env_map.get("USER_DIRS", {}).values())
        if not any(target == root or root in target.parents for root in allowed_roots):
            raise ValueError(f"Manifest target is outside configured user directories: {target}")
        return target
    raise ValueError(f"Manifest entry {entry.get('id')} has no linux_target")


def safe_join(root: Path, rel_path: str) -> Path:
    """Safely join a relative path without allowing directory traversal."""
    rel_clean = rel_path.replace("\\", "/").lstrip("/")
    candidate = (root / rel_clean).resolve()
    root_resolved = root.resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise ValueError(f"Unsafe relative path detected: {rel_path}")
    return candidate


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest for a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def normalize_crlf_if_needed(target: Path, entry_kind: str, permissions: str) -> bool:
    """Convert CRLF to LF for text dotfiles such as .gitconfig and .ssh/config."""
    if entry_kind != "dotfile":
        return False
    name = target.name.lower()
    should_normalize = (
        name in {".gitconfig", "config", "known_hosts", "authorized_keys"}
        or (permissions == "ssh" and not name.endswith(".pub") and name.startswith("id_"))
    )
    if not should_normalize or not target.is_file():
        return False
    raw = target.read_bytes()
    if b"\r\n" in raw and b"\x00" not in raw:
        target.write_bytes(raw.replace(b"\r\n", b"\n"))
        return True
    return False


def apply_permissions(target: Path, perm_mode: str, is_dir: bool) -> None:
    """Apply Linux-appropriate POSIX permissions to restored dotfiles."""
    if os.name == "nt":
        return
    if perm_mode == "ssh":
        if is_dir:
            os.chmod(target, stat.S_IRWXU)
        else:
            name = target.name.lower()
            if name.endswith(".pub") or name == "known_hosts":
                os.chmod(target, 0o644)
            else:
                os.chmod(target, 0o600)
    elif perm_mode == "private_dir":
        os.chmod(target, 0o700 if is_dir else 0o600)
    elif perm_mode == "file_600" and not is_dir:
        os.chmod(target, 0o600)
    elif perm_mode == "file_644" and not is_dir:
        os.chmod(target, 0o644)


def discover_steam_libraries(env_map: dict[str, Any]) -> list[Path]:
    """Find Steam root and library folders (native and Flatpak) on Arch Linux."""
    home: Path = env_map["HOME"]
    data_home: Path = env_map["XDG_DATA_HOME"]
    candidates = [
        data_home / "Steam",
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
    ]

    libraries: list[Path] = []
    seen: set[Path] = set()

    def add_lib(path: Path) -> None:
        if path.is_dir():
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                libraries.append(resolved)

    for cand in candidates:
        add_lib(cand)

    # Parse libraryfolders.vdf to discover secondary Steam libraries (e.g. /mnt/games/SteamLibrary)
    vdf_path_re = re.compile(r'"path"\s+"([^"]+)"')
    for lib in list(libraries):
        vdf = lib / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            text = vdf.read_text(encoding="utf-8", errors="replace")
            for match in vdf_path_re.finditer(text):
                extra = Path(match.group(1).replace("\\\\", "/"))
                add_lib(extra)

    return libraries


def find_proton_steamuser_dir(libraries: list[Path], steam_appid: str) -> Path | None:
    """Return the Proton prefix steamuser directory for a given Steam AppID if present."""
    for lib in libraries:
        steamuser = lib / "steamapps" / "compatdata" / str(steam_appid) / "pfx" / "drive_c" / "users" / "steamuser"
        if steamuser.is_dir():
            return steamuser
    return None


def link_or_copy_save(
    canonical_dir: Path,
    target_path: Path,
    mode: str,
    apply: bool,
    force: bool = False,
) -> tuple[str, str]:
    """
    Place a save from canonical_dir into target_path (native Linux or Proton).
    Returns (status, detail).
    """
    if not canonical_dir.exists():
        return ("skipped", f"Canonical save missing: {canonical_dir}")

    if target_path.is_symlink():
        try:
            if target_path.resolve() == canonical_dir.resolve():
                return ("already_linked", str(target_path))
        except OSError:
            pass
        if not force:
            return ("conflict", f"Existing symlink points elsewhere: {target_path}")

    if target_path.exists() and not target_path.is_symlink():
        if target_path.is_dir() and not any(target_path.iterdir()):
            # Empty placeholder directory created by Proton/game first-launch can be replaced safely
            if apply:
                target_path.rmdir()
        elif not force:
            return ("conflict", f"Target already exists and is non-empty: {target_path}")

    if not apply:
        action = "would_symlink" if mode == "symlink" else "would_copy"
        return (action, f"{target_path} <- {canonical_dir}")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    if force and (target_path.exists() or target_path.is_symlink()):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = target_path.with_name(f"{target_path.name}.wintolin-backup-{stamp}")
        suffix = 1
        while backup_path.exists() or backup_path.is_symlink():
            backup_path = target_path.with_name(f"{target_path.name}.wintolin-backup-{stamp}-{suffix}")
            suffix += 1
        shutil.move(str(target_path), str(backup_path))
        print(f"  [preserved existing save] {target_path} -> {backup_path}")

    if mode == "symlink":
        os.symlink(canonical_dir, target_path, target_is_directory=canonical_dir.is_dir())
        return ("linked", f"{target_path} -> {canonical_dir}")

    if canonical_dir.is_dir():
        shutil.copytree(canonical_dir, target_path, dirs_exist_ok=True)
    else:
        shutil.copy2(canonical_dir, target_path)
    return ("copied", f"{canonical_dir} -> {target_path}")


def link_saved_games_from_index(
    index_path: Path,
    env_map: dict[str, Any],
    mode: str,
    apply: bool,
    force: bool = False,
) -> dict[str, int]:
    """Link canonical saves in $XDG_DATA_HOME/game-saves to native & Proton targets."""
    if not index_path.is_file():
        print(f"No saves index found at {index_path}. Run restore first.", file=sys.stderr)
        return {"linked": 0, "already": 0, "pending": 0, "conflicts": 0}

    index_data = json.loads(index_path.read_text(encoding="utf-8"))
    steam_libs = discover_steam_libraries(env_map)

    stats = {"linked": 0, "already": 0, "pending": 0, "conflicts": 0}

    print("\n=== Game Save Linking (Native Linux & Steam Proton) ===")
    if steam_libs:
        print("Detected Steam libraries:")
        for lib in steam_libs:
            print(f"  - {lib}")
    else:
        print("No Steam installation detected yet (native Linux paths will still be checked).")

    for item in index_data.get("games", []):
        name = item["name"]
        canonical = Path(item["canonical_linux_path"])
        native_tmpl = item.get("linux_native_path")
        steam_appid = item.get("steam_appid")
        proton_rel = item.get("proton_rel_user")

        placed_any = False

        if native_tmpl:
            native_target = expand_linux_target(native_tmpl, env_map)
            status, detail = link_or_copy_save(canonical, native_target, mode, apply, force)
            if status in {"linked", "copied", "would_symlink", "would_copy"}:
                stats["linked"] += 1
                placed_any = True
                print(f"  [native:{status}] {name}: {detail}")
            elif status == "already_linked":
                stats["already"] += 1
                placed_any = True
                print(f"  [native:ok] {name}: already linked ({detail})")
            elif status == "conflict":
                stats["conflicts"] += 1
                print(f"  [native:CONFLICT] {name}: {detail} (use --force-link to replace)")

        if steam_appid and proton_rel:
            steamuser = find_proton_steamuser_dir(steam_libs, str(steam_appid))
            if steamuser:
                proton_target = safe_join(steamuser, proton_rel)
                status, detail = link_or_copy_save(canonical, proton_target, mode, apply, force)
                if status in {"linked", "copied", "would_symlink", "would_copy"}:
                    stats["linked"] += 1
                    placed_any = True
                    print(f"  [proton:{status}] {name} (AppID {steam_appid}): {detail}")
                elif status == "already_linked":
                    stats["already"] += 1
                    placed_any = True
                    print(f"  [proton:ok] {name} (AppID {steam_appid}): already linked")
                elif status == "conflict":
                    stats["conflicts"] += 1
                    print(f"  [proton:CONFLICT] {name}: {detail}")
            elif not placed_any:
                stats["pending"] += 1
                print(
                    f"  [proton:pending] {name} (AppID {steam_appid}): prefix not created yet; "
                    f"save is safe at {canonical}"
                )

    return stats


def backup_conflict_file(
    existing_path: Path,
    home: Path,
    conflict_root: Path,
) -> Path:
    """Move an existing colliding file into the WinToLin conflict backup directory."""
    try:
        rel = existing_path.resolve().relative_to(home.resolve())
    except ValueError:
        rel = Path(existing_path.name)
    backup_dest = conflict_root / rel
    backup_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(existing_path), str(backup_dest))
    return backup_dest


def restore_bundle(
    bundle_dir: Path,
    env_map: dict[str, Any],
    apply: bool,
    only_kinds: set[str] | None,
    conflict_policy: str,
    verify_hashes: bool,
    link_mode: str,
    force_link: bool,
) -> int:
    """Restore a Windows export bundle to Arch Linux standard locations."""
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"Error: manifest.json not found in {bundle_dir}", file=sys.stderr)
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    entries = manifest.get("entries", [])
    if isinstance(entries, dict):
        entries = [entries]

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    conflict_root = env_map["XDG_STATE_HOME"] / "wintolin" / "conflicts" / timestamp

    copied = 0
    skipped_identical = 0
    skipped_conflict = 0
    backed_up_conflicts = 0
    hash_failures = 0

    games_index: list[dict[str, Any]] = []

    mode_label = "APPLY" if apply else "DRY-RUN"
    print(f"=== WinToLin Arch Restore ({mode_label}) ===")
    print(f"Bundle: {bundle_dir}")
    print(f"Target HOME: {env_map['HOME']}")

    for entry in entries:
        kind = entry.get("kind", "")
        if only_kinds and kind not in only_kinds:
            continue

        target_root = resolve_entry_target(entry, env_map)
        bundle_root = safe_join(bundle_dir, entry["bundle_rel_root"])
        is_single_file = bool(entry.get("is_single_file"))
        permissions = entry.get("permissions", "default")
        files = entry.get("files", [])
        if isinstance(files, dict):
            files = [files]

        print(f"\n[{kind}] {entry.get('name')} ({len(files)} files) -> {target_root}")

        if apply and not is_single_file:
            target_root.mkdir(parents=True, exist_ok=True)
            apply_permissions(target_root, permissions, is_dir=True)

        for file_meta in files:
            rel_path = file_meta["rel_path"]
            src_file = safe_join(bundle_root, rel_path)
            if not src_file.is_file():
                print(f"  [MISSING IN BUNDLE] {src_file}", file=sys.stderr)
                hash_failures += 1
                continue

            expected_hash = file_meta.get("sha256")
            if expected_hash and (verify_hashes or apply):
                actual_hash = sha256_file(src_file)
                if actual_hash != expected_hash:
                    print(
                        f"  [HASH MISMATCH] {src_file} (expected {expected_hash}, got {actual_hash})",
                        file=sys.stderr,
                    )
                    hash_failures += 1
                    continue

            dest_file = target_root if is_single_file else safe_join(target_root, rel_path)

            if dest_file.exists():
                if expected_hash and dest_file.is_file() and sha256_file(dest_file) == expected_hash:
                    skipped_identical += 1
                    continue
                if not expected_hash and dest_file.is_file() and sha256_file(dest_file) == sha256_file(src_file):
                    skipped_identical += 1
                    continue

                if conflict_policy == "skip":
                    skipped_conflict += 1
                    print(f"  [skip-existing] {dest_file}")
                    continue
                elif conflict_policy == "backup":
                    backed_up_conflicts += 1
                    if apply:
                        bkp = backup_conflict_file(dest_file, env_map["HOME"], conflict_root)
                        print(f"  [conflict->backup] {dest_file} -> {bkp}")
                    else:
                        print(f"  [would-backup-conflict] {dest_file}")

            if apply:
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dest_file)
                normalize_crlf_if_needed(dest_file, kind, permissions)
                apply_permissions(dest_file, permissions, is_dir=False)

                # Apply directory permissions for intermediate folders in ssh/private_dir
                if permissions in {"ssh", "private_dir"}:
                    parent = dest_file.parent
                    while parent != target_root and target_root in parent.parents:
                        apply_permissions(parent, permissions, is_dir=True)
                        parent = parent.parent

            copied += 1

        if kind in {"known_game", "auto_save", "custom_save"}:
            games_index.append(
                {
                    "id": entry.get("id"),
                    "name": entry.get("name"),
                    "kind": kind,
                    "windows_source": entry.get("windows_source"),
                    "canonical_linux_path": str(target_root),
                    "steam_appid": entry.get("steam_appid"),
                    "proton_rel_user": entry.get("proton_rel_user"),
                    "linux_native_path": entry.get("linux_native_path"),
                }
            )

    saves_root = env_map["XDG_DATA_HOME"] / "game-saves"
    index_path = saves_root / "saves-index.json"

    if games_index:
        if apply:
            saves_root.mkdir(parents=True, exist_ok=True)
            # Merge with any prior index entries by id
            existing_map: dict[str, dict[str, Any]] = {}
            if index_path.is_file():
                prior = json.loads(index_path.read_text(encoding="utf-8"))
                for g in prior.get("games", []):
                    existing_map[g["id"]] = g
            for g in games_index:
                existing_map[g["id"]] = g

            merged = {
                "schema_version": 1,
                "updated_utc": datetime.now(timezone.utc).isoformat(),
                "games": list(existing_map.values()),
            }
            index_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")

            # Install helper copy of restore_arch.py for later --link-saves without USB
            self_script = Path(__file__).resolve()
            if self_script.is_file():
                shutil.copy2(self_script, saves_root / "restore_arch.py")

        # During dry-run, link against in-memory index preview if index_path doesn't exist yet
        if apply:
            link_saved_games_from_index(index_path, env_map, link_mode, apply=True, force=force_link)
        else:
            # Preview game linking using an in-memory temporary check
            steam_libs = discover_steam_libraries(env_map)
            print("\n=== Planned Game Save Links (Preview) ===")
            for g in games_index:
                if g.get("linux_native_path"):
                    nt = expand_linux_target(g["linux_native_path"], env_map)
                    print(f"  [native] {g['name']} -> {nt}")
                if g.get("steam_appid") and g.get("proton_rel_user"):
                    su = find_proton_steamuser_dir(steam_libs, str(g["steam_appid"]))
                    if su:
                        print(f"  [proton:ready] {g['name']} -> {su / g['proton_rel_user']}")
                    else:
                        print(
                            f"  [proton:pending] {g['name']} (AppID {g['steam_appid']}) "
                            f"stored at {g['canonical_linux_path']}"
                        )

    print("\n=== Summary ===")
    print(f"  Files {'restored' if apply else 'to restore'}: {copied}")
    print(f"  Identical skipped: {skipped_identical}")
    print(f"  Conflicts ({conflict_policy}): {backed_up_conflicts if conflict_policy == 'backup' else skipped_conflict}")
    if hash_failures:
        print(f"  Integrity/hash errors: {hash_failures}", file=sys.stderr)
        return 1

    if not apply:
        print("\nDry-run complete. Re-run with --apply to perform the restore.")
    else:
        print("\nRestore complete!")
        if games_index:
            print(
                f"Game saves are stored in {saves_root}.\n"
                f"When you install additional Steam/Proton games later, run:\n"
                f"  python3 {saves_root / 'restore_arch.py'} --link-saves --apply"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Restore WinToLin Windows backup bundle into Arch Linux XDG locations."
    )
    parser.add_argument(
        "--bundle",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Path to the WinToLinBackup folder containing manifest.json (default: script directory).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write files/symlinks (without this flag, runs in safe dry-run mode).",
    )
    parser.add_argument(
        "--link-saves",
        action="store_true",
        help="Link already-restored saves from $XDG_DATA_HOME/game-saves into native & Steam Proton paths.",
    )
    parser.add_argument(
        "--only",
        choices=["personal", "dotfiles", "games", "steam", "drives"],
        action="append",
        help="Restore only specific categories (can be passed multiple times).",
    )
    parser.add_argument(
        "--conflict",
        choices=["backup", "skip", "overwrite"],
        default="backup",
        help="How to handle existing non-identical files on Arch Linux (default: backup).",
    )
    parser.add_argument(
        "--link-mode",
        choices=["symlink", "copy"],
        default="symlink",
        help="How to connect canonical game saves to native/Proton paths (default: symlink).",
    )
    parser.add_argument(
        "--force-link",
        action="store_true",
        help="Replace non-empty target save directories when linking saves.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify SHA-256 checksums even during dry-run.",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Override target $HOME directory (mainly for testing).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    env_map = get_linux_env(args.home)

    if args.link_saves:
        index_path = env_map["XDG_DATA_HOME"] / "game-saves" / "saves-index.json"
        link_saved_games_from_index(
            index_path=index_path,
            env_map=env_map,
            mode=args.link_mode,
            apply=args.apply,
            force=args.force_link,
        )
        return 0

    only_kinds: set[str] | None = None
    if args.only:
        kind_map = {
            "personal": {"xdg_dir"},
            "dotfiles": {"dotfile"},
            "games": {"known_game", "auto_save", "custom_save"},
            "steam": {"steam_userdata"},
            "drives": {"drive_data"},
        }
        only_kinds = set()
        for item in args.only:
            only_kinds.update(kind_map[item])

    return restore_bundle(
        bundle_dir=args.bundle.resolve(),
        env_map=env_map,
        apply=args.apply,
        only_kinds=only_kinds,
        conflict_policy=args.conflict,
        verify_hashes=args.verify,
        link_mode=args.link_mode,
        force_link=args.force_link,
    )


if __name__ == "__main__":
    sys.exit(main())
