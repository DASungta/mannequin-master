"""GVHMR 的 SMPL-X 参数 -> Blender 骨架动画 + 蒙皮网格 + 原片机位；导出 .blend / FBX / BVH，出叠原片的验收帧。

  blender -b --factory-startup --python-exit-code 1 -P mm_to_blender.py -- \
      --smplx <GVHMR>/inputs/checkpoints/body_models/smplx/SMPLX_NEUTRAL.npz \
      --person red=out/shot/red/smplx_params_fit.npz --person white=out/shot/white/smplx_params_fit.npz \
      --out out/shot/blender [--hands hands.json]
      [--render] [--render_scale 50]

场景里两组东西：
  incam   两个人都在原片摄影机坐标里（OpenCV 坐标），摄影机固定在原点、和原片同焦距 —— 用来对着原片验收、保留两人相对站位；
  global  每人一套重力对齐、Z 向上的动作（GVHMR 的世界坐标），各自从原点出发 —— 用来导 FBX/BVH、套到别的角色上。
骨骼是 SMPL-X 的 55 个关节（GVHMR 只给身体 22 个；手指按 --hands 的手型时间轴补，脸保持静止），骨头指向子关节，导出后好重定向。
"""
import argparse
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mm_hands import FIRST, apply_wrist, hand_rotations, hand_track  # noqa: E402

JOINTS = [
    "pelvis", "left_hip", "right_hip", "spine1", "left_knee", "right_knee", "spine2", "left_ankle", "right_ankle",
    "spine3", "left_foot", "right_foot", "neck", "left_collar", "right_collar", "head", "left_shoulder",
    "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist", "jaw", "left_eye", "right_eye",
    "left_index1", "left_index2", "left_index3", "left_middle1", "left_middle2", "left_middle3",
    "left_pinky1", "left_pinky2", "left_pinky3", "left_ring1", "left_ring2", "left_ring3",
    "left_thumb1", "left_thumb2", "left_thumb3",
    "right_index1", "right_index2", "right_index3", "right_middle1", "right_middle2", "right_middle3",
    "right_pinky1", "right_pinky2", "right_pinky3", "right_ring1", "right_ring2", "right_ring3",
    "right_thumb1", "right_thumb2", "right_thumb3",
]
COLORS = {"red": (0.75, 0.12, 0.08, 1), "white": (0.92, 0.92, 0.9, 1)}


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--smplx", required=True)
    ap.add_argument("--person", action="append", required=True, help="名字=smplx_params.npz")
    ap.add_argument("--out", required=True)
    ap.add_argument("--hands", help="手型时间轴 json（格式见 mm_hands.py）；不给则手指保持张开")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--render_scale", type=int, default=50)
    return ap.parse_args(argv)


def rodrigues(aa):
    """(N,3) 轴角 -> (N,3,3)"""
    th = np.linalg.norm(aa, axis=-1, keepdims=True)
    k = aa / np.maximum(th, 1e-8)
    kx, ky, kz = k[:, 0], k[:, 1], k[:, 2]
    O = np.zeros_like(kx)
    Kx = np.stack([O, -kz, ky, kz, O, -kx, -ky, kx, O], -1).reshape(-1, 3, 3)
    th = th[..., None]
    return np.eye(3)[None] + np.sin(th) * Kx + (1 - np.cos(th)) * (Kx @ Kx)


