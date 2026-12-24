#!/usr/bin/env python3
r"""
diorama_render.py — Blender 5.2.5 LTS (bpy) JSON-driven 2.5D Cardboard-Standee-in-3D-Diorama Renderer.

Run via:
  blender --background --python diorama_render.py -- --scene scene.json --out render_silent.mp4
  blender --background --python diorama_render.py -- --scene scene.json --preview-frame 45 --out preview.png

Features:
- Supports 9:16 (1080x1920) and 16:9 (1920x1080)
- True 2.5D extruded cardboard standees (front art + kraft cardboard thickness + matte back + slotted wooden stand base)
- Miniature 3D tabletop diorama set with warm studio lighting + macro bokeh DOF
- Native 3D in-world signs (chalkboard, hanging_sign, table_card) with zero AI text garble
- Smooth motion-control camera pans/dollies/tilts with crisp shot cuts
- Cycles OptiX GPU, locked seed=42 (use_animated_seed=False), OpenImageDenoise ON, AgX color management
- Respects RENDERING.lock (KSTUDIO_LOCK, else ./outputs/RENDERING.lock) + <80C thermal guard
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Vector

def _lock_paths():
    env = os.environ.get("KSTUDIO_LOCK")
    paths = []
    if env:
        paths.append(Path(env))
    paths.extend([
        Path("RENDERING.lock"),
        Path("outputs") / "RENDERING.lock",
    ])
    seen = set()
    out = []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


LOCK_PATHS = _lock_paths()
OWN_LOCK = Path(os.environ.get("KSTUDIO_LOCK") or (Path("outputs") / "RENDERING.lock"))
DEFAULT_FONT_PATHS = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\bahnschrift.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    ap = argparse.ArgumentParser(description="Render 2.5D Cardboard Standee Diorama in Blender Cycles OptiX")
    ap.add_argument("--scene", required=True, help="Path to scene.json")
    ap.add_argument("--out", required=True, help="Output MP4 path (or PNG path when using --preview-frame)")
    ap.add_argument("--samples", type=int, default=0, help="Override Cycles samples (0 = use scene.json)")
    ap.add_argument("--res-scale", type=int, default=100, help="Resolution percentage (100 = full, 50 = half)")
    ap.add_argument("--preview-frame", type=int, default=-1, help="Render a single frame to PNG and exit")
    ap.add_argument("--frames-dir", default="", help="Optional directory for rendered PNG frames")
    ap.add_argument("--keep-frames", action="store_true", help="Keep PNG frames after encoding MP4")
    ap.add_argument("--save-blend", default="", help="Optional path to save .blend file for inspection")
    return ap.parse_args(argv)


def hex_to_linear_rgba(hex_str: str, alpha: float = 1.0):
    s = hex_str.strip().lstrip("#")
    r, g, b = int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0

    def srgb_to_lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (srgb_to_lin(r), srgb_to_lin(g), srgb_to_lin(b), alpha)


def get_gpu_temp() -> int:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return int(out.splitlines()[0].strip())
    except Exception:
        return 0


def thermal_guard(max_temp: int = 78):
    t = get_gpu_temp()
    if t >= max_temp:
        print(f"[thermal] GPU at {t}C (>= {max_temp}C), cooling 12s...", flush=True)
        time.sleep(12)


def load_font(custom_path: str = ""):
    candidates = ([custom_path] if custom_path else []) + DEFAULT_FONT_PATHS
    for p in candidates:
        if p and os.path.exists(p):
            try:
                return bpy.data.fonts.load(p)
            except Exception:
                pass
    return None


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def configure_cycles(scene, width: int, height: int, fps: int, samples: int, res_scale: int):
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = res_scale
    scene.render.fps = fps
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    # Configure OptiX GPU (fallback CUDA)
    prefs = bpy.context.preferences.addons["cycles"].preferences
    configured_gpu = False
    for backend in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = backend
            prefs.get_devices()
            gpu_found = False
            for d in prefs.devices:
                if d.type == backend:
                    d.use = True
                    gpu_found = True
                else:
                    d.use = False
            if gpu_found:
                configured_gpu = True
                print(f"[cycles] Enabled GPU backend: {backend}", flush=True)
                break
        except Exception as e:
            print(f"[cycles] Backend {backend} skipped: {e}", flush=True)

    scene.cycles.device = "GPU" if configured_gpu else "CPU"
    # LOCKED seed + OIDN denoiser + AgX
    scene.cycles.use_animated_seed = False
    scene.cycles.seed = 42
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.025
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 4
    scene.cycles.transparent_max_bounces = 8

    # AgX Color Management
    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        scene.view_settings.view_transform = "Filmic"
    for look_name in ("AgX - Medium High Contrast", "AgX - Punchy", "None"):
        try:
            scene.view_settings.look = look_name
            break
        except Exception:
            continue
    scene.view_settings.exposure = -0.15


# ---------------------- MATERIALS ----------------------

def make_matte_mat(name: str, hex_color: str, roughness: float = 0.72, noise_scale: float = 0.0, bump_strength: float = 0.05):
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Roughness"].default_value = roughness
    if noise_scale > 0:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = noise_scale
        noise.inputs["Detail"].default_value = 6.0
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = bump_strength
        bump.inputs["Distance"].default_value = 0.002
        nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_wood_mat(name: str, hex_a: str = "#B57845", hex_b: str = "#8C562B", roughness: float = 0.52, scale: float = 18.0):
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = roughness

    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.2, 6.0, 1.2)
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.inputs["Scale"].default_value = scale * 0.25
    wave.inputs["Distortion"].default_value = 2.2
    wave.inputs["Detail"].default_value = 4.0

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.15
    ramp.color_ramp.elements[0].color = hex_to_linear_rgba(hex_b)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = hex_to_linear_rgba(hex_a)

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.06
    bump.inputs["Distance"].default_value = 0.001

    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_kraft_cardboard_mat(name: str, hex_color: str = "#B98B5A"):
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.84

    tc = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 95.0
    noise.inputs["Detail"].default_value = 8.0

    base = hex_to_linear_rgba(hex_color)
    dark = (base[0] * 0.72, base[1] * 0.70, base[2] * 0.68, 1.0)
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = dark
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = base

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.14
    bump.inputs["Distance"].default_value = 0.0015

    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_emission_mat(name: str, hex_color: str, strength: float = 8.0):
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = hex_to_linear_rgba(hex_color)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def make_standee_art_mat(name: str, image_path: str, use_alpha: bool = False):
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.58
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.22

    img = bpy.data.images.load(image_path, check_existing=True)
    img.colorspace_settings.name = "sRGB"

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "EXTEND"

    # Subtle matte cardstock paper grain bump
    tc = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 180.0
    noise.inputs["Detail"].default_value = 5.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.03
    bump.inputs["Distance"].default_value = 0.0005

    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if use_alpha:
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


# ---------------------- GEOMETRY HELPERS ----------------------

def add_box(name: str, size: tuple, loc: tuple, rot_deg=(0, 0, 0), mat=None, bevel_w: float = 0.0, parent=None):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    if bevel_w > 0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel_w, segments=2, affect="EDGES")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = loc
    obj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
    if mat:
        obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    if parent:
        obj.parent = parent
    return obj


def add_cylinder(name: str, radius: float, depth: float, loc: tuple, rot_deg=(0, 0, 0), segments: int = 32, mat=None, bevel_w: float = 0.0, parent=None):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=radius, radius2=radius, depth=depth)
    if bevel_w > 0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel_w, segments=2, affect="EDGES")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = loc
    obj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
    if mat:
        obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    if parent:
        obj.parent = parent
    return obj


# ---------------------- 2.5D CARDBOARD STANDEE ----------------------

def build_standee(cfg: dict, scene_dir: Path, fps: int):
    sid = cfg["id"]
    img_path = Path(cfg["image_path"])
    if not img_path.is_absolute():
        img_path = (scene_dir / img_path).resolve()
    if not img_path.exists():
        raise FileNotFoundError(f"Standee image not found: {img_path}")

    contour_path = img_path.with_suffix(".contour.json")
    height_m = float(cfg.get("height_m", 0.19))
    thickness_m = float(cfg.get("thickness_mm", 5.5)) / 1000.0
    edge_color = cfg.get("edge_color", "#B98B5A")
    base_slot = bool(cfg.get("base_slot", True))
    pos = cfg.get("pos", [0.0, 0.0, 0.0])
    rot_z_deg = float(cfg.get("rot_z_deg", 0.0))

    # Root empty at standee floor contact point
    root = bpy.data.objects.new(f"StandeeRoot_{sid}", None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.03
    root.location = (float(pos[0]), float(pos[1]), float(pos[2]))
    root.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    bpy.context.collection.objects.link(root)

    mat_kraft = make_kraft_cardboard_mat(f"Kraft_{sid}", edge_color)
    mat_back = make_kraft_cardboard_mat(f"KraftBack_{sid}", edge_color)

    base_z_lift = 0.006 if base_slot else 0.0
    standee_w = height_m * 0.72

    if contour_path.exists():
        meta = json.loads(contour_path.read_text(encoding="utf-8"))
        aspect = float(meta.get("aspect", 0.72))
        standee_w = height_m * aspect
        uv_poly = meta.get("contour_uv", [])

        # Deduplicate consecutive close vertices
        clean_uv = []
        for pt in uv_poly:
            u, v = float(pt[0]), float(pt[1])
            if not clean_uv or math.hypot(u - clean_uv[-1][0], v - clean_uv[-1][1]) > 0.002:
                clean_uv.append((u, v))
        if len(clean_uv) > 2 and math.hypot(clean_uv[0][0] - clean_uv[-1][0], clean_uv[0][1] - clean_uv[-1][1]) < 0.002:
            clean_uv.pop()

        mat_front = make_standee_art_mat(f"StandeeArt_{sid}", str(img_path), use_alpha=False)

        # Build exact 2D curve silhouette and extrude natively (handles arbitrary concave silhouettes with zero artifacts!)
        curve_data = bpy.data.curves.new(name=f"StandeeCurve_{sid}", type="CURVE")
        curve_data.dimensions = "2D"
        curve_data.fill_mode = "BOTH"
        curve_data.extrude = thickness_m * 0.5
        curve_data.bevel_depth = min(0.0005, thickness_m * 0.08)
        curve_data.bevel_resolution = 1

        spline = curve_data.splines.new("POLY")
        spline.points.add(len(clean_uv) - 1)
        for i, (u, v) in enumerate(clean_uv):
            x = (u - 0.5) * standee_w
            y = v * height_m + base_z_lift
            spline.points[i].co = (x, y, 0.0, 1.0)
        spline.use_cyclic_u = True

        curve_obj = bpy.data.objects.new(f"StandeeBoard_{sid}", curve_data)
        bpy.context.collection.objects.link(curve_obj)
        # Rotate +90 deg around X so curve XY stands upright in world XZ, front facing -Y
        curve_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)

        # Convert extruded 2D curve to clean mesh and bake rotation
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = curve_obj.evaluated_get(depsgraph)
        mesh = bpy.data.meshes.new_from_object(eval_obj)
        # Remove temporary curve object and replace with baked mesh object
        bpy.data.objects.remove(curve_obj, do_unlink=True)
        bpy.data.curves.remove(curve_data, do_unlink=True)

        # Transform mesh vertices from curve local XY+Z into world XZ+Y (X->X, Y->Z, Z->-Y)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        for vert in bm.verts:
            vx, vy, vz = vert.co.x, vert.co.y, vert.co.z
            vert.co = Vector((vx, -vz, vy))
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

        uv_layer = bm.loops.layers.uv.verify()
        for face in bm.faces:
            ny = face.normal.y
            if ny < -0.75:
                # Front face facing camera (-Y)
                face.material_index = 0
                for loop in face.loops:
                    co = loop.vert.co
                    u = (co.x / standee_w) + 0.5
                    v = (co.z - base_z_lift) / height_m
                    loop[uv_layer].uv = (u, v)
            elif ny > 0.75:
                # Back cardboard face (+Y)
                face.material_index = 2
                for loop in face.loops:
                    loop[uv_layer].uv = (0.5, 0.5)
            else:
                # Extruded kraft-cardboard side rim
                face.material_index = 1
                for loop in face.loops:
                    loop[uv_layer].uv = (0.5, 0.5)

        bm.to_mesh(mesh)
        bm.free()

        mesh.materials.append(mat_front)
        mesh.materials.append(mat_kraft)
        mesh.materials.append(mat_back)

        board_obj = bpy.data.objects.new(f"StandeeBoard_{sid}", mesh)
        bpy.context.collection.objects.link(board_obj)
        board_obj.parent = root
    else:
        # Fallback: alpha-clipped multi-slice cardboard stack for arbitrary PNGs
        img = bpy.data.images.load(str(img_path), check_existing=True)
        aspect = img.size[0] / max(1, img.size[1])
        standee_w = height_m * aspect
        mat_front = make_standee_art_mat(f"StandeeArt_{sid}", str(img_path), use_alpha=True)
        slices = 6
        for s_idx in range(slices):
            y_off = -thickness_m * 0.5 + (thickness_m * s_idx / (slices - 1))
            m = bpy.data.meshes.new(f"StandeeSlice_{sid}_{s_idx}")
            bm = bmesh.new()
            uv_layer = bm.loops.layers.uv.new("UVMap")
            v0 = bm.verts.new((-standee_w * 0.5, y_off, base_z_lift))
            v1 = bm.verts.new((standee_w * 0.5, y_off, base_z_lift))
            v2 = bm.verts.new((standee_w * 0.5, y_off, base_z_lift + height_m))
            v3 = bm.verts.new((-standee_w * 0.5, y_off, base_z_lift + height_m))
            face = bm.faces.new([v0, v1, v2, v3])
            uvs = [(0, 0), (1, 0), (1, 1), (0, 1)]
            for loop, uv in zip(face.loops, uvs):
                loop[uv_layer].uv = uv
            bm.to_mesh(m)
            bm.free()
            m.materials.append(mat_front if s_idx == 0 else mat_kraft)
            o = bpy.data.objects.new(f"StandeeSlice_{sid}_{s_idx}", m)
            bpy.context.collection.objects.link(o)
            o.parent = root

    # Slotted wooden stand base (matching reference video!)
    if base_slot:
        wood_base_mat = make_wood_mat(f"StandBaseWood_{sid}", "#C8955A", "#9B6A37", roughness=0.48, scale=26.0)
        slot_dark_mat = make_matte_mat(f"StandSlotDark_{sid}", "#2B1B10", roughness=0.9)
        base_r = max(0.032, min(0.068, standee_w * 0.36))
        base_h = 0.0085
        disc = add_cylinder(
            f"StandBase_{sid}",
            radius=base_r,
            depth=base_h,
            loc=(0.0, 0.0, base_h * 0.5),
            segments=40,
            mat=wood_base_mat,
            bevel_w=0.0014,
            parent=root,
        )
        disc.scale = (1.0, 0.68, 1.0)
        # Recessed dark slot strip along standee foot line
        add_box(
            f"StandSlot_{sid}",
            size=(base_r * 1.45, thickness_m + 0.002, 0.0022),
            loc=(0.0, 0.0, base_h - 0.0004),
            mat=slot_dark_mat,
            parent=root,
        )

    # Animate standee entry
    enter_sec = float(cfg.get("enter_sec", 0.0))
    anim = cfg.get("anim", "pop_up")
    apply_entry_animation(root, enter_sec, anim, fps, base_loc=Vector((pos[0], pos[1], pos[2])))
    return root


# ---------------------- ENTRY ANIMATIONS ----------------------

def iter_action_fcurves(action):
    if hasattr(action, "fcurves"):
        yield from action.fcurves
        return
    # Blender 5.x layered/slotted Actions API
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            for cb in getattr(strip, "channelbags", []):
                yield from getattr(cb, "fcurves", [])


def set_keyframe(obj, data_path: str, frame: float, interp: str = "BEZIER"):
    obj.keyframe_insert(data_path=data_path, frame=frame)
    if obj.animation_data and obj.animation_data.action:
        for fc in iter_action_fcurves(obj.animation_data.action):
            if fc.data_path == data_path:
                for kp in fc.keyframe_points:
                    if abs(kp.co.x - frame) < 0.01:
                        kp.interpolation = interp


def apply_entry_animation(obj, enter_sec: float, anim: str, fps: int, base_loc: Vector, base_rot=(0.0, 0.0, 0.0)):
    f0 = max(1, int(round(enter_sec * fps)) + 1)
    if anim == "static" or enter_sec <= 0.0 and anim == "none":
        return

    if anim == "pop_up":
        if f0 > 1:
            obj.scale = (0.001, 0.001, 0.001)
            set_keyframe(obj, "scale", 1, "CONSTANT")
            set_keyframe(obj, "scale", f0 - 1, "CONSTANT")
        obj.scale = (0.001, 0.001, 0.001)
        set_keyframe(obj, "scale", f0, "BEZIER")
        obj.scale = (1.09, 1.09, 1.12)
        set_keyframe(obj, "scale", f0 + int(round(0.20 * fps)), "BEZIER")
        obj.scale = (0.97, 0.97, 0.96)
        set_keyframe(obj, "scale", f0 + int(round(0.30 * fps)), "BEZIER")
        obj.scale = (1.0, 1.0, 1.0)
        set_keyframe(obj, "scale", f0 + int(round(0.40 * fps)), "BEZIER")

    elif anim == "drop_in":
        hi = Vector((base_loc.x, base_loc.y, base_loc.z + 0.48))
        if f0 > 1:
            obj.location = hi
            set_keyframe(obj, "location", 1, "CONSTANT")
            set_keyframe(obj, "location", f0 - 1, "CONSTANT")
        obj.location = hi
        set_keyframe(obj, "location", f0, "BEZIER")
        obj.location = base_loc
        set_keyframe(obj, "location", f0 + int(round(0.22 * fps)), "BEZIER")
        obj.location = Vector((base_loc.x, base_loc.y, base_loc.z + 0.018))
        set_keyframe(obj, "location", f0 + int(round(0.30 * fps)), "BEZIER")
        obj.location = base_loc
        set_keyframe(obj, "location", f0 + int(round(0.38 * fps)), "BEZIER")

    elif anim == "slide_in":
        off = Vector((base_loc.x - 0.42, base_loc.y, base_loc.z))
        if f0 > 1:
            obj.location = off
            set_keyframe(obj, "location", 1, "CONSTANT")
            set_keyframe(obj, "location", f0 - 1, "CONSTANT")
        obj.location = off
        set_keyframe(obj, "location", f0, "BEZIER")
        obj.location = Vector((base_loc.x + 0.015, base_loc.y, base_loc.z))
        set_keyframe(obj, "location", f0 + int(round(0.28 * fps)), "BEZIER")
        obj.location = base_loc
        set_keyframe(obj, "location", f0 + int(round(0.40 * fps)), "BEZIER")

    elif anim == "swing_in":
        hi = Vector((base_loc.x, base_loc.y, base_loc.z + 0.42))
        if f0 > 1:
            obj.location = hi
            set_keyframe(obj, "location", 1, "CONSTANT")
            set_keyframe(obj, "location", f0 - 1, "CONSTANT")
        obj.location = hi
        set_keyframe(obj, "location", f0, "BEZIER")
        obj.location = base_loc
        set_keyframe(obj, "location", f0 + int(round(0.26 * fps)), "BEZIER")

        rx, ry, rz = obj.rotation_euler
        obj.rotation_euler = (rx + math.radians(14), ry, rz)
        set_keyframe(obj, "rotation_euler", f0, "BEZIER")
        obj.rotation_euler = (rx - math.radians(7), ry, rz)
        set_keyframe(obj, "rotation_euler", f0 + int(round(0.36 * fps)), "BEZIER")
        obj.rotation_euler = (rx + math.radians(3), ry, rz)
        set_keyframe(obj, "rotation_euler", f0 + int(round(0.52 * fps)), "BEZIER")
        obj.rotation_euler = (rx, ry, rz)
        set_keyframe(obj, "rotation_euler", f0 + int(round(0.68 * fps)), "BEZIER")


# ---------------------- NATIVE 3D IN-WORLD SIGNS ----------------------

def add_3d_text(name: str, text: str, loc: tuple, size: float, mat, font=None, extrude: float = 0.0008, align_x="CENTER", align_y="CENTER", parent=None, rot_deg=(90, 0, 0)):
    curve = bpy.data.curves.new(type="FONT", name=f"TextCurve_{name}")
    curve.body = text
    curve.size = size
    curve.extrude = extrude
    curve.align_x = align_x
    curve.align_y = align_y
    curve.space_line = 1.15
    if font:
        curve.font = font
    obj = bpy.data.objects.new(name, curve)
    obj.location = loc
    obj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    if parent:
        obj.parent = parent
    return obj


def build_sign(cfg: dict, fps: int, font):
    sid = cfg["id"]
    style = cfg.get("style", "chalkboard")
    title = cfg.get("title", "")
    body = cfg.get("text", "")
    pos = cfg.get("pos", [0.0, 0.1, 0.1])
    rot_z_deg = float(cfg.get("rot_z_deg", 0.0))
    width = float(cfg.get("width_m", 0.22))
    height = float(cfg.get("height_m", 0.14))
    enter_sec = float(cfg.get("enter_sec", 0.0))
    anim = cfg.get("anim", "static")

    root = bpy.data.objects.new(f"SignRoot_{sid}", None)
    root.location = (float(pos[0]), float(pos[1]), float(pos[2]))
    root.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    bpy.context.collection.objects.link(root)

    if style == "chalkboard":
        bg_hex = cfg.get("bg_color", "#19352E")
        text_hex = cfg.get("text_color", "#F5F2E8")
        accent_hex = cfg.get("accent_color", "#F0B44C")
        board_mat = make_matte_mat(f"ChalkBg_{sid}", bg_hex, roughness=0.88, noise_scale=120.0, bump_strength=0.04)
        frame_mat = make_wood_mat(f"ChalkFrame_{sid}", "#C99357", "#976432", roughness=0.48)
        text_mat = make_matte_mat(f"ChalkText_{sid}", text_hex, roughness=0.75)
        accent_mat = make_matte_mat(f"ChalkAccent_{sid}", accent_hex, roughness=0.55)

        t = 0.008
        fw = 0.011
        # Board panel
        add_box(f"ChalkBoard_{sid}", (width, t, height), (0, 0, height * 0.5 + 0.012), mat=board_mat, parent=root)
        # 4 Wooden frame bars
        add_box(f"ChalkTop_{sid}", (width + fw * 2, t + 0.005, fw), (0, 0, height + 0.012 + fw * 0.5), mat=frame_mat, bevel_w=0.001, parent=root)
        add_box(f"ChalkBot_{sid}", (width + fw * 2, t + 0.005, fw), (0, 0, 0.012 - fw * 0.5), mat=frame_mat, bevel_w=0.001, parent=root)
        add_box(f"ChalkL_{sid}", (fw, t + 0.005, height), (-width * 0.5 - fw * 0.5, 0, height * 0.5 + 0.012), mat=frame_mat, bevel_w=0.001, parent=root)
        add_box(f"ChalkR_{sid}", (fw, t + 0.005, height), (width * 0.5 + fw * 0.5, 0, height * 0.5 + 0.012), mat=frame_mat, bevel_w=0.001, parent=root)
        # Two little wooden feet
        for sx in (-1, 1):
            add_box(f"ChalkFoot_{sid}_{sx}", (0.014, 0.036, 0.012), (sx * width * 0.34, 0, 0.006), mat=frame_mat, bevel_w=0.001, parent=root)

        if title:
            add_3d_text(
                f"ChalkTitle_{sid}", title,
                loc=(0, -t * 0.5 - 0.0012, height * 0.74 + 0.012),
                size=float(cfg.get("title_size", 0.022)),
                mat=accent_mat, font=font, extrude=0.0008, parent=root,
            )
            # Subtle divider bar
            add_box(f"ChalkDiv_{sid}", (width * 0.72, 0.001, 0.0022), (0, -t * 0.5 - 0.0008, height * 0.59 + 0.012), mat=accent_mat, parent=root)
        if body:
            z_body = (height * 0.36 + 0.012) if title else (height * 0.5 + 0.012)
            add_3d_text(
                f"ChalkBody_{sid}", body,
                loc=(0, -t * 0.5 - 0.0012, z_body),
                size=float(cfg.get("text_size", 0.019)),
                mat=text_mat, font=font, extrude=0.0007, parent=root,
            )

    elif style == "hanging_sign":
        bg_hex = cfg.get("bg_color", "#F6CF69")
        text_hex = cfg.get("text_color", "#B52518")
        title_hex = cfg.get("title_color", "#261B12")
        card_mat = make_matte_mat(f"HangBg_{sid}", bg_hex, roughness=0.62, noise_scale=150.0, bump_strength=0.02)
        kraft_mat = make_kraft_cardboard_mat(f"HangKraft_{sid}", "#B98B5A")
        cord_mat = make_matte_mat(f"HangCord_{sid}", "#2B2623", roughness=0.7)
        text_mat = make_matte_mat(f"HangText_{sid}", text_hex, roughness=0.45)
        title_mat = make_matte_mat(f"HangTitle_{sid}", title_hex, roughness=0.45)

        t = 0.0055
        # Kraft cardboard backing + colored front placard
        add_box(f"HangBack_{sid}", (width, t, height), (0, 0.0006, 0), mat=kraft_mat, bevel_w=0.0008, parent=root)
        add_box(f"HangFace_{sid}", (width - 0.003, 0.0015, height - 0.003), (0, -t * 0.5, 0), mat=card_mat, parent=root)
        # Two vertical hanging cords extending up out of frame
        for sx in (-1, 1):
            add_cylinder(f"HangCord_{sid}_{sx}", radius=0.0011, depth=0.65, loc=(sx * width * 0.36, 0, height * 0.5 + 0.325), segments=10, mat=cord_mat, parent=root)

        if title:
            add_3d_text(
                f"HangTitle_{sid}", title,
                loc=(0, -t * 0.5 - 0.0014, height * 0.24),
                size=float(cfg.get("title_size", 0.015)),
                mat=title_mat, font=font, extrude=0.0006, parent=root,
            )
        if body:
            z_b = (-height * 0.14) if title else 0.0
            add_3d_text(
                f"HangBody_{sid}", body,
                loc=(0, -t * 0.5 - 0.0014, z_b),
                size=float(cfg.get("text_size", 0.024)),
                mat=text_mat, font=font, extrude=0.0009, parent=root,
            )

    elif style == "table_card":
        bg_hex = cfg.get("bg_color", "#F7F4EC")
        text_hex = cfg.get("text_color", "#1D1D1F")
        accent_hex = cfg.get("accent_color", "#C84B31")
        card_mat = make_matte_mat(f"TableCardBg_{sid}", bg_hex, roughness=0.58)
        wood_mat = make_wood_mat(f"TableCardWood_{sid}", "#C38D52", "#8E5C2D", roughness=0.48)
        text_mat = make_matte_mat(f"TableCardText_{sid}", text_hex, roughness=0.45)
        accent_mat = make_matte_mat(f"TableCardAccent_{sid}", accent_hex, roughness=0.45)

        # Small wooden holder block on floor
        add_box(f"CardHolder_{sid}", (width * 0.92, 0.024, 0.012), (0, 0, 0.006), mat=wood_mat, bevel_w=0.0015, parent=root)
        # Slightly tilted card sitting in wooden block
        card_pivot = bpy.data.objects.new(f"CardPivot_{sid}", None)
        card_pivot.location = (0, 0, 0.010)
        card_pivot.rotation_euler = (math.radians(-12), 0, 0)
        bpy.context.collection.objects.link(card_pivot)
        card_pivot.parent = root

        add_box(f"CardBoard_{sid}", (width, 0.0035, height), (0, 0, height * 0.5), mat=card_mat, bevel_w=0.0006, parent=card_pivot)
        # Top accent stripe
        add_box(f"CardStripe_{sid}", (width - 0.004, 0.0042, height * 0.14), (0, -0.0002, height * 0.88), mat=accent_mat, parent=card_pivot)
        if title:
            add_3d_text(
                f"CardTitle_{sid}", title,
                loc=(0, -0.0024, height * 0.62),
                size=float(cfg.get("title_size", 0.013)),
                mat=accent_mat, font=font, extrude=0.0005, parent=card_pivot,
            )
        if body:
            z_b = (height * 0.34) if title else (height * 0.45)
            add_3d_text(
                f"CardBody_{sid}", body,
                loc=(0, -0.0024, z_b),
                size=float(cfg.get("text_size", 0.015)),
                mat=text_mat, font=font, extrude=0.0006, parent=card_pivot,
            )

    apply_entry_animation(root, enter_sec, anim, fps, base_loc=Vector((pos[0], pos[1], pos[2])))
    return root


# ---------------------- MINIATURE 3D DIORAMA SET ----------------------

def build_diorama_set(set_cfg: dict):
    wall_hex = set_cfg.get("wall_color", "#1E4D45")
    floor_a = set_cfg.get("floor_color", "#B97D4B")
    floor_b = set_cfg.get("floor_color_dark", "#8B582F")
    side_wall_hex = set_cfg.get("side_wall_color", "#2B3A42")
    dark_studio = set_cfg.get("studio_bg_color", "#060608")

    # Dark studio world void (matches reference tabletop macro aesthetic)
    world = bpy.data.worlds.new("DioramaStudioWorld")
    bpy.context.scene.world = world
    if not world.use_nodes:
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = hex_to_linear_rgba(dark_studio)
    bg.inputs["Strength"].default_value = 0.08

    floor_mat = make_wood_mat("DioramaFloor", floor_a, floor_b, roughness=0.46, scale=14.0)
    trim_mat = make_wood_mat("DioramaTrim", "#C99357", "#946130", roughness=0.48, scale=22.0)
    wall_mat = make_matte_mat("DioramaWall", wall_hex, roughness=0.82, noise_scale=65.0, bump_strength=0.03)
    side_mat = make_matte_mat("DioramaSideWall", side_wall_hex, roughness=0.84, noise_scale=65.0, bump_strength=0.03)
    dark_table_mat = make_matte_mat("StudioTable", "#141210", roughness=0.55)

    # Outer dark studio tabletop
    add_box("StudioTable", (3.2, 2.4, 0.04), (0.0, 0.1, -0.036), mat=dark_table_mat)

    # Miniature diorama wooden stage floor (slightly raised tabletop stage)
    stage_w, stage_d, stage_h = 0.96, 0.58, 0.016
    add_box("StageFloor", (stage_w, stage_d, stage_h), (0.0, 0.04, -stage_h * 0.5), mat=floor_mat, bevel_w=0.002)

    # Back diorama wall + wooden baseboard + top cornice
    wall_y = 0.31
    wall_h = 0.52
    add_box("BackWall", (stage_w, 0.022, wall_h), (0.0, wall_y, wall_h * 0.5), mat=wall_mat)
    add_box("Baseboard", (stage_w, 0.014, 0.022), (0.0, wall_y - 0.015, 0.011), mat=trim_mat, bevel_w=0.001)
    add_box("TopTrim", (stage_w + 0.016, 0.030, 0.018), (0.0, wall_y, wall_h + 0.006), mat=trim_mat, bevel_w=0.0015)

    # Optional left return wing wall for rich 3D miniature depth
    if set_cfg.get("side_wall", True):
        add_box("LeftWingWall", (0.020, stage_d * 0.72, wall_h), (-stage_w * 0.5 + 0.01, 0.11, wall_h * 0.5), mat=side_mat)

    # Floating oak shelves on back wall with colorful miniature workshop props (great macro bokeh!)
    if set_cfg.get("shelves", True):
        prop_colors = ["#E05A47", "#F2B84B", "#4B9CD3", "#F4EFE6", "#D97B48", "#65A383", "#E8C589"]
        prop_mats = [make_matte_mat(f"MiniProp_{i}", c, roughness=0.45) for i, c in enumerate(prop_colors)]

        shelf_specs = [
            (-0.24, wall_y - 0.042, 0.30, 0.30),
            (-0.24, wall_y - 0.042, 0.39, 0.26),
            (0.26, wall_y - 0.042, 0.34, 0.26),
        ]
        for idx, (sx, sy, sz, sw) in enumerate(shelf_specs):
            add_box(f"Shelf_{idx}", (sw, 0.056, 0.010), (sx, sy, sz), mat=trim_mat, bevel_w=0.001)
            # Populate miniature jars/cans/blocks along shelf
            n_items = 5
            for j in range(n_items):
                px = sx - sw * 0.38 + (sw * 0.76) * (j / max(1, n_items - 1))
                pm = prop_mats[(idx * 3 + j) % len(prop_mats)]
                if (idx + j) % 2 == 0:
                    h = 0.026 + 0.012 * ((j * 7 + idx) % 3)
                    r = 0.009 + 0.002 * (j % 2)
                    add_cylinder(f"ShelfJar_{idx}_{j}", r, h, (px, sy - 0.004, sz + 0.005 + h * 0.5), segments=18, mat=pm, bevel_w=0.0008)
                else:
                    h = 0.024 + 0.010 * ((j + idx) % 3)
                    w = 0.018 + 0.006 * (j % 2)
                    add_box(f"ShelfBox_{idx}_{j}", (w, 0.022, h), (px, sy - 0.004, sz + 0.005 + h * 0.5), rot_deg=(0, 0, (j - 2) * 5), mat=pm, bevel_w=0.001)

    # Miniature workshop counter on far left background
    if set_cfg.get("workbench", True):
        counter_mat = make_matte_mat("MiniCounterBody", "#2E5E54", roughness=0.72)
        add_box("MiniCounter", (0.24, 0.11, 0.095), (-0.31, 0.21, 0.0475), mat=counter_mat, bevel_w=0.0015)
        add_box("MiniCounterTop", (0.26, 0.125, 0.010), (-0.31, 0.21, 0.098), mat=trim_mat, bevel_w=0.0015)
        # Cute miniature potted plant on counter
        pot_mat = make_matte_mat("MiniPot", "#C86240", roughness=0.68)
        leaf_mat = make_matte_mat("MiniLeaf", "#3E7A4A", roughness=0.62)
        add_cylinder("PlantPot", 0.018, 0.026, (-0.38, 0.19, 0.116), segments=20, mat=pot_mat, bevel_w=0.001)
        for k in range(5):
            ang = k * (2 * math.pi / 5)
            add_box(
                f"PlantLeaf_{k}", (0.014, 0.006, 0.028),
                (-0.38 + math.cos(ang) * 0.010, 0.19 + math.sin(ang) * 0.010, 0.138),
                rot_deg=(24 * math.sin(ang), -24 * math.cos(ang), math.degrees(ang)),
                mat=leaf_mat, bevel_w=0.001,
            )

    # Hanging miniature pendant lamp (warm practical accent!)
    if set_cfg.get("lamp_on", True):
        shade_mat = make_matte_mat("LampShade", "#C94832", roughness=0.42)
        cord_mat = make_matte_mat("LampCord", "#1B1B1B", roughness=0.7)
        bulb_mat = make_emission_mat("LampBulb", "#FFD79A", strength=18.0)

        lx, ly, lz = 0.24, 0.15, 0.36
        add_cylinder("LampCord", 0.0016, 0.32, (lx, ly, lz + 0.17), segments=10, mat=cord_mat)
        # Conical lamp shade
        mesh = bpy.data.meshes.new("LampShadeMesh")
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=32, radius1=0.044, radius2=0.014, depth=0.036)
        bm.to_mesh(mesh)
        bm.free()
        shade = bpy.data.objects.new("LampShade", mesh)
        shade.location = (lx, ly, lz)
        shade.data.materials.append(shade_mat)
        bpy.context.collection.objects.link(shade)

        # Glowing bulb sphere
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.011, location=(lx, ly, lz - 0.014))
        bulb = bpy.context.active_object
        bulb.name = "LampBulb"
        bulb.data.materials.append(bulb_mat)

        # Practical warm point light
        pl_data = bpy.data.lights.new("PracticalLampLight", type="POINT")
        pl_data.energy = 6.5
        pl_data.color = (1.0, 0.80, 0.54)
        pl_data.shadow_soft_size = 0.035
        pl = bpy.data.objects.new("PracticalLampLight", pl_data)
        pl.location = (lx, ly, lz - 0.032)
        bpy.context.collection.objects.link(pl)

    # Warm distant studio bokeh orbs behind/above stage edge for creamy macro DOF
    if set_cfg.get("bokeh_orbs", True):
        orb_mat_a = make_emission_mat("BokehOrbWarm", "#FFC876", strength=10.0)
        orb_mat_b = make_emission_mat("BokehOrbAmber", "#FF9A52", strength=7.0)
        orb_coords = [
            (-0.34, 0.28, 0.44, 0.008, orb_mat_a),
            (-0.10, 0.28, 0.46, 0.007, orb_mat_b),
            (0.12, 0.28, 0.45, 0.009, orb_mat_a),
            (0.36, 0.28, 0.43, 0.008, orb_mat_b),
        ]
        for idx, (ox, oy, oz, r, om) in enumerate(orb_coords):
            bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=10, radius=r, location=(ox, oy, oz))
            o = bpy.context.active_object
            o.name = f"BokehOrb_{idx}"
            o.data.materials.append(om)


# ---------------------- STUDIO LIGHTING ----------------------

def build_studio_lighting():
    # 1. Warm physical Key Light (top-front-left, casts crisp-soft standee shadows on floor & wall)
    key_data = bpy.data.lights.new("StudioKey", type="AREA")
    key_data.shape = "RECTANGLE"
    key_data.size = 0.42
    key_data.size_y = 0.36
    key_data.energy = 22.0
    key_data.color = (1.0, 0.91, 0.78)
    key = bpy.data.objects.new("StudioKey", key_data)
    key.location = (-0.48, -0.56, 0.62)
    key.rotation_euler = (math.radians(52), 0.0, math.radians(-38))
    bpy.context.collection.objects.link(key)

    # 2. Gentle Cool-Neutral Fill (right side, keeps shadows rich but readable)
    fill_data = bpy.data.lights.new("StudioFill", type="AREA")
    fill_data.shape = "RECTANGLE"
    fill_data.size = 0.55
    fill_data.size_y = 0.45
    fill_data.energy = 4.2
    fill_data.color = (0.86, 0.93, 1.0)
    fill = bpy.data.objects.new("StudioFill", fill_data)
    fill.location = (0.62, -0.44, 0.38)
    fill.rotation_euler = (math.radians(66), 0.0, math.radians(52))
    bpy.context.collection.objects.link(fill)

    # 3. Warm Rim / Edge Light (top-back-right, catches extruded kraft cardboard edges!)
    rim_data = bpy.data.lights.new("StudioRim", type="AREA")
    rim_data.shape = "RECTANGLE"
    rim_data.size = 0.50
    rim_data.size_y = 0.20
    rim_data.energy = 15.0
    rim_data.color = (1.0, 0.84, 0.62)
    rim = bpy.data.objects.new("StudioRim", rim_data)
    rim.location = (0.28, 0.22, 0.58)
    rim.rotation_euler = (math.radians(-48), 0.0, math.radians(155))
    bpy.context.collection.objects.link(rim)


# ---------------------- MOTION-CONTROL CAMERA ----------------------

def build_camera(shots: list, fps: int):
    target = bpy.data.objects.new("CamTarget", None)
    target.empty_display_type = "SPHERE"
    target.empty_display_size = 0.025
    bpy.context.collection.objects.link(target)

    cam_data = bpy.data.cameras.new("DioramaCamera")
    cam_data.clip_start = 0.01
    cam_data.clip_end = 25.0
    cam_data.sensor_width = 36.0
    cam_data.dof.use_dof = True
    cam_data.dof.focus_object = target
    cam_data.dof.aperture_blades = 7

    cam = bpy.data.objects.new("DioramaCamera", cam_data)
    bpy.context.collection.objects.link(cam)
    bpy.context.scene.camera = cam

    track = cam.constraints.new(type="TRACK_TO")
    track.target = target
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

    # Keyframe each shot cleanly: crisp instant cut at shot start, smooth cubic motion inside shot
    for s_idx, shot in enumerate(shots):
        f_start = max(1, int(round(float(shot["start_sec"]) * fps)) + 1)
        f_end = max(f_start + 1, int(round(float(shot["end_sec"]) * fps)))

        c_from = tuple(float(v) for v in shot["cam_from"])
        c_to = tuple(float(v) for v in shot["cam_to"])
        t_from = tuple(float(v) for v in shot["target_from"])
        t_to = tuple(float(v) for v in shot["target_to"])
        lens = float(shot.get("lens_mm", 55.0))
        fstop = float(shot.get("fstop", 2.4))

        # Start keyframe
        cam.location = c_from
        target.location = t_from
        cam_data.lens = lens
        cam_data.dof.aperture_fstop = fstop

        set_keyframe(cam, "location", f_start, "BEZIER")
        set_keyframe(target, "location", f_start, "BEZIER")
        cam_data.keyframe_insert(data_path="lens", frame=f_start)
        cam_data.dof.keyframe_insert(data_path="aperture_fstop", frame=f_start)

        # End keyframe (CONSTANT after end so next shot cuts cleanly on f_next without smear!)
        cam.location = c_to
        target.location = t_to
        cam_data.lens = lens
        cam_data.dof.aperture_fstop = fstop

        set_keyframe(cam, "location", f_end, "CONSTANT")
        set_keyframe(target, "location", f_end, "CONSTANT")
        cam_data.keyframe_insert(data_path="lens", frame=f_end)
        cam_data.dof.keyframe_insert(data_path="aperture_fstop", frame=f_end)

    return cam, target


# ---------------------- MAIN ----------------------

def main():
    args = parse_args()
    scene_path = Path(args.scene).resolve()
    scene_dir = scene_path.parent
    cfg = json.loads(scene_path.read_text(encoding="utf-8"))

    # Check RENDERING.lock before touching RTX 5080
    for lp in LOCK_PATHS:
        if lp.exists():
            raise RuntimeError(f"Aborted: GPU lock file present at {lp}")

    fmt = cfg.get("format", "9:16")
    if fmt == "9:16":
        width, height = 1080, 1920
    elif fmt == "16:9":
        width, height = 1920, 1080
    else:
        raise ValueError(f"Unsupported format '{fmt}' (use '9:16' or '16:9')")

    fps = int(cfg.get("fps", 30))
    samples = args.samples if args.samples > 0 else int(cfg.get("samples", 40))
    shots = cfg.get("shots", [])
    if not shots:
        raise ValueError("scene.json must define at least one shot in 'shots'")
    duration_sec = float(cfg.get("duration_sec", max(float(s["end_sec"]) for s in shots)))
    total_frames = max(1, int(round(duration_sec * fps)))

    clear_scene()
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = total_frames
    configure_cycles(scene, width, height, fps, samples, args.res_scale)

    font = load_font(cfg.get("font_path", ""))
    build_diorama_set(cfg.get("set", {}))
    build_studio_lighting()

    for st in cfg.get("standees", []):
        build_standee(st, scene_dir, fps)

    for sg in cfg.get("signs", []):
        build_sign(sg, fps, font)

    build_camera(shots, fps)

    if args.save_blend:
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(args.save_blend).resolve()))

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    lock_acquired = False
    try:
        if OWN_LOCK.parent.exists():
            OWN_LOCK.write_text(f"diorama_render.py pid={os.getpid()} started={time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
            lock_acquired = True

        t0 = time.time()
        if args.preview_frame > 0:
            scene.frame_set(args.preview_frame)
            scene.render.filepath = str(out_path)
            bpy.ops.render.render(write_still=True)
            print(f"[render] Preview frame {args.preview_frame} saved to {out_path} in {time.time() - t0:.1f}s", flush=True)
            return

        frames_dir = Path(args.frames_dir).resolve() if args.frames_dir else (out_path.parent / f"_frames_{out_path.stem}")
        frames_dir.mkdir(parents=True, exist_ok=True)

        print(f"[render] Starting {total_frames} frames ({width}x{height}@{fps}fps, {samples} samples)...", flush=True)
        for f in range(1, total_frames + 1):
            if f % 20 == 1:
                thermal_guard(78)
            scene.frame_set(f)
            scene.render.filepath = str(frames_dir / f"frame_{f:04d}.png")
            bpy.ops.render.render(write_still=True)
            if f % 30 == 0 or f == total_frames:
                elapsed = time.time() - t0
                fps_rate = f / max(0.01, elapsed)
                eta = (total_frames - f) / max(0.01, fps_rate)
                print(f"[render] Frame {f}/{total_frames} | {elapsed:.1f}s elapsed | ETA {eta:.1f}s | GPU {get_gpu_temp()}C", flush=True)

        # Encode PNG sequence to crisp H.264 MP4
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg not found on PATH")
        cmd = [
            ffmpeg_bin, "-y",
            "-framerate", str(fps),
            "-i", str(frames_dir / "frame_%04d.png"),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "17",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True)
        print(f"[render] Encoded {out_path} in {time.time() - t0:.1f}s total", flush=True)

        if not args.keep_frames:
            shutil.rmtree(frames_dir, ignore_errors=True)
    finally:
        if lock_acquired and OWN_LOCK.exists():
            try:
                OWN_LOCK.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
