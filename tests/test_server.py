import json
import os
import sys
import tempfile
import unittest
import zipfile
import hashlib
import shutil
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import server


class ParserTests(unittest.TestCase):
    def test_small_blk(self):
        obj = server.parse_blk_text('Mass {\n EmptyMass:r = 100.5\n Count:i = 3\n On:b = true\n}\nWeapon { slot:i=1\n preset:t="p1" }\nWeapon {\n slot:i = 2\n preset:t = "p2"\n}\n')
        self.assertEqual(obj["Mass"]["EmptyMass"], 100.5)
        self.assertEqual(obj["Mass"]["Count"], 3)
        self.assertIs(obj["Mass"]["On"], True)
        self.assertEqual(len(obj["Weapon"]), 2)  # both multi-line and one-line blocks

    def test_layout_validation(self):
        self.assertEqual(server.validate_layout({"emitters": {}})["emitters"], {})
        self.assertEqual(server.validate_layout({"emitters": {"aim_9_001": [1, 2, 3]}})["emitters"]["aim_9_001"], [1.0, 2.0, 3.0])
        for bad in ({}, {"emitters":{"BAD NAME":[0,0,0]}}, {"emitters":{"ok":[0,float("nan"),0]}}, {"emitters":{"ok":[2000,0,0]}}):
            with self.assertRaises(ValueError): server.validate_layout(bad)

    def test_flight_validation(self):
        schema = {"groups": [{"params": [{"id":"x","label":"X","path":["A"],"baseline":1.0,"unit":"u","min":0,"max":6}]}]}
        clean, changes = server.validate_flight({"x": 1.0}, schema)
        self.assertEqual(clean, {})
        clean, changes = server.validate_flight({"x": 2.0}, schema)
        self.assertEqual(clean, {"x": 2.0}); self.assertEqual(changes[0]["old"], 1.0)
        for bad in ({"x": 9}, {"y": 1}, {"x": True}):
            with self.assertRaises(ValueError): server.validate_flight(bad, schema)

    def test_blank_export_and_safe_path(self):
        old = server.EXPORT_ROOT
        with tempfile.TemporaryDirectory() as td:
            server.EXPORT_ROOT = Path(td).resolve()
            try:
                r = server.do_export({"name":"blank_test", "layout":{"emitters":{}}, "flight_overrides":{}})
                self.assertTrue(r["ok"]); self.assertEqual(r["emitter_count"], 0)
                d = Path(td)/r["export_id"]
                self.assertEqual(json.loads((d/"emitter_layout.json").read_text(encoding="utf-8"))["emitters"], {})
                self.assertFalse((d/"candidate_game_overlay").exists())
                with zipfile.ZipFile(d/"wt_aircraft_editor_export.zip") as z:
                    self.assertIn("emitter_layout.json", z.namelist())
                with self.assertRaises(ValueError): server.do_export({"layout":{"emitters":{}}, "flight_overrides":{"x":1}})
                with self.assertRaises(ValueError): server.safe_export_dir("../x")
            finally: server.EXPORT_ROOT = old

    def test_explicit_tool_paths_and_shapes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "my_scripts"; addon = root / "addons" / "dag4blend"; addon.mkdir(parents=True)
            (addon / "__init__.py").write_text("", encoding="utf-8")
            exe = Path(td) / "blender.exe"; exe.write_bytes(b"MZ-test")
            self.assertEqual(server.find_blender(str(exe)), str(exe.resolve()))
            self.assertEqual(server.find_addon_scripts(str(root)), str(root.resolve()))
            self.assertEqual(server.find_addon_scripts(str(addon)), str(root.resolve()))
            with self.assertRaises(ValueError): server.find_blender(str(Path(td) / "missing.exe"))
            with self.assertRaises(ValueError): server.find_addon_scripts(str(Path(td) / "not_addons"))

    def test_glb_embedded_png_to_tga_material(self):
        import io, struct
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            im = Image.new("RGBA", (3, 2), (128, 64, 32, 200)); png = io.BytesIO(); im.save(png, format="PNG"); pb = png.getvalue()
            g = {"asset":{"version":"2.0"}, "materials":[{"name":"DemoMat", "alphaMode":"BLEND", "doubleSided":True,
                 "pbrMetallicRoughness":{"baseColorTexture":{"index":0}, "baseColorFactor":[0.8,0.7,0.6,1.0]}}],
                 "textures":[{"source":0}], "images":[{"name":"Demo Texture","mimeType":"image/png","bufferView":0}],
                 "bufferViews":[{"buffer":0,"byteOffset":0,"byteLength":len(pb)}], "buffers":[{"byteLength":len(pb)}]}
            jb=json.dumps(g,separators=(",",":")).encode(); jb+=b" "*((-len(jb))%4); bb=pb+b"\0"*((-len(pb))%4)
            glb=struct.pack("<4sII",b"glTF",2,12+8+len(jb)+8+len(bb))+struct.pack("<I4s",len(jb),b"JSON")+jb+struct.pack("<I4s",len(bb),b"BIN\0")+bb
            p=Path(td)/"demo.glb"; p.write_bytes(glb)
            r=server.extract_glb_basecolor_textures(p,Path(td)/"textures")
            self.assertEqual(len(r["files"]),1); self.assertTrue(r["files"][0]["name"].endswith(".tga")); self.assertTrue(r["files"][0]["generated"])
            self.assertEqual(r["materials"][0]["texture"],r["files"][0]["name"]); self.assertEqual(r["materials"][0]["alpha_mode"],"BLEND"); self.assertTrue(r["materials"][0]["double_sided"])
            out=Path(td)/"textures"/r["files"][0]["name"]
            with Image.open(out) as got:
                self.assertEqual(got.format,"TGA"); self.assertEqual(got.convert("RGBA").getpixel((0,0)),(128,64,32,200))

    def test_flight_apply_message_is_neutral_and_keeps_diagnostics(self):
        text=(HERE.parent/"web/app.js").read_text(encoding="utf-8")
        for assistant_voice in ("请把本次","给我核对","若仍无感觉"):
            self.assertNotIn(assistant_voice,text)
        for diagnostic in ("参数名与 old→new 值","最新 .clog","游戏实际加载的 fmFile","不代表游戏内已生效"):
            self.assertIn(diagnostic,text)


