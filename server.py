#!/usr/bin/env python3
"""WT Aircraft Editor: blank, local-first visual node + flight override editor.

No game models, presets, layouts or vehicle data are bundled or cached in this
project. A connected War Thunder root is read on demand from a local unpacked
WT Asset Explorer cache (outside this project) in memory only.
The only outbound network path is the user-triggered GitHub root-config
download (api.github.com / raw.githubusercontent.com); normal editing is local.
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import shutil
import subprocess
import struct
import sys
import time
import traceback
import uuid
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

PROJECT = Path(__file__).resolve().parent
WEB = PROJECT / "web"
EXPORT_ROOT = Path(os.environ.get("WT_EDITOR_EXPORT_ROOT", str(PROJECT / "exports"))).resolve()
BUILTIN_MISSIONS = PROJECT / "presets" / "missions"
BUILTIN_TEMPLATE_PREFIX = "builtin:"
BUILTIN_IMPORT_FOLDER = "wt_editor_range_deps"
BUILTIN_ORDER = [
    "default_range.blk",
]
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,79}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
STATE = {"game_dir": None, "gamedata": None, "aircraft": [], "cdk_dir": None}

# Human-friendly scalar whitelist; only fields actually present for the selected
# aircraft are exposed. Values remain in game-internal units.
FIELD_SPECS = [
    ("mass", "质量与燃油", [
        ("empty_mass", "空重 EmptyMass", ["Mass", "EmptyMass"], "kg", 1000, 300000, 100, "机体基础质量；影响推重比、惯性、起降。"),
        ("max_fuel", "最大机内燃油 MaxFuelMass0", ["Mass", "MaxFuelMass0"], "kg", 0, 200000, 100, "最大燃油质量；影响航程、爬升和机动。")]),
    ("engine", "发动机与加力", [
        ("dry_thrust", "基础推力 Thrust", ["EngineType0", "Main", "Thrust"], "游戏内部单位", 0, 25000, 10, "基础推力标量；上限按当前安装原版 FM 最大观测值的保守包络，不保证任意调高安全。"),
        ("max_thrust0", "最大推力曲线 ThrustMax0", ["EngineType0", "Main", "ThrustMax", "ThrustMax0"], "游戏内部单位", 0, 15000, 10, "全包线推力主标量之一。上限15000仅略高于原版全库最大11700；超限有物理/原生崩溃风险。"),
        ("wep_fuel", "加力油耗 FuelConsumptionOnWEP", ["EngineType0", "Main", "FuelConsumptionOnWEP"], "系数", 0, 15, 0.05, "加力时燃油消耗系数；原版最大观测8.4，保守上限15。")]),
    ("control", "操纵与舵面", [
        ("aileron_max_dv", "副翼最大偏转 AileronMaxDv", ["AileronMaxDv"], "游戏内部单位", 0, 60, 0.1, "副翼最大偏转标量。"),
        ("elevator_max_dv", "升降舵最大偏转 ElevatorMaxDv", ["ElevatorMaxDv"], "游戏内部单位", 0, 60, 0.1, "升降舵最大偏转标量。"),
        ("rudder_max_dv", "方向舵最大偏转 RudderMaxDv", ["RudderMaxDv"], "游戏内部单位", 0, 60, 0.1, "方向舵最大偏转标量。"),
        ("aileron_speed", "副翼有效速度 AileronEffectiveSpeed", ["AileronEffectiveSpeed"], "游戏内部单位", 10, 5000, 10, "舵面气动效率相关速度。"),
        ("rudder_speed", "方向舵有效速度 RudderEffectiveSpeed", ["RudderEffectiveSpeed"], "游戏内部单位", 10, 5000, 10, "方向舵气动效率相关速度。")]),
    ("limits", "速度限制", [
        ("vne", "结构速度上限 VneControl", ["VneControl"], "游戏内部速度标量", 10, 2500, 10, "飞控速度限制标量，不代表机体实际安全包线；上限2500略高于原版最大观测1970。"),
        ("max_speed_ground", "低空最大速度 MaxSpeedNearGround", ["MaxSpeedNearGround"], "游戏内部速度标量", 10, 3000, 10, "近地最大速度参考值；上限3000略高于原版最大观测2592。"),
        ("max_speed_altitude", "高空最大速度 MaxSpeedAtAltitude", ["MaxSpeedAtAltitude"], "游戏内部速度标量", 10, 1500, 10, "高空最大速度参考值；上限1500高于原版最大观测1110。")]),
]

# These three directly participate in afterburner calculation and can push an
# engine far outside its stock envelope. They are retired from the editable
# whitelist; validation also rejects stale browser snapshots or old TXT drafts.
RETIRED_FLIGHT_PARAMS = {
    "afterburner_boost": "AfterburnerBoost（加力倍率）：直接放大加力输出，风险过高，已停用。",
    "throttle_boost": "ThrottleBoost（节流阀/加力链增益）：直接影响节流阀与加力链，风险过高，已停用。",
    "rpm_afterburner": "RPMAfterburner（加力目标转速）：可能要求发动机超过自身允许转速，已停用。",
}


# ───── Minimal, self-contained reader for Dagor text BLK (the extracted cache)
def _strip_comment(s):
    out, quote, i = [], None, 0
    while i < len(s):
        c = s[i]
        if c in "\"'" and (i == 0 or s[i-1] != "\\"):
            quote = None if quote == c else (c if quote is None else quote)
        if quote is None and s.startswith("//", i):
            break
        out.append(c); i += 1
    return "".join(out).strip()


def _parse_value(tag, raw):
    raw = raw.strip().rstrip(";").strip()
    if tag in ("t", "s"):
        if len(raw) >= 2 and raw[0] == raw[-1] == '"':
            try: return json.loads(raw)
            except Exception: return raw[1:-1]
        return raw.strip('"')
    if tag == "b": return raw.lower() in ("true", "yes", "1")
    if tag in ("p2", "p3", "p4", "c", "ip2", "ip3", "ip4", "r2", "r3", "r4"):
        return [float(x.strip()) if any(ch in x for ch in ".eE") else int(x.strip())
                for x in raw.split(",") if x.strip()]
    if tag in ("i", "i64"):
        try: return int(raw)
        except Exception: return 0
    try:
        f = float(raw)
        return int(f) if f.is_integer() and tag != "r" else f
    except Exception:
        return raw.strip('"')


def parse_blk_text(text):
    """Parse extracted human-readable BLK into dicts; repeated blocks become lists."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    def many(start, end, top=False):
        out = {}
        i = start
        while i < end:
            raw = _strip_comment(lines[i]).strip()
            i += 1
            if not raw or raw.startswith(("//", "#")):
                continue
            if raw == "}": break
            m = re.match(r"^([A-Za-z0-9_.@\-]+)\s*\{$", raw)
            if m:
                name = m.group(1); depth = 1; j = i
                while j < end:
                    rr = _strip_comment(lines[j]).strip()
                    if rr.endswith("{"): depth += 1
                    elif rr == "}":
                        depth -= 1
                        if depth == 0: break
                    j += 1
                val = many(i, j)
                if name in out:
                    if not isinstance(out[name], list): out[name] = [out[name]]
                    out[name].append(val)
                else: out[name] = val
                i = j + 1; continue
            m = re.match(r"^([A-Za-z0-9_.@\-]+)\s*\{([^{}]*)\}$", raw)
            if m:
                inner = m.group(2).strip()
                val = many(0, 0) if not inner else {}
                if inner:
                    for part in inner.split(";"):
                        mm = re.match(r"\s*([A-Za-z0-9_.@\-]+)\s*(?::([A-Za-z0-9_, ]+))?\s*=\s*(.*)$", part)
                        if mm: val[mm.group(1)] = _parse_value((mm.group(2) or "r").strip(), mm.group(3))
                name = m.group(1)
                if name in out:
                    if not isinstance(out[name], list): out[name] = [out[name]]
                    out[name].append(val)
                else: out[name] = val
                continue
            m = re.match(r'^([A-Za-z0-9_.@\-]+)\s*(?::\s*([A-Za-z0-9_]+(?:\s*,\s*[A-Za-z0-9_]+)*))?\s*=\s*(.*)$', raw)
            if m:
                name, tag, value = m.group(1), (m.group(2) or "r").split(",")[0].strip(), m.group(3)
                val = _parse_value(tag, value)
                if name in out:
                    if not isinstance(out[name], list): out[name] = [out[name]]
                    out[name].append(val)
                else: out[name] = val
                continue
            # tolerate one-line include/unknown directives
        return out
    return many(0, len(lines))


def as_list(x): return x if isinstance(x, list) else ([] if x is None else [x])
def at(obj, path):
    cur = obj
    for k in path:
        if not isinstance(cur, dict) or k not in cur: raise KeyError(".".join(path))
        cur = cur[k]
    return cur
def _path_exists(obj, path):
    try: at(obj, path); return True
    except (KeyError, TypeError): return False
def put(obj, path, value):
    cur = obj
    for k in path[:-1]: cur = cur[k]
    if path[-1] not in cur: raise KeyError(".".join(path))
    old = cur[path[-1]]
    if isinstance(old, bool) or not isinstance(old, (int, float)): raise TypeError("not numeric: " + ".".join(path))
    cur[path[-1]] = float(value) if isinstance(old, float) else int(value)


def _cdk_root():
    if not STATE.get("cdk_dir"):
        if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
        return Path(STATE["game_dir"]) / "WarThunderCDK"
    return Path(STATE["cdk_dir"])


def _validate_cdk_dir(p):
    p=Path(p).expanduser().resolve()
    needed=(p/"develop/assets/gameres/aircrafts",p/"assetviewer.cmd")
    if not all(x.exists() for x in needed):
        raise ValueError("不是有效的 WarThunderCDK 工具目录：需包含 assetviewer.cmd 与 develop\\assets\\gameres\\aircrafts。请填写 WarThunderCDK 文件夹；若未安装 CDK，可在连接后暂时只读，但构建部署前需安装并填写路径。")
    return p


class GameCatalog:
    def connect(self, game_dir, data_dir=None, cdk_dir=None):
        root = Path(game_dir).expanduser().resolve()
        markers = [root / "aces.vromfs.bin", root / "content" / "base" / "res"]
        if not all(x.exists() for x in markers):
            raise ValueError("不是有效的战争雷霆根目录（缺 aces.vromfs.bin 或 content/base/res）")
        candidates = []
        if data_dir: candidates.append(Path(data_dir).expanduser())
        if os.environ.get("WT_EXTRACTED_GAMEDATA"): candidates.append(Path(os.environ["WT_EXTRACTED_GAMEDATA"]))
        # On-demand, external-to-project read-only cache produced by WT Asset Explorer.
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        candidates += sorted((local / "WT Asset Explorer").glob("gamedata_*"))
        found = None
        for c in candidates:
            for sub in (c, c / "aces.vromfs.bin_u" / "gamedata"):
                if (sub / "flightmodels").is_dir():
                    found = sub; break
            if found: break
        if not found:
            raise ValueError("未找到本机只读解包缓存。请先用 WT Asset Explorer 连接游戏（只需一次）；不会把游戏数据复制进编辑器。")
        self.game_root, self.gamedata, self.flightdir = root, found.resolve(), found.resolve() / "flightmodels"
        ids = sorted(p.stem for p in self.flightdir.iterdir() if p.is_file() and p.suffix.lower() in (".blk", ".blkx"))
        if not ids: raise ValueError("解包缓存中没有飞机配置")
        cdk_dir=str(cdk_dir).strip() if cdk_dir else ""
        cdk_candidate=Path(cdk_dir).expanduser().resolve() if cdk_dir else root/"WarThunderCDK"
        STATE.update(game_dir=str(root), gamedata=str(self.gamedata), aircraft=ids, cdk_dir=None)
        cdk_warning=None
        if cdk_candidate.exists():
            try: cdk=_validate_cdk_dir(cdk_candidate); STATE["cdk_dir"]=str(cdk)
            except ValueError as e: cdk_warning=str(e)
        elif cdk_dir:
            cdk_warning=f"指定的 WarThunderCDK 目录不存在：{cdk_candidate}。请填写包含 assetviewer.cmd 的 CDK 根目录后重新连接；游戏读取／编辑仍可用，但写入 CDK、导出 DM 到 CDK 和启动 AssetViewer 不可用。"
        else:
            cdk_warning=f"未在默认位置 {cdk_candidate} 找到 WarThunderCDK。若 CDK 安装在其它位置，请在连接卡片单独填写 CDK 根目录（含 assetviewer.cmd）后重新连接；只读读取／编辑仍可用，但部署到 CDK、写入 CDK 的 DM 和 AssetViewer 不可用。"
        return {"game_dir": str(root), "cdk_dir":STATE["cdk_dir"] or str(cdk_candidate), "cdk_available":cdk_warning is None,"cdk_warning":cdk_warning,"data_source": str(self.gamedata), "aircraft_count": len(ids), "aircraft": ids}

    def _need(self):
        if not STATE["gamedata"]: raise ValueError("尚未连接游戏根目录")
        return Path(STATE["gamedata"]) / "flightmodels"
    def _id(self, aid):
        if not ID_RE.fullmatch(aid or ""): raise ValueError("invalid aircraft id")
        if aid not in STATE["aircraft"]: raise ValueError("所选飞机不在当前目录")
        return aid
    def read_blk(self, rel):
        base = self._need()
        target = (base / rel).resolve()
        if base.resolve() not in target.parents: raise ValueError("bad resource path")
        for p in (target, target.with_suffix(".blk"), target.with_suffix(".blkx")):
            if p.is_file():
                text = p.read_text(encoding="utf-8-sig", errors="replace")
                try:
                    if p.suffix.lower() == ".blkx" and text.lstrip().startswith("{"): return json.loads(text)
                except Exception: pass
                return parse_blk_text(text)
        raise FileNotFoundError("resource missing: " + rel)
    def root(self, aid): return self.read_blk(self._id(aid) + ".blk")
    def fm(self, aid, root=None):
        root = root or self.root(aid); ref = root.get("fmFile", "")
        if not ref: raise ValueError("该飞机没有 fmFile 字段")
        return self.read_blk(str(ref).replace("\\", "/"))
    def raw_fm(self, aid, root=None):
        """Original BLK flight-model text (patched in place, never serialized as JSON)."""
        root = root or self.root(aid); ref = str(root.get("fmFile") or "").replace("\\", "/")
        if not ref: raise ValueError("该飞机没有 fmFile 字段")
        base = self._need().resolve(); target = (base / ref).resolve()
        if base not in target.parents: raise ValueError("bad FM path")
        for p in (target, target.with_suffix(".blk"), target.with_suffix(".blkx")):
            if p.is_file(): return p.read_text(encoding="utf-8-sig", errors="strict")
        raise FileNotFoundError("flight model source missing: " + ref)
    def schema(self, aid, root=None, fm=None):
        fm = fm if fm is not None else self.fm(aid, root)
        groups = []
        for gid, glabel, specs in FIELD_SPECS:
            ps = []
            for pid, label, path, unit, lo, hi, step, desc in specs:
                try: base = at(fm, path)
                except KeyError: continue
                if isinstance(base, bool) or not isinstance(base, (int, float)): continue
                ps.append({"id":pid,"label":label,"path":path,"unit":unit,"min":lo,"max":hi,"step":step,"description":desc,"baseline":base})
            if ps: groups.append({"id":gid,"label":glabel,"params":ps})
        return {"name": aid, "aircraft_id": aid, "groups": groups}
    def aircraft(self, aid):
        aid = self._id(aid); root = self.root(aid); fm = self.fm(aid, root)
        presets = []
        for p in as_list((root.get("weapon_presets") or {}).get("preset")):
            if isinstance(p, dict) and p.get("name") and p.get("blk"):
                row = {"name": p["name"], "blk": p["blk"]}
                try:
                    lo = self.loadout(aid, p["name"], root)
                    row.update({"rows": lo["rows"], "emitters": lo["emitters"], "rows_count": len(lo["rows"])})
                except Exception as e:
                    row.update({"rows": [], "emitters": [], "rows_count": 0, "read_warning": str(e)})
                presets.append(row)
        engine_count = len([k for k in fm if re.fullmatch(r"Engine\d+", k)])
        effects = [f"jet_flame{i}" for i in range(1, max(1, engine_count) + 1)] + [f"emtr_exhaust{i}" for i in range(1, max(1, engine_count) + 1)]
        ac = fm.get("AvailableControls") or {}
        control_labels = {
            "hasAileronControl":"副翼", "hasElevatorControl":"升降舵", "hasRudderControl":"方向舵",
            "hasFlapsControl":"襟翼", "hasAirbrake":"减速板", "hasGearControl":"起落架",
            "hasArrestorControl":"拦阻钩", "hasCockpitDoorControl":"座舱盖", "hasWheelBrakeControl":"轮刹",
            "hasManeuverabilityMode":"机动模式", "hasChutes":"减速伞", "hasAileronTrimControl":"副翼配平",
            "hasElevatorTrimControl":"升降舵配平", "hasRudderTrimControl":"方向舵配平", "bHasBoosterSwitcher":"助推器切换"
        }
        controls = [label for key,label in control_labels.items() if ac.get(key) is True]
        unsupported = [label for key,label in control_labels.items() if ac.get(key) is False]
        fbw = fm.get("FlyByWire") or {}; ap = fm.get("Autopilot") or {}
        sweep_mode = ac.get("HasSweepControlMode") or {}
        root_path = self._need() / (aid + ".blk"); root_text = ""
        if root_path.is_file(): root_text = root_path.read_text(encoding="utf-8-sig", errors="replace")
        all_em = sorted(set(e for p in presets for e in p.get("emitters", [])))
        controller_profile = {"available":controls, "unavailable":unsupported,
             "trim_steps":{"aileron":ac.get("dvAileronTrim"),"elevator":ac.get("dvElevatorTrim"),"rudder":ac.get("dvRudderTrim")},
             "fly_by_wire_modes":list(fbw.keys()), "autopilot_channels":list(ap.keys()),
             "instructor_configured":bool(fm.get("Instructor")), "variable_sweep":sweep_mode,
             "afterburner_boost":at(fm,["EngineType0","Main","AfterburnerBoost"]) if _path_exists(fm,["EngineType0","Main","AfterburnerBoost"]) else None}
        fm_summary={"keys":len(fm), "fmFile":root.get("fmFile"), "engine_count":engine_count,
                    "fly_by_wire":bool(fbw), "autopilot":bool(ap),
                    "gear_configured":bool(fm.get("Gear")), "aerodynamics_configured":bool(fm.get("Aerodynamics"))}
        return {"id": aid, "model": root.get("model"), "fmFile": root.get("fmFile"),
                "presets": presets, "schema": self.schema(aid, root, fm),
                "engine_count": engine_count, "effect_candidates": effects,
                "controllers":controller_profile, "flight_model_summary":fm_summary,
                "root_config_text":root_text, "root_config_bytes":len(root_text.encode("utf-8")),
                "root_summary": {"keys":len(root), "DamageParts": len(root.get("DamageParts") or {}), "WeaponSlots": len((root.get("WeaponSlots") or {}).get("WeaponSlot") or [])},
                "all_emitters":all_em, "profile_note":"根配置、飞模、控制器能力和全部挂载预设已在本响应一次读取。"}
    def loadout(self, aid, preset_name, root=None):
        root = root if root is not None else self.root(aid)
        found = next((p for p in as_list((root.get("weapon_presets") or {}).get("preset")) if p.get("name") == preset_name), None)
        if not found: raise ValueError("未知挂载预设")
        stem = Path(str(found["blk"]).replace("\\", "/")).stem
        wp = self.read_blk("weaponpresets/" + stem + ".blk")
        slotmap = {}
        for slot in as_list((root.get("WeaponSlots") or {}).get("WeaponSlot")):
            for p in as_list(slot.get("WeaponPreset")):
                if p.get("name"): slotmap[p["name"]] = (slot.get("index"), p)
        rows = []
        for w in as_list(wp.get("Weapon")):
            if not isinstance(w, dict): continue
            pname = w.get("preset"); ent = slotmap.get(pname)
            if not ent: continue
            idx, pdef = ent
            for ww in as_list(pdef.get("Weapon")):
                if not isinstance(ww, dict): continue
                rows.append({"slot": w.get("slot", idx), "preset": pname, "trigger": ww.get("trigger"),
                             "emitter": ww.get("emitter"), "weapon": Path(str(ww.get("blk", ""))).name})
        emitters = sorted(set(r["emitter"] for r in rows if r.get("emitter")))
        return {"aircraft": aid, "preset": preset_name, "preset_blk": str(found["blk"]), "rows": rows, "emitters": emitters}
    def all_emitters(self, aid, root=None):
        names = set()
        root = root if root is not None else self.root(aid)
        for s in as_list((root.get("WeaponSlots") or {}).get("WeaponSlot")):
            for p in as_list(s.get("WeaponPreset")):
                for w in as_list(p.get("Weapon")):
                    if isinstance(w, dict) and w.get("emitter"): names.add(w["emitter"])
        return sorted(names)


