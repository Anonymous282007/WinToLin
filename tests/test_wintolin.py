import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "linux"))
sys.path.insert(0, str(REPO_ROOT / "app"))

import install_game_drivers  # noqa: E402
import migrate_apps  # noqa: E402
import restore_arch  # noqa: E402
import wintolin_core  # noqa: E402
import wintolin_gui  # noqa: E402


class TestWinToLin(unittest.TestCase):
    def test_linux_scripts_use_lf_line_endings(self) -> None:
        for rel in (
            "linux/restore-arch.sh",
            "linux/restore_arch.py",
            "linux/migrate-apps.sh",
            "linux/migrate_apps.py",
            "linux/install-game-drivers.sh",
            "linux/install_game_drivers.py",
            "linux/launch-wintolin-arch.sh",
            "app/wintolin_core.py",
            "app/wintolin_gui.py",
        ):
            raw = (REPO_ROOT / rel).read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{rel} must use LF line endings for Arch Linux")

    def test_configs_json_valid(self) -> None:
        mappings = json.loads((REPO_ROOT / "mappings.json").read_text(encoding="utf-8"))
        self.assertEqual(mappings["schema_version"], 1)
        self.assertTrue(len(mappings["xdg_user_dirs"]) >= 6)
        self.assertTrue(len(mappings["known_games"]) >= 20)
        self.assertIn("documents_save_heuristics", mappings)
        self.assertIn("drive_scan", mappings)

        catalog = json.loads((REPO_ROOT / "app_catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["schema_version"], 1)
        self.assertTrue(len(catalog["rules"]) >= 20)

    def test_safe_join_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            with self.assertRaises(ValueError):
                restore_arch.safe_join(root, "../../etc/passwd")
            ok = restore_arch.safe_join(root, "sub/file.txt")
            self.assertEqual(ok, root.resolve() / "sub" / "file.txt")

    def test_user_dirs_parsing_and_expansion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = home / ".config"
            cfg.mkdir(parents=True)
            (cfg / "user-dirs.dirs").write_text(
                '# comment\nXDG_DOCUMENTS_DIR="$HOME/CustomDocs"\nXDG_PICTURES_DIR="$HOME/Media/Pics"\n',
                encoding="utf-8",
            )
            env_map = restore_arch.get_linux_env(home)
            self.assertEqual(env_map["USER_DIRS"]["XDG_DOCUMENTS_DIR"], home / "CustomDocs")
            self.assertEqual(env_map["USER_DIRS"]["XDG_PICTURES_DIR"], home / "Media" / "Pics")
            self.assertEqual(
                restore_arch.expand_linux_target("$XDG_PICTURES_DIR/From_D_Photos", env_map),
                home / "Media" / "Pics" / "From_D_Photos",
            )

    def test_hash_mismatch_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = tmp_path / "bundle"
            home = tmp_path / "linux_home"
            home.mkdir()
            payload_dir = bundle / "payload" / "xdg" / "documents"
            payload_dir.mkdir(parents=True)
            (payload_dir / "hello.txt").write_text("tampered", encoding="utf-8")

            manifest = {
                "schema_version": 1,
                "entries": [
                    {
                        "id": "xdg_documents",
                        "kind": "xdg_dir",
                        "name": "Documents",
                        "bundle_rel_root": "payload/xdg/documents",
                        "is_single_file": False,
                        "xdg_env": "XDG_DOCUMENTS_DIR",
                        "linux_target": "$HOME/Documents",
                        "permissions": "default",
                        "files": [
                            {
                                "rel_path": "hello.txt",
                                "size": 8,
                                "sha256": "0" * 64,
                            }
                        ],
                    }
                ],
            }
            (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            env_map = restore_arch.get_linux_env(home)
            rc = restore_arch.restore_bundle(
                bundle_dir=bundle,
                env_map=env_map,
                apply=True,
                only_kinds=None,
                conflict_policy="backup",
                verify_hashes=True,
                link_mode="symlink",
                force_link=False,
            )
            self.assertEqual(rc, 1)
            self.assertFalse((home / "Documents" / "hello.txt").exists())

    def test_app_scanner_and_migrator_plan(self) -> None:
        if os.name != "nt" or shutil.which("powershell.exe") is None:
            self.skipTest("Windows PowerShell integration test requires Windows")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_apps = tmp_path / "mock_apps.json"
            out_dir = tmp_path / "bundle"
            mock_apps.write_text(
                json.dumps(
                    [
                        {
                            "name": "Microsoft Visual Studio Code",
                            "version": "1.95",
                            "install_location": "D:\\Microsoft VS Code",
                            "uninstall_string": "",
                        },
                        {
                            "name": "OBS Studio",
                            "version": "31.0.3",
                            "install_location": "D:\\obs-studio",
                            "uninstall_string": "",
                        },
                        {
                            "name": "WinRAR 7.11 (64-bit)",
                            "version": "7.11",
                            "install_location": "C:\\Program Files\\WinRAR",
                            "uninstall_string": "uninstall.exe",
                        },
                        {
                            "name": "Riot Vanguard",
                            "version": "1.0",
                            "install_location": "C:\\Program Files\\Riot Vanguard",
                            "uninstall_string": "",
                        },
                        {
                            "name": "NVIDIA Graphics Driver 621.01",
                            "version": "621.01",
                            "install_location": "",
                            "uninstall_string": "",
                        },
                        {
                            "name": "Sekiro: Shadows Die Twice",
                            "version": "",
                            "install_location": "D:\\Games\\Sekiro - Shadows Die Twice",
                            "uninstall_string": "",
                        },
                    ]
                ),
                encoding="utf-8",
            )

            scan_script = REPO_ROOT / "windows" / "scan-apps.ps1"
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(scan_script),
                    "-OutputDir",
                    str(out_dir),
                    "-MockAppsPath",
                    str(mock_apps),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"scan-apps.ps1 failed:\n{proc.stdout}\n{proc.stderr}")

            (out_dir / "vscode-extensions.txt").write_text("ms-python.python\n", encoding="utf-8")
            manifest = migrate_apps.load_apps_manifest(out_dir)

            plan_default = migrate_apps.build_install_plan(manifest, out_dir, include_gpu=False)
            self.assertIn("code", plan_default["pacman"])
            self.assertIn("obs-studio", plan_default["pacman"])
            self.assertIn("7zip", plan_default["pacman"])
            self.assertNotIn("nvidia-open", plan_default["pacman"])
            self.assertEqual(plan_default["vscode_extensions"], ["ms-python.python"])
            self.assertTrue(any("Riot Vanguard" in d["name"] for d in plan_default["dropped_or_replaced"]))
            self.assertTrue(any("WinRAR" in d["name"] for d in plan_default["dropped_or_replaced"]))
            self.assertTrue(any("Sekiro" in g["name"] for g in plan_default["proton_games"]))

            plan_gpu = migrate_apps.build_install_plan(manifest, out_dir, include_gpu=True)
            self.assertIn("nvidia-open", plan_gpu["pacman"])

    def test_end_to_end_windows_export_documents_multidrive_and_arch_restore(self) -> None:
        if os.name != "nt" or shutil.which("powershell.exe") is None:
            self.skipTest("Windows PowerShell integration test requires Windows")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            win_profile = tmp_path / "WinUser"
            drive_d = tmp_path / "DriveD"
            bundle = tmp_path / "WinToLinBackup"
            arch_home = tmp_path / "ArchHome"
            custom_emu = tmp_path / "CustomEmuSaves"
            secondary_steam_lib = tmp_path / "ExtraSteamLib"

            # Populate mock Windows profile
            (win_profile / "Desktop").mkdir(parents=True)
            (win_profile / "Desktop" / "todo.txt").write_text("install arch", encoding="utf-8")

            (win_profile / "Documents").mkdir(parents=True)
            (win_profile / "Documents" / "notes.txt").write_text("from windows", encoding="utf-8")
            (win_profile / "Documents" / "song [flac].txt").write_text("brackets ok", encoding="utf-8")

            # Known game in Documents (Ghost of Tsushima) + heuristic unknown game in Documents + PCSX2 emulator
            (win_profile / "Documents" / "Ghost of Tsushima DIRECTOR'S CUT").mkdir(parents=True)
            (win_profile / "Documents" / "Ghost of Tsushima DIRECTOR'S CUT" / "auto.sav").write_bytes(b"GOT1")
            (win_profile / "Documents" / "UnknownIndieRPG" / "Saves").mkdir(parents=True)
            (win_profile / "Documents" / "UnknownIndieRPG" / "Saves" / "slot1.sav").write_bytes(b"INDIE1")
            (win_profile / "Documents" / "PCSX2" / "memcards").mkdir(parents=True)
            (win_profile / "Documents" / "PCSX2" / "memcards" / "Mcd001.ps2").write_bytes(b"PS2MC")

            # Known game in My Games (Terraria) + unknown auto-discovered game in My Games
            (win_profile / "Documents" / "My Games" / "Terraria" / "Worlds").mkdir(parents=True)
            (win_profile / "Documents" / "My Games" / "Terraria" / "Worlds" / "Main.wld").write_bytes(b"WLD123")
            (win_profile / "Documents" / "My Games" / "Borderlands 2").mkdir(parents=True)
            (win_profile / "Documents" / "My Games" / "Borderlands 2" / "Save0001.sav").write_bytes(b"BL2")

            # Known game in Saved Games (Hades)
            (win_profile / "Saved Games" / "Hades").mkdir(parents=True)
            (win_profile / "Saved Games" / "Hades" / "Profile1.sav").write_bytes(b"HADES")

            # Known game in AppData\LocalLow (Hollow Knight) + excluded junk (Microsoft)
            (win_profile / "AppData" / "LocalLow" / "Team Cherry" / "Hollow Knight").mkdir(parents=True)
            (win_profile / "AppData" / "LocalLow" / "Team Cherry" / "Hollow Knight" / "user1.dat").write_bytes(b"HK1")
            (win_profile / "AppData" / "LocalLow" / "Microsoft" / "CryptnetUrlCache").mkdir(parents=True)
            (win_profile / "AppData" / "LocalLow" / "Microsoft" / "CryptnetUrlCache" / "junk.bin").write_bytes(b"JUNK")

            # Public Documents OnlineFix save
            (win_profile / "Public" / "Documents" / "OnlineFix" / "CoopGame").mkdir(parents=True)
            (win_profile / "Public" / "Documents" / "OnlineFix" / "CoopGame" / "save.bin").write_bytes(b"ONL1")

            # Dotfiles with CRLF
            (win_profile / ".ssh").mkdir(parents=True)
            (win_profile / ".ssh" / "id_ed25519").write_bytes(b"KEYLINE1\r\nKEYLINE2\r\n")
            (win_profile / ".ssh" / "config").write_bytes(b"Host arch\r\n  User me\r\n")
            (win_profile / ".gitconfig").write_bytes(b"[user]\r\n\tname = ArchUser\r\n")

            # Extra drive D:\ simulation
            (drive_d / "Projects" / "CoolApp").mkdir(parents=True)
            (drive_d / "Projects" / "CoolApp" / "main.py").write_text("print('hi')", encoding="utf-8")
            (drive_d / "Photos").mkdir(parents=True)
            (drive_d / "Photos" / "vacation.jpg").write_bytes(b"JPGDATA")
            (drive_d / "Blender").mkdir(parents=True)
            (drive_d / "Blender" / "blender.exe").write_bytes(b"WINEXE")
            (drive_d / "SteamLibrary" / "steamapps").mkdir(parents=True)
            (drive_d / "SteamLibrary" / "steamapps" / "appmanifest_1091500.acf").write_text(
                '"AppState"\n{\n  "appid" "1091500"\n  "name" "Cyberpunk 2077"\n}\n',
                encoding="utf-8",
            )
            (drive_d / "Games" / "PortableRPG" / "Saves").mkdir(parents=True)
            (drive_d / "Games" / "PortableRPG" / "Saves" / "hero.sav").write_bytes(b"PORTABLE")
            (drive_d / "Games" / "PortableRPG" / "game.exe").write_bytes(b"BIGBIN")

            # Custom save folder
            custom_emu.mkdir(parents=True)
            (custom_emu / "memcard.mcr").write_bytes(b"PS1")

            # Run PowerShell export script
            ps_script = REPO_ROOT / "windows" / "export-windows.ps1"
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-UserProfileOverride",
                    str(win_profile),
                    "-Destination",
                    str(bundle),
                    "-CustomSavePaths",
                    str(custom_emu),
                    "-ExtraDriveRoots",
                    str(drive_d),
                    "-SkipApps",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"PowerShell failed:\n{proc.stdout}\n{proc.stderr}")

            # Verify self-contained bundle files
            for fname in (
                "manifest.json",
                "drives-inventory.json",
                "restore-arch.sh",
                "restore_arch.py",
                "migrate-apps.sh",
                "migrate_apps.py",
                "install-game-drivers.sh",
                "install_game_drivers.py",
                "launch-wintolin-arch.sh",
                "wintolin_core.py",
                "wintolin_gui.py",
                "mappings.json",
            ):
                self.assertTrue((bundle / fname).is_file(), f"Missing {fname} in bundle")

            # Verify UTF-8 without BOM
            raw_manifest = (bundle / "manifest.json").read_bytes()
            self.assertFalse(raw_manifest.startswith(b"\xef\xbb\xbf"), "manifest.json must not have UTF-8 BOM")
            manifest = json.loads(raw_manifest.decode("utf-8"))

            entry_ids = {e["id"] for e in manifest["entries"]}
            self.assertIn("xdg_documents", entry_ids)
            self.assertIn("dotfile_pcsx2", entry_ids)
            self.assertIn("game_terraria", entry_ids)
            self.assertIn("game_hades", entry_ids)
            self.assertIn("game_hollow_knight", entry_ids)
            self.assertIn("game_ghost_of_tsushima", entry_ids)
            self.assertIn("docs_save_UnknownIndieRPG", entry_ids)
            self.assertIn("auto_my_games_Borderlands_2", entry_ids)
            self.assertIn("auto_public_documents_saves_OnlineFix", entry_ids)
            self.assertIn("drive_DriveD_Projects", entry_ids)
            self.assertIn("drive_DriveD_Photos", entry_ids)
            self.assertIn("drive_gamesave_DriveD_PortableRPG_Saves", entry_ids)

            # Ensure Documents saves & PCSX2 were excluded from xdg_documents
            doc_entry = next(e for e in manifest["entries"] if e["id"] == "xdg_documents")
            doc_rels = {f["rel_path"] for f in doc_entry["files"]}
            self.assertIn("notes.txt", doc_rels)
            self.assertIn("song [flac].txt", doc_rels)
            self.assertFalse(any("My Games" in r for r in doc_rels))
            self.assertFalse(any("Ghost of Tsushima" in r for r in doc_rels))
            self.assertFalse(any("UnknownIndieRPG" in r for r in doc_rels))
            self.assertFalse(any("PCSX2" in r for r in doc_rels))

            # Verify drives-inventory recorded Steam game 1091500 and skipped Blender.exe
            drives_inv = json.loads((bundle / "drives-inventory.json").read_text(encoding="utf-8"))
            self.assertTrue(any(g["appid"] == "1091500" for g in drives_inv["discovered_steam_games"]))
            self.assertFalse(any("Blender" in eid for eid in entry_ids))

            # Prepare mock Arch Linux HOME with a conflicting file and Steam Proton prefixes
            arch_home.mkdir()
            (arch_home / "Documents").mkdir()
            (arch_home / "Documents" / "notes.txt").write_text("old arch draft", encoding="utf-8")

            primary_steam = arch_home / ".local" / "share" / "Steam"
            (primary_steam / "steamapps" / "compatdata" / "1145360" / "pfx" / "drive_c" / "users" / "steamuser").mkdir(
                parents=True
            )
            (
                secondary_steam_lib
                / "steamapps"
                / "compatdata"
                / "367520"
                / "pfx"
                / "drive_c"
                / "users"
                / "steamuser"
            ).mkdir(parents=True)
            vdf_content = f'"libraryfolders"\n{{\n  "1"\n  {{\n    "path" "{secondary_steam_lib.as_posix()}"\n  }}\n}}\n'
            (primary_steam / "steamapps" / "libraryfolders.vdf").write_text(vdf_content, encoding="utf-8")

            env_map = restore_arch.get_linux_env(arch_home)

            # Dry-run must not mutate arch_home
            rc_dry = restore_arch.restore_bundle(
                bundle_dir=bundle,
                env_map=env_map,
                apply=False,
                only_kinds=None,
                conflict_policy="backup",
                verify_hashes=True,
                link_mode="symlink",
                force_link=False,
            )
            self.assertEqual(rc_dry, 0)
            self.assertEqual((arch_home / "Documents" / "notes.txt").read_text(encoding="utf-8"), "old arch draft")
            self.assertFalse((arch_home / ".local" / "share" / "game-saves").exists())

            link_mode = "symlink"
            try:
                test_link = tmp_path / "symtest"
                os.symlink(bundle / "manifest.json", test_link)
                test_link.unlink()
            except OSError:
                link_mode = "copy"

            rc_apply = restore_arch.restore_bundle(
                bundle_dir=bundle,
                env_map=env_map,
                apply=True,
                only_kinds=None,
                conflict_policy="backup",
                verify_hashes=True,
                link_mode=link_mode,
                force_link=False,
            )
            self.assertEqual(rc_apply, 0)

            # Verify XDG files, PCSX2, Documents saves, and extra drive data
            self.assertEqual((arch_home / "Desktop" / "todo.txt").read_text(encoding="utf-8"), "install arch")
            self.assertEqual((arch_home / "Documents" / "notes.txt").read_text(encoding="utf-8"), "from windows")
            self.assertEqual((arch_home / "Documents" / "song [flac].txt").read_text(encoding="utf-8"), "brackets ok")
            self.assertFalse((arch_home / "Documents" / "My Games").exists())
            self.assertFalse((arch_home / "Documents" / "UnknownIndieRPG").exists())

            self.assertEqual(
                (arch_home / ".config" / "PCSX2" / "memcards" / "Mcd001.ps2").read_bytes(),
                b"PS2MC",
            )
            self.assertEqual(
                (arch_home / "Projects" / "DriveD_Projects" / "CoolApp" / "main.py").read_text(encoding="utf-8"),
                "print('hi')",
            )
            self.assertEqual(
                (arch_home / "Pictures" / "From_DriveD_Photos" / "vacation.jpg").read_bytes(),
                b"JPGDATA",
            )

            # Verify canonical game save archive
            saves_root = arch_home / ".local" / "share" / "game-saves"
            self.assertEqual((saves_root / "known" / "terraria" / "Worlds" / "Main.wld").read_bytes(), b"WLD123")
            self.assertEqual((saves_root / "known" / "ghost_of_tsushima" / "auto.sav").read_bytes(), b"GOT1")
            self.assertEqual((saves_root / "documents" / "UnknownIndieRPG" / "Saves" / "slot1.sav").read_bytes(), b"INDIE1")
            self.assertEqual((saves_root / "my_games" / "Borderlands 2" / "Save0001.sav").read_bytes(), b"BL2")
            self.assertEqual((saves_root / "public_documents" / "OnlineFix" / "CoopGame" / "save.bin").read_bytes(), b"ONL1")
            self.assertEqual((saves_root / "portable_game_dirs" / "PortableRPG" / "Saves" / "hero.sav").read_bytes(), b"PORTABLE")
            self.assertEqual((saves_root / "custom" / "1_CustomEmuSaves" / "memcard.mcr").read_bytes(), b"PS1")

            # Verify native Linux & Proton placements
            self.assertEqual(
                (arch_home / ".local" / "share" / "Terraria" / "Worlds" / "Main.wld").read_bytes(),
                b"WLD123",
            )
            hades_proton = (
                primary_steam
                / "steamapps"
                / "compatdata"
                / "1145360"
                / "pfx"
                / "drive_c"
                / "users"
                / "steamuser"
                / "Saved Games"
                / "Hades"
                / "Profile1.sav"
            )
            self.assertEqual(hades_proton.read_bytes(), b"HADES")

            # Late-link test for Terraria Proton prefix
            terraria_steamuser = (
                primary_steam / "steamapps" / "compatdata" / "105600" / "pfx" / "drive_c" / "users" / "steamuser"
            )
            terraria_steamuser.mkdir(parents=True)
            stats = restore_arch.link_saved_games_from_index(
                index_path=saves_root / "saves-index.json",
                env_map=env_map,
                mode=link_mode,
                apply=True,
                force=False,
            )
            self.assertGreaterEqual(stats["linked"], 1)
            self.assertEqual(
                (terraria_steamuser / "Documents" / "My Games" / "Terraria" / "Worlds" / "Main.wld").read_bytes(),
                b"WLD123",
            )


    def test_game_driver_installer_planning_and_multilib(self) -> None:
        sample_lspci = (
            "00:02.0 VGA compatible controller [0300]: Intel Corporation Raptor Lake-P [Iris Xe Graphics] [8086:a7a0]\n"
            "01:00.0 3D controller [0302]: NVIDIA Corporation AD107M [GeForce RTX 4060 Max-Q] [10de:28e0]\n"
        )
        vendors = install_game_drivers.detect_gpus_from_lspci(sample_lspci)
        self.assertEqual(vendors, {"intel", "nvidia"})

        conf_commented = "#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n"
        new_conf, changed = install_game_drivers.enable_multilib_text(conf_commented)
        self.assertTrue(changed)
        self.assertTrue(install_game_drivers.is_multilib_enabled(new_conf))

        # Idempotent when already enabled
        _, changed_again = install_game_drivers.enable_multilib_text(new_conf)
        self.assertFalse(changed_again)

        # Stock linux + NVIDIA/Intel + ASUS
        plan_stock = install_game_drivers.build_driver_plan(
            gpu_vendors=vendors,
            kernel_pkgbase="linux",
            nvidia_driver="open",
            include_gaming_stack=True,
            is_asus=True,
        )
        for pkg in ("nvidia-open", "nvidia-utils", "lib32-nvidia-utils", "mesa", "lib32-mesa", "vulkan-intel", "lib32-vulkan-intel", "steam", "gamemode", "lib32-gamemode", "mangohud", "lib32-mangohud", "wine-staging"):
            self.assertIn(pkg, plan_stock["pacman"])
        self.assertIn("asusctl", plan_stock["aur"])
        self.assertIn("protonup-qt", plan_stock["aur"])

        # Custom kernel (linux-zen) picks DKMS + headers
        plan_zen = install_game_drivers.build_driver_plan(
            gpu_vendors={"nvidia"},
            kernel_pkgbase="linux-zen",
            nvidia_driver="open",
            include_gaming_stack=False,
            is_asus=False,
        )
        self.assertIn("linux-zen-headers", plan_zen["pacman"])
        self.assertIn("nvidia-open-dkms", plan_zen["pacman"])
        self.assertNotIn("steam", plan_zen["pacman"])

    def test_keep_other_drives_skips_duplicating_d_and_e(self) -> None:
        if os.name != "nt" or shutil.which("powershell.exe") is None:
            self.skipTest("Windows PowerShell integration test requires Windows")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            win_profile = tmp_path / "WinUser"
            drive_d = tmp_path / "DriveD"
            bundle = tmp_path / "WinToLinBackup"

            (win_profile / "Documents").mkdir(parents=True)
            (win_profile / "Documents" / "important.txt").write_text("keep me", encoding="utf-8")
            (drive_d / "Projects" / "BigRepo").mkdir(parents=True)
            (drive_d / "Projects" / "BigRepo" / "data.bin").write_bytes(b"BIGDATA")
            (drive_d / "Games" / "SomeGame" / "Saves").mkdir(parents=True)
            (drive_d / "Games" / "SomeGame" / "Saves" / "slot.sav").write_bytes(b"SAV")

            ps_script = REPO_ROOT / "windows" / "export-windows.ps1"
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-UserProfileOverride",
                    str(win_profile),
                    "-Destination",
                    str(bundle),
                    "-ExtraDriveRoots",
                    str(drive_d),
                    "-KeepOtherDrives",
                    "-SkipApps",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"PowerShell failed:\n{proc.stdout}\n{proc.stderr}")

            manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
            entry_ids = {e["id"] for e in manifest["entries"]}
            self.assertIn("xdg_documents", entry_ids)
            self.assertIn("drive_gamesave_DriveD_SomeGame_Saves", entry_ids)
            self.assertFalse(any(eid.startswith("drive_DriveD_") for eid in entry_ids))

            drives_inv = json.loads((bundle / "drives-inventory.json").read_text(encoding="utf-8"))
            self.assertTrue(
                any(item["classification"] == "kept_in_place_on_drive" and item["name"] == "Projects" for item in drives_inv["drive_items"])
            )

    def test_gui_core_selective_backup_and_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            win_profile = tmp_path / "WinUser"
            drive_d = tmp_path / "DriveD"
            bundle = tmp_path / "WinToLinBackup"

            (win_profile / "Desktop").mkdir(parents=True)
            (win_profile / "Desktop" / "keep.txt").write_text("hello", encoding="utf-8")
            (win_profile / "Downloads").mkdir(parents=True)
            (win_profile / "Downloads" / "big.iso").write_bytes(b"X" * 2048)
            (drive_d / "Photos").mkdir(parents=True)
            (drive_d / "Photos" / "img.jpg").write_bytes(b"IMG")

            items, meta = wintolin_core.scan_backup_items(
                profile_override=win_profile,
                extra_drive_roots=[drive_d],
                keep_other_drives_unchecked=True,
            )
            by_id = {it.id: it for it in items}
            self.assertTrue(by_id["xdg_desktop"].selected)
            self.assertTrue(by_id["xdg_downloads"].selected)
            self.assertFalse(by_id["drive_DriveD_Photos"].selected)

            # Deselect Downloads and verify export omits it and bundles GUI + selected apps
            by_id["xdg_downloads"].selected = False
            apps_manifest = wintolin_core.scan_installed_apps(
                mock_apps=[
                    {"name": "OBS Studio", "version": "31.0", "install_location": "", "uninstall_string": ""},
                    {"name": "WinRAR 7.11", "version": "7.11", "install_location": "", "uninstall_string": ""},
                    {"name": "Riot Vanguard", "version": "1.0", "install_location": "", "uninstall_string": ""},
                ]
            )
            # Uncheck WinRAR too
            for a in apps_manifest["apps"]:
                if a["id"] == "winrar":
                    a["selected"] = False

            wintolin_core.export_selected_bundle(
                destination=bundle,
                selected_items=items,
                drive_meta=meta,
                apps_manifest=apps_manifest,
                driver_options={"enable_drivers": True},
            )

            manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
            exported_ids = {e["id"] for e in manifest["entries"]}
            self.assertIn("xdg_desktop", exported_ids)
            self.assertNotIn("xdg_downloads", exported_ids)
            self.assertNotIn("drive_DriveD_Photos", exported_ids)
            self.assertEqual(manifest["total_bytes"], 5)

            sel_apps = json.loads((bundle / "apps-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual([a["id"] for a in sel_apps["apps"]], ["obs_studio"])
            self.assertTrue((bundle / "wintolin_gui.py").is_file())
            self.assertTrue((bundle / "launch-wintolin-arch.sh").is_file())

        # Headless Tkinter widget tree smoke test
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        app = wintolin_gui.WinToLinApp(root)
        root.update_idletasks()
        self.assertIsNotNone(app.backup_tree)
        self.assertIsNotNone(app.apps_tree)
        root.destroy()

    def test_gui_light_and_dark_theme_switching(self) -> None:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        app = wintolin_gui.WinToLinApp(root, theme_mode="light")
        self.assertEqual(wintolin_gui.Theme.mode, "light")
        self.assertEqual(root.cget("bg"), wintolin_gui.LIGHT_PALETTE["BG"])

        app.set_theme_mode("dark")
        root.update_idletasks()
        self.assertEqual(wintolin_gui.Theme.mode, "dark")
        self.assertEqual(root.cget("bg"), wintolin_gui.DARK_PALETTE["BG"])
        self.assertEqual(app.shell_card.body.cget("bg"), wintolin_gui.DARK_PALETTE["SHELL"])
        self.assertEqual(app.arch_log.cget("bg"), wintolin_gui.DARK_PALETTE["SHELL"])

        app.set_theme_mode("light")
        root.update_idletasks()
        self.assertEqual(wintolin_gui.Theme.mode, "light")
        self.assertEqual(root.cget("bg"), wintolin_gui.LIGHT_PALETTE["BG"])
        root.destroy()

    def test_gui_export_refuses_destination_inside_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            destination = source / "WinToLinBackup"
            item = wintolin_core.BackupItem(
                id="custom_source",
                category="Game Saves",
                kind="custom_save",
                name="source",
                windows_source=source,
                bundle_rel_root="payload/games/custom/source",
                linux_target="$XDG_DATA_HOME/game-saves/source",
                files=[],
            )
            with self.assertRaises(ValueError):
                wintolin_core.export_selected_bundle(destination, [item], {})
            self.assertFalse(destination.exists())

    def test_scan_reports_file_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "many_files"
            source.mkdir()
            for index in range(300):
                (source / f"file_{index:03}.txt").write_text("data", encoding="utf-8")
            progress: list[str] = []
            files, _ = wintolin_core.collect_files(source, progress_cb=progress.append)
            self.assertEqual(len(files), 300)
            self.assertTrue(any("250 files found" in message for message in progress))

    def test_gui_export_removes_stale_manifest_on_copy_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            bundle = root / "bundle"
            bundle.mkdir()
            stale_manifest = bundle / "manifest.json"
            stale_manifest.write_text('{"old": true}', encoding="utf-8")
            item = wintolin_core.BackupItem(
                id="missing_file",
                category="Personal Files",
                kind="xdg_dir",
                name="Documents",
                windows_source=source,
                bundle_rel_root="payload/xdg/documents",
                linux_target="$HOME/Documents",
                files=[(source / "disappeared.txt", "disappeared.txt", 1, "")],
                total_bytes=1,
            )
            with self.assertRaises(OSError):
                wintolin_core.export_selected_bundle(bundle, [item], {})
            self.assertFalse(stale_manifest.exists())

    def test_app_migrator_rejects_option_like_package_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "apps": [
                    {
                        "id": "malformed",
                        "windows_name": "Unknown App",
                        "strategy": "convert_and_install",
                        "arch_pacman": ["--config"],
                    }
                ]
            }
            with self.assertRaises(ValueError):
                migrate_apps.build_install_plan(manifest, Path(tmp))

    def test_app_migrator_reports_skipped_aur_packages_as_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(migrate_apps, "detect_aur_helper", return_value=None):
            plan = {"pacman": [], "aur": ["example-bin"], "flatpak": [], "vscode_extensions": [],
                    "npm_globals": [], "pip_requirements": []}
            rc = migrate_apps.apply_plan(plan, Path(tmp), with_flatpak=False, with_dev_tools=False)
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
