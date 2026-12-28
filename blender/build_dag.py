"""Headless Blender bridge: source model + editor layout -> Dag4Blend DAG.

Run by server.py with the user's own Blender and Dag4Blend addon (tested with Blender 4.2.0 and 5.4.0 Alpha):
  blender --background --python build_dag.py -- /path/to/job.json
Not bundled with the editor; the server discovers the user's local addon.
"""
import sys, json, traceback, math, time
from pathlib import Path
import bpy
import addon_utils
from mathutils import Matrix, Euler

def log(*a): print("[WT_BUILD]", *a, flush=True)
try:
    job = json.loads(Path(sys.argv[sys.argv.index("--")+1]).read_text(encoding="utf-8"))
    kind = job["source_kind"]; src = job["source_file"]; layout = job["layout"]["emitters"]
    if kind == "blend":
        log("opening Blender source", src)
        bpy.ops.wm.open_mainfile(filepath=src)
    elif kind == "glb":
        log("empty scene + glTF import", src)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=src)
        t = job.get("transform") or {}
        scale = float(t.get("scale",1)); rot = [math.radians(float(x)) for x in t.get("rot",[0,0,0])]
        off = [float(x) for x in t.get("offset",[0,0,0])]
        if abs(scale-1)>1e-9 or any(abs(x)>1e-9 for x in rot+off):
            M = Matrix.Translation(off) @ Euler(rot,"XYZ").to_matrix().to_4x4() @ Matrix.Diagonal((scale,scale,scale,1.0))
            for obj in list(bpy.context.scene.objects):
                if obj.type in ("MESH","CURVE"): obj.matrix_world = M @ obj.matrix_world
            bpy.context.view_layer.update()
            log("applied preview-equivalent model transform", t)
    else:
        raise ValueError("source_kind must be blend or glb")

    addon_utils.enable("dag4blend", default_set=True)
    if not hasattr(bpy.ops.export_scene, "dag"):
        raise RuntimeError("Dag4Blend export not available; check BLENDER_USER_SCRIPTS/addon path")

    if kind == "glb":
        # Base-colour images were already extracted from GLB to TGA by server.py.
        # Bind those TGA filenames and glTF alpha/double-sided parameters to Dagor
        # materials before export.
        assigned = set()
        for item in job.get("glb_materials") or []:
            mat = bpy.data.materials.get(item["name"])
            if mat is None:
                log("glb material name mismatch", item["name"]); continue
            try:
                dm = mat.dagormat
                dm.shader_class = "dynamic_simple_transparent" if item.get("alpha_mode") == "BLEND" else "dynamic_simple"
                dm.sides = 1 if item.get("double_sided") else 0
                if item.get("texture"): dm.textures.tex0 = item["texture"]
                rgb = item.get("diffuse") or [1.0,1.0,1.0]
                dm.diffuse = (float(rgb[0]),float(rgb[1]),float(rgb[2]))
                dm.ambient = (0.5,0.5,0.5); dm.specular = (0.2,0.2,0.2); dm.power = 2.0
                mat.use_backface_culling = not bool(item.get("double_sided"))
                assigned.add(mat.name)
                log("glb material", mat.name, dm.shader_class, "tex0", item.get("texture") or "(none)", "sides", dm.sides)
            except Exception as e: log("glb material warning", mat.name, str(e))
        # Any material not listed in glTF JSON (or no material definition) gets a simple fallback.
        for mat in bpy.data.materials:
            if mat.users and mat.name not in assigned and hasattr(mat,"dagormat"):
                try:
                    mat.dagormat.shader_class = "dynamic_simple"
                    mat.dagormat.sides = 2 if getattr(mat,"use_backface_culling",False)==False else 0
                    c = mat.diffuse_color
                    mat.dagormat.diffuse = (float(c[0]),float(c[1]),float(c[2]))
                except Exception as e: log("material fallback warning", mat.name, str(e))
        # The exporter's auto-name path needs a configured Dag4Blend project for an
        # empty material slot. Always replace missing slots with our explicit simple fallback.
        fallback = bpy.data.materials.get("wt_editor_glb_fallback") or bpy.data.materials.new("wt_editor_glb_fallback")
        fallback.use_nodes = True
        try:
            fallback.dagormat.shader_class = "dynamic_simple"
            fallback.dagormat.sides = 2
            fallback.dagormat.diffuse = (0.65,0.72,0.8)
        except Exception as e: log("fallback material warning", str(e))
        for obj in bpy.context.scene.objects:
            if obj.type != "MESH": continue
            if len(obj.data.materials) == 0: obj.data.materials.append(fallback)
            else:
                for i,m in enumerate(obj.data.materials):
                    if m is None: obj.data.materials[i] = fallback

    # Remove nodes created by an earlier editor build so re-running is idempotent.
    for o in list(bpy.context.scene.objects):
        if o.name in layout or o.get("wt_editor_emitter"):
            bpy.data.objects.remove(o, do_unlink=True)

    mat = bpy.data.materials.get("wt_editor_marker_null")
    if mat is None:
        mat = bpy.data.materials.new("wt_editor_marker_null")
    mat.use_nodes = True
    mat.dagormat.shader_class = "dynamic_null"
    mat.dagormat.sides = 0
    made = []
    for name,pos in layout.items():
        flame = name.startswith("jet_flame") or name.startswith("emtr_exhaust")
        size = (0.24,0.025,0.025) if flame else (0.03,0.03,0.03)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(v) for v in pos))
        o = bpy.context.object; o.name = name; o.data.name = name; o.scale = size
        if flame: o.rotation_euler[2] = math.pi  # local +X -> aft (-X)
        o.data.materials.clear(); o.data.materials.append(mat)
        o["wt_editor_emitter"] = True
        # Critical learned on the aircraft model: default renderable plus helper
        # node flag, hidden by dynamic_null. Do NOT set renderable:b=False.
        o.dagorprops["helper_node:b"] = True
        o.dagorprops["cast_shadows:b"] = False
        made.append(name)
        log("marker", name, [round(float(x),4) for x in pos])

    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.update()
    # Save a reproducible staging .blend (outside the open-source tree when run locally).
    staging = job.get("staging_blend")
    if staging:
        log("saving staging blend", staging)
        bpy.ops.wm.save_as_mainfile(filepath=staging)
    out = job["out_dag"]; Path(out).parent.mkdir(parents=True, exist_ok=True)
    r = bpy.ops.export_scene.dag(filepath=out, limits="Visible", normals=True, modifiers=True, mopt=False, orphans=False)
    size = Path(out).stat().st_size if Path(out).exists() else 0
    meshes = [o.name for o in bpy.context.scene.objects if o.type in ("MESH","CURVE")]
    textures = set()
    for m in bpy.data.materials:
        if m.users and hasattr(m, "dagormat"):
            try:
                t = str(m.dagormat.textures.tex0).strip()
                if t and "/" not in t and "\\" not in t and Path(t).suffix.lower() in (".tga", ".png", ".dds"):
                    textures.add(t)
            except Exception:
                pass
    result = {"ok": r == {"FINISHED"} and size > 0, "dag": out, "dag_size": size,
              "marker_count": len(made), "markers": made, "export_objects": len(meshes),
              "required_textures": sorted(textures), "source_kind": kind, "blender": bpy.app.version_string}
    print("WT_BUILD_RESULT " + json.dumps(result, ensure_ascii=False), flush=True)
except Exception:
    traceback.print_exc()
    print("WT_BUILD_RESULT " + json.dumps({"ok": False, "error": traceback.format_exc()}), flush=True)
    raise