CATALOG = GameCatalog()


def find_reference_models(aid):
    """List GLBs the user already exported outside this project; never copies them."""
    if not STATE["gamedata"]: raise ValueError("尚未连接游戏根目录")
    CATALOG._id(aid)
    roots = []
    if os.environ.get("WT_REFERENCE_DIR"): roots += [Path(p) for p in os.environ["WT_REFERENCE_DIR"].split(os.pathsep) if p]
    roots.append(Path.home() / "Documents" / "WT Exports")
    key = aid.lower()
    found = []
    for r in roots:
        if not r.is_dir(): continue
        try:
            for p in r.rglob("*.glb"):
                if p.is_file() and (key in p.stem.lower() or key in p.parent.name.lower()):
                    found.append(p)
        except OSError: pass
    STATE["references"] = [str(p) for p in found[:20]]
    return [{"token": i, "path": str(p), "name": p.name, "size": p.stat().st_size} for i, p in enumerate(found[:20])]


def validate_layout(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("emitters"), dict): raise ValueError("layout must have emitters object")
    emitters = payload["emitters"]
    if len(emitters) > 500: raise ValueError("too many emitters")
    out = {}
    for name, pos in emitters.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name): raise ValueError(f"invalid emitter name: {name!r}")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3: raise ValueError(f"{name}: position must be [x,y,z]")
        vals = []
        for v in pos:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or abs(float(v)) > 1000:
                raise ValueError(f"{name}: coordinate must be finite within +/-1000")
            vals.append(round(float(v), 4))
        out[name] = vals
    return {"emitters": out}


def validate_flight(overrides, schema):
    if not isinstance(overrides, dict): raise ValueError("flight overrides must be object")
    byid = {p["id"]: p for g in schema["groups"] for p in g["params"]}
    clean, changes = {}, []
    for k, v in overrides.items():
        if k in RETIRED_FLIGHT_PARAMS:
            raise ValueError("该参数已因安全风险从编辑器移除，不能应用：" + RETIRED_FLIGHT_PARAMS[k])
        if k not in byid: raise ValueError("unknown/inapplicable flight parameter: " + str(k))
        p = byid[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)): raise ValueError(k + ": finite number required")
        v = float(v)
        if v < p["min"] or v > p["max"]: raise ValueError(f"{k}: outside [{p['min']}, {p['max']}]")
        if abs(v - float(p["baseline"])) > 1e-9:
            clean[k] = v; changes.append({"id": k, "label": p["label"], "path": p["path"], "old": p["baseline"], "new": v, "unit": p["unit"]})
    return clean, changes


def patch_fm_text(text, changes):
    """Patch only changed scalar leaves in original BLK text, preserving all other bytes."""
    out = text
    for c in changes:
        path = c["path"]
        start, end = 0, len(out)
        for seg in path[:-1]:
            span = _block_span(out, seg, start)
            if span is None: raise ValueError("FM block not found: " + ".".join(path))
            if span[1] > end: raise ValueError("FM block outside parent: " + ".".join(path))
            start, end = span
        leaf = path[-1]
        m = re.search(r'(?m)^([ \t]*' + re.escape(leaf) + r'\s*:[A-Za-z0-9]+\s*=\s*)([^\r\n]+)', out[start:end])
        if not m: raise ValueError("FM scalar not found: " + ".".join(path))
        old = c["old"]; new = c["new"]
        if isinstance(old, bool) or not isinstance(old, (int, float)):
            raise ValueError("FM field is not numeric: " + ".".join(path))
        # Keep scalar kind from the original value (integer vs floating point).
        rendered = str(int(new)) if isinstance(old, int) and not isinstance(old, bool) else repr(float(new))
        a, b = start + m.start(2), start + m.end(2)
        out = out[:a] + rendered + out[b:]
    return out


RETIRED_FLIGHT_PATHS = {
    "afterburner_boost": ["EngineType0", "Main", "AfterburnerBoost"],
    "throttle_boost": ["EngineType0", "Main", "ThrottleBoost"],
    "rpm_afterburner": ["EngineType0", "Main", "RPMAfterburner"],
}

def audit_flight_model(text, baseline_text=None):
    """Static safety audit for a tuned FM, independent of UI state.

    Returns human-readable issues. The retired afterburner controls are rejected
    if changed from stock. Other exposed scalar upper bounds are conservative
    envelopes from the 1241 jet/piston FMs installed in the tested game build,
    not claims of a universal official hard limit.
    """
    issues = []
    try: obj = parse_blk_text(text)
    except Exception as e: return ["调校FM无法解析：" + str(e)]
    base = None
    if baseline_text:
        try: base = parse_blk_text(baseline_text)
        except Exception: base = None
    for pid, path in RETIRED_FLIGHT_PATHS.items():
        try: val = float(at(obj, path))
        except Exception: continue
        stock = None
        if base is not None:
            try: stock = float(at(base, path))
            except Exception: stock = None
        if stock is None or not math.isclose(val, stock, rel_tol=1e-9, abs_tol=1e-9):
            issues.append(f"已停用的加力参数 {pid}/{path[-1]} = {val:g}（原版基线 {('%g' % stock) if stock is not None else '未知'}）")
    specs = {"dry_thrust":("Thrust",25000),"max_thrust0":("ThrustMax0",15000),"wep_fuel":("FuelConsumptionOnWEP",15),
             "vne":("VneControl",2500),"max_speed_ground":("MaxSpeedNearGround",3000),"max_speed_altitude":("MaxSpeedAtAltitude",1500)}
    for pid,(leaf,hi) in specs.items():
        # Use the schema path; read leaf within the expected parent.
        p = next((p for g in FIELD_SPECS for item in g[2] if item[0]==pid for p in [item]),None)
        if not p: continue
        try: val = float(at(obj,p[2]))
        except Exception: continue
        if val > hi + 1e-9: issues.append(f"{pid}/{leaf} = {val:g} 超出当前安全上限 {hi:g}")
    # Su-35-class redline guard for any aircraft that defines RPMMaxAllowed.
    try:
        rpm_ab = float(at(obj, ["EngineType0","Main","RPMAfterburner"]))
        rpm_allowed = float(at(obj, ["EngineType0","Main","RPMMaxAllowed"]))
        if rpm_ab > rpm_allowed + 1e-9:
            issues.append(f"RPMAfterburner = {rpm_ab:g} 超过该机自身 RPMMaxAllowed = {rpm_allowed:g}")
    except Exception:
        pass
    # de-duplicate identical reasons from retired-policy plus redline checks
    return list(dict.fromkeys(issues))


def safe_export_dir(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name or ""): raise ValueError("bad export id")
    p = (EXPORT_ROOT / name).resolve()
    if p.parent != EXPORT_ROOT: raise ValueError("bad export path")
    return p


