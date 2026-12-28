"""Headless-Edge smoke test for WT Aircraft Editor. Server must be on :8765.

Live-resource identifiers are supplied by environment variables, never hardcoded:
WT_TEST_GAME_DIR, WT_TEST_AIRCRAFT, WT_TEST_PRESET, WT_TEST_EXTRA_EMITTER,
WT_TEST_FLIGHT_PARAM. Blender/Dag4Blend must be detectable by the server
(WT_EDITOR_BLENDER / WT_EDITOR_BLENDER_SCRIPTS or explicit page fields).
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
GAME = os.environ.get("WT_TEST_GAME_DIR", "")
AIRCRAFT = os.environ.get("WT_TEST_AIRCRAFT", "")
PRESET = os.environ.get("WT_TEST_PRESET", "")
EXTRA = os.environ.get("WT_TEST_EXTRA_EMITTER", "")
FLIGHT = os.environ.get("WT_TEST_FLIGHT_PARAM", "")
with sync_playwright() as p:
    b = p.chromium.launch(headless=True, executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                          args=["--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={"width": 1440, "height": 980})
    errs = []
    pg.on("console", lambda m: errs.append(m.type + ": " + m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append("PAGEERROR " + str(e)))
    pg.goto("http://127.0.0.1:8765/", wait_until="networkidle", timeout=60000)
    print("blank startup: markers =", pg.locator("#markerCount").inner_text(), "| status =", pg.locator("#viewStatus").inner_text())
    print("auto connection =", pg.locator("#gameStatus").inner_text(), "| aircraft options =", pg.locator("#aircraftList option").count())
    assert pg.locator("#wizardSelect option").count() == 13
    assert pg.locator(".wizard-page.active").count() == 1
    assert "开始之前" in pg.locator("#wizardSelect option").first.inner_text()
    assert pg.locator("#welcomeCard").is_visible() and not pg.locator("#modelCard").is_visible()
    assert pg.locator(".extlink").count() == 7 and sum(1 for v in pg.locator(".extlink").evaluate_all("es=>es.map(e=>e.value)") if v.startswith("https://github.com/")) >= 4
    print("workflow guide =", pg.locator(".workflow").inner_text().splitlines()[0])
    assert "文件从哪来" in pg.locator(".workflow").inner_text()
    if not all([GAME, AIRCRAFT, PRESET, EXTRA, FLIGHT]):
        print("SKIP live browser scenario: set WT_TEST_GAME_DIR, WT_TEST_AIRCRAFT, WT_TEST_PRESET, WT_TEST_EXTRA_EMITTER, WT_TEST_FLIGHT_PARAM")
        print("console errors:", errs)
        b.close()
        raise SystemExit(0)
    pg.evaluate("window.__WTAE__.goWizard(2)")
    assert pg.locator("#connectCard").is_visible()
    if "已连接" not in pg.locator("#gameStatus").inner_text():
        pg.locator("#gameDir").fill(GAME)
        pg.locator("#connectBtn").click()
        pg.wait_for_function("document.querySelector('#gameStatus').textContent.includes('已连接')", timeout=15000)
    pg.evaluate("window.__WTAE__.goWizard(2)")
    assert pg.locator("#connectCard").is_visible()
    pg.locator("#aircraftId").select_option(AIRCRAFT)
    pg.locator("#loadAircraftBtn").click()
    pg.wait_for_function("(aid)=>document.querySelector('#aircraftStatus').textContent.includes('库存 '+aid)", arg=AIRCRAFT, timeout=30000)
    print("aircraft:", pg.locator("#aircraftStatus").inner_text())
    print("profile summary:", pg.locator("#vehicleProfile").inner_text().replace("\n", " / "))
    assert "一次读取完成" in pg.locator("#vehicleProfile").inner_text() and "控制器能力" in pg.locator("#vehicleProfile").inner_text()
    assert "来自一次读取档案" in pg.locator("#presetStatus").inner_text()
    assert AIRCRAFT in [o.get_attribute("value") for o in pg.locator("#rootDonor option").all()]
    assert any("F-15EX" in o.inner_text() for o in pg.locator("#rootDonor optgroup").first.locator("option").all())
    # v1.8: generate (but do not save) a donor inheritance root template in the editor.
    pg.evaluate("window.__WTAE__.goWizard(3)")
    assert pg.locator("#rootCard").is_visible()
    pg.locator("#rootDonor").select_option(AIRCRAFT)
    pg.locator("#rootTarget").fill("wt_root_preview")
    pg.locator("#rootTemplateBtn").click()
    pg.wait_for_function("document.querySelector('#rootConfigText').value.includes('@override:model')", timeout=10000)
    root_preview = pg.locator("#rootConfigText").input_value()
    print("root template preview:", root_preview.strip().splitlines()[-2:])
    assert f'include "{AIRCRAFT}.blk"' in root_preview and '"@override:model":t = "wt_root_preview"' in root_preview
    assert "github.com" in pg.locator(".rootcard").inner_text() and "不会自动写入游戏" in pg.locator("#rootConfigText").get_attribute("placeholder")
    pg.evaluate("window.__WTAE__.goWizard(2)")
    assert pg.locator("#connectCard").is_visible()
    pg.locator("#presetSelect").select_option(PRESET)
    pg.wait_for_function("(p)=>document.querySelector('#presetStatus').textContent.includes(p)", arg=PRESET, timeout=15000)
    print("preset:", pg.locator("#presetStatus").inner_text())
    pg.on("dialog", lambda d: d.accept())
    pg.locator("#addPresetNodes").click(force=True)
    pg.wait_for_timeout(500)
    pg.evaluate("window.__WTAE__.goWizard(4)")
    assert pg.locator("#panel-markers").is_visible() and not pg.locator("#panel-flight").is_visible()
    print("after import preset nodes:", pg.locator("#markerCount").inner_text())
    print("dynamic legend:", pg.locator("#markerLegend").inner_text().replace("\n", " / "))
    assert "空空导弹" in pg.locator("#markerLegend").inner_text() or "其他" in pg.locator("#markerLegend").inner_text()
    # New: quick effect nodes, automatically select first added node.
    pg.locator("#addFlameNodes").click(force=True)
    pg.wait_for_timeout(300)
    print("after flame nodes:", pg.locator("#markerCount").inner_text(), "| selected:", pg.locator("#selectedInfo").inner_text())
    assert pg.locator("#selectedInfo").inner_text().startswith("jet_flame1 ")
    assert "尾焰 jet_flame" in pg.locator("#markerLegend").inner_text()
    assert "排气 emtr_exhaust" in pg.locator("#markerLegend").inner_text()
    # New: pick a dynamically discovered game emitter from dropdown and add/select it.
    pg.locator("#candidateSelect").select_option(EXTRA)
    pg.locator("#addCandidate").click(force=True)
    pg.wait_for_timeout(250)
    assert pg.locator("#selectedInfo").inner_text().startswith(EXTRA + " ")
    print("after candidate add:", pg.locator("#markerCount").inner_text(), "| selected:", pg.locator("#selectedInfo").inner_text())
    # file import with a tiny synthetic neutral triangle GLB bundled as a test fixture
    pg.evaluate("window.__WTAE__.goWizard(1)")
    assert pg.locator("#modelCard").is_visible() and pg.locator("#refCard").is_visible()
    pg.locator("#modelFile").set_input_files(str(ROOT / "tests/neutral_triangle.glb"))
    pg.wait_for_function("document.querySelector('#modelInfo').textContent.includes('已载入')", timeout=60000)
    print("model:", pg.locator("#modelInfo").inner_text())
    # New: free preview transform (scale, rotate, translate) then reset.
    pg.locator("#modelScale").fill("2.5")
    pg.locator("#modelRotZ").fill("35")
    pg.locator("#modelOffX").fill("1.2")
    pg.locator("#modelOffY").fill("-0.7")
    pg.locator("#modelOffZ").fill("0.4")
    mt = pg.evaluate("(()=>{const s=window.__WTAE__.state;return {t:s.modelTransform,scale:s.modelRoot.scale.x,pos:s.modelRoot.position.toArray(),quat:s.modelRoot.quaternion.toArray()}})()")
    print("model transform:", mt)
    assert abs(mt["scale"] - 2.5) < 1e-6 and abs(mt["pos"][0] - 1.2) < 1e-6 and abs(mt["pos"][1] - 0.4) < 1e-6 and abs(mt["pos"][2] - 0.7) < 1e-6
    assert abs(mt["quat"][1]) > 0.1
    pg.locator("#resetModelTransform").click()
    assert pg.evaluate("window.__WTAE__.state.modelRoot.scale.x") == 1
    # New: positive direction legend is visible.
    axis = pg.locator(".axislegend").inner_text()
    print("axis legend:", axis.replace("\n", " / "))
    assert "+X 前" in axis and "+Y 左" in axis and "+Z 上" in axis
    # New: faded locally exported reference GLB (same synthetic triangle for smoke only).
    pg.locator("#referenceFile").set_input_files(str(ROOT / "tests/neutral_triangle.glb"))
    pg.wait_for_function("document.querySelector('#referenceInfo').textContent.includes('与本地模型同时显示')", timeout=30000)
    pg.locator("#referenceOpacity").fill("0.31")
    ref = pg.evaluate("(()=>{const s=window.__WTAE__.state;let m=null;s.referenceRoot.traverse(o=>{if(o.isMesh)m=o.material});return {visible:s.referenceRoot.visible,opacity:m.opacity,transparent:m.transparent,depthWrite:m.depthWrite,depthTest:m.depthTest,isBasic:m.isMeshBasicMaterial,modelPresent:!!s.modelRoot,modelVisible:s.modelRoot.visible,modelInScene:s.modelRoot.parent.type==='Scene',referenceInScene:s.referenceRoot.parent.type==='Scene'}})()")
    print("ghost reference:", ref)
    assert ref["visible"] and abs(ref["opacity"] - 0.31) < 1e-6 and ref["transparent"] and not ref["depthWrite"] and not ref["depthTest"] and ref["isBasic"]
    assert ref["modelPresent"] and ref["modelVisible"] and ref["modelInScene"] and ref["referenceInScene"]
    pg.locator("#toggleReference").click()
    assert pg.evaluate("window.__WTAE__.state.referenceRoot.visible") is False
    pg.evaluate("window.__WTAE__.goWizard(4)")
    # drag first marker after selecting it via numeric editor
    first = pg.locator(".mrow").first
    name = first.get_attribute("data-name")
    first.locator("input").nth(1).fill("2.2")
    first.locator("input").nth(1).press("Tab")
    pt = pg.evaluate("(name)=>window.__WTAE__.projectMarker(name)", name)
    pg.mouse.move(pt["x"], pt["y"]); pg.mouse.down(); pg.mouse.move(pt["x"] + 35, pt["y"] + 15, steps=6); pg.mouse.up()
    print("dragged:", name, pg.evaluate("(name)=>window.__WTAE__.state.layout.emitters[name]", name))
    pg.evaluate("window.__WTAE__.goWizard(5)")
    assert pg.locator("#panel-flight").is_visible() and not pg.locator("#panel-markers").is_visible()
    print("flight params:", pg.locator("#flightForm .param").count())
    fi = pg.locator(f'.param[data-pid="{FLIGHT}"] input')
    fi.fill("1.30"); fi.dispatch_event("input")
    print("overrides:", pg.evaluate("window.__WTAE__.state.flightOverrides"))
    pg.evaluate("window.__WTAE__.goWizard(12)")
    assert pg.locator("#exportCard").is_visible()
    pg.locator("#exportName").fill("generic_smoke")
    pg.locator("#exportBtn").click()
    pg.wait_for_selector("#exportLinks a", timeout=15000)
    print("optional backup export:", pg.locator("#exportStatus").inner_text())
    assert pg.locator("#exportLinks a").count() >= 4
    assert "如果我还是导出了 ZIP" in pg.locator(".aftercare").first.inner_text()
    assert "可选" in pg.locator(".exportcard").inner_text() and "不是内置工作流的必需步骤" in pg.locator(".exportcard").inner_text()
    # v1.4: TXT progress export via browser download; content reflects live state.
    pg.evaluate("window.__WTAE__.goWizard(1)")
    pg.locator("#modelScale").fill("1.7")
    pg.locator("#modelRotY").fill("10")
    pg.locator("#modelOffZ").fill("0.25")
    pg.evaluate("window.__WTAE__.goWizard(12)")
    with pg.expect_download() as dl:
        pg.locator("#saveProgressBtn").click()
    progress_path = dl.value.path()
    progress = Path(progress_path).read_text(encoding="utf-8-sig")
    print("progress TXT:", dl.value.suggested_filename, len(progress), "chars")
    assert "当前编辑进度" in progress and "[3] 挂点/特效节点布局（13 个" in progress and "JSON SNAPSHOT" in progress
    assert EXTRA in progress and FLIGHT in progress and '"modelFile": "neutral_triangle.glb"' in progress
    # v1.6: import TXT in a brand-new page (no aircraft/model loaded yet), then read the aircraft to restore pending flight/preset.
    pg2 = b.new_page(viewport={"width": 1440, "height": 980})
    pg2.goto("http://127.0.0.1:8765/", wait_until="networkidle", timeout=60000)
    assert pg2.locator("#markerCount").inner_text() == "0"
    pg2.evaluate("window.__WTAE__.goWizard(12)")
    pg2.locator("#progressFile").set_input_files(progress_path)
    pg2.wait_for_function("document.querySelector('#progressStatus').textContent.includes('已还原布局 13 个节点')", timeout=15000)
    restored = pg2.evaluate("(()=>{const s=window.__WTAE__.state;return {n:Object.keys(s.layout.emitters).length,t:s.modelTransform,pending:s.pendingRestore,modelRoot:!!s.modelRoot,aircraftId:document.querySelector('#aircraftId').value,exportName:document.querySelector('#exportName').value}})()")
    print("imported TXT into fresh page:", restored)
    assert restored["n"] == 13 and restored["modelRoot"]  # v1.21 TXT v2 auto-imports its embedded GLB
    assert abs(restored["t"]["scale"] - 1.7) < 1e-9 and restored["t"]["rot"][1] == 10 and restored["t"]["offset"][2] == 0.25
    assert restored["pending"]["aircraftId"] == AIRCRAFT and restored["pending"]["preset"] == PRESET
    assert abs(restored["pending"]["overrides"][FLIGHT] - 1.3) < 1e-9
    assert restored["aircraftId"] == AIRCRAFT and restored["exportName"] == "generic_smoke"
    pg2.wait_for_function("!document.querySelector('#loadAircraftBtn').disabled", timeout=15000)
    pg2.evaluate("window.__WTAE__.goWizard(2)")
    pg2.locator("#loadAircraftBtn").click()
    pg2.wait_for_function("(k)=>window.__WTAE__.state.flightOverrides[k]===1.3", arg=FLIGHT, timeout=30000)
    pg2.wait_for_function("(p)=>window.__WTAE__.state.presetInfo&&window.__WTAE__.state.presetInfo.preset===p", arg=PRESET, timeout=30000)
    restored2 = pg2.evaluate("(()=>{const s=window.__WTAE__.state;return {overrides:s.flightOverrides,preset:s.presetInfo.preset,pending:s.pendingRestore,display:s.modelTransform}})()")
    print("after reloading aircraft:", restored2)
    assert restored2["pending"] is None and restored2["preset"] == PRESET and abs(restored2["display"]["scale"] - 1.7) < 1e-9
    pg2.close()
    # New v1.3: actual headless Blender build of the current layout into a candidate DAG.
    pg.wait_for_function("document.querySelector('#blenderPath').value.length>0 && document.querySelector('#dagScriptsPath').value.length>0", timeout=10000)
    print("auto-detected tool paths:", pg.locator("#blenderPath").input_value(), "|", pg.locator("#dagScriptsPath").input_value())
    assert "已找到本地工具路径" in pg.locator("#toolsStatus").inner_text()
    pg.evaluate("window.__WTAE__.goWizard(6)")
    assert pg.locator("#buildCard").is_visible()
    pg.locator("#buildModelId").fill("wt_browser_smoke")
    pg.locator("#buildSourceFile").set_input_files(str(ROOT / "tests/neutral_triangle.glb"))
    pg.locator("#buildBtn").click()
    pg.wait_for_function("document.querySelector('#buildStatus').textContent.includes('构建成功') || document.querySelector('#buildStatus').textContent.includes('构建失败')", timeout=150000)
    print("build:", pg.locator("#buildStatus").inner_text())
    assert "构建成功" in pg.locator("#buildStatus").inner_text(), pg.locator("#buildStatus").inner_text()
    assert "已生成候选 DAG" in pg.locator("#buildLog").inner_text()
    assert not pg.locator("#deployBtn").is_disabled()
    assert "备份并写入 CDK" in pg.locator("#deployBtn").inner_text()
    assert pg.locator("#allowCreateAssetDir").count() == 1 and pg.locator("#textureSourceDir").count() == 1
    pg.evaluate("window.__WTAE__.goWizard(7)")
    assert pg.locator("#deployBtn").is_visible() and pg.locator("#deployCard").is_visible()
    pg.evaluate("window.__WTAE__.goWizard(8)")
    assert pg.locator("#generateDmBtn").is_visible()
    pg.evaluate("window.__WTAE__.goWizard(9)")
    assert pg.locator("#launchViewerBtn").is_visible() and pg.locator("#assetStatus").is_visible()
    # v1.20: built-in self-contained mission is the default even with no local templates.
    pg.evaluate("window.__WTAE__.goWizard(11)")
    pg.wait_for_function("document.querySelectorAll('#missionTemplate option').length>0 && !document.querySelector('#missionTemplate').disabled", timeout=15000)
    tpl_rel = pg.locator("#missionTemplate").input_value()
    print("mission templates:", pg.locator("#missionTemplate option").count(), "| default:", tpl_rel)
    assert (tpl_rel.startswith("builtin:") or tpl_rel.endswith(".blk")) and "任务文件名 ID" in pg.locator(".missioncard").inner_text()
    mission_id = "wt_editor_smoke_mission"
    pg.locator("#missionModelId").fill("wt_mission_probe")
    pg.locator("#missionName").fill(mission_id)
    pg.locator("#missionDisplayName").fill("[WT Editor Smoke] Offline Trial")
    assert pg.locator("#missionWeapon").evaluate("el=>el.tagName") == "SELECT"
    assert pg.locator("#missionWeapon").input_value() == PRESET
    pg.locator("#createMissionBtn").click()
    pg.wait_for_function("document.querySelector('#missionStatus').textContent.includes('任务文件已生成') || document.querySelector('#missionStatus').textContent.includes('创建任务失败')", timeout=15000)
    print("mission create:", pg.locator("#missionStatus").inner_text())
    assert "任务文件已生成" in pg.locator("#missionStatus").inner_text()
    new_mission = Path(GAME) / "UserMissions" / Path(tpl_rel).parent / (mission_id + ".blk")
    try:
        txt = new_mission.read_text(encoding="utf-8")
        assert 'unit_class:t="wt_mission_probe"' in txt and 'weapons:t="' in txt and 'name:t = "' + mission_id + '"' in txt
        assert 'locName:t = "[WT Editor Smoke] Offline Trial"' in txt and "is_airfield_spawn:b = no" in txt
        assert "缺少飞机根配置" in pg.locator("#missionLog").inner_text()  # honest warning: probe id has no root config
        print("new mission verified:", new_mission)
        # Legacy generated-task release control was removed; direct ZIP export is the single publishing flow.
        assert pg.locator("#exportReleaseBtn").count() == 0 and pg.locator("#directExportBtn").count() == 1
        print("publish zip control consolidated to direct export")
    finally:
        new_mission.unlink(missing_ok=True)
    print("console errors:", errs)
    b.close()