def build_body(name, model, betas, color, coll):
    v = model["v_template"] + model["shapedirs"][:, :, :10] @ betas
    J = model["J_regressor"] @ v
    parents = model["kintree_table"][0].astype(int)
    parents[0] = -1
    nj = len(parents)

    arm_data = bpy.data.armatures.new(name + "_rig")
    arm = bpy.data.objects.new(name + "_rig", arm_data)
    coll.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    children = {i: [c for c in range(nj) if parents[c] == i] for i in range(nj)}
    ebs = []
    for i in range(nj):
        eb = arm_data.edit_bones.new(JOINTS[i])
        head = Vector(J[i])
        kids = [c for c in children[i] if c < 22 or i >= 20]  # 躯干骨指向躯干子关节，别被手指/眼睛拉偏
        if i == 15:  # head：往头顶延伸
            tail = head + (head - Vector(J[12])) * 1.2
        elif kids:
            tail = Vector(np.mean(J[kids], 0))
        else:
            d = head - Vector(J[parents[i]])
            tail = head + d.normalized() * max(d.length * 0.5, 0.01)
        if (tail - head).length < 1e-3:
            tail = head + Vector((0, 0.02, 0))
        eb.head, eb.tail = head, tail
        ebs.append(eb)
    for i in range(1, nj):
        ebs[i].parent = ebs[parents[i]]
        ebs[i].use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")

    me = bpy.data.meshes.new(name + "_body")
    me.from_pydata(v.tolist(), [], model["f"].astype(int).tolist())
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    body = bpy.data.objects.new(name + "_body", me)
    coll.objects.link(body)
    W = model["weights"]
    for j in range(nj):
        vg = body.vertex_groups.new(name=JOINTS[j])
        idx = np.nonzero(W[:, j] > 1e-4)[0]
        for vi in idx:
            vg.add([int(vi)], float(W[vi, j]), "REPLACE")
    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    body.parent = arm
    mat = bpy.data.materials.new(name + "_mat")
    mat.diffuse_color = color
    try:
        mat.use_nodes = True  # 5.x 里材质总是节点，这个属性可能已废弃
    except Exception:
        pass
    bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat.node_tree else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = 0.6
    me.materials.append(mat)
    body.color = color
    return arm, body, J


def animate(arm, J, go, bp, tr, fps):
    """go (F,3), bp (F,63), tr (F,3) —— SMPL-X 的 global_orient / body_pose / transl。"""
    F = go.shape[0]
    L = np.concatenate([go[:, None], bp.reshape(F, 21, 3)], 1)  # (F,22,3)
    R = rodrigues(L.reshape(-1, 3)).reshape(F, 22, 3, 3)
    pbs = arm.pose.bones
    B = {i: np.array(arm.data.bones[JOINTS[i]].matrix_local.to_3x3()) for i in range(22)}
    prev = {}
    for f in range(F):
        for i in range(22):
            pb = pbs[JOINTS[i]]
            pb.rotation_mode = "QUATERNION"
            m = B[i].T @ R[f, i] @ B[i]
            q = Quaternion(Matrix(m.tolist()).to_quaternion())
            if i in prev and prev[i].dot(q) < 0:
                q.negate()
            prev[i] = q
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=f + 1)
        pb = pbs["pelvis"]
        pb.location = Vector((B[0].T @ tr[f]).tolist())
        pb.keyframe_insert("location", frame=f + 1)


def animate_hands(arm, J, tracks, F):
    """tracks: {"left": [[起, 止, 手型], ...], "right": [...]}"""
    for side in ("left", "right"):
        segs = tracks.get(side)
        if not segs:
            continue
        base = {}
        prev = {}
        for f, mix in enumerate(hand_track(segs, F)):
            for i in range(15):
                j = FIRST[side] + i
                qs = []
                for pose, w in mix:
                    if pose not in base:
                        base[pose] = hand_rotations(J, side, pose)
                    B = np.array(arm.data.bones[JOINTS[j]].matrix_local.to_3x3())
                    qs.append((Matrix((B.T @ base[pose][i] @ B).tolist()).to_quaternion(), w))
                q = qs[0][0] if len(qs) == 1 else qs[0][0].slerp(qs[1][0], qs[1][1])
                if j in prev and prev[j].dot(q) < 0:
                    q.negate()
                prev[j] = q.copy()
                pb = arm.pose.bones[JOINTS[j]]
                pb.rotation_mode = "QUATERNION"
                pb.rotation_quaternion = q
                pb.keyframe_insert("rotation_quaternion", frame=f + 1)


