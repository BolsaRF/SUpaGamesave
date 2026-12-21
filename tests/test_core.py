from __future__ import annotations

import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from save_finder.app_config import _resolve_windowless_python
import save_finder.game_detector as game_detector
from save_finder.game_detector import (
    detect_game_root_from_exe,
    is_user_excluded,
    list_running_user_apps,
    load_excluded_entries,
    save_excluded_entries,
    seed_initial_exclusions_if_needed,
)
import save_finder.game_icons as game_icons
import save_finder.profile_meta as profile_meta
from save_finder.profile_meta import (
    format_playtime,
    get_backup_pin_note,
    get_pinned_backup_names,
    get_playtime_info,
    is_backup_pinned,
    merge_remote_meta,
    pin_backup,
    record_playtime,
    rename_profile_meta,
    unpin_backup,
)
from save_finder.game_icons import (
    _strip_steam_news_markup,
    build_steam_store_uri,
    clean_profile_name_for_search,
    get_cached_steam_appid,
    normalize_game_match_key,
    resolve_steam_appid,
    strip_game_version_tags,
)
import save_finder.game_launchers as game_launchers
from save_finder.game_launchers import (
    clear_launcher,
    find_best_game_exe,
    get_launcher,
    set_exe_launcher,
)
from save_finder.qt_ui.main_window import (
    _format_backup_label as format_backup_label,
    _match_profile_by_save_paths,
    _match_profile_name_smart,
    should_flush_dirty_path,
)
from save_finder.updater import is_newer_version, parse_release_payload, parse_version
from save_finder.hashing import (
    compute_directory_tree_hash,
    compute_save_location_id,
    parse_zip_name_for_fields,
)
from save_finder.ludusavi import (
    lookup_ludusavi_saves,
    normalize_game_title,
    parse_ludusavi_yaml,
)
from save_finder.scanner import _keyword_matches_name
from save_finder.storage_drive import (
    DriveAuthRequiredError,
    DriveOfflineError,
    _escape_drive_query_value,
    _is_network_error,
    drive_cleanup_old_backups,
    drive_delete_profile_folder,
    drive_list_profiles,
)
from save_finder.storage_local import (
    cleanup_old_backups,
    has_sha_dedupe_match,
    list_profile_backups,
    upload_backup_zip,
)
from save_finder.zip_manifest import (
    create_zip_with_manifest,
    extract_zip_contents,
    normalize_save_path_for_current_user,
    restore_zip_to_target,
)


class _FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class _FakeFilesResource:
    def __init__(self, pages):
        self._pages = pages
        self.deleted_ids = []

    def list(self, **kwargs):
        token = kwargs.get("pageToken")
        page = self._pages.get(token, {"files": []})
        return _FakeRequest(page)

    def delete(self, fileId):
        self.deleted_ids.append(fileId)
        return _FakeRequest({})


class _FakeDriveService:
    def __init__(self, pages):
        self._files = _FakeFilesResource(pages)

    def files(self):
        return self._files