def do_export(body):
    layout = validate_layout(body.get("layout"))
    aid = body.get("aircraft_id") or None
    schema = {"groups": []}; fm_source = None
    if aid:
        CATALOG._id(aid); root = CATALOG.root(aid); fm_source = CATALOG.fm(aid, root); schema = CATALOG.schema(aid, root, fm_source)
    overrides, changes = validate_flight(body.get("flight_overrides") or {}, schema)
    if changes and not aid: raise ValueError("flight overrides require selected aircraft")
    base = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + re.sub(r"[^A-Za-z0-9_.-]+", "_", str(body.get("name") or "layout"))[:50]
    eid, n = base, 1
    while (EXPORT_ROOT / eid).exists(): n += 1; eid = f"{base}_{n}"
    safe_export_dir(eid); od = EXPORT_ROOT / eid; od.mkdir(parents=True)
    (od / "emitter_layout.json").write_text(json.dumps({"_comment":"Editor coords in metres: +X forward, +Y left, +Z up. Import into your own Blender/Dagor adapter.", "emitters":layout["emitters"]}, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    (od / "flight_overrides.json").write_text(json.dumps({"aircraft":aid,"overrides":overrides,"changes":changes,"note":"Experimental candidate values in game-internal units; not auto-installed."}, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
    (od / "flight_overrides.txt").write_text("\n".join(f"{c['id']}: {'.'.join(c['path'])}: {c['old']} -> {c['new']} {c['unit']}" for c in changes)+("\n" if changes else "(no flight overrides)\n"),encoding="utf-8")
    files = ["emitter_layout.json","flight_overrides.json","flight_overrides.txt"]
    if changes:
        # Native BLK text must stay native text. The earlier JSON dump here was
        # only a backup candidate and was never read by the game.
        fm_text = patch_fm_text(CATALOG.raw_fm(aid), changes)
        pkg = od / "candidate_game_overlay/content/pkg_local/gameData/flightModels"
        (pkg / "fm").mkdir(parents=True)
        (pkg / "fm" / f"{aid}_tuned.blk").write_text(fm_text,encoding="utf-8",newline="\n")
        (pkg / f"{aid}_tuned.blk").write_text(f'// EXPERIMENTAL CANDIDATE generated on export from in-memory game resource; verify before use.\ninclude "{aid}.blk"\n"@override:fmFile":t = "fm/{aid}_tuned.blk"\n',encoding="utf-8")
        files += [f"candidate_game_overlay/content/pkg_local/gameData/flightModels/{aid}_tuned.blk", f"candidate_game_overlay/content/pkg_local/gameData/flightModels/fm/{aid}_tuned.blk"]
    (od/"README.txt").write_text("WT Aircraft Editor export. Game assets were read only on demand and are not bundled in the editor. Layout JSON is coordinate data for your own model/DAG adapter. Flight candidate is experimental, not automatically installed or tested.\n",encoding="utf-8")
    files.append("README.txt"); zpath = od/"wt_aircraft_editor_export.zip"
    with zipfile.ZipFile(zpath,"w",zipfile.ZIP_DEFLATED) as z:
        for f in files: z.write(od/f,f)
    return {"ok":True,"export_id":eid,"aircraft_id":aid,"changes":changes,"emitter_count":len(layout["emitters"]),"files":files+["wt_aircraft_editor_export.zip"],"download":f"/exports/{eid}/wt_aircraft_editor_export.zip","links":[{"name":f,"url":f"/exports/{eid}/{f}"} for f in files]}


# ───── Local build/deploy bridge (only operates on explicit user requests) ─────
def _build_root(): return EXPORT_ROOT / "builds"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""): h.update(chunk)
    return h.hexdigest()


def _stat_info(path):
    p = Path(path)
    if not p.is_file(): return None
    s = p.stat()
    return {"path": str(p), "size": s.st_size, "mtime_ns": s.st_mtime_ns, "sha256": _sha256(p)}


def find_blender(user_path=None):
    """Use an explicit path, or auto-detect PATH/env/standard Blender installs only.

    No developer-specific workspace path is compiled into the editor.
    """
    if user_path:
        p = Path(str(user_path).strip().strip('"')).expanduser()
        if p.is_file(): return str(p.resolve())
        raise ValueError("Blender 路径不存在：" + str(p) + "。请选择 blender.exe 的完整路径，而不是 .blend 文件。")
    cands = [os.environ.get("WT_EDITOR_BLENDER"), shutil.which("blender")]
    for root in [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")]:
        if root and Path(root, "Blender Foundation").is_dir():
            cands += sorted((str(p) for p in Path(root, "Blender Foundation").glob("Blender */blender.exe")), reverse=True)
    for c in cands:
        if c and Path(c).is_file(): return str(Path(c).resolve())
    raise ValueError("未能自动找到 Blender。请在工具路径栏填写 blender.exe 完整路径（不是 .blend 文件）；推荐使用已实测的 Blender 4.2。")


def _scripts_root_from_path(p):
    """Accept scripts root, addons root, or the dag4blend folder itself."""
    p = Path(str(p).strip().strip('"')).expanduser()
    for root in (p, p.parent, p.parent.parent):
        if (root / "addons" / "dag4blend" / "__init__.py").is_file():
            return str(root.resolve())
    return None


def find_addon_scripts(user_path=None):
    """Explicit path first; otherwise env and normal Blender user-script locations."""
    if user_path:
        root = _scripts_root_from_path(user_path)
        if root: return root
        raise ValueError("Dag4Blend 目录无效：需指向含 addons\\dag4blend\\__init__.py 的 scripts 目录（或其上级／该 addon 文件夹）。不是 dag4blend.zip 压缩包。")
    cands = [os.environ.get("WT_EDITOR_BLENDER_SCRIPTS")]
    for base in [os.environ.get("APPDATA"), str(Path.home() / ".config")]:
        if base and Path(base, "Blender Foundation", "Blender").is_dir():
            cands += [str(p) for p in Path(base, "Blender Foundation", "Blender").glob("*/scripts")]
        if base and Path(base, "blender").is_dir():
            cands += [str(p) for p in Path(base, "blender").glob("*/scripts")]
    for c in cands:
        if c:
            root = _scripts_root_from_path(c)
            if root: return root
    # A remembered or environment-supplied path can become stale after the
    # workspace is moved. Search sibling workspace directories for an installed
    # addon without copying it or embedding machine-specific paths.
    try:
        seen = set()
        for hit in (PROJECT.parent).rglob("dag4blend/__init__.py"):
            if hit.parent.parent.name != "addons": continue
            scripts = hit.parents[2]
            if scripts in seen: continue
            seen.add(scripts)
            root = _scripts_root_from_path(str(scripts))
            if root: return root
    except OSError:
        pass
    raise ValueError("未能自动找到已安装的 Dag4Blend 脚本目录。请在工具路径栏填写含 addons\\dag4blend\\__init__.py 的 scripts 目录；本编辑器不分发该插件。")


def detect_tools(blender_hint=None, scripts_hint=None):
    out = {"blender": "", "blender_scripts": "", "notes": []}
    if blender_hint:
        try: out["blender_hint_valid"] = bool(find_blender(blender_hint))
        except ValueError: out["blender_hint_valid"] = False
    if scripts_hint:
        try: out["scripts_hint_valid"] = bool(find_addon_scripts(scripts_hint))
        except ValueError: out["scripts_hint_valid"] = False
    try: out["blender"] = find_blender()
    except ValueError as e: out["notes"].append(str(e))
    try: out["blender_scripts"] = find_addon_scripts()
    except ValueError as e: out["notes"].append(str(e))
    return out


def store_build_upload(name, kind, raw):
    safe = Path(name or "model").name
    if not re.fullmatch(r"[A-Za-z0-9_. \-]{1,120}", safe): raise ValueError("bad source file name")
    if kind not in ("glb", "blend"): raise ValueError("source kind must be glb or blend")
    ext = Path(safe).suffix.lower()
    if (kind == "glb" and ext != ".glb") or (kind == "blend" and ext != ".blend"): raise ValueError("file extension does not match source kind")
    if len(raw) < 12 or len(raw) > 400 * 1024 * 1024: raise ValueError("source empty or too large")
    token = uuid.uuid4().hex; d = _build_root() / "_sources" / token; d.mkdir(parents=True, exist_ok=True)
    p = d / safe; p.write_bytes(raw); STATE.setdefault("uploads", {})[token] = {"path": str(p), "kind": kind, "name": safe}
    return {"token": token, "name": safe, "kind": kind, "bytes": len(raw)}


def _check_transform(t):
    t = t or {}; scale = t.get("scale", 1); rot = t.get("rot", [0, 0, 0]); off = t.get("offset", [0, 0, 0])
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in [scale] + list(rot) + list(off)) or len(rot) != 3 or len(off) != 3 or scale <= 0 or scale > 10000:
        raise ValueError("bad model transform")
    return {"scale": float(scale), "rot": [float(x) for x in rot], "offset": [float(x) for x in off]}


def extract_glb_basecolor_textures(glb_path, outdir):
    """Convert embedded glTF 2.0 baseColor images (and data URIs) to TGA inputs.

    Returns Blender material assignments. Advanced glTF extensions/normal maps
    are outside Dagor's simple shader path and reported as warnings.
    """
    raw = Path(glb_path).read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF": raise ValueError("not a binary GLB")
    ver, total = struct.unpack_from("<II", raw, 4)
    if ver != 2: raise ValueError("only glTF 2.0 GLB supported")
    n, typ = struct.unpack_from("<I4s", raw, 12)
    if typ != b"JSON": raise ValueError("GLB missing JSON chunk")
    g = json.loads(raw[20:20+n].rstrip(b" \x00").decode("utf-8"))
    p = 20 + n; blob = b""
    if p + 8 <= len(raw):
        bn, bt = struct.unpack_from("<I4s", raw, p)
        if bt == b"BIN\x00": blob = raw[p+8:p+8+bn]
    images, textures, materials = g.get("images") or [], g.get("textures") or [], g.get("materials") or []
    try:
        from PIL import Image
    except Exception as e:
        raise ValueError("自动转换 GLB 贴图需要 Pillow（pip install Pillow）；或先准备带 Dagor 材质的 .blend。") from e
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True)
    files = []; material_rows = []; by_image = {}; warnings = []; used = set()
    for mi, m in enumerate(materials):
        name = m.get("name") or f"Material_{mi}"
        pbr = m.get("pbrMetallicRoughness") or {}
        factor = pbr.get("baseColorFactor") or [1,1,1,1]
        alpha = m.get("alphaMode", "OPAQUE"); double_sided = bool(m.get("doubleSided", False))
        texture = ""; bt = pbr.get("baseColorTexture")
        if isinstance(bt, dict):
            try:
                src = (textures[bt["index"]].get("source"))
                if src is None:
                    ext = (textures[bt["index"]].get("extensions") or {}).get("KHR_texture_basisu") or {}
                    src = ext.get("source")
                if src is None: raise ValueError("texture source unavailable (possibly compressed extension)")
                if src not in by_image:
                    im = images[src]; data = None
                    if "bufferView" in im:
                        bv = g["bufferViews"][im["bufferView"]]
                        data = blob[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]]
                    elif str(im.get("uri", "")).startswith("data:"):
                        data = base64.b64decode(str(im["uri"]).split(",", 1)[1])
                    if data is None: raise ValueError("external image URI is not embedded in GLB")
                    img = Image.open(io.BytesIO(data)).convert("RGBA")
                    base = re.sub(r"[^A-Za-z0-9_]+", "_", Path(str(im.get("name") or f"texture_{src}")).stem).strip("_")[:48] or f"texture_{src}"
                    tganame = "wt_" + base + "_c.tga"
                    if tganame in used: tganame = f"wt_{base}_{src}_c.tga"
                    while tganame in used: tganame = "wt_" + base + "_" + uuid.uuid4().hex[:5] + "_c.tga"
                    used.add(tganame); dst = outdir / tganame; img.save(dst, format="TGA")
                    info = {"name": tganame, "size": dst.stat().st_size, "sha256": _sha256(dst), "generated": True, "source_image": src}
                    by_image[src] = tganame; files.append(info)
                texture = by_image[src]
            except Exception as e:
                warnings.append(f"material {name}: 读不到内嵌 baseColor 贴图，已退化为基色（{e}）")
        if m.get("normalTexture") or m.get("occlusionTexture") or (m.get("pbrMetallicRoughness") or {}).get("metallicRoughnessTexture"):
            warnings.append(f"material {name}: 普通法线／金属度／AO 贴图未映射到 dynamic_simple 简化材质")
        if m.get("extensions"): warnings.append(f"material {name}: 含 glTF 扩展，未完整转换：{', '.join(m['extensions'])}")
        rgb = [float(x) for x in list(factor)[:3]] + [1.0] * (3 - len(list(factor)[:3]))
        material_rows.append({"name": name, "texture": texture, "alpha_mode": alpha, "double_sided": double_sided,
                              "diffuse": rgb[:3], "alpha": float(list(factor)[3]) if len(factor) > 3 else 1.0})
    # Keep the file list pure texture records; assignments are separate.
    if not materials: warnings.append("GLB 没有定义材质：将使用基础灰色回退材质，没有 TGA 引用。")
    return {"files": files, "materials": material_rows, "warnings": warnings}


def run_build(body):
    layout = validate_layout(body.get("layout"))["emitters"]
    model_id = body.get("model_id", "")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", model_id): raise ValueError("模型 ID 需小写字母开头，仅含 a-z、0-9、_")
    token = body.get("source_token", "")
    up = STATE.get("uploads", {}).get(token)
    if not up: raise ValueError("请先选择要构建的 .blend/.glb 源文件（上传令牌缺失或服务器已重启）")
    blender = find_blender(body.get("blender_path") or None)
    scripts = find_addon_scripts(body.get("blender_scripts") or None)
    bid = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    bdir = _build_root() / bid; bdir.mkdir(parents=True)
    staging = bdir / "staging.blend"; dag = bdir / f"{model_id}.lod00.dag"
    glb_materials = []; glb_texture_warnings = []
    if up["kind"] == "glb":
        extracted = extract_glb_basecolor_textures(up["path"], bdir / "textures")
        glb_materials = extracted["materials"]; glb_texture_warnings = extracted["warnings"]
    job = {"source_kind": up["kind"], "source_file": up["path"], "layout": {"emitters": layout},
           "transform": _check_transform(body.get("transform")) if up["kind"] == "glb" else None,
           "staging_blend": str(staging), "out_dag": str(dag), "model_id": model_id, "blender_scripts": scripts,
           "glb_materials": glb_materials}
    jp = bdir / "job.json"; jp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    env = os.environ.copy(); env["BLENDER_USER_SCRIPTS"] = scripts; env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.time()
    try:
        cp = subprocess.run([blender, "--background", "--python", str(PROJECT / "blender" / "build_dag.py"), "--", str(jp)],
                            cwd=str(PROJECT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    except subprocess.TimeoutExpired as e:
        (bdir / "blender.log").write_bytes(e.stdout or b""); raise ValueError("Blender 构建超时（300秒），见 exports/builds/" + bid + "/blender.log")
    out = cp.stdout.decode("utf-8", "replace"); (bdir / "blender.log").write_text(out, encoding="utf-8")
    parsed = None
    for ln in reversed(out.splitlines()):
        if ln.startswith("WT_BUILD_RESULT "):
            try: parsed = json.loads(ln[len("WT_BUILD_RESULT "):])
            except Exception: pass
            break
    if cp.returncode != 0 or not parsed or not parsed.get("ok") or not dag.is_file():
        tail = "\n".join(out.splitlines()[-18:])[-3500:]
        raise ValueError("Blender 构建失败。日志尾部：\n" + tail)
    # Collect external textures referenced by the prepared .blend materials from the
    # folder explicitly supplied by the user. Missing ones are reported, not invented.
    texture_copies = []; missing = []
    if up["kind"] == "glb":
        # These TGA files were genuinely converted from the GLB's embedded PNG/JPEG
        # images in this build directory, before Blender imported the model.
        texture_copies = extracted["files"]
        required = [x["name"] for x in texture_copies]
    else:
        required = [str(x) for x in (parsed.get("required_textures") or [])]
    tex_dir = str(body.get("texture_source_dir") or "").strip()
    if required and up["kind"] == "blend":
        if not tex_dir:
            missing = required[:]
        else:
            sroot = Path(tex_dir).expanduser()
            if not sroot.is_dir(): raise ValueError("贴图来源目录不存在：请填包含 .blend 所引用 .tga 的本地文件夹（不是 .blend 文件）。")
            (bdir / "textures").mkdir(exist_ok=True)
            for name in required:
                if Path(name).name != name: raise ValueError("unsafe texture reference")
                found = sroot / name
                if not found.is_file():
                    hits = [p for p in sroot.rglob(name) if p.is_file()]
                    found = hits[0] if hits else None
                if found is None:
                    missing.append(name); continue
                dst = bdir / "textures" / name; shutil.copy2(found, dst)
                texture_copies.append({"name": name, "source": str(found.resolve()), "size": dst.stat().st_size, "sha256": _sha256(dst)})
    manifest = {"build_id": bid, "model_id": model_id, "source_kind": up["kind"], "source_name": up["name"],
                "dag_name": dag.name, "dag_size": dag.stat().st_size, "dag_sha256": _sha256(dag), "staging_blend": str(staging),
                "marker_count": parsed.get("marker_count"), "export_objects": parsed.get("export_objects"),
                "blender": parsed.get("blender"), "seconds": round(time.time() - t0, 2),
                "required_textures": required, "textures_copied": texture_copies, "textures_missing": missing,
                "glb_texture_warnings": glb_texture_warnings}
    (bdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tail = "\n".join([ln for ln in out.splitlines() if ln.startswith("[WT_BUILD]")][-8:])
    note = "已生成候选 DAG 于 exports/builds；尚未部署到 CDK。"
    if up["kind"] == "glb":
        note += f" GLB 内嵌 baseColor 图片已转成 {len(texture_copies)} 个 TGA 并配置为 Dagor dynamic_simple 材质；高级 PBR 通道未映射，见警告。"
        if glb_texture_warnings: note += " 警告：" + "；".join(glb_texture_warnings[:4])
    elif required:
        note += f" .blend 引用的贴图：已从你填写的来源目录复制 {len(texture_copies)} 个，缺少 {len(missing)} 个。"
    else:
        note += " .blend 没声明外部贴图；或模型没有定义材质。"
    return {"ok": True, **manifest, "log_tail": tail, "note": note}


def _valid_id_part(s): return bool(re.fullmatch(r"[A-Za-z0-9_.-]+", s or "")) and s not in (".", "..")
def _load_build(build_id):
    if not _valid_id_part(build_id): raise ValueError("bad build id")
    bdir = (_build_root() / build_id).resolve()
    if bdir.parent != _build_root().resolve() or not (bdir / "manifest.json").is_file(): raise FileNotFoundError("build not found")
    return bdir, json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))


def deploy_build(body):
    if not STATE["game_dir"]: raise ValueError("尚未连接游戏根目录")
    bdir, m = _load_build(body.get("build_id", "")); model_id = m["model_id"]
    root = Path(STATE["game_dir"]); cdk = _cdk_root()
    target = (cdk / "develop" / "assets" / "gameres" / "aircrafts" / model_id).resolve()
    expected = (cdk / "develop" / "assets" / "gameres" / "aircrafts").resolve()
    if expected not in target.parents: raise ValueError("unsafe target")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", model_id): raise ValueError("bad model id")
    allow_create = bool(body.get("allow_create_asset_dir"))
    created_target = False
    if not target.is_dir():
        if not allow_create:
            raise ValueError(f"CDK 工作树没有 {model_id} 资产目录：{target}。可勾选「目标目录不存在时自动创建」后重试；新目录只有 DAG 不保证完整。")
        if not expected.is_dir(): raise ValueError("CDK develop\\assets\\gameres\\aircrafts 不存在；请确认已安装 CDK 并连接正确根目录。")
        if model_id in STATE.get("aircraft", []): raise ValueError("该 ID 是库存飞机；拒绝自动新建/覆盖官方 ID，请选择唯一自定义 ID。")
        target.mkdir(parents=False, exist_ok=False); created_target = True
    src = bdir / m["dag_name"]
    if not src.is_file() or _sha256(src) != m["dag_sha256"]: raise ValueError("candidate DAG missing or changed since build; rebuild it")
    deploy_id = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + model_id
    dd = EXPORT_ROOT / "_deploy" / deploy_id; backup = dd / "cdk_dag_backup"; backup.mkdir(parents=True)
    before_dags = {}
    for p in sorted(target.glob("*.dag")):
        if p.is_file():
            shutil.copy2(p, backup / p.name); before_dags[p.name] = _stat_info(p)
    lods = sorted(target.glob(model_id + ".lod[0-9][0-9].dag"))
    created_lods = False
    if not lods:
        lods = [target / f"{model_id}.lod{i:02d}.dag" for i in range(4)]; created_lods = True
    runtime_grp = root / "content" / "pkg_local" / "res" / "pkg_local_" / (model_id + ".grp")
    runtime_dxp = runtime_grp.with_name(model_id + ".dxp.bin")
    backup_game = dd / "game_runtime_backup"; backup_game.mkdir()
    for p in (runtime_grp, runtime_dxp):
        if p.is_file(): shutil.copy2(p, backup_game / p.name)
    runtime_before = _stat_info(runtime_grp)
    overwritten = []
    for p in lods:
        shutil.copy2(src, p); overwritten.append({"path": str(p), "size": p.stat().st_size, "sha256": _sha256(p)})
    # Copy only textures that were explicitly collected during this build. Existing
    # identical files are left alone; changed files are backed up before replacement.
    textures_copied = []; texture_backup_dir = None
    for t in m.get("textures_copied", []):
        ts = bdir / "textures" / t["name"]
        if not ts.is_file() or _sha256(ts) != t["sha256"]: raise ValueError("built texture copy missing/changed: " + t["name"])
        dst = target / t["name"]
        if dst.is_file() and _sha256(dst) == t["sha256"]: continue
        if dst.is_file():
            if texture_backup_dir is None:
                texture_backup_dir = dd / "cdk_texture_backup"; texture_backup_dir.mkdir()
            shutil.copy2(dst, texture_backup_dir / t["name"])
        shutil.copy2(ts, dst); textures_copied.append({"name": t["name"], "size": dst.stat().st_size, "sha256": _sha256(dst)})
    warnings = []
    if created_target: warnings.append("已自动新建模型目录。")
    if not (target / f"{model_id}_dm.dag").is_file(): warnings.append("缺少 _dm.dag：视觉 DAG 可预览/导出，但伤害/碰撞模型未建立，任务完整性不保证。")
    if m.get("textures_missing"): warnings.append("构建时仍缺少贴图：" + ", ".join(m["textures_missing"]) + "；请在贴图来源目录补齐后重建。")
    if not m.get("required_textures"): warnings.append("该构建没有收集到贴图引用：若模型需要贴图，请使用准备好的 .blend 并填写贴图来源目录重建。")
    manifest = {"deploy_id": deploy_id, "build_id": m["build_id"], "model_id": model_id, "target_dir": str(target),
                "overwritten": overwritten, "created_lods": created_lods, "backup_dir": str(backup),
                "game_runtime_backup": str(backup_game), "runtime_grp": str(runtime_grp), "runtime_before": runtime_before,
                "created_target": created_target, "textures_copied": textures_copied, "texture_backup_dir": str(texture_backup_dir) if texture_backup_dir else None,
                "textures_missing": m.get("textures_missing", []), "warnings": warnings,
                "cdk_root": str(cdk), "assetviewer_cmd": str(cdk / "assetviewer.cmd"), "when": time.time()}
    (dd / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE.setdefault("deploys", {})[deploy_id] = manifest
    return {"ok": True, **manifest, "next": "DAG 已复制并备份。最后一步 AssetViewer GUI 的 Export 仍需你触发；完成后点「检查 GameRes 是否更新」。"}


def _load_deploy(did):
    if not _valid_id_part(did): raise ValueError("bad deploy id")
    m = STATE.get("deploys", {}).get(did)
    if not m:
        p = EXPORT_ROOT / "_deploy" / did / "manifest.json"
        if not p.is_file(): raise FileNotFoundError("deploy record not found")
        m = json.loads(p.read_text(encoding="utf-8"))
    return m


def deploy_status(did):
    m = _load_deploy(did); now = _stat_info(m["runtime_grp"]); before = m.get("runtime_before")
    changed = bool(now and (not before or now["mtime_ns"] != before["mtime_ns"] or now["sha256"] != before["sha256"]))
    gp=Path(m["runtime_grp"]); dxp=Path(m.get("runtime_dxp") or gp.with_name(gp.stem+".dxp.bin")); dxp_now=_stat_info(dxp)
    msg=("GameRes 运行时 .grp 已更新；可重启游戏进离线任务测试。" if changed else "运行时 .grp 尚未变化：还需要在 AssetViewer 中手动 Export（或先退出/重载资源后再导出）。")
    warning=None
    if dxp_now is None:
        warning=f"未找到 {dxp.name}：模型运行时贴图包可能尚未导出。若模型带贴图，AssetViewer 的模型 .grp 导出不等于贴图导出；请在 AssetViewer 执行纹理／GameRes 打包，或确认是否误依赖了其它同源模型的 .dxp.bin。"
        msg += " 注意：" + warning
    else:
        msg += f" 贴图包已存在：{dxp.name}（{dxp_now['size']} 字节）。"
    return {"ok": True, "deploy_id": did, "runtime_grp": m["runtime_grp"], "runtime_dxp": str(dxp), "runtime_before": before, "runtime_now": now,
            "runtime_dxp_now": dxp_now, "texture_package_present": dxp_now is not None, "warning": warning,
            "updated": changed, "message": msg}


def launch_assetviewer():
    if not STATE["game_dir"]: raise ValueError("尚未连接游戏根目录")
    cdk = _cdk_root(); cmd = cdk / "assetviewer.cmd"
    if not cmd.is_file(): raise FileNotFoundError("assetviewer.cmd not found")
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    p = subprocess.Popen(["cmd.exe", "/c", str(cmd)], cwd=str(cdk), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    return {"ok": True, "launched": True, "pid": p.pid, "note": "AssetViewer GUI 已尝试启动；仍需在其中选择模型并点击 Export。"}


# ───── Reuse an existing custom model's basic collision DAG (explicit same-source acknowledgment) ─────
def dm_templates():
    if not STATE.get("game_dir"): return []
    d=_cdk_root()/"develop/assets/gameres/aircrafts"
    out=[]
    if not d.is_dir(): return out
    for p in sorted(d.iterdir()):
        if not p.is_dir() or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}",p.name): continue
        f=p/(p.name+"_dm.dag")
        if f.is_file() and f.stat().st_size>0:
            s=f.stat(); out.append({"id":p.name,"name":f.name,"size":s.st_size,"mtime":s.st_mtime,"sha256":_sha256(f)})
    return out


def reuse_dm(body):
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    target=str(body.get("target_id") or ""); template=str(body.get("template_id") or "")
    for x in (target,template):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}",x): raise ValueError("DM 目标或模板模型 ID 无效")
    if not body.get("confirm_same_source"): raise ValueError("请先确认目标模型与模板来自同源网格／相同变换，或模板碰撞盒确实适用于目标。")
    root=_cdk_root()/"develop/assets/gameres/aircrafts"
    td=(root/template).resolve(); dst_dir=(root/target).resolve()
    if td.parent!=root.resolve() or dst_dir.parent!=root.resolve(): raise ValueError("unsafe model path")
    src=td/(template+"_dm.dag"); dst=dst_dir/(target+"_dm.dag")
    if not src.is_file(): raise FileNotFoundError("模板模型没有 _dm.dag：" + str(src))
    if not dst_dir.is_dir(): raise ValueError("目标模型目录不存在，请先构建／部署或创建 " + str(dst_dir))
    if target==template: raise ValueError("目标与模板是同一个模型，无需复制。")
    old_sha=_sha256(src)
    if dst.is_file() and _sha256(dst)==old_sha:
        return {"ok":True,"unchanged":True,"target":str(dst),"template_id":template,"sha256":old_sha,"next":"目标已具有相同 DM；若运行时包未包含它，仍需 AssetViewer Export GameRes。"}
    backup=None
    if dst.is_file():
        if not body.get("overwrite"): raise ValueError("目标已有不同的 _dm.dag；如确认要替换，请勾选覆盖并先备份。")
        bdir=EXPORT_ROOT/"_dm_reuse"/"backup"; bdir.mkdir(parents=True,exist_ok=True)
        backup=bdir/(_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+target+"_dm.dag")
        shutil.copy2(dst,backup)
    shutil.copy2(src,dst)
    if _sha256(dst)!=old_sha: raise ValueError("复制后校验失败")
    return {"ok":True,"unchanged":False,"target":str(dst),"template_id":template,"sha256":old_sha,"backup":str(backup) if backup else None,
            "warnings":["这是复用既有近似碰撞 DAG，不是针对目标重新计算的精确碰撞；确认二者同源几何／相同缩放原点，否则命中范围可能不对。"],
            "next":"DM 已复制到 CDK 工作树。请关闭游戏后打开 AssetViewer，对目标模型重新 Export GameRes，使运行时 .grp 包含 collision 资源。"}


def generate_basic_dm(body):
    """Fit one collision primitive to the visual build's bounds and optionally install it."""
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    bdir,m=_load_build(body.get("build_id","")); model_id=m["model_id"]
    shape=str(body.get("shape") or "box")
    if shape not in ("box","sphere","ellipsoid"): raise ValueError("shape 需为 box、sphere 或 ellipsoid")
    try: margin=float(body.get("margin",1.03))
    except Exception: margin=0
    if not 0.5<=margin<=2.0: raise ValueError("margin 需在 0.5–2.0 倍之间")
    staging=Path(m.get("staging_blend") or (bdir/"staging.blend")); 
    if not staging.is_file(): raise ValueError("构建记录没有 staging.blend，无法从导入模型计算包围盒；请重新构建视觉 DAG。")
    blender=find_blender(body.get("blender_path") or None); scripts=find_addon_scripts(body.get("blender_scripts") or None)
    dm_dag=bdir/(model_id+"_dm.dag"); dm_blend=bdir/(model_id+"_dm.blend")
    supplied=body.get("clips") or {}; clips_request={}
    if supplied:
        for k in ("L","R","C"):
            v=supplied.get(k) if isinstance(supplied,dict) else None
            if v is None: continue
            if not isinstance(v,(list,tuple)) or len(v)!=3: raise ValueError("着地点 "+k+" 必须有 X、Y、Z 三个数字")
            try: nums=[float(x) for x in v]
            except Exception: raise ValueError("着地点 "+k+" 含非数字坐标")
            if any(not math.isfinite(n) or abs(n)>100000 for n in nums): raise ValueError("着地点 "+k+" 坐标超出范围")
            clips_request[k]=nums
    allowed_sizes={"fuse_dm","engine1_dm","engine2_dm","tank1_dm","pilot_dm","wing_l_dm","wing_r_dm","gear_l_dm","gear_r_dm","gear_c_dm"}
    raw_sizes=body.get("box_sizes") or {}; box_sizes={}
    if not isinstance(raw_sizes,dict): raise ValueError("box_sizes 必须是以碰撞体名为键的对象")
    for nm,v in raw_sizes.items():
        if nm not in allowed_sizes: raise ValueError("未知的碰撞体名称："+str(nm))
        if not isinstance(v,(list,tuple)) or len(v)!=3: raise ValueError("碰撞体 "+nm+" 尺寸必须为 [X,Y,Z] 米")
        try: nums=[float(x) for x in v]
        except Exception: raise ValueError("碰撞体 "+nm+" 含非数字尺寸")
        if any(not math.isfinite(x) or x<0.02 or x>1000 for x in nums): raise ValueError("碰撞体 "+nm+" 每维需在 0.02–1000 米之间")
        box_sizes[nm]=nums
    raw_centers=body.get("box_centers") or {}; box_centers={}
    if not isinstance(raw_centers,dict): raise ValueError("box_centers 必须是以碰撞体名为键的对象")
    for nm,v in raw_centers.items():
        if nm not in allowed_sizes: raise ValueError("未知的碰撞体名称："+str(nm))
        if not isinstance(v,(list,tuple)) or len(v)!=3: raise ValueError("碰撞体 "+nm+" 中心必须为 [X,Y,Z] 米")
        try: nums=[float(x) for x in v]
        except Exception: raise ValueError("碰撞体 "+nm+" 含非数字中心坐标")
        if any(not math.isfinite(x) or abs(x)>1000 for x in nums): raise ValueError("碰撞体 "+nm+" 中心每轴需在 -1000–1000 米之间")
        box_centers[nm]=nums
    # v1.18 safety rollback: v1.17 tried to generate every DamagePart name from
    # the inherited root (56 objects for J-35). That produced unstable native
    # crashes even though names were present. The compact 14-object legacy set
    # (10 proxy damage parts + 4 clips) is the only auto-generated DM variation
    # that has passed a full game run; keep it as the default. Do not switch
    # back to synthesizing a full DamageParts array from heuristics.
    part_names=[]; names_source=None
    job={"staging_blend":str(staging),"out_dag":str(dm_dag),"out_blend":str(dm_blend),"shape":shape,"margin":margin,"model_id":model_id}
    if clips_request: job["clips"]=clips_request
    if box_sizes: job["box_sizes"]=box_sizes
    if box_centers: job["box_centers"]=box_centers
    jp=bdir/"dm_job.json"; jp.write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding="utf-8")
    env=os.environ.copy(); env["BLENDER_USER_SCRIPTS"]=scripts; env["PYTHONIOENCODING"]="utf-8"
    t0=time.time()
    try:
        cp=subprocess.run([blender,"--background","--python",str(PROJECT/"blender"/"build_dm.py"),"--",str(jp)],cwd=str(PROJECT),env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
    except subprocess.TimeoutExpired:
        raise ValueError("Blender DM 生成超时（180秒）")
    out=cp.stdout.decode("utf-8","replace"); (bdir/"dm_blender.log").write_text(out,encoding="utf-8")
    parsed=None
    for ln in reversed(out.splitlines()):
        if ln.startswith("WT_DM_RESULT "):
            try: parsed=json.loads(ln[len("WT_DM_RESULT "):])
            except Exception: pass
            break
    if cp.returncode!=0 or not parsed or not parsed.get("ok") or not dm_dag.is_file():
        raise ValueError("基础 DM 生成失败：\n"+"\n".join(out.splitlines()[-16:])[-3000:])
    sha=_sha256(dm_dag); target_dir=(_cdk_root()/"develop/assets/gameres/aircrafts"/model_id).resolve()
    if not target_dir.is_dir(): raise ValueError("已生成候选 DM 于 "+str(dm_dag)+"，但目标模型目录不存在；请先部署到 CDK 后再生成。")
    dst=target_dir/(model_id+"_dm.dag"); backup=None; installed=False
    if dst.is_file() and _sha256(dst)==sha: pass
    elif dst.is_file() and not body.get("overwrite"):
        # Candidate stays in the build folder; return the suggested touchdown
        # coordinates so the UI can fill them in without touching the game.
        pass
    else:
        if dst.is_file():
            bdir2=EXPORT_ROOT/"_dm_reuse"/"backup"; bdir2.mkdir(parents=True,exist_ok=True)
            backup=bdir2/(_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+model_id+"_dm.dag")
            shutil.copy2(dst,backup)
        shutil.copy2(dm_dag,dst); installed=True
    result={"ok":True,"model_id":model_id,"shape":shape,"margin":margin,"bounds":parsed.get("bounds"),"objects":parsed.get("objects"),"volumes":parsed.get("volumes") or [],
            "sha256":sha,"candidate":str(dm_dag),"target":str(dst),"installed":installed,"backup":str(backup) if backup else None,
            "clips":parsed.get("clips"),"clip_source":parsed.get("clip_source"),"part_names":part_names,"part_names_source":names_source if part_names else None,
            "seconds":round(time.time()-t0,2),"blender":parsed.get("blender"),
            "warnings":["这是经实机验证的 14 对象紧凑基础代理集：10 个近似受弹盒（fuse/engine1,2/tank1/pilot/wing_l,r/gear_l,r,c）+ 4 个 Clip 标记。不是精确 DM；v1.17 的动态 56 部件扩展已被实机证明不稳定，v1.18 已撤回默认使用。"],
            "next":"已写入 CDK 工作树。请关闭游戏后在 AssetViewer 对目标重新 Export GameRes，使运行时 .grp 包含碰撞资源。"}
    if dst.is_file() and _sha256(dst)!=sha and not installed:
        result["warnings"].insert(0,"目标已有不同的 DM，本次只生成候选，未覆盖原 DM。建议着地点已返回，可修改后勾选备份覆盖再生成。")
        result["next"]="候选 DM 在构建目录；目标原 DM 未改。确认着地点后勾选“目标已有不同的 _dm.dag 时先备份再替换”并重新生成，再在 AssetViewer 导出。"
    (bdir/"dm_manifest.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


# ───── Offline test mission generator (templates stay on the user's disk) ─────
def _block_span(text, name, start=0):
    m = re.search(r"(?m)^[ \t]*" + re.escape(name) + r"\s*\{", text[start:])
    if not m: return None
    a = start + m.end(); depth = 1; i = a; quote = None
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\": i += 2; continue
            if c == quote: quote = None
        else:
            if c in "\"'": quote = c
            elif c == "{": depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0: return (a, i)
        i += 1
    return None


def _mission_template_candidates():
    out = []
    def add_from(p, rel, builtin):
        try:
            if not p.is_file() or p.stat().st_size > 3_000_000: return
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            if "mission_settings" not in raw or not re.search(r"(?m)^units\s*\{", raw): return
            obj = parse_blk_text(raw); ms = obj.get("mission_settings"); m = ms.get("mission") if isinstance(ms, dict) else None
            player = ms.get("player") if isinstance(ms, dict) else None; units = obj.get("units")
            if not isinstance(m, dict) or not isinstance(player, dict) or not isinstance(units, dict): return
            wing = player.get("wing")
            entries = []
            for v in units.values():
                entries.extend(v if isinstance(v, list) else [v])
            unit = next((v for v in entries if isinstance(v, dict) and v.get("name") == wing), None)
            if not unit or not unit.get("unit_class"): return
            out.append({"rel": rel, "name": str(m.get("name") or p.stem), "loc_name": str(m.get("locName") or p.stem),
                        "level": str(m.get("level") or ""), "airborne": not bool(m.get("is_airfield_spawn", True)),
                        "model": str(unit.get("unit_class") or ""), "weapon": str(unit.get("weapons") or ""), "wing": str(wing),
                        "size": p.stat().st_size, "modified": p.stat().st_mtime, "builtin": builtin})
        except Exception:
            pass
    # Always ship a self-contained verified base mission so a freshly
    # installed game with an empty UserMissions folder still has a template.
    for p in sorted(BUILTIN_MISSIONS.glob("*.blk")):
        add_from(p, BUILTIN_TEMPLATE_PREFIX + p.stem, True)
        if out and p.name in BUILTIN_ORDER and out[-1]["rel"] == BUILTIN_TEMPLATE_PREFIX + p.stem:
            out[-1]["order"] = BUILTIN_ORDER.index(p.name)
    game_dir = STATE.get("game_dir")
    um = (Path(game_dir) / "UserMissions") if game_dir else None
    if um and um.is_dir():
        for p in sorted(um.rglob("*.blk")):
            add_from(p, p.relative_to(um).as_posix(), False)
    # Bundle is always offered first; local airborne, human-readable recent tests follow.
    out.sort(key=lambda x: (x["builtin"], -x.get("order", 999), x["airborne"], bool(x["loc_name"]), x["modified"]), reverse=True)
    STATE["mission_templates"] = out
    return out


def _replace_mission_field(segment, key, value, kind="t"):
    pat = re.compile(r"(?m)^([ \t]*)" + re.escape(key) + r"\s*:[A-Za-z0-9]+\s*=\s*[^\r\n]*")
    if kind == "t": literal = '"' + value.replace('"', "'").replace("\n", " ").replace("\r", " ") + '"'
    else: literal = value
    def repl(m): return m.group(1) + key + ":" + kind + " = " + literal
    return pat.subn(repl, segment, count=1)


def create_test_mission(body):
    """Clone a working local user mission to a new file. Source is never modified."""
    if not STATE["game_dir"]: raise ValueError("尚未连接游戏根目录")
    root = Path(STATE["game_dir"]); um = (root / "UserMissions").resolve()
    rel = str(body.get("template_rel") or "").replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in Path(rel).parts: raise ValueError("bad template path")
    candidates = _mission_template_candidates()
    cand = next((c for c in candidates if c["rel"] == rel), None)
    if not cand: raise ValueError("模板不在当前已发现的单机任务模板列表中，请刷新模板列表。")
    builtin = bool(cand.get("builtin"))
    if builtin:
        src = (BUILTIN_MISSIONS / (rel[len(BUILTIN_TEMPLATE_PREFIX):] + ".blk")).resolve()
        if src.parent != BUILTIN_MISSIONS.resolve() or not src.is_file(): raise ValueError("built-in template not found")
    else:
        src = (um / rel).resolve()
        if um not in src.parents or not src.is_file(): raise ValueError("template not found")
    name = str(body.get("mission_name") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", name): raise ValueError("任务文件名 ID 需小写字母开头，3–64 位，仅含 a-z、0-9、_")
    display = str(body.get("display_name") or "").strip()
    if not display or len(display) > 120 or "\n" in display or "\r" in display: raise ValueError("显示名称需为 1–120 字符单行文字")
    model_id = str(body.get("model_id") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", model_id): raise ValueError("玩家模型 ID 无效")
    weapon = str(body.get("weapon") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}", weapon): raise ValueError("武器预设名不能为空，仅用字母数字和 _ . -")
    air_spawn = bool(body.get("air_spawn", True))
    raw = src.read_text(encoding="utf-8-sig", errors="strict")
    parsed = parse_blk_text(raw); ms = parsed.get("mission_settings") or {}; m = ms.get("mission") or {}; player = ms.get("player") or {}
    wing = str(player.get("wing") or "")
    # Patch mission metadata inside the mission_settings -> mission sub-block.
    mss = _block_span(raw, "mission_settings"); mission_span = _block_span(raw, "mission", mss[0]) if mss else None
    if not mission_span: raise ValueError("模板缺少 mission_settings.mission 结构")
    a, b = mission_span; seg = raw[a:b]
    for key, val in [("name", name), ("locName", display), ("locDesc", "Local single-player test mission generated by WT Aircraft Editor. No online use.")]:
        newseg, n = _replace_mission_field(seg, key, val, "t")
        if n: seg = newseg
        elif key == "name": raise ValueError("模板缺少 mission.name，无法安全修改")
    newseg, n = _replace_mission_field(seg, "is_airfield_spawn", "no" if air_spawn else "yes", "b")
    if not n: raise ValueError("模板缺少 mission.is_airfield_spawn，无法设置出生方式")
    seg = newseg
    raw = raw[:a] + seg + raw[b:]
    # Patch only the player wing unit identified by mission_settings.player.wing.
    us = _block_span(raw, "units")
    if not us: raise ValueError("模板缺少 units 块")
    a, b = us; useg = raw[a:b]
    nm = re.search(r'name\s*:[A-Za-z0-9]+\s*=\s*"' + re.escape(wing) + r'"', useg)
    if not nm: raise ValueError("找不到玩家 wing 单位：" + wing)
    pos = nm.start(); tail = useg[pos:]
    tail2, n1 = re.subn(r'(unit_class\s*:[A-Za-z0-9]+\s*=\s*")[^"]*(")', lambda mm: mm.group(1) + model_id + mm.group(2), tail, count=1)
    if not n1: raise ValueError("玩家单位缺少 unit_class")
    tail2, n2 = re.subn(r'(weapons\s*:[A-Za-z0-9]+\s*=\s*")[^"]*(")', lambda mm: mm.group(1) + weapon + mm.group(2), tail2, count=1)
    if not n2: raise ValueError("玩家单位缺少 weapons")
    raw = raw[:a] + useg[:pos] + tail2 + raw[b:]
    # Local templates stay in their folder so relative imports still resolve.
    # Built-ins are self-contained, so generated missions go straight into the
    # game's UserMissions root (created on demand for a clean installation).
    target = (um / (name + ".blk")) if builtin else (src.parent / (name + ".blk"))
    if builtin: um.mkdir(parents=True, exist_ok=True)
    if target.resolve() == src.resolve(): raise ValueError("新任务名不能与模板同名；请换一个新名称。")
    overwrite = bool(body.get("overwrite")); backup_path = None
    if target.exists():
        if not overwrite: raise ValueError("目标任务文件已存在：" + str(target) + "。换一个任务名，或明确勾选备份并覆盖。")
        bdir = EXPORT_ROOT / "_missions" / "backup"; bdir.mkdir(parents=True, exist_ok=True)
        backup_path = bdir / (_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + target.name)
        shutil.copy2(target, backup_path)
    materialized = []
    if builtin:
        dep_root = um / BUILTIN_IMPORT_FOLDER
        for dep in re.findall(r'(?m)^\s*file:t="UserMissions/' + re.escape(BUILTIN_IMPORT_FOLDER) + r'/([^"]+)"', raw):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+\.blk", dep):
                raise ValueError("内置模板依赖名不安全：" + dep)
            dep_src = (BUILTIN_MISSIONS / "bundled_deps" / dep).resolve()
            if dep_src.parent != (BUILTIN_MISSIONS / "bundled_deps").resolve() or not dep_src.is_file():
                raise FileNotFoundError("内置模板缺少依赖：" + dep)
            dep_dst = dep_root / dep
            dep_dst.parent.mkdir(parents=True, exist_ok=True)
            if dep_dst.exists() and _sha256(dep_dst) != _sha256(dep_src):
                bdir = EXPORT_ROOT / "_missions" / "backup"; bdir.mkdir(parents=True, exist_ok=True)
                bk = bdir / (_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "_dependency_" + dep)
                shutil.copy2(dep_dst, bk)
            if not dep_dst.exists() or _sha256(dep_dst) != _sha256(dep_src):
                shutil.copy2(dep_src, dep_dst)
            materialized.append(dep_dst.relative_to(root).as_posix())
    target.write_text(raw, encoding="utf-8", newline="\n")
    warnings = []
    # Stock aircraft are resolved from the game's base packages, not pkg_local.
    # The bundled base template defaults to stock J-35 and should be usable in
    # a fresh install without any custom root/grp or false missing-file warnings.
    if model_id not in STATE.get("aircraft", []):
        flight_root = root / "content" / "pkg_local" / "gameData" / "flightModels" / (model_id + ".blk")
        if not flight_root.is_file(): warnings.append(f"缺少飞机根配置 {flight_root}；任务可生成但游戏无法加载该玩家机型，请先建立并测试它。")
        if not (root / "content" / "pkg_local" / "res" / "pkg_local_" / (model_id + ".grp")).is_file(): warnings.append(f"尚未找到运行时 {model_id}.grp；请先从 AssetViewer Export GameRes。")
    result = {"ok": True, "target": str(target), "mission_rel": target.relative_to(root).as_posix(), "mission_name": name, "display_name": display, "model_id": model_id, "weapon": weapon,
              "air_spawn": air_spawn, "template_rel": rel, "template_name": src.name, "template_source": "built-in" if builtin else "local",
              "backup_path": str(backup_path) if backup_path else None, "dependencies_materialized": materialized,
              "warnings": warnings, "next": "重启或进入游戏主菜单的「用户任务 / User Missions」选择该任务名，仅本地离线游玩。"}
    return result


# ───── Read-only preflight before creating a map / release ─────
KNOWN_UNSTABLE_DM_SHA256 = "d8965ad0cbf951e1af018f21"  # v1.17 dynamically expanded 56-part J-35 DM

def preflight_report(body):
    """Read-only readiness inspection for the generated custom model and mission.

    This never writes or repairs files. It deliberately reports three levels so
    optional comfort checks do not block a runnable model, while missing runtime
    artifacts or the known-unstable experimental DM do block release.
    """
    checks = []
    def add(key, label, state, detail, fix=""):
        checks.append({"id": key, "label": label, "state": state, "detail": detail, "fix": fix})
    root_txt = STATE.get("game_dir")
    root = Path(root_txt) if root_txt else None
    if not root or not root.is_dir():
        add("game", "游戏目录已连接", "fail", "尚未连接有效的游戏根目录。", "回第 03 步连接包含 aces.vromfs.bin 的 War Thunder 目录。")
    else:
        add("game", "游戏目录已连接", "pass", str(root))
    model_id = str(body.get("model_id") or "").strip()
    model_ok = bool(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", model_id))
    if not model_id:
        add("model_id", "自定义模型 ID 已填写", "fail", "当前没有目标模型 ID。", "在根配置／生成 DAG 页填写同一输出模型 ID。")
    elif not model_ok:
        add("model_id", "自定义模型 ID 格式有效", "fail", "需以小写字母开头，仅 a-z、0-9、_，最多 64 位。", "修正输出模型 ID。")
    else:
        add("model_id", "自定义模型 ID 格式有效", "pass", model_id)
    cdk_txt = STATE.get("cdk_dir")
    cdk = Path(cdk_txt) if cdk_txt else ((root / "WarThunderCDK") if root else None)
    cdk_ok = bool(cdk and cdk.is_dir())
    if cdk_ok:
        add("cdk", "WarThunderCDK 可用", "pass", str(cdk))
    else:
        add("cdk", "WarThunderCDK 可用", "fail", "找不到 CDK 目录。", "在连接步骤填写正确的 WarThunderCDK 路径。")
    if root and model_ok:
        flight_root = root / "content/pkg_local/gameData/flightModels" / (model_id + ".blk")
        try:
            rt = flight_root.read_text(encoding="utf-8-sig", errors="replace")
            if flight_root.is_file() and model_id in rt:
                add("flight_root", "飞机根配置存在并指向该模型", "pass", f"{flight_root.name} · {flight_root.stat().st_size} 字节")
            elif not flight_root.is_file():
                add("flight_root", "飞机根配置存在并指向该模型", "fail", f"缺少 {flight_root}", "在根配置页生成继承模板并保存。")
            else:
                add("flight_root", "飞机根配置存在并指向该模型", "fail", f"{flight_root.name} 中没有出现目标模型 ID {model_id}。", "把根配置的 model 改为该 ID 后保存。")
        except OSError as e:
            add("flight_root", "飞机根配置可读取", "fail", str(e))
        runtime_dir = root / "content/pkg_local/res/pkg_local_"
        grp = runtime_dir / (model_id + ".grp")
        dxp = runtime_dir / (model_id + ".dxp.bin")
        for key, label, path, hint in [
            ("runtime_grp", "运行时模型／DM 包 .grp 已导出", grp, "在 AssetViewer 中选择该 dynModel 导出模型／GameRes，再回来检查。"),
            ("runtime_dxp", "运行时纹理包 .dxp.bin 已导出", dxp, "在 AssetViewer 中导出纹理；仅 .grp 不带自定义贴图。")]:
            if path.is_file() and path.stat().st_size > 0:
                add(key, label, "pass", f"{path.name} · {path.stat().st_size:,} 字节")
            else:
                add(key, label, "fail", f"缺少或为空：{path.name}", hint)
    if model_ok and not cdk_ok:
        add("lod", "CDK 中四档视觉 DAG 齐全", "fail", "CDK 不可用，无法检查四档 DAG。", "先修正 CDK 路径。")
        add("dm", "碰撞 DM 已写入 CDK", "fail", "CDK 不可用，无法检查 DM。", "先修正 CDK 路径。")
    if cdk_ok and model_ok:
        asset = cdk / "develop/assets/gameres/aircrafts" / model_id
        lods = [asset / f"{model_id}.lod{i:02d}.dag" for i in range(4)]
        missing_lods = [p.name for p in lods if not p.is_file() or p.stat().st_size == 0]
        if missing_lods:
            add("lod", "CDK 中四档视觉 DAG 齐全", "fail", "缺少：" + "、".join(missing_lods), "重新构建视觉 DAG 并写入 CDK，再在 AssetViewer 导出。")
        else:
            add("lod", "CDK 中四档视觉 DAG 齐全", "pass", f"{model_id}.lod00…03.dag · 各 {lods[0].stat().st_size:,} 字节")
        dm = asset / (model_id + "_dm.dag")
        if not dm.is_file() or dm.stat().st_size == 0:
            add("dm", "碰撞 DM 已写入 CDK", "fail", f"缺少 {dm.name}。", "在 DM 页复用同源模板或使用 v1.19+ 默认紧凑基础代理生成。")
        else:
            dm_hash = hashlib.sha256(dm.read_bytes()).hexdigest()
            if dm_hash.startswith(KNOWN_UNSTABLE_DM_SHA256):
                add("dm", "碰撞 DM 结构安全", "fail", f"{dm.name} · {dm.stat().st_size:,} 字节 · SHA256 {dm_hash[:16]}… 疑似 v1.17 扩展多部件实验 DM；实测会闪退。", "备份后按 v1.19+ 的紧凑 14 对象基础 DM 重新生成并导出。")
            else:
                state = "pass" if dm.stat().st_size <= 12000 else "warn"
                note = f"{dm.name} · {dm.stat().st_size:,} 字节 · SHA256 {dm_hash[:16]}…"
                add("dm", "碰撞 DM 已写入且不是已知不稳定版本", state, note, "" if state == "pass" else "非紧凑基础 DM 未经本版本实机验证，优先使用 v1.19+ 自动基础代理。")
            if grp_is_file := (root / "content/pkg_local/res/pkg_local_" / (model_id + ".grp")).is_file():
                if grp_is_file and (root / "content/pkg_local/res/pkg_local_" / (model_id + ".grp")).stat().st_mtime + 1 < dm.stat().st_mtime:
                    add("runtime_fresh", "运行时 .grp 晚于最新 DM", "warn", "DM 的修改时间晚于运行时 .grp，可能还没有重新导出。", "在 AssetViewer 重新 Export GameRes，再点「检查 .grp 与 .dxp.bin」。")
    if root and model_ok:
        # Source build is valuable for re-editing and evidence, but an already
        # complete runtime can still be played after the exports dir was cleaned.
        build_id = str(body.get("build_id") or "").strip()
        candidates = []
        if re.fullmatch(r"[A-Za-z0-9_-]{6,80}", build_id):
            candidates = [EXPORT_ROOT / "builds" / build_id]
        if not candidates:
            try:
                candidates = sorted((EXPORT_ROOT / "builds").glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
            except OSError:
                candidates = []
        found = None
        for b in candidates[:40]:
            mf = b / "manifest.json"
            try:
                md = json.loads(mf.read_text(encoding="utf-8"))
                if md.get("model_id") == model_id:
                    found = (b, md); break
            except Exception:
                continue
        if found:
            add("build", "本次会话有可继续编辑的构建记录", "pass", f"exports/builds/{found[0].name} · DAG SHA256 {str(found[1].get('dag_sha256',''))[:12]}…")
        else:
            add("build", "有可继续编辑的构建记录", "warn", "exports 中没有找到此模型的构建记录（若你刚清理了编辑器目录则可忽略；当前运行包可能仍完整）。", "需要再编辑模型时重新在「生成视觉 DAG」构建并写入 CDK。")
    try:
        templates = _mission_template_candidates()
    except Exception:
        templates = []
    if templates:
        bi = sum(1 for t in templates if t.get("builtin")); lc = len(templates) - bi
        add("template", "可用的离线任务模板存在", "pass", f"内置 {bi} 个，本机 {lc} 个。" + (" 内置自包含模板不依赖其它用户任务。" if bi else ""), "" if bi else "新用户空环境务必保留 presets/missions 内置模板。")
    else:
        add("template", "可用的离线任务模板存在", "fail", "没有找到内置或本机模板。", "确认编辑器完整性；presets/missions/default_range.blk 应随包分发。")
    flight_n = int(body.get("flight_override_count") or 0)
    flight_applied_flag = bool(body.get("flight_applied"))
    if root and model_ok:
        fp = root / "content/pkg_local/gameData/flightModels" / (model_id + ".blk")
        ftuned = root / "content/pkg_local/gameData/flightModels/fm" / (model_id + "_tuned.blk")
        bound = False; has_override = False
        try:
            rtxt = fp.read_text(encoding="utf-8-sig", errors="replace") if fp.is_file() else ""
            m = re.search(r'(?m)^[ \t]*"?@override:fmFile"?\s*:[A-Za-z0-9]+\s*=\s*"([^"]+)"', rtxt)
            if m:
                has_override = True
                expected = f"fm/{model_id}_tuned.blk"
                bound = (m.group(1).replace("\\", "/") == expected and ftuned.is_file() and ftuned.stat().st_size > 1024)
        except OSError:
            pass
        if flight_n > 0 and not flight_applied_flag:
            add("flight", "飞控修改已真正应用", "fail", f"第 05 步仍有 {flight_n} 项改动的数字只在浏览器内，视觉 DAG／AssetViewer 不会应用它们。", "进入第 05 步点「应用飞控改动到当前自定义模型」，看到绿色成功回执后重启游戏。")
        elif has_override and not bound:
            add("flight", "已绑定的调校飞模文件完整", "fail", "根配置含 @override:fmFile，但它没有指向本模型的有效 fm/<ID>_tuned.blk。", "回第 05 步重新应用，或点「恢复库存飞模」。")
        elif has_override:
            try:
                donor = re.search(r'(?m)^\s*include\s+"([^"]+)\.blk"', rtxt)
                stock_text = CATALOG.raw_fm(donor.group(1)) if donor else None
                audit = audit_flight_model(ftuned.read_text(encoding="utf-8-sig", errors="replace"), stock_text)
                if audit:
                    add("flight", "已绑定的调校飞模通过安全审计", "fail", f"根配置 → {expected}，但检测到：" + "；".join(audit), "不要再次试飞该调校。用旧版已写入的回执定位超限值，回第 05 步点「恢复库存飞模」；新版已从白名单移除加力链危险参数，刷新页面后按安全范围重新调校。")
                else:
                    add("flight", "已绑定的调校飞模通过安全审计", "pass", f"根配置 → {expected} · {ftuned.stat().st_size:,} 字节；无已停用加力字段或超上限值。")
            except Exception as e:
                add("flight", "已绑定的调校飞模通过安全审计", "warn", "无法完成静态安全审计：" + str(e), "仍可用「恢复库存飞模」立即回退。")
        elif flight_n == 0 and not flight_applied_flag:
            add("flight", "飞控设置与基准一致", "pass", "当前无待应用的飞控改动，且根配置未覆盖库存飞模；继承库存性能属正常。")
        else:
            add("flight", "飞控修改已真正应用", "fail", "浏览器记录了改动，但根配置中没有 @override:fmFile 绑定。", "回第 05 步重新应用飞控。")
    weapon = str(body.get("weapon") or "").strip()
    if weapon or (model_ok and any(t.get("builtin") for t in templates)):
        add("mission_inputs", "生成任务所需输入已就绪", "pass", ("已选择武器预设：" + weapon) if weapon else "可使用内置模板的默认库存 F-15EX／原武器预设；自定义机型建议选择对应武器预设。")
    else:
        add("mission_inputs", "生成任务所需输入已就绪", "warn", "尚未读取武器预设；生成自定义机型任务前请先连接并读取同源飞机。", "在下一步选择有效的玩家武器预设。")
    mission_rel = str(body.get("mission_rel") or "").replace("\\", "/").strip()
    if root and mission_rel.startswith("UserMissions/") and ".." not in Path(mission_rel).parts:
        mp = root / mission_rel
        if mp.is_file():
            add("mission_file", "试飞任务已生成", "pass", f"{mp.name} · {mp.stat().st_size:,} 字节")
        else:
            add("mission_file", "试飞任务已生成", "warn", "尚未生成；这是下一步要创建的文件。", "通过预检后在「创建离线试飞任务」页生成。")
    else:
        add("mission_file", "试飞任务已生成", "warn", "尚未生成；这是下一步要创建的文件。", "通过预检后在「创建离线试飞任务」页生成。")
    counts = {k: sum(1 for c in checks if c["state"] == k) for k in ("pass", "warn", "fail")}
    ready = counts["fail"] == 0
    summary = ("可进入地图／发布步骤。" if ready else f"还有 {counts['fail']} 项必需内容未就绪，请先修复失败项。") + (f" {counts['warn']} 项提示。" if counts["warn"] else "")
    return {"ok": True, "ready": ready, "model_id": model_id, "summary": summary, "counts": counts, "checks": checks,
            "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds")}


# ───── Direct release ZIP: patch template in memory, never create game mission ─────
def _render_direct_mission(raw, name, display, model_id, weapon, air_spawn):
    """Same player/meta substitutions as create_test_mission, returning text only."""
    parsed=parse_blk_text(raw); ms=parsed.get("mission_settings") or {}; m=ms.get("mission") or {}; player=ms.get("player") or {}; wing=str(player.get("wing") or "")
    mss=_block_span(raw,"mission_settings"); mission_span=_block_span(raw,"mission",mss[0]) if mss else None
    if not mission_span: raise ValueError("模板缺少 mission_settings.mission 结构")
    a,b=mission_span;seg=raw[a:b]
    for key,val in [("name",name),("locName",display),("locDesc","Local single-player test mission generated by WT Aircraft Editor. No online use.")]:
        newseg,n=_replace_mission_field(seg,key,val,"t")
        if n: seg=newseg
        elif key=="name": raise ValueError("模板缺少 mission.name，无法安全修改")
    newseg,n=_replace_mission_field(seg,"is_airfield_spawn","no" if air_spawn else "yes","b")
    if not n: raise ValueError("模板缺少 mission.is_airfield_spawn，无法设置出生方式")
    raw=raw[:a]+newseg+raw[b:]
    us=_block_span(raw,"units")
    if not us: raise ValueError("模板缺少 units 块")
    a,b=us;useg=raw[a:b];nm=re.search(r'name\s*:[A-Za-z0-9]+\s*=\s*"'+re.escape(wing)+r'"',useg)
    if not nm: raise ValueError("找不到玩家 wing 单位："+wing)
    pos=nm.start();tail=useg[pos:]
    tail2,n1=re.subn(r'(unit_class\s*:[A-Za-z0-9]+\s*=\s*")[^"]*(")',lambda mm:mm.group(1)+model_id+mm.group(2),tail,count=1)
    if not n1: raise ValueError("玩家单位缺少 unit_class")
    tail2,n2=re.subn(r'(weapons\s*:[A-Za-z0-9]+\s*=\s*")[^"]*(")',lambda mm:mm.group(1)+weapon+mm.group(2),tail2,count=1)
    if not n2: raise ValueError("玩家单位缺少 weapons")
    return raw[:a]+useg[:pos]+tail2+raw[b:]


def export_release_direct(body):
    """Build a publishable ZIP straight from a template + current model. No mission is written to the game."""
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    root=Path(STATE["game_dir"]).resolve()
    rel=str(body.get("template_rel") or "").replace("\\","/")
    if not rel or rel.startswith("/") or ".." in Path(rel).parts: raise ValueError("bad template path")
    candidates=_mission_template_candidates();cand=next((c for c in candidates if c["rel"]==rel),None)
    if not cand: raise ValueError("模板不在当前可用列表中，请刷新。")
    name=str(body.get("mission_name") or "").strip();display=str(body.get("display_name") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}",name): raise ValueError("任务文件名 ID 需小写字母开头，3–64 位，仅含 a-z、0-9、_")
    if not display or len(display)>120 or "\n" in display or "\r" in display: raise ValueError("显示名称需为 1–120 字符单行文字")
    model_id=str(body.get("model_id") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}",model_id): raise ValueError("玩家模型 ID 无效")
    weapon=str(body.get("weapon") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}",weapon): raise ValueError("武器预设名不能为空，仅用字母数字和 _ . -")
    air_spawn=bool(body.get("air_spawn",True));builtin=bool(cand.get("builtin"))
    if builtin:
        src=(BUILTIN_MISSIONS/(rel[len(BUILTIN_TEMPLATE_PREFIX):]+".blk")).resolve()
        if src.parent!=BUILTIN_MISSIONS.resolve() or not src.is_file(): raise ValueError("built-in template not found")
        mission_rel="UserMissions/"+name+".blk"
    else:
        um=(root/"UserMissions").resolve();src=(um/rel).resolve()
        if um not in src.parents or not src.is_file(): raise ValueError("template not found")
        mission_rel=(src.parent/(name+".blk")).relative_to(root).as_posix()
    original=src.read_text(encoding="utf-8-sig",errors="strict")
    rendered=_render_direct_mission(original,name,display,model_id,weapon,air_spawn)
    virtual={mission_rel:rendered}
    if builtin:
        prefix="UserMissions/"+BUILTIN_IMPORT_FOLDER+"/"
        for dep in re.findall(r'(?m)^\s*file:t="UserMissions/'+re.escape(BUILTIN_IMPORT_FOLDER)+r'/([^"]+)"',rendered):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+\.blk",dep): raise ValueError("unsafe builtin dependency")
            src_dep=(BUILTIN_MISSIONS/"bundled_deps"/dep).resolve()
            if src_dep.parent!=(BUILTIN_MISSIONS/"bundled_deps").resolve() or not src_dep.is_file(): raise FileNotFoundError("内置模板缺少依赖："+dep)
            virtual[prefix+dep]=src_dep.read_text(encoding="utf-8-sig",errors="strict")
    result=export_release_package({"model_id":model_id,"mission_rel":mission_rel,"_mission_text":rendered,"_virtual_sources":virtual,"_template_rel":rel})
    # Assert the no-write property explicitly in the response; export_release_package only reads game files.
    result["direct_from_template"]=True;result["template_rel"]=rel;result["template_name"]=src.name
    result["mission_written_to_game_dir"]=False
    result["next"]="直接导出的 ZIP 已生成；没有在游戏内创建任何任务文件。解压后把 content 和 UserMissions 文件夹合并到目标游戏根目录，重启游戏即可看到任务。"
    return result


# ───── v1.13 publishable offline release ZIP (runtime + root config + self-contained mission imports) ─────
def export_release_package(body):
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    root=Path(STATE["game_dir"]).resolve(); um=(root/"UserMissions").resolve()
    model_id=str(body.get("model_id") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}",model_id): raise ValueError("发布包模型 ID 无效")
    mission_rel=str(body.get("mission_rel") or "").replace("\\","/").strip()
    if not mission_rel.startswith("UserMissions/") or ".." in Path(mission_rel).parts: raise ValueError("mission_rel 必须是本机 UserMissions 下已创建的任务")
    mission_text=body.get("_mission_text");virtual=body.get("_virtual_sources") or {}
    if mission_text is not None:
        mission_src=Path(mission_rel)  # virtual name only; nothing is written under game dir
        parsed=parse_blk_text(mission_text)
    else:
        mission_src=(root/mission_rel).resolve()
        if um not in mission_src.parents or not mission_src.is_file(): raise FileNotFoundError("找不到要发布的任务："+mission_rel)
        parsed=parse_blk_text(mission_src.read_text(encoding="utf-8-sig",errors="replace"))
    ms=parsed.get("mission_settings") or {}; md=ms.get("mission") or {}; pl=ms.get("player") or {}
    wing=str(pl.get("wing") or ""); units=parsed.get("units") or {}; armada=units.get("armada") if isinstance(units,dict) else {}
    # parse_blk_text collapses units.armada to the armada_01 block for these generated missions.
    if isinstance(armada,dict) and str(armada.get("unit_class") or "")!=model_id:
        raise ValueError(f"任务玩家机型是 {armada.get('unit_class')!r}，与要发布的模型 ID {model_id!r} 不一致")
    display=str(md.get("locName") or md.get("name") or mission_src.stem)
    stage=f"{model_id}_release"; shared=f"{model_id}_share"
    def new_mission_path(rel):
        tail=rel[len("UserMissions/"):] if rel.startswith("UserMissions/") else Path(rel).name
        return f"UserMissions/{shared}/{tail}"
    included={}; queue=[mission_rel]; warnings=[]
    while queue:
        rel=queue.pop(0)
        if rel in included: continue
        if not rel.startswith("UserMissions/") or ".." in Path(rel).parts:
            warnings.append(f"未复制不在 UserMissions 内的导入依赖：{rel}"); continue
        if rel in virtual:
            raw=str(virtual[rel]); included[rel]=raw
        else:
            src=(root/rel).resolve()
            if um not in src.parents or not src.is_file():
                warnings.append(f"任务导入依赖不存在：{rel}"); continue
            raw=src.read_text(encoding="utf-8-sig",errors="replace"); included[rel]=raw
        try: dep_o=parse_blk_text(raw); rec=(dep_o.get("imports") or {}).get("import_record") or []
        except Exception as e:
            warnings.append(f"导入文件无法解析：{rel} ({e})"); rec=[]
        for r in rec if isinstance(rec,list) else []:
            f=str((r or {}).get("file") or "").replace("\\","/")
            if f: queue.append(f)
    # Rewrite imports in all copied mission blocks to the isolated folder included in this ZIP.
    map_paths={rel:new_mission_path(rel) for rel in included}
    for rel,raw in list(included.items()):
        for old,new in map_paths.items():
            raw=raw.replace(old,new)
        included[rel]=raw
    grp=root/"content/pkg_local/res/pkg_local_"/f"{model_id}.grp"; dxp=grp.with_name(model_id+".dxp.bin")
    root_cfg=root/"content/pkg_local/gameData/flightModels"/f"{model_id}.blk"
    if not grp.is_file(): raise FileNotFoundError(f"缺少运行时模型包 {grp}，请先在 AssetViewer 完成模型导出")
    if not root_cfg.is_file(): raise FileNotFoundError(f"缺少飞机根配置 {root_cfg}，请先在根配置步骤保存")
    if not dxp.is_file(): warnings.append(f"缺少运行时贴图包 {dxp.name}。仍已导出，但接收方可能看不到贴图；请在 AssetViewer 导出纹理后重新生成本 ZIP。")
    root_text=root_cfg.read_text(encoding="utf-8-sig",errors="replace")
    inherited=re.findall(r'(?m)^\s*include\s+"([^"]+)"',root_text)
    if inherited: warnings.append("根配置继承库存资源："+"、".join(inherited)+"。接收方需要同版本的官方完整客户端，其游戏本体应已包含这些库存根配置、飞模及关联资源；本 ZIP 不包含、也不复制官方资源。")
    # An applied editor tuning is a custom model-specific asset, not a stock resource.
    # Include the exact fm/<model>_tuned.blk referenced by the root so the shared
    # package remains self-contained apart from stock game content.
    tuned_rel=f"fm/{model_id}_tuned.blk"
    override=re.search(r'(?m)^\s*"?@override:fmFile"?\s*:t\s*=\s*"([^"]+)"',root_text)
    tuned_path=root_cfg.parent/tuned_rel
    tuned_included=False
    if override and override.group(1).replace("\\","/")==tuned_rel:
        if tuned_path.is_file(): tuned_included=True
        else: warnings.append(f"根配置引用了 {tuned_rel}，但该调校文件不存在；分享任务可能无法加载此自定义机型。请重新应用飞控，或在第 05 步恢复库存飞模后再导出。")
    elif override:
        warnings.append(f"根配置通过 fmFile 引用了非标准的飞模路径 {override.group(1)}；本打包器只自动包含自定义机型自己的 {tuned_rel}，请检查接收方是否具备该文件。")
    if not included: warnings.append("任务 imports 可能缺失；仅靠单个任务文件可能无法运行。")
    prefix=f"{model_id}_release/"
    stamp=_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    outdir=EXPORT_ROOT/"releases"; outdir.mkdir(parents=True,exist_ok=True)
    zpath=outdir/f"{model_id}_release_{stamp}.zip"
    payload=[]; hashes=[]
    def addfile(arc,data):
        payload.append((arc,data if isinstance(data,bytes) else data.encode("utf-8"))); hashes.append(hashlib.sha256(payload[-1][1]).hexdigest()+"  "+arc)
    for src in (grp,dxp,root_cfg):
        if src.is_file(): addfile(src.relative_to(root).as_posix(),src.read_bytes())
    if tuned_included: addfile(tuned_path.relative_to(root).as_posix(),tuned_path.read_bytes())
    for rel,text in sorted(included.items()): addfile(map_paths[rel],text)
    manifest={"format":"wt-editor-release-v1","created_utc":stamp,"model_id":model_id,"mission_display":display,"mission_original":mission_rel,
              "direct_from_template":bool(mission_text is not None),"source_template":body.get("_template_rel"),
              "archive_root":prefix,"runtime_grp":f"content/pkg_local/res/pkg_local_/{model_id}.grp","runtime_dxp_present":dxp.is_file(),"root_config":f"content/pkg_local/gameData/flightModels/{model_id}.blk",
              "mission_folder":f"UserMissions/{shared}","imports":[pair for pair in sorted(map_paths.items()) if pair[0]!=mission_rel],"inherited_roots":inherited,"custom_tuned_fm_included":tuned_included,"custom_tuned_fm":tuned_rel if tuned_included else None,"required_stock_content":{"roots":inherited,"included_in_zip":False,"client_requirement":"同版本的官方完整 PC 客户端；库存根配置、飞模、武器预设及关联资源属于游戏本体，无需另行安装编辑器或 CDK。"},"installation":{"steps":["完全关闭游戏并备份目标电脑已有同名文件。","将包内 content 文件夹合并到 <War Thunder 根目录>\\content。","将包内 UserMissions 下的分享目录复制到 <War Thunder 根目录>\\UserMissions。","启动游戏，在本地离线用户任务中选择显示名。"],"offline_single_player_only":True},"warnings":warnings,
              "files":[{"path":a,"size":len(b),"sha256":h.split("  ")[0]} for (a,b),h in zip(payload,hashes)]}
    addfile("RELEASE_MANIFEST.json",json.dumps(manifest,ensure_ascii=False,indent=2)); addfile("SHA256SUMS.txt","\n".join(hashes)+"\n")
    with zipfile.ZipFile(zpath,"w",zipfile.ZIP_DEFLATED) as z:
        for arc,data in payload: z.writestr(prefix+arc,data)
    final=[arc for arc,_ in payload]
    relurl="releases/"+zpath.name
    return {"ok":True,"zip":str(zpath),"url":"/exports/"+relurl,"download_url":"/exports/"+relurl,"filename":zpath.name,"size":zpath.stat().st_size,"sha256":_sha256(zpath),
            "archive_root":prefix,"files":final,"warnings":warnings,"model_id":model_id,"mission_display":display,"shared_mission_folder":f"UserMissions/{shared}",
            "manifest":manifest,"next":"下载并分享 ZIP：解压后将 content 合并到目标游戏根目录，将 UserMissions\\"+shared+" 复制进 UserMissions。仅本地离线单人。接收方需使用同版本官方完整客户端。"}


# ───── Root-config editor and GitHub text importer ─────
def root_config_presets():
    p = PROJECT / "presets" / "root_configs.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    out=[]
    for r in data.get("roots",[]):
        f = PROJECT / "presets" / r["file"]
        out.append({"id":r["id"],"label":r.get("label",r["id"]),"note":r.get("note",""),
                    "available":r["id"] in STATE.get("aircraft",[]),"template_path":"presets/"+r["file"].replace("\\","/")})
    return out


def installed_custom_model_ids():
    if not STATE.get("game_dir"): return []
    root=Path(STATE["game_dir"]); out=set()
    d=_cdk_root()/"develop/assets/gameres/aircrafts"
    if d.is_dir():
        for p in d.iterdir():
            if p.is_dir() and re.fullmatch(r"[a-z][a-z0-9_]{0,63}",p.name): out.add(p.name)
    f=root/"content/pkg_local/gameData/flightModels"
    if f.is_dir():
        for p in f.glob("*.blk"):
            if re.fullmatch(r"[a-z][a-z0-9_]{0,63}",p.stem) and p.stem not in STATE.get("aircraft",[]): out.add(p.stem)
    return sorted(out)


def root_config_template(aircraft_id, target_id):
    if not STATE["gamedata"]: raise ValueError("尚未连接游戏根目录")
    CATALOG._id(aircraft_id)
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", target_id or ""): raise ValueError("目标模型 ID 无效")
    if target_id == aircraft_id: raise ValueError("目标模型 ID 不能与库存继承来源同名；请取唯一自定义 ID。")
    return (f'// Local offline single-player custom aircraft root. Generated by WT Aircraft Editor.\n'
            f'// Inherits installed "{aircraft_id}" flight model, systems and weapon slots; overrides only visual model.\n'
            f'include "{aircraft_id}.blk"\n'
            f'"@override:model":t = "{target_id}"\n')


def _github_raw_url(url):
    u = str(url or "").strip(); parsed = urlparse(u)
    if parsed.scheme != "https": raise ValueError("仅支持 HTTPS 的 GitHub 配置链接")
    host = parsed.hostname or ""
    if host == "github.com":
        m = re.fullmatch(r"/([^/]+)/([^/]+)/blob/([^/]+)/(.+)", parsed.path)
        if not m: raise ValueError("请粘贴 GitHub 文件页面（/blob/）或 raw.githubusercontent.com 直链")
        return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}/{m.group(4)}"
    if host == "raw.githubusercontent.com": return u.split("#",1)[0].split("?",1)[0]
    raise ValueError("只允许从 github.com 或 raw.githubusercontent.com 下载，不允许其它域名或本地网络地址")


def fetch_github_root(url):
    raw = _github_raw_url(url)
    parts = urlparse(raw).path.lstrip("/").split("/",3)
    if len(parts) != 4: raise ValueError("raw GitHub URL 需包含 owner/repo/branch/path")
    owner, repo, branch, filepath = parts
    try:
        import requests
    except Exception as e: raise ValueError("GitHub 下载需要本机 Python requests 库") from e
    text = None; source_used = raw
    # Some networks allow api.github.com but throttle raw.githubusercontent.com.
    # Try API contents endpoint first (text/base64 only, same GitHub repository).
    try:
        api = f"https://api.github.com/repos/{owner}/{repo}/contents/{filepath}"
        rr = requests.get(api, params={"ref":branch}, timeout=25, headers={"User-Agent":"WT-Aircraft-Editor/1.8"})
        if rr.status_code == 200:
            d = rr.json()
            if d.get("type") != "file": raise ValueError("GitHub 链接不是普通文件")
            if d.get("size",0) > 2_000_000: raise ValueError("根配置超过 2 MB 上限，拒绝下载")
            if d.get("encoding") == "base64" and d.get("content"):
                import base64 as _b64
                rawb = _b64.b64decode(d["content"])
                text = rawb.decode("utf-8-sig")
            source_used = f"api.github.com:{owner}/{repo}@{branch}:{filepath}"
    except ValueError: raise
    except Exception: pass
    if text is None:
        try:
            rr = requests.get(raw, timeout=25, headers={"User-Agent":"WT-Aircraft-Editor/1.8"}, stream=True)
            if rr.status_code != 200: raise ValueError(f"GitHub 返回 HTTP {rr.status_code}")
            cl = int(rr.headers.get("content-length") or 0)
            if cl > 2_000_000: raise ValueError("根配置超过 2 MB 上限，拒绝下载")
            data = rr.raw.read(2_000_001, decode_content=True)
            if len(data) > 2_000_000: raise ValueError("根配置超过 2 MB 上限，拒绝下载")
            text = data.decode("utf-8-sig")
        except ValueError: raise
        except Exception as e:
            raise ValueError("下载失败：GitHub API 与 raw 链接均不可用（当前网络可能无法访问 GitHub）：" + str(e))
    if "\x00" in text or len(text.encode("utf-8")) > 2_000_000: raise ValueError("下载内容不是可接受的小型 UTF-8 文本")
    warnings = []
    if text.lstrip().startswith("{") or filepath.lower().endswith((".json",".blkx")):
        warnings.append("内容是 JSON／BLKX 数据文件，不一定能直接作为游戏 .blk 根配置；请确认来源格式。编辑器不会执行它。")
    (EXPORT_ROOT / "root_configs" / "downloads").mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    import re as _re
    savename = _re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filepath).name)[:100] or "downloaded_root.blk"
    saved = EXPORT_ROOT / "root_configs" / "downloads" / (sha[:10] + "_" + savename)
    saved.write_text(text, encoding="utf-8", newline="\n")
    return {"ok": True, "text": text, "url": raw, "source_used": source_used, "sha256": sha,
            "bytes": len(text.encode("utf-8")), "saved_to": str(saved), "warnings": warnings,
            "note": "只下载到本地运行时 exports/root_configs/downloads，供预览／编辑；未写入游戏，也不会补齐缺失的载具资源包。"}


def save_root_config(body):
    if not STATE["game_dir"]: raise ValueError("尚未连接游戏根目录")
    target = str(body.get("target_id") or "")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", target): raise ValueError("目标模型 ID 无效")
    if target in STATE.get("aircraft", []): raise ValueError("目标 ID 是库存机；拒绝覆盖官方根配置，请填唯一自定义 ID。")
    text = str(body.get("text") or "").replace("\r\n","\n").replace("\r","\n")
    if not text.strip() or len(text.encode("utf-8")) > 2_000_000: raise ValueError("根配置文本为空或超过2MB")
    if "\x00" in text: raise ValueError("根配置含 NUL 字符")
    donor = str(body.get("donor_id") or "").strip()
    if donor:
        if donor not in STATE.get("aircraft", []): raise ValueError("继承来源不在当前已读取的库存列表：" + donor)
        includes = re.findall(r'(?m)^\s*include\s+"([^"]+)"', text)
        if includes != [donor + ".blk"]: raise ValueError(f'继承模板必须恰好包含一行 include "{donor}.blk"；其它 include 不允许。')
    else:
        for inc in re.findall(r'(?m)^\s*include\s+"([^"]+)"', text):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", inc) or ".." in inc: raise ValueError("根配置里的 include 只允许简单文件名")
    # Must actually point visual model at target id, either direct model or @override:model.
    pat = re.compile(r'(?m)^\s*(?:"?@override:model"?\s*:t|model\s*:t)\s*=\s*"(?P<m>[^"]+)"')
    models = pat.findall(text)
    if target not in models: raise ValueError('根配置中未找到 model 或 "@override:model" 指向目标 "' + target + '"')
    folder = Path(STATE["game_dir"]) / "content" / "pkg_local" / "gameData" / "flightModels"
    # A fresh game/user profile normally has no pkg_local tree yet. Creating the
    # custom-model directory is part of saving a new root config, not a user
    # prerequisite. Only this dedicated folder is created; stock files are untouched.
    folder_created = not folder.exists()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError("无法创建自定义机型根配置目录 " + str(folder) + "：" + str(e)) from e
    if not folder.is_dir(): raise ValueError("自定义机型根配置路径不是目录：" + str(folder))
    dst = folder / (target + ".blk"); backup = None
    if dst.exists():
        bdir = EXPORT_ROOT / "root_configs" / "backup"; bdir.mkdir(parents=True, exist_ok=True)
        backup = bdir / (_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + target + ".blk")
        shutil.copy2(dst, backup)
    dst.write_text(text, encoding="utf-8", newline="\n")
    warnings = []
    runtime_grp=(Path(STATE["game_dir"]) / "content/pkg_local/res/pkg_local_" / (target + ".grp"))
    runtime_dxp=runtime_grp.with_name(target+".dxp.bin")
    cdk_target=_cdk_root()/"develop/assets/gameres/aircrafts"/target
    if not runtime_grp.is_file(): warnings.append("根配置已保存，但尚未找到运行时 " + target + ".grp。根配置文件不依赖 CDK；然而游戏按此 ID 找外观时，若还没有对应模型资源就无法加载本机，须完成后续构建、部署和 AssetViewer 导出。")
    if not cdk_target.is_dir(): warnings.append("CDK 工作树尚没有目标目录 " + str(cdk_target) + "。这与根配置写入无关；后续部署时可勾选自动创建目录。")
    if runtime_grp.is_file() and not runtime_dxp.is_file(): warnings.append("正在使用现有运行时资源，但尚未找到自己的 "+target+".dxp.bin；若模型有贴图请从 AssetViewer 导出纹理。")
    return {"ok":True,"target":str(dst),"backup":str(backup) if backup else None,"model_id":target,"bytes":dst.stat().st_size,
            "sha256":_sha256(dst),"warnings":warnings,
            "dependencies":{"runtime_grp_present":runtime_grp.is_file(),"runtime_dxp_present":runtime_dxp.is_file(),"cdk_target_present":cdk_target.is_dir(),"root_config_written":True,"flight_models_dir_created":folder_created},
            "next":"根配置与 CDK 写入彼此独立。文件现在已在游戏 pkg_local 的 flightModels 中，游戏重启后即可读取根文本；真正加载自定义外观还需要运行时 .grp（以及贴图时 .dxp.bin）存在。完成后续导出后重启进入离线单人任务验证。"}


def _flight_backup_dir():
    d = EXPORT_ROOT / "_flight_apply" / "backup" / (_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S%f"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def apply_flight_overrides(body):
    """Write a tuned native-BLK FM copy and bind the custom root to it.

    Only the explicitly selected custom model root is changed. The stock donor's
    files in the game install are never modified.
    """
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    donor = str(body.get("aircraft_id") or "").strip()
    target = str(body.get("target_id") or "").strip()
    CATALOG._id(donor)
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", target): raise ValueError("自定义模型 ID 无效")
    if target in STATE.get("aircraft", []): raise ValueError("目标是库存机，拒绝修改官方飞模；请填写唯一自定义模型 ID。")
    root = CATALOG.root(donor); fm_source = CATALOG.fm(donor, root); fm_text = CATALOG.raw_fm(donor, root)
    schema = CATALOG.schema(donor, root, fm_source)
    overrides, changes = validate_flight(body.get("overrides") or {}, schema)
    if not changes: raise ValueError("没有不同于基准的飞控改动；请先在第 05 步修改至少一个参数。")
    game_root = Path(STATE["game_dir"]); fm_dir = game_root / "content/pkg_local/gameData/flightModels"
    root_path = fm_dir / (target + ".blk")
    if not root_path.is_file(): raise ValueError("尚未找到自定义根配置 " + str(root_path) + "；请先在第 03 步备份并保存根配置，再应用飞控。")
    root_text = root_path.read_text(encoding="utf-8-sig", errors="strict")
    inherited = re.findall(r'(?m)^\s*include\s+"([^"]+)"', root_text)
    if donor + ".blk" not in inherited:
        raise ValueError(f"当前飞控基准是 {donor}，但目标根配置的 include 不是 {donor}.blk；请读取与根配置同源的库存机，避免把错误机型的飞模绑定到外观。")
    model_pat = re.compile(r'(?m)^\s*(?:"?@override:model"?\s*:t|model\s*:t)\s*=\s*"([^"]+)"')
    if target not in model_pat.findall(root_text): raise ValueError("目标根配置没有把外观 model 指向 " + target)
    new_fm_text = patch_fm_text(fm_text, changes)
    # Readback: parsed native BLK must now contain each requested new scalar.
    check = parse_blk_text(new_fm_text)
    for c in changes:
        got = float(at(check, c["path"]))
        if not math.isclose(got, float(c["new"]), rel_tol=1e-12, abs_tol=1e-12): raise ValueError("飞模写入回读不一致：" + c["id"])
    tuned_rel = f"fm/{target}_tuned.blk"; tuned_path = fm_dir / "fm" / (target + "_tuned.blk")
    override_line = f'"@override:fmFile":t = "{tuned_rel}"'
    ov_pat = re.compile(r'(?m)^[ \t]*"?@override:fmFile"?\s*:[A-Za-z0-9]+\s*=\s*"[^"]*"')
    if ov_pat.search(root_text):
        new_root_text, n = ov_pat.subn(lambda m: override_line, root_text, count=1)
    else:
        new_root_text = root_text.rstrip("\r\n") + "\n" + override_line + "\n"
    backup_dir = _flight_backup_dir()
    shutil.copy2(root_path, backup_dir / ("root_" + target + ".before.blk"))
    if tuned_path.exists(): shutil.copy2(tuned_path, backup_dir / (target + "_tuned.before.blk"))
    tuned_path.parent.mkdir(parents=True, exist_ok=True)
    tuned_path.write_text(new_fm_text, encoding="utf-8", newline="\n")
    root_path.write_text(new_root_text, encoding="utf-8", newline="\n")
    receipt = {"ok": True, "status": "applied_unverified_in_game", "aircraft_id": donor, "target_id": target,
               "overrides": overrides, "changes": changes, "source_fm": str(root.get("fmFile")),
               "tuned_fm": str(tuned_path), "tuned_fm_bytes": tuned_path.stat().st_size, "tuned_fm_sha256": _sha256(tuned_path),
               "root_path": str(root_path), "root_sha256": _sha256(root_path), "override_line": override_line,
               "format": "native BLK patched in place", "backup_dir": str(backup_dir), "root_text": new_root_text,
               "note": "已写入磁盘并回读数值一致；是否在游戏中实际生效仍需重启并读取游戏日志/试飞体感确认，本响应不把体感视为自动验证。"}
    rd = EXPORT_ROOT / "_flight_apply"; rd.mkdir(parents=True, exist_ok=True)
    (rd / (target + "_last_receipt.json")).write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return receipt


def restore_flight_overrides(body):
    """Remove only this editor's fmFile override and archive its tuned file."""
    if not STATE.get("game_dir"): raise ValueError("尚未连接游戏根目录")
    target = str(body.get("target_id") or "").strip()
    game_root = Path(STATE["game_dir"]); fm_dir = game_root / "content/pkg_local/gameData/flightModels"
    tuned_path = fm_dir / "fm" / (target + "_tuned.blk")
    if target in STATE.get("aircraft", []): raise ValueError("目标是库存机，拒绝修改官方根配置。")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", target): raise ValueError("自定义模型 ID 无效")
    root_path = fm_dir / (target + ".blk")
    if not root_path.is_file(): raise ValueError("尚未找到自定义根配置：" + str(root_path))
    text = root_path.read_text(encoding="utf-8-sig", errors="strict")
    pat = re.compile(r'(?m)^[ \t]*"?@override:fmFile"?\s*:[A-Za-z0-9]+\s*=\s*"[^"]*"[ \t]*\r?\n?')
    found = pat.search(text)
    if not found: return {"ok": True, "restored": False, "target_id": target, "root_text": text, "message": "根配置中没有 @override:fmFile，已经是库存继承状态。"}
    backup_dir = _flight_backup_dir(); shutil.copy2(root_path, backup_dir / ("root_" + target + ".before_restore.blk"))
    new_text = pat.sub("", text, count=1)
    if new_text and not new_text.endswith("\n"): new_text += "\n"
    root_path.write_text(new_text, encoding="utf-8", newline="\n")
    backed = None
    if tuned_path.exists():
        shutil.copy2(tuned_path, backup_dir / (target + "_tuned.restored.bak")); tuned_path.unlink(); backed = str(backup_dir)
    (EXPORT_ROOT / "_flight_apply").mkdir(parents=True, exist_ok=True)
    (EXPORT_ROOT / "_flight_apply" / (target + "_last_receipt.json")).write_text(json.dumps({"status": "restored_stock_fm", "target_id": target, "root_sha256": _sha256(root_path), "backup_dir": backed}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "restored": True, "target_id": target, "root_sha256": _sha256(root_path), "backup_dir": backed, "root_text": new_text, "message": "已移除本编辑器的 fmFile 覆盖并归档调校飞模；重启游戏后恢复继承库存飞模。"}


class Handler(SimpleHTTPRequestHandler):
    server_version = "WTAircraftEditor/1.0"
    def __init__(self,*a,**kw): super().__init__(*a,directory=str(WEB),**kw)
    def log_message(self,fmt,*args): sys.stdout.write("[http] "+(fmt%args)+"\n")
    def end_headers(self): self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff"); super().end_headers()
    def json(self,code,obj):
        b=json.dumps(obj,ensure_ascii=False).encode("utf-8"); self.send_response(code); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u=urlparse(self.path); path=u.path; q=parse_qs(u.query)
        try:
            if path=="/api/health": return self.json(200,{"ok":True,"service":"WT Aircraft Editor","version":"1.0.0"})
            if path=="/api/tools/detect": return self.json(200,{"ok":True,**detect_tools(q.get("blender",[""])[0] or None,q.get("scripts",[""])[0] or None)})
            if path=="/api/missions/templates": return self.json(200,{"ok":True,"templates":_mission_template_candidates(),"note":"包内提供自包含的默认 60 km 试射场离线任务模板；连接后还会列出本机 UserMissions 模板，模板仅在内存中读取。"})
            if path=="/api/root_config/template": return self.json(200,{"ok":True,"text":root_config_template(q.get("aircraft_id",[""])[0],q.get("target_id",[""])[0])})
            if path=="/api/root_config/presets": return self.json(200,{"ok":True,"roots":root_config_presets()})
            if path=="/api/models/custom": return self.json(200,{"ok":True,"ids":installed_custom_model_ids()})
            if path=="/api/dm/templates": return self.json(200,{"ok":True,"templates":dm_templates()})
            if path=="/api/dm/preview":
                bdir,m=_load_build(q.get("build_id",[""])[0])
                mf=bdir/"dm_manifest.json"
                if not mf.is_file(): return self.json(200,{"ok":True,"available":False,"error":"该构建尚未生成过基础 DM。"})
                dm=json.loads(mf.read_text(encoding="utf-8"))
                vols=dm.get("volumes") or []
                return self.json(200,{"ok":True,"available":bool(vols),"model_id":m.get("model_id"),"build_id":bdir.name,"shape":dm.get("shape"),"margin":dm.get("margin"),"volumes":vols,"clips":dm.get("clips"),"bounds":dm.get("bounds"),"source":"auto-generated compact proxy" if vols else ""})
            if path=="/api/status": return self.json(200,{"ok":True,"connected":bool(STATE["gamedata"]),"game_dir":STATE["game_dir"],"cdk_dir":STATE.get("cdk_dir"),"data_source":STATE["gamedata"],"aircraft_count":len(STATE["aircraft"]),"aircraft":STATE["aircraft"]})
            if path=="/api/aircraft": return self.json(200,{"ok":True,**CATALOG.aircraft(q.get("id",[""])[0])})
            if path=="/api/loadout": return self.json(200,{"ok":True,**CATALOG.loadout(q.get("aircraft",[""])[0],q.get("preset",[""])[0])})
            if path=="/api/all_emitters": return self.json(200,{"ok":True,"emitters":CATALOG.all_emitters(q.get("aircraft",[""])[0])})
            if path=="/api/references": return self.json(200,{"ok":True,"candidates":find_reference_models(q.get("aircraft",[""])[0])})
            if path=="/api/deploy/status": return self.json(200,deploy_status(q.get("deploy_id",[""])[0]))
            if path=="/api/reference":
                refs=STATE.get("references",[]); idx=int(q.get("token",["-1"])[0])
                if idx<0 or idx>=len(refs): raise FileNotFoundError("reference export not found")
                target=Path(refs[idx]); data=target.read_bytes()
                self.send_response(200); self.send_header("Content-Type","model/gltf-binary"); self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data); return
            if path.startswith("/exports/"):
                parts=[p for p in path[9:].split("/") if p]
                target=safe_export_dir(parts[0])
                for p in parts[1:]: target=target/p
                target=target.resolve()
                if EXPORT_ROOT not in target.parents or not target.is_file(): return self.json(404,{"ok":False,"error":"export not found"})
                data=target.read_bytes(); self.send_response(200); self.send_header("Content-Type",mimetypes.guess_type(target.name)[0] or "application/octet-stream"); self.send_header("Content-Disposition",'attachment; filename="'+target.name+'"'); self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data); return
            if path=="/": self.path="/index.html"
            return super().do_GET()
        except (ValueError,KeyError,FileNotFoundError) as e: return self.json(404,{"ok":False,"error":str(e)})
        except Exception: traceback.print_exc(); return self.json(500,{"ok":False,"error":"internal server error"})
    def do_POST(self):
        path=urlparse(self.path).path
        try:
            n=int(self.headers.get("Content-Length","0"))
            limit=400_000_000 if path=="/api/build/upload" else 2_000_000
            if n<=0 or n>limit: raise ValueError("request body missing or too large")
            raw=self.rfile.read(n)
            if path=="/api/build/upload":
                q=parse_qs(urlparse(self.path).query)
                return self.json(200,{"ok":True,**store_build_upload(q.get("name",["model"])[0],q.get("kind",[""])[0],raw)})
            body=json.loads(raw.decode("utf-8"))
            if path=="/api/connect": return self.json(200,{"ok":True,**CATALOG.connect(body.get("game_dir",""),body.get("data_dir") or None,body.get("cdk_dir") or None)})
            if path=="/api/export": return self.json(200,do_export(body))
            if path=="/api/missions/create": return self.json(200,create_test_mission(body))
            if path=="/api/preflight": return self.json(200,preflight_report(body))
            if path=="/api/release/export_direct": return self.json(200,export_release_direct(body))
            if path=="/api/root_config/download": return self.json(200,fetch_github_root(body.get("url","")))
            if path=="/api/root_config/save": return self.json(200,save_root_config(body))
            if path=="/api/flight/apply": return self.json(200,apply_flight_overrides(body))
            if path=="/api/flight/restore": return self.json(200,restore_flight_overrides(body))
            if path=="/api/dm/reuse": return self.json(200,reuse_dm(body))
            if path=="/api/dm/generate": return self.json(200,generate_basic_dm(body))
            if path=="/api/build": return self.json(200,run_build(body))
            if path=="/api/deploy": return self.json(200,deploy_build(body))
            if path=="/api/assetviewer/launch": return self.json(200,launch_assetviewer())
            return self.json(404,{"ok":False,"error":"unknown API"})
        except (ValueError,KeyError,TypeError,json.JSONDecodeError) as e: return self.json(400,{"ok":False,"error":str(e)})
        except Exception: traceback.print_exc(); return self.json(500,{"ok":False,"error":"server error"})


def main(argv=None):
    ap=argparse.ArgumentParser(description="WT Aircraft Editor — blank local visual editor")
    ap.add_argument("--host",default="127.0.0.1"); ap.add_argument("--port",type=int,default=8765); ap.add_argument("--game-dir",default=None,help="optional War Thunder root to connect at startup")
    a=ap.parse_args(argv)
    if a.host not in ("127.0.0.1","localhost","::1"): raise SystemExit("loopback only")
    EXPORT_ROOT.mkdir(parents=True,exist_ok=True)
    if a.game_dir:
        try: print("Connected:",CATALOG.connect(a.game_dir)["aircraft_count"],"aircraft")
        except Exception as e: print("Auto-connect failed:",e)
    httpd=ThreadingHTTPServer((a.host,a.port),Handler); print(f"WT Aircraft Editor: http://{a.host}:{a.port}/"); print("Blank layout; game resources are read only after Connect. Ctrl+C to stop.")
    try: httpd.serve_forever()
    except KeyboardInterrupt: print("\nStopped.")
    finally: httpd.server_close()

if __name__=="__main__": main()