def main():
    a = args()
    os.makedirs(a.out, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    model = dict(np.load(a.smplx, allow_pickle=True))

    people = [p.split("=", 1) for p in a.person]
    first = np.load(people[0][1])
    fps = float(first["fps"])
    W, H = int(first["width"]), int(first["height"])
    K = first["K"]
    F = first["incam_body_pose"].shape[0]
    scn.render.fps = round(fps)
    scn.frame_start, scn.frame_end = 1, F
    scn.render.resolution_x, scn.render.resolution_y = W, H

    root_cv = bpy.data.objects.new("incam_OpenCV", None)  # OpenCV 相机坐标 -> Blender（Z 向上，镜头朝 +Y）
    root_cv.rotation_euler = (-math.pi / 2, 0, 0)
    c_in = bpy.data.collections.new("incam")
    c_gl = bpy.data.collections.new("global")
    scn.collection.children.link(c_in)
    scn.collection.children.link(c_gl)
    c_in.objects.link(root_cv)
    root_gl = bpy.data.objects.new("global_Yup", None)  # GVHMR 世界坐标 Y 向上 -> Z 向上
    root_gl.rotation_euler = (math.pi / 2, 0, 0)
    c_gl.objects.link(root_gl)

    cam_d = bpy.data.cameras.new("src_cam")
    cam_d.sensor_fit = "HORIZONTAL"
    cam_d.sensor_width = 36
    cam_d.lens = float(K[0, 0]) * 36 / W
    cam_d.shift_x = (W / 2 - float(K[0, 2])) / W
    cam_d.shift_y = (float(K[1, 2]) - H / 2) / W
    cam_d.clip_start, cam_d.clip_end = 0.05, 200
    cam = bpy.data.objects.new("src_cam", cam_d)
    c_in.objects.link(cam)
    cam.parent = root_cv
    cam.rotation_euler = (math.pi, 0, 0)  # Blender 相机看 -Z、上为 +Y；OpenCV 看 +Z、上为 -Y
    scn.camera = cam

    hands = json.load(open(a.hands, encoding="utf-8")) if a.hands else {}
    exported = {}
    for name, path in people:
        d = np.load(path)
        betas = d["incam_betas"].mean(0)
        color = COLORS.get(name, (0.6, 0.6, 0.6, 1))
        for tag, coll, root in (("incam", c_in, root_cv), ("global", c_gl, root_gl)):
            arm, body, J = build_body(f"{name}_{tag}", model, betas, color, coll)
            arm.parent = root
            go, bp, tr = d[f"{tag}_global_orient"], d[f"{tag}_body_pose"], d[f"{tag}_transl"]
            for side, keys in hands.get(name, {}).get("wrist", {}).items():
                if tag == "incam":
                    print(f"[wrist] {name}", end=" ")
                    bp = apply_wrist(J, model["kintree_table"][0].astype(int), go, bp, side, keys)
            if tag == "incam":
                bp_fixed = bp
            elif hands.get(name, {}).get("wrist"):  # 关节角两套一样，直接沿用 incam 改好的
                bp = bp_fixed
            animate(arm, J, go, bp, tr, fps)
            if name in hands:
                animate_hands(arm, J, hands[name], F)
            if tag == "global":
                exported[name] = (arm, body)
        print(f"[person] {name}: {F} 帧，身高约 {J[15][1] - min(J[10][1], J[11][1]) + 0.1:.2f} m（粗估）")

    # 灯光：一盏太阳光，验收图用 Workbench
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    scn.collection.objects.link(sun)

    blend = os.path.join(a.out, "mocap.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    print("[save]", blend)

    # 每人导一份 FBX（global 那套），BVH 只导骨架
    for name, (arm, body) in exported.items():
        bpy.ops.object.select_all(action="DESELECT")
        arm.select_set(True)
        body.select_set(True)
        bpy.context.view_layer.objects.active = arm
        fbx = os.path.join(a.out, f"{name}.fbx")
        bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={"ARMATURE", "MESH"},
                                 add_leaf_bones=False, bake_anim=True, bake_anim_use_all_actions=False,
                                 bake_anim_use_nla_strips=False, bake_anim_simplify_factor=0.0)
        print("[fbx]", fbx)
        try:
            bpy.ops.object.select_all(action="DESELECT")
            arm.select_set(True)
            bpy.ops.export_anim.bvh(filepath=os.path.join(a.out, f"{name}.bvh"),
                                    frame_start=1, frame_end=F, root_transform_only=False)
            print("[bvh]", name)
        except Exception as e:  # BVH 插件在新版本里可能被挪成扩展
            print("[bvh] 跳过：", e)

    if a.render:
        c_gl.hide_render = True
        scn.render.engine = "BLENDER_WORKBENCH"
        scn.display.shading.light = "STUDIO"
        scn.display.shading.color_type = "OBJECT"
        scn.render.film_transparent = True
        scn.render.resolution_percentage = a.render_scale
        scn.render.image_settings.file_format = "PNG"
        scn.render.image_settings.color_mode = "RGBA"
        scn.render.filepath = os.path.join(a.out, "overlay", "f_")
        bpy.ops.render.render(animation=True)
        print("[render] done")


main()