class LiveGameResourceTests(unittest.TestCase):
    def setUp(self):
        candidates = [os.environ.get("WT_TEST_GAME_DIR")]
        self.game = next((p for p in candidates if p and Path(p, "aces.vromfs.bin").exists()), None)
        if not self.game: self.skipTest("set WT_TEST_GAME_DIR to test live resource access")
        self.aid = os.environ.get("WT_TEST_AIRCRAFT")
        if not self.aid: self.skipTest("set WT_TEST_AIRCRAFT to an aircraft id present in that installation")
        try: self.info = server.CATALOG.connect(self.game)
        except Exception as e: self.skipTest("no local extracted WT resource cache: " + str(e))

    def test_catalog_aircraft_and_dynamic_schema(self):
        self.assertGreater(self.info["aircraft_count"], 100)
        self.assertIn(self.aid, server.STATE["aircraft"])
        a = server.CATALOG.aircraft(self.aid)
        params = [p for g in a["schema"]["groups"] for p in g["params"]]
        self.assertTrue(params)
        self.assertTrue(a["presets"])
        self.assertTrue(a["effect_candidates"])
        self.assertEqual(a["effect_candidates"][0], "jet_flame1")
        # v1.9: the single aircraft request carries root text + controllers + all preset details.
        self.assertGreater(a["root_config_bytes"], 1000)
        self.assertIn("controllers", a)
        self.assertTrue(a["controllers"]["available"])
        self.assertTrue(any(x in a["controllers"]["available"] for x in ("副翼", "升降舵", "方向舵")))
        self.assertTrue(all("rows" in p and "emitters" in p for p in a["presets"]))
        self.assertTrue(any(p["rows"] for p in a["presets"]))
        self.assertEqual(a["all_emitters"], sorted(set(e for p in a["presets"] for e in p["emitters"])))
        roots = server.root_config_presets()
        self.assertEqual([r["id"] for r in roots], ["f_15ex", "j_35", "su_35s"])
        self.assertTrue(all(r["available"] for r in roots))
        self.assertTrue(all((server.PROJECT / "presets" / "roots" / (r["id"] + ".root.blk")).is_file() for r in roots))

    def test_loadout_emitters_come_from_installed_data(self):
        names = []
        # Pick a preset with any external weapon emitters from the installed config, not a bundled layout.
        a = server.CATALOG.aircraft(self.aid)
        for p in a["presets"]:
            lo = server.CATALOG.loadout(self.aid, p["name"])
            if lo["emitters"]:
                names = lo["emitters"]; break
        self.assertTrue(names)
        self.assertTrue(all(server.NAME_RE.fullmatch(n) for n in names))
        self.assertTrue(all(isinstance(n, str) for n in server.CATALOG.all_emitters(self.aid)))

    def test_candidate_export_diff_only_target(self):
        old = server.EXPORT_ROOT
        with tempfile.TemporaryDirectory() as td:
            server.EXPORT_ROOT = Path(td).resolve()
            try:
                # Pick a dynamically available field.
                a = server.CATALOG.aircraft(self.aid)
                p = next((p for g in a["schema"]["groups"] for p in g["params"] if p["id"] == "afterburner_boost"), None)
                if p is None: self.skipTest("selected sample aircraft lacks afterburner_boost")
                newv = float(p["baseline"]) + (0.05 if float(p["baseline"]) < p["max"] else -0.05)
                r = server.do_export({"name":"live_diff","aircraft_id":self.aid,"layout":{"emitters":{"aim_9_001":[1,2,3]}},"flight_overrides":{"afterburner_boost":newv}})
                self.assertEqual(len(r["changes"]), 1)
                d = Path(td)/r["export_id"]
                tuned = json.loads((d/f"candidate_game_overlay/content/pkg_local/gameData/flightModels/fm/{self.aid}_tuned.blk").read_text(encoding="utf-8"))
                self.assertAlmostEqual(tuned["EngineType0"]["Main"]["AfterburnerBoost"], newv)
            finally: server.EXPORT_ROOT = old

    def test_reference_discovery_never_copies(self):
        old_env = os.environ.get("WT_REFERENCE_DIR")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / f"{self.aid}_reference.glb"
            p.write_bytes(b"glTF-dummy")
            os.environ["WT_REFERENCE_DIR"] = td
            try:
                found = server.find_reference_models(self.aid)
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["path"], str(p))
                self.assertTrue(Path(server.STATE["references"][0]).is_file())
                self.assertEqual(list(server.PROJECT.rglob(f"{self.aid}_reference.glb")), [])
            finally:
                if old_env is None: os.environ.pop("WT_REFERENCE_DIR", None)
                else: os.environ["WT_REFERENCE_DIR"] = old_env


class IndependentCdkPathTests(unittest.TestCase):
    def test_connect_accepts_cdk_outside_game_root_and_reports_missing_paths(self):
        old_state, old_catalog = dict(server.STATE), dict(server.CATALOG.__dict__)
        old_local, old_override = os.environ.get("LOCALAPPDATA"), os.environ.get("WT_EXTRACTED_GAMEDATA")
        with tempfile.TemporaryDirectory() as td:
            t = Path(td); game = t / "game"; game.mkdir()
            (game / "aces.vromfs.bin").write_bytes(b"test marker")
            (game / "content/base/res").mkdir(parents=True)
            # Minimal read-only catalog cache; no real game installation is touched.
            local = t / "local"; (local / "WT Asset Explorer/gamedata_test/flightmodels").mkdir(parents=True)
            (local / "WT Asset Explorer/gamedata_test/flightmodels/stock_demo.blk").write_text("model:t=\"stock_demo\"\n", encoding="utf-8")
            os.environ["LOCALAPPDATA"] = str(local); os.environ.pop("WT_EXTRACTED_GAMEDATA", None)
            cdk = t / "other_drive/WarThunderCDK"
            (cdk / "develop/assets/gameres/aircrafts").mkdir(parents=True); (cdk / "assetviewer.cmd").write_text("@echo off\n", encoding="utf-8")
            server.STATE.clear()
            try:
                r = server.CATALOG.connect(str(game), cdk_dir="  " + str(cdk) + "  ")
                self.assertTrue(r["cdk_available"], r["cdk_warning"])
                self.assertEqual(Path(r["cdk_dir"]), cdk.resolve()); self.assertEqual(server._cdk_root(), cdk.resolve())
                self.assertEqual(r["aircraft"], ["stock_demo"]); self.assertEqual(server.STATE["cdk_dir"], str(cdk.resolve()))
                self.assertFalse((game / "WarThunderCDK").exists())
                # Empty input only probes the documented default location and does not make CDK mandatory.
                r2 = server.CATALOG.connect(str(game), cdk_dir="")
                self.assertFalse(r2["cdk_available"]); self.assertIsNone(server.STATE["cdk_dir"]); self.assertIn(str(game / "WarThunderCDK"), r2["cdk_warning"])
                self.assertTrue(server.STATE["gamedata"])  # read/edit still connected without CDK
                # A wrong explicit path is reported specifically, not silently replaced with the default.
                wrong = t / "typo/WarThunderCDK"
                r3 = server.CATALOG.connect(str(game), cdk_dir=str(wrong))
                self.assertFalse(r3["cdk_available"]); self.assertIsNone(server.STATE["cdk_dir"]); self.assertIn(str(wrong), r3["cdk_warning"])
            finally:
                server.STATE.clear(); server.STATE.update(old_state); server.CATALOG.__dict__.clear(); server.CATALOG.__dict__.update(old_catalog)
                if old_local is None: os.environ.pop("LOCALAPPDATA", None)
                else: os.environ["LOCALAPPDATA"] = old_local
                if old_override is None: os.environ.pop("WT_EXTRACTED_GAMEDATA", None)
                else: os.environ["WT_EXTRACTED_GAMEDATA"] = old_override


