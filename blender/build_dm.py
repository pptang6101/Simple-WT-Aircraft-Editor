"""Generate a basic proxy collision DAG from the current build's staging .blend.

Not a semantic rig: one fitted fuse_dm primitive (box / sphere / ellipsoid)
plus the official layout of root and three wheel clipping points. The three
touchdown points may be supplied by the editor in model/editor coordinates.
"""
import bpy, addon_utils, json, sys, traceback, math
from pathlib import Path
from mathutils import Vector

def log(*a): print("[WT_DM]", *a, flush=True)
try:
    job=json.loads(Path(sys.argv[sys.argv.index("--")+1]).read_text(encoding="utf-8"))
    bpy.ops.wm.open_mainfile(filepath=job["staging_blend"])
    pts=[]
    for o in bpy.context.scene.objects:
        if o.type!="MESH": continue
        if o.get("wt_editor_emitter") or o.name in (job.get("markers") or []): continue
        pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    if not pts: raise ValueError("no visual mesh vertices/bounds found in staging blend")
    mn=Vector((min(p.x for p in pts),min(p.y for p in pts),min(p.z for p in pts)))
    mx=Vector((max(p.x for p in pts),max(p.y for p in pts),max(p.z for p in pts)))
    center=(mn+mx)/2; dims=mx-mn; margin=float(job.get("margin",1.03)); shape=job.get("shape","box")
    if shape not in ("box","sphere","ellipsoid"): raise ValueError("shape must be box/sphere/ellipsoid")
    manual_sizes=job.get("box_sizes") or {}
    if not isinstance(manual_sizes,dict): raise ValueError("box_sizes must be object")
    def manual_size(name):
        v=manual_sizes.get(name)
        if v is None: return None
        if not isinstance(v,list) or len(v)!=3: raise ValueError("manual size "+name+" needs [x,y,z] in metres")
        out=[float(x) for x in v]
        if any(not (0.02<=x<=1000) for x in out): raise ValueError("manual size "+name+" outside 0.02..1000 m")
        return out
    manual_centers=job.get("box_centers") or {}
    if not isinstance(manual_centers,dict): raise ValueError("box_centers must be object")
    def manual_center(name):
        v=manual_centers.get(name)
        if v is None: return None
        if not isinstance(v,list) or len(v)!=3: raise ValueError("manual center "+name+" needs [x,y,z] in metres")
        out=[float(x) for x in v]
        if any((not math.isfinite(x)) or abs(x)>1000 for x in out): raise ValueError("manual center "+name+" outside +/-1000 m")
        return out
    log("visual bounds min",list(mn),"max",list(mx),"shape",shape,"margin",margin)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("dag4blend", default_set=True)
    mat=bpy.data.materials.new("dynamic_null"); mat.use_nodes=True
    mat.dagormat.shader_class="dynamic_null"; mat.dagormat.sides=0
    volumes=[]
    fuse_mc=manual_center("fuse_dm");fuse_loc=Vector(fuse_mc) if fuse_mc is not None else center
    if shape=="box":
        bpy.ops.mesh.primitive_cube_add(size=1.0,location=fuse_loc)
        body=bpy.context.object; body.name="fuse_dm"; body.data.name="fuse_dm";default_size=[max(float(d)*margin,0.05) for d in dims];ms=manual_size("fuse_dm"); fsize=ms if ms is not None else default_size
        body.scale=tuple(fsize)
        volumes.append({"name":"fuse_dm","kind":"box","center":list(fuse_loc),"half":[x*0.5 for x in fsize],"manual":ms is not None or fuse_mc is not None,"manual_size":ms is not None,"manual_center":fuse_mc is not None})
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=1.0,location=fuse_loc)
        body=bpy.context.object; body.name="fuse_dm"; body.data.name="fuse_dm"
        r=max(dims)*0.5*margin
        body.scale=(r,r,r) if shape=="sphere" else tuple(max(float(d)*0.5*margin,0.025) for d in dims)
        radii=[r,r,r] if shape=="sphere" else [max(float(d)*0.5*margin,0.025) for d in dims];ms=manual_size("fuse_dm"); radii=[x*0.5 for x in ms] if ms is not None else radii
        body.scale=tuple(radii)
        volumes.append({"name":"fuse_dm","kind":"ellipsoid" if ms is not None else ("sphere" if shape=="sphere" else "ellipsoid"),"center":list(fuse_loc),"radii":radii,"manual":ms is not None or fuse_mc is not None,"manual_size":ms is not None,"manual_center":fuse_mc is not None})
    bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    body.data.materials.clear(); body.data.materials.append(mat)
    # A DM with only fuse_dm is NOT a safe minimal DM: the engine expects the
    # conventional aircraft part names and crashes in native code when they
    # are absent. Add the same legacy proxy set that was verified to load in
    # game, fitted proportionally to the current visual bounds.
    def add_dm_box(name, frac_center, frac_size):
        loc=(center.x+frac_center[0]*dims.x,center.y+frac_center[1]*dims.y,center.z+frac_center[2]*dims.z)
        mc=manual_center(name);loc=tuple(mc) if mc is not None else loc
        ms=manual_size(name);size=tuple(ms) if ms is not None else tuple(max(frac_size[i]*dims[i],0.05) for i in range(3))
        bpy.ops.mesh.primitive_cube_add(size=1.0,location=loc)
        o=bpy.context.object; o.name=name; o.data.name=name; o.scale=size
        bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
        o.data.materials.clear(); o.data.materials.append(mat)
        volumes.append({"name":name,"kind":"box","center":list(loc),"half":[float(s)*0.5 for s in size],"manual":ms is not None or mc is not None,"manual_size":ms is not None,"manual_center":mc is not None})
    legacy_parts=[
        ("engine1_dm",(-0.24,0.20,-0.22),(0.38,0.16,0.25)),("engine2_dm",(-0.24,-0.20,-0.22),(0.38,0.16,0.25)),
        ("tank1_dm",(0.10,0.0,-0.04),(0.46,0.22,0.26)),("pilot_dm",(0.09,0.0,0.38),(0.25,0.20,0.34)),
        ("wing_l_dm",(-0.12,0.30,0.20),(0.65,0.43,0.30)),("wing_r_dm",(-0.12,-0.30,0.20),(0.65,0.43,0.30)),
        ("gear_l_dm",(0.05,0.24,-0.65),(0.27,0.11,0.18)),("gear_r_dm",(0.05,-0.24,-0.65),(0.27,0.11,0.18)),
        ("gear_c_dm",(-0.32,0.0,-0.67),(0.24,0.10,0.16)),
    ]
    requested=[n for n in (job.get("part_names") or []) if isinstance(n,str) and n and n!="fuse_dm"]
    if requested:
        # One named proxy for every DamagePart in the inherited root. Positions
        # are coarse region heuristics, not semantic segmentation.
        def region_for(name):
            n=name.lower(); right=n.endswith("_r_dm") or "_r_" in n; left=n.endswith("_l_dm") or "_l_" in n; side=-1 if right else (1 if left else 0)
            digits="".join(ch for ch in n if ch.isdigit()); idx=int(digits or "1")
            if n.startswith("engine"): return (-0.24,0.20*side,-0.20),(0.32,0.18,0.25)
            if n.startswith("oil"): return (-0.16,0.23*side,-0.10),(0.16,0.10,0.16)
            if n.startswith("tank"):
                return ((-0.15+min(idx,11)*0.035),0.0,-0.03),(0.12,0.20,0.16)
            if n.startswith(("wing","spar","flap","slat","flaperon","aileron")):
                yy=0.30 if n.startswith("wing") or n.startswith("spar") else 0.36
                return (-0.12,side*yy,0.12),(0.48,0.32,0.20)
            if n.startswith(("tail","fin","rudder","elevator","stab")):
                return (-0.39,side*(0.08 if side else 0),0.22),(0.26,0.24,0.20)
            if n.startswith(("radar","electronic","optic","cover","cockpit")):
                return (0.27,0.0,0.26),(0.16,0.18,0.20)
            if n.startswith("pilot"): return (0.08,0.0,0.38),(0.24,0.20,0.30)
            if n.startswith("gear"): return ((-0.32 if n.startswith("gear_c") else 0.05),(side*0.24),-0.65),((0.24,0.10,0.16) if n.startswith("gear_c") else (0.27,0.11,0.18))
            return (0.0,side*0.15,0.0),(0.22,0.18,0.24)
        for name in requested:
            fc,fs=region_for(name); add_dm_box(name,fc,fs)
    else:
        for name,fc,fs in legacy_parts: add_dm_box(name,fc,fs)
    # Official DM clip-point layout: _Clip is always the scene root [0,0,0].
    # The three gear clips are pivots placed at wheel-ground contact points.
    # Suggested tricycle defaults are only a starting point; the editor may
    # override each coordinate for unusual models or belly landings.
    # Three-decimal coordinates are what the editor UI shows and sends on the
    # second (custom-clip) generation. Round defaults too so a plain one-click
    # generation reproduces the exact known-good compact DM hash.
    suggested={"L":tuple(round(v,3) for v in (float(center.x-0.12*dims.x),float(center.y+0.24*dims.y),float(mn.z))),
               "R":tuple(round(v,3) for v in (float(center.x-0.12*dims.x),float(center.y-0.24*dims.y),float(mn.z))),
               "C":tuple(round(v,3) for v in (float(center.x+0.30*dims.x),float(center.y),float(mn.z)))}
    supplied=job.get("clips") or {}; clips={}; use_custom=False
    for k,default in suggested.items():
        v=supplied.get(k)
        if v is None: clips[k]=default
        else:
            if len(v)!=3 or any(not isinstance(float(x),(int,float)) for x in v): raise ValueError("clip "+k+" needs 3 numeric coordinates")
            clips[k]=tuple(float(x) for x in v); use_custom=True
    def add_clip(name,loc):
        bpy.ops.mesh.primitive_cube_add(size=0.04,location=loc)
        o=bpy.context.object; o.name=name; o.data.name=name
        bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
        o.data.materials.clear(); o.data.materials.append(mat)
    add_clip("_Clip",(0.0,0.0,0.0))
    add_clip("_ClipLGear",clips["L"]); add_clip("_ClipRGear",clips["R"]); add_clip("_ClipCGear",clips["C"])
    bpy.ops.object.select_all(action="DESELECT"); bpy.context.view_layer.update()
    if job.get("out_blend"): bpy.ops.wm.save_as_mainfile(filepath=job["out_blend"])
    out=job["out_dag"]; Path(out).parent.mkdir(parents=True,exist_ok=True)
    r=bpy.ops.export_scene.dag(filepath=out,limits="Visible",normals=True,modifiers=True,mopt=False,orphans=False)
    result={"ok":r=={"FINISHED"} and Path(out).is_file() and Path(out).stat().st_size>0,
            "dag":out,"dag_size":Path(out).stat().st_size if Path(out).is_file() else 0,"shape":shape,"margin":margin,
            "bounds":{"min":list(mn),"max":list(mx),"size":list(dims)},"objects":[o.name for o in bpy.context.scene.objects],"volumes":volumes,
            "clips":clips,"clip_source":"custom" if use_custom else "suggested_tricycle",
            "blender":bpy.app.version_string}
    print("WT_DM_RESULT "+json.dumps(result,ensure_ascii=False),flush=True)
except Exception:
    traceback.print_exc(); print("WT_DM_RESULT "+json.dumps({"ok":False,"error":traceback.format_exc()}),flush=True); raise
