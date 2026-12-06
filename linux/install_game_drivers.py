#!/usr/bin/env python3
"""
WinToLin Arch Linux Game Driver & Gaming Stack Installer

Enables [multilib] in /etc/pacman.conf (with backup), detects GPU(s) and
running kernel on Arch Linux, and installs the appropriate 64-bit + 32-bit
Vulkan/OpenGL GPU drivers, Steam, Wine/Proton dependencies, GameMode,
MangoHud, and optional AUR gaming utilities (ProtonUp-Qt, Heroic, asusctl).

Defaults to dry-run mode; pass --apply to modify pacman.conf and install.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def detect_gpus_from_lspci(lspci_output: str | None = None) -> set[str]:
    """Detect GPU vendors ('nvidia', 'amd', 'intel') from lspci output."""
    if lspci_output is None:
        if not shutil.which("lspci"):
            return set()
        proc = subprocess.run(["lspci", "-nn"], capture_output=True, text=True, check=False)
        lspci_output = proc.stdout

    vendors: set[str] = set()
    for line in lspci_output.splitlines():
        if not re.search(r"(VGA compatible controller|3D controller|Display controller)", line, re.IGNORECASE):
            continue
        low = line.lower()
        if "nvidia" in low:
            vendors.add("nvidia")
        if "amd" in low or "advanced micro devices" in low or "ati " in low:
            vendors.add("amd")
        if "intel" in low:
            vendors.add("intel")
    return vendors


def detect_kernel_pkgbase(uname_release: str | None = None) -> str:
    """Detect the installed Arch kernel pkgbase ('linux', 'linux-zen', 'linux-lts', etc.)."""
    release = uname_release
    if release is None:
        if hasattr(os, "uname"):
            release = os.uname().release
        else:
            return "linux"

    pkgbase_file = Path("/usr/lib/modules") / release / "pkgbase"
    if pkgbase_file.is_file():
        return pkgbase_file.read_text(encoding="utf-8").strip() or "linux"

    low = release.lower()
    if "zen" in low:
        return "linux-zen"
    if "lts" in low:
        return "linux-lts"
    if "hardened" in low:
        return "linux-hardened"
    return "linux"


def detect_asus_hardware(bundle_dir: Path | None = None) -> bool:
    """Detect ASUS hardware via DMI sys_vendor or apps-manifest.json."""
    dmi_vendor = Path("/sys/class/dmi/id/sys_vendor")
    if dmi_vendor.is_file():
        if "asus" in dmi_vendor.read_text(encoding="utf-8", errors="replace").lower():
            return True
    if bundle_dir:
        apps_manifest = bundle_dir / "apps-manifest.json"
        if apps_manifest.is_file():
            try:
                data = json.loads(apps_manifest.read_text(encoding="utf-8-sig"))
                for app in data.get("apps", []):
                    if app.get("id") == "asus_armoury":
                        return True
            except (OSError, ValueError):
                pass
    return False


def is_multilib_enabled(pacman_conf_text: str) -> bool:
    """Return True if an active (uncommented) [multilib] section exists."""
    return bool(re.search(r"(?m)^\s*\[multilib\]\s*$", pacman_conf_text))


def enable_multilib_text(pacman_conf_text: str) -> tuple[str, bool]:
    """
    Uncomment [multilib] and its following Include line in pacman.conf text,
    or append a [multilib] block if absent. Returns (new_text, changed).
    """
    if is_multilib_enabled(pacman_conf_text):
        return (pacman_conf_text, False)

    pattern = re.compile(
        r"(?m)^[ \t]*#[ \t]*\[multilib\][ \t]*\r?\n[ \t]*#[ \t]*(Include[ \t]*=[ \t]*/etc/pacman\.d/mirrorlist)[ \t]*$"
    )
    if pattern.search(pacman_conf_text):
        updated = pattern.sub(r"[multilib]\n\1", pacman_conf_text, count=1)
        return (updated, True)

    suffix = "\n" if pacman_conf_text.endswith("\n") else "\n\n"
    updated = (
        pacman_conf_text
        + suffix
        + "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n"
    )
    return (updated, True)


def build_driver_plan(
    gpu_vendors: set[str],
    kernel_pkgbase: str = "linux",
    nvidia_driver: str = "open",
    include_gaming_stack: bool = True,
    is_asus: bool = False,
) -> dict[str, Any]:
    """Build deduplicated Arch pacman + AUR package lists for GPU & gaming support."""
    pacman_pkgs: list[str] = []
    aur_pkgs: list[str] = []
    notes: list[str] = []

    def add_pacman(*names: str) -> None:
        for name in names:
            if name and name not in pacman_pkgs:
                pacman_pkgs.append(name)

    def add_aur(*names: str) -> None:
        for name in names:
            if name and name not in aur_pkgs:
                aur_pkgs.append(name)

    if not gpu_vendors:
        notes.append("No GPU detected automatically; pass --gpu nvidia|amd|intel to select drivers explicitly.")

    if "nvidia" in gpu_vendors:
        use_dkms = kernel_pkgbase != "linux"
        if nvidia_driver == "open":
            mod_pkg = "nvidia-open-dkms" if use_dkms else "nvidia-open"
        else:
            mod_pkg = "nvidia-dkms" if use_dkms else "nvidia"

        if use_dkms:
            add_pacman(f"{kernel_pkgbase}-headers")
        add_pacman(
            mod_pkg,
            "nvidia-utils",
            "lib32-nvidia-utils",
            "nvidia-settings",
            "vulkan-icd-loader",
            "lib32-vulkan-icd-loader",
        )
        notes.append(
            "Ensure kernel parameter 'nvidia_drm.modeset=1' is enabled (standard on modern Arch nvidia-utils; "
            "required for Wayland & PRIME offload)."
        )

    if "amd" in gpu_vendors:
        add_pacman(
            "mesa",
            "lib32-mesa",
            "vulkan-radeon",
            "lib32-vulkan-radeon",
            "libva-mesa-driver",
            "vulkan-icd-loader",
            "lib32-vulkan-icd-loader",
        )

    if "intel" in gpu_vendors:
        add_pacman(
            "mesa",
            "lib32-mesa",
            "vulkan-intel",
            "lib32-vulkan-intel",
            "intel-media-driver",
            "vulkan-icd-loader",
            "lib32-vulkan-icd-loader",
        )

    if include_gaming_stack:
        add_pacman(
            "steam",
            "gamemode",
            "lib32-gamemode",
            "mangohud",
            "lib32-mangohud",
            "goverlay",
            "wine-staging",
            "winetricks",
            "gamescope",
            "vulkan-tools",
            "lib32-pipewire",
        )
        add_aur("protonup-qt", "heroic-games-launcher-bin")

    if is_asus:
        add_aur("asusctl", "rog-control-center")
        notes.append("ASUS hardware detected: asusctl + rog-control-center replace Armoury Crate on Arch Linux.")

    return {
        "gpu_vendors": sorted(gpu_vendors),
        "kernel_pkgbase": kernel_pkgbase,
        "pacman": pacman_pkgs,
        "aur": aur_pkgs,
        "notes": notes,
    }


def parse_gpu_override(gpu_arg: str, bundle_dir: Path | None = None) -> set[str]:
    """Resolve --gpu CLI value into a vendor set."""
    gpu_arg = gpu_arg.strip().lower()
    if gpu_arg == "auto":
        vendors = detect_gpus_from_lspci()
        if not vendors and bundle_dir:
            apps_manifest = bundle_dir / "apps-manifest.json"
            if apps_manifest.is_file():
                try:
                    data = json.loads(apps_manifest.read_text(encoding="utf-8-sig"))
                    for app in data.get("apps", []):
                        if app.get("id") == "nvidia_windows":
                            vendors.add("nvidia")
                except (OSError, ValueError):
                    pass
        return vendors
    vendors = {part.strip() for part in gpu_arg.split(",") if part.strip()}
    invalid = vendors - {"nvidia", "amd", "intel"}
    if invalid or not vendors:
        allowed = "auto, nvidia, amd, intel (or a comma-separated combination)"
        raise ValueError(f"Invalid GPU selection {gpu_arg!r}; choose {allowed}.")
    return vendors


def print_driver_plan(plan: dict[str, Any], multilib_enabled: bool) -> None:
    """Print the Arch Linux gaming driver installation plan."""
    print("=== WinToLin Arch Linux Game Driver Plan ===")
    print(f"Detected GPUs   : {', '.join(plan['gpu_vendors']) if plan['gpu_vendors'] else 'none'}")
    print(f"Kernel pkgbase  : {plan['kernel_pkgbase']}")
    print(f"[multilib] repo : {'enabled' if multilib_enabled else 'disabled (will enable in /etc/pacman.conf)'}")
    print(f"\npacman packages [{len(plan['pacman'])}]:")
    print("  " + (" ".join(plan["pacman"]) if plan["pacman"] else "(none)"))
    print(f"\nOptional AUR packages [{len(plan['aur'])}]:")
    print("  " + (" ".join(plan["aur"]) if plan["aur"] else "(none)"))
    if plan["notes"]:
        print("\nNotes:")
        for note in plan["notes"]:
            print(f"  - {note}")


def run_cmd(cmd: list[str], check: bool = True) -> int:
    print("  $ " + " ".join(cmd))
    proc = subprocess.run(cmd, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def apply_driver_plan(
    plan: dict[str, Any],
    pacman_conf_path: Path,
    with_aur: bool,
) -> int:
    """Enable [multilib] if needed and install drivers + gaming stack."""
    if not shutil.which("pacman"):
        print("Error: pacman not found. Run this command on Arch Linux.", file=sys.stderr)
        return 2

    try:
        if pacman_conf_path.is_file():
            original = pacman_conf_path.read_text(encoding="utf-8")
            updated, changed = enable_multilib_text(original)
            if changed:
                backup_path = Path(f"{pacman_conf_path}.wintolin.bak")
                print(f"\nEnabling [multilib] in {pacman_conf_path} (backup at {backup_path})...")
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", prefix="wintolin-pacman-conf-", suffix=".new",
                    dir="/tmp", delete=False,
                ) as handle:
                    handle.write(updated)
                    tmp_conf = Path(handle.name)
                try:
                    run_cmd(["sudo", "cp", str(pacman_conf_path), str(backup_path)])
                    run_cmd(["sudo", "cp", str(tmp_conf), str(pacman_conf_path)])
                finally:
                    tmp_conf.unlink(missing_ok=True)

        if plan["pacman"]:
            print("\nSyncing repositories and installing GPU + gaming packages...")
            run_cmd(["sudo", "pacman", "-Syu", "--needed", *plan["pacman"]])
    except (OSError, RuntimeError) as exc:
        print(f"Error: driver configuration or official package installation failed: {exc}", file=sys.stderr)
        return 1

    if with_aur and plan["aur"]:
        helper = next((h for h in ("paru", "yay") if shutil.which(h)), None)
        if helper:
            print(f"\nInstalling AUR gaming packages via {helper}...")
            try:
                if run_cmd([helper, "-S", "--needed", *plan["aur"]], check=False) != 0:
                    print("Error: one or more AUR packages failed to install.", file=sys.stderr)
                    return 1
            except OSError as exc:
                print(f"Error: could not start AUR helper: {exc}", file=sys.stderr)
                return 1
        else:
            print(
                "\n[NOTE] Neither paru nor yay is installed. To install AUR gaming tools later:\n"
                f"  yay -S --needed {' '.join(plan['aur'])}",
                file=sys.stderr,
            )
            return 1

    print("\nDriver installation complete! Reboot recommended before launching Steam/Proton games.")
    if shutil.which("vulkaninfo"):
        print("Verify Vulkan after reboot with: vulkaninfo --summary")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install Arch Linux GPU, Vulkan, 32-bit multilib, and Steam/Proton gaming drivers."
    )
    parser.add_argument(
        "--bundle",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Optional bundle directory (checked for apps-manifest.json hardware hints).",
    )
    parser.add_argument(
        "--gpu",
        default="auto",
        help="GPU vendor(s): 'auto', or comma-separated 'nvidia', 'amd', 'intel' (e.g. 'nvidia,intel').",
    )
    parser.add_argument(
        "--nvidia-driver",
        choices=["open", "proprietary"],
        default="open",
        help="NVIDIA kernel module variant: 'open' (RTX 20+/GTX 16+, default) or 'proprietary' (GTX 10xx and older).",
    )
    parser.add_argument(
        "--drivers-only",
        action="store_true",
        help="Install only GPU/Vulkan drivers and [multilib], skipping Steam/Wine/MangoHud/GameMode.",
    )
    parser.add_argument(
        "--with-aur",
        action="store_true",
        help="Also install AUR gaming tools (protonup-qt, heroic-games-launcher-bin, asusctl) via paru/yay.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply /etc/pacman.conf [multilib] change and run pacman (dry-run by default).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    bundle_dir = args.bundle.resolve()
    try:
        vendors = parse_gpu_override(args.gpu, bundle_dir)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    kernel_pkgbase = detect_kernel_pkgbase()
    is_asus = detect_asus_hardware(bundle_dir)

    pacman_conf = Path("/etc/pacman.conf")
    multilib_enabled = is_multilib_enabled(pacman_conf.read_text(encoding="utf-8")) if pacman_conf.is_file() else False

    plan = build_driver_plan(
        gpu_vendors=vendors,
        kernel_pkgbase=kernel_pkgbase,
        nvidia_driver=args.nvidia_driver,
        include_gaming_stack=(not args.drivers_only),
        is_asus=is_asus,
    )
    print_driver_plan(plan, multilib_enabled)

    if not args.apply:
        print("\nDry-run complete. Re-run with --apply on Arch Linux to enable [multilib] and install drivers.")
        return 0

    return apply_driver_plan(plan, pacman_conf_path=pacman_conf, with_aur=args.with_aur)


if __name__ == "__main__":
    sys.exit(main())