class DeploymentBackendTests(unittest.TestCase):
    """Exercise backup/copy/status on a fake CDK tree; never touches the real game."""
    def test_candidate_dag_backup_and_deploy_status(self):
        old_root, old_env = server.EXPORT_ROOT, dict(server.STATE)
        with tempfile.TemporaryDirectory() as td:
            t = Path(td); server.EXPORT_ROOT = t / "exports"; server.EXPORT_ROOT.mkdir()
            fake_game = t / "fake_game"; external_cdk = t / "external_tools/WarThunderCDK"; target = external_cdk / "develop/assets/gameres/aircrafts/demo_custom"
            target.mkdir(parents=True)
            for i in range(4):
                (target / f"demo_custom.lod{i:02d}.dag").write_bytes(b"old-lod-" + bytes([i]))
            (target / "demo_custom_dm.dag").write_bytes(b"keepdamage")
            runtime = fake_game / "content/pkg_local/res/pkg_local_/demo_custom.grp"; runtime.parent.mkdir(parents=True); runtime.write_bytes(b"old-grp")
            bid = "test_build"; bd = server.EXPORT_ROOT / "builds" / bid; bd.mkdir(parents=True)
            dag = bd / "demo_custom.lod00.dag"; dag.write_bytes(b"new-dag-generated-for-test")
            (bd / "textures").mkdir(); tex = bd / "textures" / "demo_color.tga"; tex.write_bytes(b"new-tga-bytes")
            (target / "demo_color.tga").write_bytes(b"old-tga")
            m = {"build_id": bid, "model_id": "demo_custom", "dag_name": dag.name, "dag_sha256": hashlib.sha256(dag.read_bytes()).hexdigest(),
                 "required_textures":["demo_color.tga"], "textures_missing":[],
                 "textures_copied":[{"name":"demo_color.tga","size":len(b"new-tga-bytes"),"sha256":hashlib.sha256(b"new-tga-bytes").hexdigest()}]}
            (bd / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
            server.STATE.clear(); server.STATE.update({"game_dir": str(fake_game), "cdk_dir": str(external_cdk)})
            try:
                self.assertEqual(server._cdk_root(), external_cdk)
                self.assertFalse((fake_game / "WarThunderCDK").exists())
                r = server.deploy_build({"build_id": bid})
                self.assertEqual(len(r["overwritten"]), 4)
                for i in range(4): self.assertEqual((target / f"demo_custom.lod{i:02d}.dag").read_bytes(), dag.read_bytes())
                self.assertEqual((target / "demo_custom_dm.dag").read_bytes(), b"keepdamage")
                self.assertEqual((Path(r["backup_dir"]) / "demo_custom.lod00.dag").read_bytes(), b"old-lod-\x00")
                self.assertEqual((Path(r["game_runtime_backup"]) / "demo_custom.grp").read_bytes(), b"old-grp")
                self.assertEqual((target / "demo_color.tga").read_bytes(), b"new-tga-bytes")
                self.assertEqual((Path(r["texture_backup_dir"]) / "demo_color.tga").read_bytes(), b"old-tga")
                self.assertEqual(len(r["textures_copied"]), 1)
                status = server.deploy_status(r["deploy_id"])
                self.assertFalse(status["updated"])
                runtime.write_bytes(b"new-exported-grp"); status = server.deploy_status(r["deploy_id"])
                self.assertTrue(status["updated"])
            finally:
                server.EXPORT_ROOT = old_root; server.STATE.clear(); server.STATE.update(old_env)

    def test_auto_create_custom_directory_but_not_stock_id(self):
        old_root, old_env = server.EXPORT_ROOT, dict(server.STATE)
        with tempfile.TemporaryDirectory() as td:
            t = Path(td); server.EXPORT_ROOT = t / "exports"; server.EXPORT_ROOT.mkdir()
            fake_game = t / "fake_game"; parent = fake_game / "WarThunderCDK/develop/assets/gameres/aircrafts"; parent.mkdir(parents=True)
            bid = "new_build"; bd = server.EXPORT_ROOT / "builds" / bid; bd.mkdir(parents=True)
            dag = bd / "brand_new.lod00.dag"; dag.write_bytes(b"fresh-dag")
            m = {"build_id":bid, "model_id":"brand_new", "dag_name":dag.name, "dag_sha256":hashlib.sha256(dag.read_bytes()).hexdigest()}
            (bd / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
            server.STATE.clear(); server.STATE.update({"game_dir":str(fake_game), "aircraft":["stock_plane"]})
            try:
                with self.assertRaises(ValueError): server.deploy_build({"build_id":bid})
                self.assertFalse((parent / "brand_new").exists())
                r = server.deploy_build({"build_id":bid, "allow_create_asset_dir":True})
                self.assertTrue(r["created_target"])
                for i in range(4): self.assertTrue((parent / "brand_new" / f"brand_new.lod{i:02d}.dag").is_file())
                self.assertTrue(any("_dm.dag" in w for w in r["warnings"]))
                # Refuse auto-creating a directory under a stock aircraft id.
                m2 = dict(m); m2["model_id"]="stock_plane"; dag2=bd/"stock_plane.lod00.dag"; dag2.write_bytes(b"x")
                m2["dag_name"]=dag2.name; m2["dag_sha256"]=hashlib.sha256(b"x").hexdigest()
                (bd/"manifest.json").write_text(json.dumps(m2), encoding="utf-8")
                with self.assertRaises(ValueError): server.deploy_build({"build_id":bid,"allow_create_asset_dir":True})
                self.assertFalse((parent / "stock_plane").exists())
            finally:
                server.EXPORT_ROOT = old_root; server.STATE.clear(); server.STATE.update(old_env)

    def test_same_source_dm_template_reuse_requires_confirmation_and_backs_up(self):
        old_root, old_env = server.EXPORT_ROOT, dict(server.STATE)
        with tempfile.TemporaryDirectory() as td:
            t=Path(td); server.EXPORT_ROOT=t/"exports"; server.EXPORT_ROOT.mkdir()
            root=t/"fake_game/WarThunderCDK/develop/assets/gameres/aircrafts"; donor=root/"donor_model"; target=root/"target_model"
            donor.mkdir(parents=True); target.mkdir(); src=donor/"donor_model_dm.dag"; src.write_bytes(b"basic-collision-boxes")
            server.STATE.clear(); server.STATE.update({"game_dir":str(t/"fake_game")})
            try:
                ts=server.dm_templates(); self.assertEqual([x["id"] for x in ts],["donor_model"]); self.assertEqual(ts[0]["sha256"],hashlib.sha256(src.read_bytes()).hexdigest())
                with self.assertRaises(ValueError): server.reuse_dm({"target_id":"target_model","template_id":"donor_model"})
                r=server.reuse_dm({"target_id":"target_model","template_id":"donor_model","confirm_same_source":True})
                dst=target/"target_model_dm.dag"; self.assertEqual(dst.read_bytes(),src.read_bytes()); self.assertTrue(r["warnings"])
                dst.write_bytes(b"old-different-dm")
                with self.assertRaises(ValueError): server.reuse_dm({"target_id":"target_model","template_id":"donor_model","confirm_same_source":True})
                r2=server.reuse_dm({"target_id":"target_model","template_id":"donor_model","confirm_same_source":True,"overwrite":True})
                self.assertEqual(Path(r2["backup"]).read_bytes(),b"old-different-dm"); self.assertEqual(dst.read_bytes(),src.read_bytes())
                with self.assertRaises(ValueError): server.reuse_dm({"target_id":"donor_model","template_id":"donor_model","confirm_same_source":True})
            finally:
                server.EXPORT_ROOT=old_root; server.STATE.clear(); server.STATE.update(old_env)


class MissionGeneratorTests(unittest.TestCase):
    TEMPLATE = """selected_tag:t=""
mission_settings{
  player{
    army:i=1
    wing:t="armada_01"
  }
  mission{
    level:t="levels/test.bin"
    type:t="singleMission"
    is_airfield_spawn:b=yes
    name:t="old_mission"
    locName:t="Old Mission"
    locDesc:t="old description"
  }
}
units{
  armada{
    name:t="armada_01"
    tm:m=[[1, 0, 0] [0, 1, 0] [0, 0, 1] [0, 100, 0]]
    unit_class:t="old_model"
    weapons:t="old_weapons"
    props{
      skin:t=""
    }
  }
  objectGroups{
    name:t="ai_unit"
    unit_class:t="dont_touch_ai"
    weapons:t="dont_touch_weapon"
  }
}
imports{
  import_record{
    file:t="UserMissions/demo/part_template.blk"
  }
}
"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.t = Path(self.tmp.name)
        self.old_root, self.old_env = server.EXPORT_ROOT, dict(server.STATE)
        server.EXPORT_ROOT = self.t / "exports"; server.EXPORT_ROOT.mkdir()
        self.game = self.t / "fake_game"; self.folder = self.game / "UserMissions/demo"; self.folder.mkdir(parents=True)
        self.src = self.folder / "template.blk"; self.src.write_text(self.TEMPLATE, encoding="utf-8")
        server.STATE.clear(); server.STATE.update({"game_dir": str(self.game)})

    def tearDown(self):
        server.EXPORT_ROOT = self.old_root; server.STATE.clear(); server.STATE.update(self.old_env); self.tmp.cleanup()

    def test_discover_template_and_create_patched_copy(self):
        ts = server._mission_template_candidates()
        self.assertEqual(len(ts), 2)
        builtin = [t for t in ts if t["builtin"]]; local = [t for t in ts if not t["builtin"]]
        self.assertEqual(len(builtin), 1); self.assertEqual(builtin[0]["rel"], "builtin:default_range"); self.assertTrue(all(t["rel"].startswith("builtin:") for t in builtin))
        self.assertEqual(local[0]["rel"], "demo/template.blk")
        self.assertEqual(local[0]["airborne"], False); self.assertEqual(local[0]["model"], "old_model")
        r = server.create_test_mission({"template_rel":"demo/template.blk", "mission_name":"demo_test_flight", "display_name":"[Demo] Test Flight",
                                         "model_id":"custom_demo", "weapon":"f_demo_aim", "air_spawn":True})
        self.assertEqual(self.src.read_text(encoding="utf-8"), self.TEMPLATE)  # template never changed
        target = Path(r["target"]); self.assertEqual(target, self.folder / "demo_test_flight.blk")
        o = server.parse_blk_text(target.read_text(encoding="utf-8")); m = o["mission_settings"]["mission"]; u = o["units"]["armada"]
        self.assertEqual(m["name"], "demo_test_flight"); self.assertEqual(m["locName"], "[Demo] Test Flight"); self.assertIs(m["is_airfield_spawn"], False)
        self.assertIn("WT Aircraft Editor", m["locDesc"]); self.assertEqual(u["unit_class"], "custom_demo"); self.assertEqual(u["weapons"], "f_demo_aim")
        self.assertEqual(o["units"]["objectGroups"]["unit_class"], "dont_touch_ai")
        self.assertIn("part_template.blk", target.read_text(encoding="utf-8"))
        self.assertTrue(any("flightModels" in w and "custom_demo.blk" in w for w in r["warnings"]))
        self.assertTrue(any(".grp" in w for w in r["warnings"]))

    def test_existing_target_requires_explicit_backup_overwrite(self):
        body = {"template_rel":"demo/template.blk", "mission_name":"demo_test", "display_name":"Demo", "model_id":"custom_demo", "weapon":"w", "air_spawn":False}
        first = server.create_test_mission(body); target = Path(first["target"])
        target.write_text("previous generated task", encoding="utf-8")
        with self.assertRaises(ValueError): server.create_test_mission(body)
        self.assertEqual(target.read_text(encoding="utf-8"), "previous generated task")
        second = server.create_test_mission(dict(body, overwrite=True))
        self.assertTrue(Path(second["backup_path"]).is_file()); self.assertEqual(Path(second["backup_path"]).read_text(encoding="utf-8"), "previous generated task")
        self.assertIs(server.parse_blk_text(target.read_text(encoding="utf-8"))["mission_settings"]["mission"]["is_airfield_spawn"], True)
        bad = dict(body); bad["mission_name"]="template"
        with self.assertRaises(ValueError): server.create_test_mission(bad)
        self.assertEqual(self.src.read_text(encoding="utf-8"), self.TEMPLATE)

    def test_default_range_builtin_creates_mission_and_dependencies_in_empty_user_missions(self):
        fresh = self.t / "fresh_game"; fresh.mkdir()
        server.STATE.clear(); server.STATE.update({"game_dir": str(fresh)})
        ts = server._mission_template_candidates()
        self.assertEqual(len(ts), 1); self.assertTrue(all(t["builtin"] for t in ts))
        self.assertEqual(ts[0]["rel"], "builtin:default_range")
        self.assertEqual(ts[0]["model"], "f_15ex"); self.assertTrue(ts[0]["airborne"])
        self.assertEqual(ts[0]["level"], "levels/air_equatorial_island.bin")
        before = (Path(server.BUILTIN_MISSIONS) / "default_range.blk").read_bytes()
        self.assertFalse((fresh / "UserMissions").exists())
        r = server.create_test_mission({"template_rel": ts[0]["rel"], "mission_name": "clean_install_test",
                                        "display_name": "[Fresh] Offline Test", "model_id": "fresh_visual",
                                        "weapon": "m_demo", "air_spawn": True})
        target = fresh / "UserMissions/clean_install_test.blk"
        self.assertEqual(Path(r["target"]), target); self.assertEqual(r["template_source"], "built-in")
        o = server.parse_blk_text(target.read_text(encoding="utf-8"))
        self.assertEqual(o["mission_settings"]["mission"]["name"], "clean_install_test")
        armada=o["units"]["armada"]; armada=armada if isinstance(armada,list) else [armada]
        players = [u for u in armada if u.get("name") == o["mission_settings"]["player"]["wing"]]
        self.assertEqual(len(players), 1)
        self.assertEqual(players[0]["unit_class"], "fresh_visual")
        self.assertEqual(players[0]["weapons"], "m_demo")
        imports=o.get("imports",{}).get("import_record",[])
        self.assertEqual(imports,[])
        self.assertEqual(r["dependencies_materialized"],[])
        self.assertFalse((fresh/"UserMissions/wt_editor_range_deps").exists())
        self.assertEqual(before, (Path(server.BUILTIN_MISSIONS) / "default_range.blk").read_bytes())
        # A second generated mission reuses identical dependencies without rewriting them.
        r2=server.create_test_mission({"template_rel":ts[0]["rel"],"mission_name":"second_range","display_name":"Second Range","model_id":"fresh_visual","weapon":"m_demo","air_spawn":True})
        self.assertEqual(r2["dependencies_materialized"],[])

    def test_default_range_has_no_trigger_gate_and_activates_enemies_at_60km(self):
        import math
        p=Path(server.BUILTIN_MISSIONS)/"default_range.blk";raw=p.read_text(encoding="utf-8-sig");o=server.parse_blk_text(raw)
        triggers=[k for k,v in o["triggers"].items() if isinstance(v,dict)]
        self.assertEqual({k for k in triggers if k.startswith("cdk_range_")},{"cdk_range_ai_init"})
        self.assertFalse(any(k.startswith("cdk_range_") for k in o["areas"]))
        self.assertNotIn("cdk_range_testbed_main_wave",o["mission_objectives"])
        for removed in ["cdk_range_testbed_init","cdk_range_reach_start_point","cdk_range_all_main_enemies_down","cdk_range_player_down","cdk_range_test_start_point","cdk_range_spawn_f_15ex"]:
            self.assertNotIn(removed,raw)
        self.assertNotIn("cdk_range_testbed_main_wave",raw)
        self.assertEqual(o["mission_settings"]["mission"]["locName"],"默认试射场 · 60 km 敌机")
        self.assertNotIn("v1.",o["mission_settings"]["mission"]["locDesc"])
        def xyz(tm): return [float(x) for x in re.findall(r"\[([-0-9.eE, ]+)\]",tm)[-1].split(",")]
        pv=xyz(re.search(r'name:t="armada_01"\n\s*tm:m=([^\n]+)',raw).group(1));self.assertEqual(pv,[-3866.5,2000.0,-27570.7])
        armada=o["units"]["armada"];armada=armada if isinstance(armada,list) else [armada]
        enemies=[u for u in armada if u.get("name","").startswith("cdk_range_enemy_")];drones=[u for u in armada if u.get("name","").startswith("cdk_range_target_drone_")]
        self.assertEqual(len(enemies),8);self.assertEqual(len(drones),6)
        for i,u in enumerate(enemies):
            v=xyz(u["tm"]);self.assertAlmostEqual(math.hypot(v[0]-pv[0],v[2]-pv[2]),60000.0,places=2);self.assertEqual(v[1],7500.0+500*i)
            pr=u["props"];self.assertEqual(pr["attack_type"],"fire_at_will");self.assertIs(pr["use_search_radar"],True);self.assertIs(pr["targetAir"],True);self.assertIs(pr["aiEnabled"],True);self.assertIs(pr["cannotShoot"],False);self.assertIs(pr["isImmortal"],False);self.assertEqual(pr["plane"]["task"],"FLY_WAYPOINT")
            # v1.25: each active AI plane belongs to a one-member stock-style flight squad, all nested under one new parent.
            squads=o["units"]["squad"];self.assertIsInstance(squads,list)
            own=next(q for q in squads if q["props"]["squad_members"]==u["name"]);self.assertEqual(own["name"],u["name"]+"_squad")
        master=next(q for q in o["units"]["squad"] if q["name"]=="cdk_range_enemy_master_squad");self.assertEqual(set(master["props"]["squad_members"]),{u["name"]+"_squad" for u in enemies});self.assertEqual(len([q for q in o["units"]["squad"] if q["name"].startswith("cdk_range_enemy_")]),9)
        self.assertEqual(raw.count('attack_type:t="fire_at_will"'),9) # 8 enemies + unchanged stock player
        self.assertEqual(raw.count('attack_type:t="fire_at_will_air"'),1)
        self.assertEqual(raw.count('attack_type:t="attack_target"'),8)
        expected_weapons=dict(zip([u["name"] for u in enemies],["f_15ex_aim_120d","j_35_pl12a","f_35a_aim_120d","rafale_c_f3_mica_em","ef_2000_aesa_aim_120c","su_35s_r77","su_30sm2_r77","j_16_pl12a"]))
        self.assertEqual({u["name"]:u["weapons"] for u in enemies},expected_weapons)
        for u in drones:
            self.assertEqual(u["props"]["attack_type"],"hold_fire");self.assertEqual(u["props"]["plane"]["task"],"WAIT")
        # v1.26: only ONE added cdk hook, initMission, no conditions/areas/waypoint.
        init=o["triggers"]["cdk_range_ai_init"];self.assertEqual(init["events"],{"initMission":{}});self.assertEqual(init["conditions"],{});self.assertEqual(init["props"]["actionsType"],"PERFORM_ONE_BY_ONE")
        self.assertEqual(set(init["actions"]),{"unitSetProperties","unitAttackTarget"})
        props=init["actions"]["unitSetProperties"];self.assertEqual(set(props["object"]),set(expected_weapons));self.assertEqual(props["attack_type"],"fire_at_will_air");self.assertIs(props["targetAir"],True);self.assertIs(props["cannotShoot"],False);self.assertIs(props["aiEnabled"],True);self.assertIs(props["useSearchRadar"],True);self.assertIs(props["isImmortal"],False)
        targets=init["actions"]["unitAttackTarget"];self.assertEqual({x["object"] for x in targets},set(expected_weapons));self.assertTrue(all(x["attack_type"]=="attack_target" and x["target"]=="armada_01" and x["playerAttracted"] is False and x["trackingTime"]==3.0 for x in targets))
        hook_start=raw.index("  cdk_range_ai_init{");hook_raw=raw[hook_start:raw.index("\n  }",hook_start)+4]
        for banned in ("unitPutToSleep","unitRespawn","playersDistanceBetween","playHint","missionMarkAsWaypoint","triggerEnable"):
            self.assertNotIn(banned,hook_raw)
        self.assertNotIn("triggerEnable",init["actions"])
        # Original mission triggers + one startup-only AI hook.
        self.assertEqual(set(k for k in triggers if k not in ("isCategory","is_enabled")),{"cdk_range_ai_init"})

class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.t = Path(self.tmp.name); self.game = self.t / "game"
        self.old_root, self.old_env = server.EXPORT_ROOT, dict(server.STATE)
        server.EXPORT_ROOT = self.t / "exports"; server.EXPORT_ROOT.mkdir()
        self.game.mkdir()
        server.STATE.clear(); server.STATE.update({"game_dir": str(self.game), "cdk_dir": str(self.game / "WarThunderCDK")})

    def tearDown(self):
        server.EXPORT_ROOT = self.old_root; server.STATE.clear(); server.STATE.update(self.old_env); self.tmp.cleanup()

    def _write(self, rel, data):
        p = self.game / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data); return p

    def test_empty_game_reports_missing_required_content_but_builtin_template_exists(self):
        r = server.preflight_report({"model_id": "my_model"})
        states = {c["id"]: c["state"] for c in r["checks"]}
        self.assertFalse(r["ready"]); self.assertEqual(states["template"], "pass")
        self.assertEqual(states["flight_root"], "fail"); self.assertEqual(states["runtime_grp"], "fail"); self.assertEqual(states["runtime_dxp"], "fail")
        self.assertEqual(states["lod"], "fail"); self.assertEqual(states["dm"], "fail")

    def test_complete_compact_model_passes_and_known_bad_dm_blocks(self):
        mid = "my_model"; self._write(f"content/pkg_local/gameData/flightModels/{mid}.blk", f'include "j_35.blk"\n"@override:model":t = "{mid}"\n'.encode())
        self._write(f"WarThunderCDK/develop/assets/gameres/aircrafts/{mid}/{mid}.lod00.dag", b"lod")
        for i in range(1, 4): self._write(f"WarThunderCDK/develop/assets/gameres/aircrafts/{mid}/{mid}.lod{i:02d}.dag", b"lod")
        self._write(f"WarThunderCDK/develop/assets/gameres/aircrafts/{mid}/{mid}_dm.dag", b"compact-dm")
        self._write(f"content/pkg_local/res/pkg_local_/{mid}.grp", b"grp")
        self._write(f"content/pkg_local/res/pkg_local_/{mid}.dxp.bin", b"dxp")
        r = server.preflight_report({"model_id": mid, "weapon": "preset", "template_rel": "builtin:default_range"})
        self.assertTrue(r["ready"], r); self.assertEqual(r["counts"]["fail"], 0)
        bad = self._write(f"WarThunderCDK/develop/assets/gameres/aircrafts/{mid}/{mid}_dm.dag", b"unstable-dm")
        saved = server.KNOWN_UNSTABLE_DM_SHA256; server.KNOWN_UNSTABLE_DM_SHA256 = hashlib.sha256(bad.read_bytes()).hexdigest()
        try:
            r2 = server.preflight_report({"model_id": mid, "weapon": "preset"})
            self.assertFalse(r2["ready"]); self.assertEqual(next(c for c in r2["checks"] if c["id"] == "dm")["state"], "fail")
        finally:
            server.KNOWN_UNSTABLE_DM_SHA256 = saved


class RootConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.t = Path(self.tmp.name)
        self.old_root, self.old_env = server.EXPORT_ROOT, dict(server.STATE)
        server.EXPORT_ROOT = self.t / "exports"; server.EXPORT_ROOT.mkdir()
        self.game = self.t / "fake_game"; self.folder = self.game / "content/pkg_local/gameData/flightModels"; self.folder.mkdir(parents=True)
        (self.game / "content/pkg_local/res/pkg_local_").mkdir(parents=True)
        server.STATE.clear(); server.STATE.update({"game_dir":str(self.game), "gamedata":"dummy-cache", "aircraft":["donor_a","donor_b"]})
    def tearDown(self):
        server.EXPORT_ROOT = self.old_root; server.STATE.clear(); server.STATE.update(self.old_env); self.tmp.cleanup()
    def test_template_and_safe_save_with_backup(self):
        text = server.root_config_template("donor_b", "my_visual")
        self.assertIn('include "donor_b.blk"', text); self.assertIn('"@override:model":t = "my_visual"', text)
        with self.assertRaises(ValueError): server.root_config_template("donor_b", "donor_b")
        r = server.save_root_config({"target_id":"my_visual", "donor_id":"donor_b", "text":text})
        dst=Path(r["target"]); self.assertEqual(dst, self.folder/"my_visual.blk"); self.assertEqual(dst.read_text(encoding="utf-8"), text); self.assertIsNone(r["backup"])
        self.assertTrue(any(".grp" in w for w in r["warnings"]))
        text2=text.replace("Generated by WT Aircraft Editor","Edited by hand")
        r2=server.save_root_config({"target_id":"my_visual", "donor_id":"donor_b", "text":text2})
        self.assertEqual(Path(r2["backup"]).read_text(encoding="utf-8"),text); self.assertEqual(dst.read_text(encoding="utf-8"),text2)
    def test_reject_stock_target_bad_model_and_extra_include(self):
        text=server.root_config_template("donor_a","visual_demo")
        with self.assertRaises(ValueError): server.save_root_config({"target_id":"donor_a","donor_id":"donor_a","text":text})
        with self.assertRaises(ValueError): server.save_root_config({"target_id":"other_id","donor_id":"donor_a","text":text})
        with self.assertRaises(ValueError): server.save_root_config({"target_id":"visual_demo","donor_id":"donor_a","text":text+'include "other.blk"\n'})
        full='// downloaded full root\nmodel:t = "visual_demo"\nfmFile:t = "fm/donor_a.blk"\n'
        r=server.save_root_config({"target_id":"visual_demo","text":full}); self.assertEqual(Path(r["target"]).read_text(encoding="utf-8"),full)

    def test_save_root_config_creates_missing_pkg_local_dirs_in_clean_game(self):
        # Reproduce a genuinely fresh game: no content/pkg_local at all.
        shutil.rmtree(self.game / "content")
        self.assertFalse((self.game / "content").exists())
        text=server.root_config_template("donor_b","fresh_visual")
        r=server.save_root_config({"target_id":"fresh_visual","donor_id":"donor_b","text":text})
        self.assertTrue(r["ok"]);self.assertTrue(r["dependencies"]["flight_models_dir_created"])
        dst=Path(r["target"]);self.assertEqual(dst,self.folder/"fresh_visual.blk")
        self.assertEqual(dst.read_text(encoding="utf-8"),text)
        self.assertTrue((self.game/"content/pkg_local/gameData/flightModels").is_dir())
        self.assertFalse((self.game/"content/pkg_local/res").exists())
        # A subsequent overwrite uses normal backup logic and does not claim the folder was created again.
        r2=server.save_root_config({"target_id":"fresh_visual","donor_id":"donor_b","text":text.replace("Generated by WT Aircraft Editor","Edited")})
        self.assertFalse(r2["dependencies"]["flight_models_dir_created"]);self.assertEqual(Path(r2["backup"]).read_text(encoding="utf-8"),text)
    def test_github_url_allowlist_and_blob_conversion(self):
        r=server._github_raw_url("https://github.com/owner/repo/blob/main/path/donor_a.blk")
        self.assertEqual(r,"https://raw.githubusercontent.com/owner/repo/main/path/donor_a.blk")
        self.assertEqual(server._github_raw_url("https://raw.githubusercontent.com/a/b/c/d.blk"),"https://raw.githubusercontent.com/a/b/c/d.blk")
        for bad in ["http://raw.githubusercontent.com/a/b/c/d.blk","https://example.com/file.blk","https://github.com/owner/repo/raw/main/file.blk","file:///C:/x.blk"]:
            with self.assertRaises(ValueError): server._github_raw_url(bad)


class FlightApplyTests(unittest.TestCase):
    FM_TEXT = "// native test BLK\nAileronEffectiveSpeed:r = 680\nShoulderMass:r = 42.5\n"
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.t=Path(self.tmp.name)
        self.old_root,self.old_env=server.EXPORT_ROOT,dict(server.STATE)
        server.EXPORT_ROOT=self.t/"exports";server.EXPORT_ROOT.mkdir()
        self.game=self.t/"game";self.cache=self.t/"cache";(self.cache/"flightmodels/fm").mkdir(parents=True)
        self.fm=self.cache/"flightmodels/fm/donor.blk";self.fm.write_text(self.FM_TEXT,encoding="utf-8")
        self.root=(self.cache/"flightmodels/donor.blk");self.root.write_text('model:t = "donor"\nfmFile:t = "fm/donor.blk"\n',encoding="utf-8")
        (self.game/"content/pkg_local/gameData/flightModels").mkdir(parents=True)
        self.custom=self.game/"content/pkg_local/gameData/flightModels/my_model.blk"
        self.custom.write_text('include "donor.blk"\n"@override:model":t = "my_model"\n',encoding="utf-8")
        server.STATE.clear();server.STATE.update({"game_dir":str(self.game),"cdk_dir":str(self.game/"WarThunderCDK"),"aircraft":["donor"],"gamedata":str(self.cache)})
    def tearDown(self):
        server.EXPORT_ROOT=self.old_root;server.STATE.clear();server.STATE.update(self.old_env);self.tmp.cleanup()
    def test_native_blk_patch_and_apply_restore_roundtrip(self):
        schema=server.CATALOG.schema("donor");params=[p for g in schema["groups"] for p in g["params"]]
        self.assertGreaterEqual(len(params),1)
        # Patch all exposed synthetic fields and verify only scalar values changed.
        changes=[];ov={}
        for p in params:
            new=float(p["baseline"])+0.5;ov[p["id"]]=new;changes.append({"id":p["id"],"path":p["path"],"old":p["baseline"],"new":new})
        patched=server.patch_fm_text(self.FM_TEXT,changes);chk=server.parse_blk_text(patched)
        for c in changes: self.assertAlmostEqual(server.at(chk,c["path"]),c["new"],places=9)
        self.assertIn("// native test BLK",patched);self.assertNotIn('{"',patched)
        self.assertEqual(self.fm.read_text(encoding="utf-8"),self.FM_TEXT)  # stock cache read-only
        r=server.apply_flight_overrides({"aircraft_id":"donor","target_id":"my_model","overrides":ov})
        tuned=Path(r["tuned_fm"]);self.assertTrue(tuned.is_file());self.assertEqual(tuned.read_text(encoding="utf-8"),patched)
        txt=self.custom.read_text(encoding="utf-8");self.assertIn('"@override:fmFile":t = "fm/my_model_tuned.blk"',txt);self.assertIn('"@override:model":t = "my_model"',txt)
        self.assertEqual(r["status"],"applied_unverified_in_game");self.assertGreater(len(r["changes"]),0);self.assertTrue((Path(r["backup_dir"])/"root_my_model.before.blk").is_file())
        restored=server.restore_flight_overrides({"target_id":"my_model"});self.assertTrue(restored["restored"]);self.assertNotIn("@override:fmFile",self.custom.read_text(encoding="utf-8"));self.assertFalse(tuned.exists())
    def test_export_candidate_is_native_blk_not_json(self):
        schema=server.CATALOG.schema("donor");p=schema["groups"][0]["params"][0];new=float(p["baseline"])+0.25
        r=server.do_export({"name":"flight_export","aircraft_id":"donor","layout":{"emitters":{}},"flight_overrides":{p["id"]:new}})
        z=server.EXPORT_ROOT/r["export_id"]/"candidate_game_overlay/content/pkg_local/gameData/flightModels/fm/donor_tuned.blk"
        txt=z.read_text(encoding="utf-8");self.assertFalse(txt.lstrip().startswith("{"));self.assertIn("// native test BLK",txt);self.assertAlmostEqual(server.at(server.parse_blk_text(txt),p["path"]),new,places=9)


    def test_retired_afterburner_fields_rejected_and_legacy_extreme_fm_flagged(self):
        schema=server.CATALOG.schema("donor")
        self.assertFalse(any(p["id"] in server.RETIRED_FLIGHT_PARAMS for g in schema["groups"] for p in g["params"]))
        for bad in ("afterburner_boost","throttle_boost","rpm_afterburner"):
            with self.assertRaisesRegex(ValueError,"已因安全风险从编辑器移除"): server.validate_flight({bad:1.2},schema)
        base="EngineType0{\n Main{\n  AfterburnerBoost:r = 1.15\n  ThrottleBoost:r = 1.01\n  RPMAfterburner:r = 13800\n  RPMMaxAllowed:r = 15300\n  ThrustMax{\n   ThrustMax0:r = 8800\n  }\n }\n}\nVneControl:r = 1400\nMaxSpeedNearGround:r = 900\nMaxSpeedAtAltitude:r = 930\n"
        unsafe=base.replace("AfterburnerBoost:r = 1.15","AfterburnerBoost:r = 3.0").replace("ThrottleBoost:r = 1.01","ThrottleBoost:r = 2.0").replace("RPMAfterburner:r = 13800","RPMAfterburner:r = 26000").replace("ThrustMax0:r = 8800","ThrustMax0:r = 16000").replace("VneControl:r = 1400","VneControl:r = 5000")
        self.assertEqual(server.audit_flight_model(base,base),[])
        issues=server.audit_flight_model(unsafe,base);self.assertEqual(len(issues),6,issues)
        self.assertTrue(any("afterburner_boost" in x for x in issues) and any("超过该机自身 RPMMaxAllowed" in x for x in issues))


class DirectReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.t=Path(self.tmp.name);self.game=self.t/"game"
        self.old_root,self.old_env=server.EXPORT_ROOT,dict(server.STATE)
        server.EXPORT_ROOT=self.t/"exports";server.EXPORT_ROOT.mkdir();(self.game/"UserMissions").mkdir(parents=True)
        r=self.game/"content/pkg_local/res/pkg_local_";r.mkdir(parents=True);(r/"my_model.grp").write_bytes(b"GRP-data");(r/"my_model.dxp.bin").write_bytes(b"DXP-data")
        f=self.game/"content/pkg_local/gameData/flightModels";f.mkdir(parents=True);(f/"my_model.blk").write_text('include "f_15ex.blk"\n"@override:model":t = "my_model"\n"@override:fmFile":t = "fm/my_model_tuned.blk"\n',encoding="utf-8")
        (f/"fm").mkdir();(f/"fm/my_model_tuned.blk").write_text("// custom tuned flight model\n",encoding="utf-8")
        server.STATE.clear();server.STATE.update({"game_dir":str(self.game),"aircraft":[],"cdk_dir":str(self.game/"WarThunderCDK")})
    def tearDown(self):
        server.EXPORT_ROOT=self.old_root;server.STATE.clear();server.STATE.update(self.old_env);self.tmp.cleanup()
    def test_direct_zip_from_default_range_without_creating_game_mission(self):
        before=list((self.game/"UserMissions").rglob("*"))
        r=server.export_release_direct({"template_rel":"builtin:default_range","mission_name":"direct_share_test","display_name":"[Direct] Range Share","model_id":"my_model","weapon":"f_15ex_default","air_spawn":True})
        after=list((self.game/"UserMissions").rglob("*"))
        self.assertEqual(before,after);self.assertTrue(r["direct_from_template"]);self.assertFalse(r["mission_written_to_game_dir"]);self.assertTrue(Path(r["zip"]).is_file())
        import zipfile
        with zipfile.ZipFile(r["zip"]) as z:
            names=z.namelist();mission_name=next(x for x in names if x.endswith("direct_share_test.blk"));raw=z.read(mission_name).decode("utf-8-sig")
            self.assertIn("my_model_share",mission_name);self.assertIn('unit_class:t="my_model"',raw);parsed=server.parse_blk_text(raw);self.assertEqual(parsed["mission_settings"]["mission"]["locName"],"[Direct] Range Share")
            # Standalone default mission has no external mission imports to copy.
            imports=re.findall(r'file:t="([^"]+)"',raw);self.assertEqual(imports,[])
            self.assertIn("my_model_release/content/pkg_local/res/pkg_local_/my_model.grp",names)
            man=json.loads(z.read("my_model_release/RELEASE_MANIFEST.json"));self.assertTrue(man["direct_from_template"]);self.assertEqual(man["source_template"],"builtin:default_range");self.assertEqual(man["imports"],[])
            # Export carries machine-readable instructions only: no separate friend-facing README.
            self.assertFalse(any(n.endswith("README_FOR_FRIEND.txt") for n in names));self.assertNotIn("README_FOR_FRIEND.txt",r["files"])
            self.assertEqual(man["inherited_roots"],["f_15ex.blk"]);self.assertEqual(man["required_stock_content"]["roots"],["f_15ex.blk"]);self.assertFalse(man["required_stock_content"]["included_in_zip"])
            self.assertTrue(man["installation"]["offline_single_player_only"]);self.assertEqual(len(man["installation"]["steps"]),4)
            self.assertFalse(any("README_FOR_FRIEND" in x["path"] for x in man["files"]))
            self.assertIn("同版本", ";".join(man["warnings"]))
            # Model-specific tuning referenced by the exported root travels with the package; stock roots do not.
            self.assertIn("my_model_release/content/pkg_local/gameData/flightModels/fm/my_model_tuned.blk",names)
            self.assertTrue(man["custom_tuned_fm_included"]);self.assertEqual(man["custom_tuned_fm"],"fm/my_model_tuned.blk")
            self.assertEqual(z.read("my_model_release/content/pkg_local/gameData/flightModels/fm/my_model_tuned.blk").strip(),b"// custom tuned flight model")


if __name__ == "__main__": unittest.main(verbosity=2)