class TestSaveFinderCore(unittest.TestCase):
    def test_directory_tree_hash_deterministic_and_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp) / "save1"
            d1.mkdir()
            (d1 / "slot1.sav").write_bytes(b"hello world")
            (d1 / "sub").mkdir()
            (d1 / "sub" / "meta.json").write_text('{"level": 5}', encoding="utf-8")

            h1 = compute_directory_tree_hash(str(d1))
            h2 = compute_directory_tree_hash(str(d1))
            self.assertEqual(h1, h2)

            (d1 / "slot1.sav").write_bytes(b"hello world!")
            h3 = compute_directory_tree_hash(str(d1))
            self.assertNotEqual(h3, h1)

    def test_parse_zip_name_for_fields(self):
        parsed = parse_zip_name_for_fields(
            "SaveGames_20261210-215300__sha256_abcdef123456__path_998877665544.zip"
        )
        self.assertEqual(parsed["save_root"], "SaveGames")
        self.assertEqual(parsed["timestamp"], "20261210-215300")
        self.assertEqual(parsed["sha12"], "abcdef123456")
        self.assertEqual(parsed["path_id"], "998877665544")

    def test_compute_save_location_id_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "MyGame" / "Saves"
            self.assertEqual(
                compute_save_location_id(str(p)),
                compute_save_location_id(str(p) + os.sep),
            )

    def test_zip_roundtrip_and_clean_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src_save"
            src.mkdir()
            (src / "slot1.sav").write_text("v1", encoding="utf-8")

            zip_path = tmp_path / "backup.zip"
            manifest = {
                "timestamp": "20261210-120000",
                "game_root": "src_save",
                "original_save_path": str(src),
            }
            create_zip_with_manifest(str(zip_path), manifest, str(src))

            target = tmp_path / "target_save"
            target.mkdir()
            (target / "slot1.sav").write_text("v2", encoding="utf-8")
            (target / "extra_newer.sav").write_text("stale", encoding="utf-8")

            # Overlay restore keeps extra_newer.sav
            restore_zip_to_target(str(zip_path), str(target), clean_target=False)
            self.assertEqual((target / "slot1.sav").read_text(encoding="utf-8"), "v1")
            self.assertTrue((target / "extra_newer.sav").exists())

            # Clean restore removes extra_newer.sav
            (target / "slot1.sav").write_text("v3", encoding="utf-8")
            restore_zip_to_target(str(zip_path), str(target), clean_target=True)
            self.assertEqual((target / "slot1.sav").read_text(encoding="utf-8"), "v1")
            self.assertFalse((target / "extra_newer.sav").exists())

    def test_extract_zip_blocks_zip_slip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bad_zip = tmp_path / "evil.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../../outside.txt", "pwned")

            out_dir = tmp_path / "out"
            with self.assertRaises(ValueError):
                extract_zip_contents(str(bad_zip), str(out_dir))

    def test_normalize_save_path_for_current_user(self):
        home = os.path.abspath(os.path.expanduser("~"))
        mapped = normalize_save_path_for_current_user(
            r"C:\Users\NonExistentOtherUser12345\Saved Games\MyGame"
        )
        if os.name == "nt" and "\\users\\" in home.lower():
            self.assertTrue(mapped.lower().startswith(home.lower()))
            self.assertTrue(mapped.lower().endswith(os.path.join("saved games", "mygame")))

    def test_local_dedupe_accepts_log_callback_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            prof_dir = tmp_path / "ProfileA"
            prof_dir.mkdir()
            dummy_zip = tmp_path / "dummy.zip"
            dummy_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

            loc_id = "112233445566"
            uploaded = []
            now = time.time()
            for i in range(5):
                sha = f"{i:012d}" + "a" * 52
                manifest = {
                    "timestamp": f"20261210-12000{i}",
                    "game_root": "SaveGames",
                    "save_location_id": loc_id,
                }
                p = upload_backup_zip(str(prof_dir), str(dummy_zip), manifest, sha)
                os.utime(p, (now + i, now + i))
                uploaded.append((p, sha[:12]))

            self.assertTrue(
                has_sha_dedupe_match(
                    str(prof_dir), uploaded[0][1], location_id=loc_id, log_callback=lambda _m: None
                )
            )
            self.assertFalse(
                has_sha_dedupe_match(
                    str(prof_dir), "ffffffffffff", location_id=loc_id, log_callback=lambda _m: None
                )
            )

            listed = list_profile_backups(str(prof_dir), save_root="SaveGames", location_id=loc_id)
            self.assertEqual(len(listed), 5)
            self.assertTrue(all("size" in b and b["size"] > 0 for b in listed))

            cleanup_old_backups(
                str(prof_dir),
                save_root="SaveGames",
                keep_path=uploaded[-1][0],
                location_id=loc_id,
                keep_count=3,
            )
            remaining = list_profile_backups(str(prof_dir), save_root="SaveGames", location_id=loc_id)
            self.assertEqual(len(remaining), 3)
            remaining_paths = {os.path.normcase(os.path.abspath(b["id"])) for b in remaining}
            self.assertIn(os.path.normcase(os.path.abspath(uploaded[-1][0])), remaining_paths)

    def test_drive_query_escaping(self):
        self.assertEqual(_escape_drive_query_value("Baldur's Gate 3"), "Baldur\\'s Gate 3")

    def test_drive_network_error_detection(self):
        self.assertTrue(_is_network_error(OSError("getaddrinfo failed")))
        self.assertTrue(_is_network_error(TimeoutError("timed out")))
        self.assertTrue(_is_network_error(RuntimeError("Failed to resolve 'oauth2.googleapis.com'")))
        self.assertFalse(_is_network_error(RuntimeError("invalid_grant: Token has been expired or revoked.")))

    def test_drive_pagination_and_apostrophe_delete(self):
        pages = {
            None: {
                "files": [{"id": "p1", "name": "Hades"}],
                "nextPageToken": "tok2",
            },
            "tok2": {
                "files": [{"id": "p2", "name": "Baldur's Gate 3"}],
            },
        }
        svc = _FakeDriveService(pages)
        profiles = drive_list_profiles(svc, "app_root")
        self.assertEqual([p["name"] for p in profiles], ["Hades", "Baldur's Gate 3"])

        self.assertTrue(drive_delete_profile_folder(svc, "app_root", "baldur's gate 3"))
        self.assertEqual(svc._files.deleted_ids, ["p2"])

    def test_drive_cleanup_retention(self):
        pages = {
            None: {
                "files": [
                    {"id": "f1", "name": "Saves_20261210-100001__sha256_111111111111__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:01Z"},
                    {"id": "f2", "name": "Saves_20261210-100002__sha256_222222222222__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:02Z"},
                    {"id": "f3", "name": "Saves_20261210-100003__sha256_333333333333__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:03Z"},
                    {"id": "f4", "name": "Saves_20261210-100004__sha256_444444444444__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:04Z"},
                ]
            }
        }
        svc = _FakeDriveService(pages)
        drive_cleanup_old_backups(
            svc,
            "prof1",
            save_root="Saves",
            keep_file_id="f4",
            location_id="aaaaaaaaaaaa",
            keep_count=2,
        )
        self.assertEqual(set(svc._files.deleted_ids), {"f1", "f2"})

        # Legacy backups without __path_<id> suffix should also be pruned when keep_count=1
        legacy_pages = {
            None: {
                "files": [
                    {"id": "old_legacy", "name": "Cinderia_20260815-214257__sha256_ef669a06b894.zip", "modifiedTime": "2026-08-15T21:42:57Z"},
                    {"id": "new_with_path", "name": "Cinderia_20261213-110414__sha256_3283ecb4ce35__path_2c503193bcfe.zip", "modifiedTime": "2026-12-13T11:04:14Z"},
                ]
            }
        }
        svc2 = _FakeDriveService(legacy_pages)
        drive_cleanup_old_backups(
            svc2,
            "prof_cinderia",
            save_root="Cinderia",
            keep_file_id="new_with_path",
            location_id="2c503193bcfe",
            keep_count=1,
        )
        self.assertEqual(svc2._files.deleted_ids, ["old_legacy"])

    def test_ludusavi_yaml_parse_and_lookup(self):
        sample_yaml = """
"Hollow Knight":
  files:
    "<base>/Saves":
      tags:
        - save
      when:
        - os: windows
    "<home>/.config/hollow_knight":
      tags:
        - save
      when:
        - os: linux
    "<base>/settings.ini":
      tags:
        - config
      when:
        - os: windows
  steam:
    id: 367520
"""
        index = parse_ludusavi_yaml(sample_yaml)
        self.assertIn("367520", index["by_steam_id"])
        self.assertEqual(index["by_steam_id"]["367520"], ["<base>/Saves"])
        self.assertIn(normalize_game_title("Hollow Knight"), index["by_name"])

        with tempfile.TemporaryDirectory() as tmp:
            game_dir = Path(tmp) / "Hollow Knight"
            save_dir = game_dir / "Saves"
            save_dir.mkdir(parents=True)

            hits = lookup_ludusavi_saves(str(game_dir), app_id="367520", index=index)
            self.assertEqual(hits, [os.path.normpath(str(save_dir))])

            hits_by_name = lookup_ludusavi_saves(str(game_dir), app_id=None, index=index)
            self.assertEqual(hits_by_name, [os.path.normpath(str(save_dir))])

    def test_format_backup_label(self):
        label = format_backup_label(
            {
                "name": "SaveGames_20261210-215300__sha256_abcdef123456__path_998877665544.zip",
                "size": 2 * 1024 * 1024,
            }
        )
        self.assertIn("SaveGames", label)
        self.assertIn("2026-12-10 21:53:00", label)
        self.assertIn("2.0 MB", label)

    def test_clean_profile_name_for_search(self):
        self.assertEqual(clean_profile_name_for_search("Grounded.2.v0.4.2.1.Early.Access"), "Grounded 2")
        self.assertEqual(clean_profile_name_for_search("TheOuterWorlds2"), "The Outer Worlds 2")
        self.assertEqual(clean_profile_name_for_search("Aether.and.Iron"), "Aether and Iron")

    def test_game_detector_fingerprints_and_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Unreal Engine layout: <Root>/<Project>/Binaries/Win64/Game-Win64-Shipping.exe
            ue_root = tmp_path / "CoolUnrealGame"
            (ue_root / "Engine").mkdir(parents=True)
            ue_exe = ue_root / "MyProj" / "Binaries" / "Win64" / "MyProj-Win64-Shipping.exe"
            ue_exe.parent.mkdir(parents=True)
            ue_exe.write_bytes(b"MZ")
            self.assertEqual(
                os.path.normcase(detect_game_root_from_exe(str(ue_exe), steam_common_roots=[]) or ""),
                os.path.normcase(str(ue_root)),
            )

            # 2. Unity game (non-Steam portable folder)
            unity_root = tmp_path / "IndieUnityGame"
            unity_root.mkdir()
            (unity_root / "UnityPlayer.dll").write_bytes(b"MZ")
            unity_exe = unity_root / "IndieGame.exe"
            unity_exe.write_bytes(b"MZ")
            self.assertEqual(
                os.path.normcase(detect_game_root_from_exe(str(unity_exe), steam_common_roots=[]) or ""),
                os.path.normcase(str(unity_root)),
            )

            # 3. Non-game executable (browser) is always ignored even if fullscreen
            fake_chrome = tmp_path / "chrome.exe"
            fake_chrome.write_bytes(b"MZ")
            self.assertIsNone(detect_game_root_from_exe(str(fake_chrome), is_fullscreen=True, steam_common_roots=[]))

            # 4. Standalone retro game detected via fullscreen fallback
            retro_root = tmp_path / "RetroGame"
            retro_root.mkdir()
            retro_exe = retro_root / "RetroGame.exe"
            retro_exe.write_bytes(b"MZ")
            self.assertIsNone(detect_game_root_from_exe(str(retro_exe), is_fullscreen=False, steam_common_roots=[]))
            self.assertEqual(
                os.path.normcase(detect_game_root_from_exe(str(retro_exe), is_fullscreen=True, steam_common_roots=[]) or ""),
                os.path.normcase(str(retro_root)),
            )

    def test_updater_version_and_release_parsing(self):
        self.assertEqual(parse_version("v1.2.10"), (1, 2, 10))
        self.assertTrue(is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("v1.10.0", "1.2.9"))
        self.assertFalse(is_newer_version("v1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("v0.9.9", "1.0.0"))

        payload = {
            "tag_name": "v1.1.0",
            "body": "Added auto-updater!",
            "html_url": "https://github.com/BolsaRF/SUpaGamesave/releases/tag/v1.1.0",
            "assets": [
                {
                    "name": "SaveFinder.zip",
                    "browser_download_url": "https://example.com/SaveFinder.zip",
                }
            ],
        }
        parsed = parse_release_payload(payload, current_version="1.0.0")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["version"], "1.1.0")
        self.assertEqual(parsed["download_url"], "https://example.com/SaveFinder.zip")
        self.assertIsNone(parse_release_payload(payload, current_version="1.1.0"))

    def test_resolve_windowless_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            py = tmp_path / "python.exe"
            py.write_bytes(b"")
            # Falls back to python.exe when pythonw.exe does not exist
            self.assertEqual(_resolve_windowless_python(str(py)), str(py))

            pyw = tmp_path / "pythonw.exe"
            pyw.write_bytes(b"")
            self.assertEqual(_resolve_windowless_python(str(py)), str(pyw))

    def test_game_launchers_find_best_exe_and_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            game_dir = tmp_path / "MyGame"
            game_dir.mkdir()
            (game_dir / "unins000.exe").write_bytes(b"MZ" * 100)
            (game_dir / "UnityCrashHandler64.exe").write_bytes(b"MZ" * 100)
            (game_dir / "MyGame.exe").write_bytes(b"MZ" * 10)
            shipping = game_dir / "Binaries" / "Win64" / "MyGame-Win64-Shipping.exe"
            shipping.parent.mkdir(parents=True)
            shipping.write_bytes(b"MZ" * 20)

            best = find_best_game_exe(str(game_dir))
            self.assertEqual(os.path.normcase(best or ""), os.path.normcase(str(shipping)))

            orig_path_fn = game_launchers._launchers_path
            fake_json = tmp_path / "game_launchers.json"
            game_launchers._launchers_path = lambda: str(fake_json)
            try:
                entry = set_exe_launcher("MyGame", str(shipping))
                self.assertEqual(entry["type"], "exe")
                self.assertEqual(os.path.normcase(get_launcher("mygame")["target"]), os.path.normcase(str(shipping)))
                clear_launcher("MyGame")
                self.assertIsNone(get_launcher("MyGame"))
            finally:
                game_launchers._launchers_path = orig_path_fn

    def test_smart_updated_game_matching(self):
        # Version-agnostic key strips versions & release tags from both sides
        self.assertEqual(
            normalize_game_match_key("Grounded.2.v0.4.2.1.Early.Access"),
            normalize_game_match_key("Grounded.2.v0.5.0.0.Early.Access"),
        )
        self.assertEqual(
            normalize_game_match_key("Grounded 2 (v0.6.0) [P2P]"),
            "grounded2",
        )
        self.assertEqual(strip_game_version_tags("Aether.and.Iron.Build.18293"), "Aether.and.Iron")
        # Distinct editions/sequels must not collide
        self.assertNotEqual(
            normalize_game_match_key("Dark Souls"),
            normalize_game_match_key("Dark Souls Remastered"),
        )
        self.assertNotEqual(
            normalize_game_match_key("Hollow Knight"),
            normalize_game_match_key("Hollow Knight Silksong"),
        )

        # Smart profile matching reuses existing versioned profile name
        existing = ["Grounded.2.v0.4.2.1.Early.Access", "Aether.and.Iron", "ANOMALITH"]
        self.assertEqual(
            _match_profile_name_smart("Grounded.2.v0.5.0.0.Early.Access", existing),
            "Grounded.2.v0.4.2.1.Early.Access",
        )
        self.assertEqual(
            _match_profile_name_smart("Aether and Iron Build 9999", existing),
            "Aether.and.Iron",
        )
        self.assertEqual(
            _match_profile_name_smart("Brand New Game", existing),
            "Brand New Game",
        )

        # Save-path matching reuses existing profile regardless of folder name
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = os.path.join(tmp, "Saved Games", "Grounded2")
            targets = {save_dir: "Grounded.2.v0.4.2.1.Early.Access"}
            self.assertEqual(
                _match_profile_by_save_paths([save_dir.upper() if os.name == "nt" else save_dir], targets),
                "Grounded.2.v0.4.2.1.Early.Access",
            )
            self.assertIsNone(
                _match_profile_by_save_paths([os.path.join(tmp, "OtherGame")], targets),
            )

    def test_transient_lock_and_log_files_ignored_by_hash_and_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "Cinderia"
            save_dir.mkdir()
            (save_dir / "slot1.sav").write_text("real save data", encoding="utf-8")
            base_hash = compute_directory_tree_hash(str(save_dir))

            # Add Unity/Sentry runtime lock/log/crash files that are locked while playing
            (save_dir / "sentry-unity.lock").write_bytes(b"locked")
            (save_dir / "Player.log").write_text("unity log line", encoding="utf-8")
            (save_dir / "autosave.tmp").write_bytes(b"temp")
            crashes = save_dir / "Crashes"
            crashes.mkdir()
            (crashes / "crash.dmp").write_bytes(b"dump")

            self.assertEqual(compute_directory_tree_hash(str(save_dir)), base_hash)

            zip_path = Path(tmp) / "backup.zip"
            create_zip_with_manifest(str(zip_path), {"game_root": "Cinderia"}, str(save_dir))
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
            self.assertIn("contents/slot1.sav", names)
            self.assertNotIn("contents/sentry-unity.lock", names)
            self.assertNotIn("contents/Player.log", names)
            self.assertNotIn("contents/autosave.tmp", names)
            self.assertNotIn("contents/Crashes/crash.dmp", names)

    def test_user_exclusions_and_running_apps_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            game_dir = tmp_path / "MyExcludedApp"
            game_dir.mkdir()
            exe_path = game_dir / "MyExcludedApp.exe"
            exe_path.write_bytes(b"MZ")
            (game_dir / "UnityPlayer.dll").write_bytes(b"MZ")

            orig_fn = game_detector._excluded_games_path
            fake_json = tmp_path / "excluded_games.json"
            game_detector._excluded_games_path = lambda: str(fake_json)
            try:
                # Initially detected as a game
                self.assertIsNotNone(detect_game_root_from_exe(str(exe_path), steam_common_roots=[]))

                # Exclude by exe path
                save_excluded_entries({str(exe_path)})
                loaded = load_excluded_entries()
                self.assertTrue(is_user_excluded(str(exe_path), str(game_dir), excluded=loaded))
                self.assertIsNone(detect_game_root_from_exe(str(exe_path), steam_common_roots=[]))

                # Exclude by parent folder
                save_excluded_entries({str(game_dir)})
                self.assertTrue(is_user_excluded(str(exe_path), str(game_dir)))
                self.assertIsNone(detect_game_root_from_exe(str(exe_path), steam_common_roots=[]))

                # Remove exclusion -> detected again
                save_excluded_entries(set())
                self.assertIsNotNone(detect_game_root_from_exe(str(exe_path), steam_common_roots=[]))

                # First-run seeding auto-excludes background utilities but skips real games
                if fake_json.exists():
                    fake_json.unlink()
                util_exe = tmp_path / "BackgroundUtil.exe"
                util_exe.write_bytes(b"MZ")
                orig_list_fn = game_detector.list_running_user_apps
                game_detector.list_running_user_apps = lambda: [
                    {"name": "BackgroundUtil.exe", "exe_path": str(util_exe), "norm_exe": os.path.normcase(str(util_exe))},
                    {"name": "MyExcludedApp.exe", "exe_path": str(exe_path), "norm_exe": os.path.normcase(str(exe_path))},
                ]
                try:
                    added = seed_initial_exclusions_if_needed()
                    self.assertEqual(added, 1)
                    seeded = load_excluded_entries()
                    self.assertIn(os.path.normcase(str(util_exe)), seeded)
                    self.assertNotIn(os.path.normcase(str(exe_path)), seeded)
                    # Second call does nothing since excluded_games.json already exists
                    self.assertEqual(seed_initial_exclusions_if_needed(), 0)
                finally:
                    game_detector.list_running_user_apps = orig_list_fn
            finally:
                game_detector._excluded_games_path = orig_fn

        running = list_running_user_apps()
        self.assertIsInstance(running, list)

    def test_short_keyword_matching_avoids_false_positives(self):
        # 2-letter Unreal codename 'ds' must NOT match 'theouterworlds2', 'feedsessions', or 'worlds'
        self.assertFalse(_keyword_matches_name("ds", "theouterworlds2"))
        self.assertFalse(_keyword_matches_name("ds", "feedsessions"))
        self.assertFalse(_keyword_matches_name("ds", "worlds"))
        self.assertTrue(_keyword_matches_name("ds", "ds"))
        # 3-letter keyword requires word boundaries
        self.assertFalse(_keyword_matches_name("pgr", "upgrades"))
        self.assertTrue(_keyword_matches_name("pgr", "pgr_save"))
        # 4+ letter keyword allows normal substring matching
        self.assertTrue(_keyword_matches_name("cinderia", "cinderia_backup"))

    def test_auto_backup_cooldown_logic(self):
        # Respects initial 10s debounce even before first upload
        self.assertFalse(should_flush_dirty_path(now=105, last_dirty_ts=100, last_backup_ts=0, debounce_s=10, cooldown_mode="300"))
        self.assertTrue(should_flush_dirty_path(now=115, last_dirty_ts=100, last_backup_ts=0, debounce_s=10, cooldown_mode="300"))
        # Blocks rapid 30s re-uploads during 5-minute cooldown
        self.assertFalse(should_flush_dirty_path(now=145, last_dirty_ts=130, last_backup_ts=115, debounce_s=10, cooldown_mode="300"))
        # Allows upload once 5-minute cooldown elapses
        self.assertTrue(should_flush_dirty_path(now=420, last_dirty_ts=400, last_backup_ts=115, debounce_s=10, cooldown_mode="300"))
        # 'exit' mode waits until force_exit=True
        self.assertFalse(should_flush_dirty_path(now=9999, last_dirty_ts=100, last_backup_ts=0, debounce_s=10, cooldown_mode="exit"))
        self.assertTrue(should_flush_dirty_path(now=102, last_dirty_ts=100, last_backup_ts=100, debounce_s=10, cooldown_mode="exit", force_exit=True))

    def test_steam_store_page_uri_and_appid_cache(self):
        self.assertEqual(build_steam_store_uri("Hades", "1145360"), "steam://store/1145360")
        self.assertEqual(
            build_steam_store_uri("Grounded.2.v0.4.2.1.Early.Access", None),
            "steam://openurl/https://store.steampowered.com/search/?term=Grounded+2",
        )
        with tempfile.TemporaryDirectory() as tmp:
            orig_index = game_icons._index_path
            orig_search = game_icons.search_steam_covers
            game_icons._index_path = lambda: os.path.join(tmp, "index.json")
            game_icons.search_steam_covers = lambda query, timeout=5, max_results=1: [
                {"id": "3259780", "name": "FINAL FANTASY RESONANCE"}
            ]
            try:
                self.assertIsNone(get_cached_steam_appid("FINAL FANTASY RESONANCE"))
                self.assertEqual(resolve_steam_appid("FINAL FANTASY RESONANCE"), "3259780")
                self.assertEqual(get_cached_steam_appid("FINAL FANTASY RESONANCE"), "3259780")
            finally:
                game_icons._index_path = orig_index
                game_icons.search_steam_covers = orig_search

    def test_profile_meta_pins_playtime_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig_meta_fn = profile_meta._meta_path
            profile_meta._meta_path = lambda: os.path.join(tmp, "profile_meta.json")
            try:
                pin_name = "SaveGames_20261210-100001__sha256_111111111111__path_aaaaaaaaaaaa.zip"
                self.assertFalse(is_backup_pinned(pin_name))
                pin_backup(pin_name, "Before final boss")
                self.assertTrue(is_backup_pinned(pin_name))
                self.assertEqual(get_backup_pin_note(pin_name), "Before final boss")

                # Pinned backup survives Keep last 1 Drive retention cleanup
                pages = {
                    None: {
                        "files": [
                            {"id": "f_pin", "name": pin_name, "modifiedTime": "2026-12-10T10:00:01Z"},
                            {"id": "f_old", "name": "SaveGames_20261210-100002__sha256_222222222222__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:02Z"},
                            {"id": "f_new", "name": "SaveGames_20261210-100003__sha256_333333333333__path_aaaaaaaaaaaa.zip", "modifiedTime": "2026-12-10T10:00:03Z"},
                        ]
                    }
                }
                svc = _FakeDriveService(pages)
                drive_cleanup_old_backups(
                    svc,
                    "prof1",
                    save_root="SaveGames",
                    keep_file_id="f_new",
                    location_id="aaaaaaaaaaaa",
                    keep_count=1,
                    pinned_names=get_pinned_backup_names(),
                )
                self.assertEqual(svc._files.deleted_ids, ["f_old"])

                unpin_backup(pin_name)
                self.assertFalse(is_backup_pinned(pin_name))

                # Playtime tracking + formatting + rename + remote merge
                record_playtime("Grounded.2.v0.4", 3900.0, ended_at=1700000000.0)
                self.assertEqual(format_playtime(get_playtime_info("Grounded.2.v0.4")["seconds"]), "1h 5m")
                rename_profile_meta("Grounded.2.v0.4", "Grounded 2")
                self.assertEqual(get_playtime_info("Grounded 2")["seconds"], 3900.0)

                merged = merge_remote_meta({
                    "pinned_backups": {"remote.zip": "100%"},
                    "playtime": {"grounded2": {"seconds": 7200.0, "last_played": 1700005000.0}},
                })
                self.assertIn("remote.zip", merged["pinned_backups"])
                self.assertEqual(merged["playtime"]["grounded2"]["seconds"], 7200.0)
            finally:
                profile_meta._meta_path = orig_meta_fn

        self.assertEqual(
            _strip_steam_news_markup("[h1]Patch 1.2[/h1] [img]http://x/y.png[/img] <b>Fixed crash</b>!"),
            "Patch 1.2 Fixed crash !",
        )


if __name__ == "__main__":
    unittest.main()
