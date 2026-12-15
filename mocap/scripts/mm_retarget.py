"""动作套到 Mixamo 角色上，放进一个 Blender 布景，按原片的镜头走位渲染。

  blender -b 布景.blend --python-exit-code 1 -P mm_retarget.py -- --motion motion.npz --legs_from 68 \
      --char red=Xbot.glb --char white=Michelle.glb [--tint red=0.45,0.03,0.02] --at 0,2.2,0 [--clip_y 0.3] \
      --out 输出目录 [--frames 1-91] [--spp 64] [--size 1280x549] [--engine cycles|workbench] [--save x.blend]

motion.npz 由 mm_dump.py 从 mocap.blend 导出。骨骼按名字对应（mixamorig:*）；先按骨头方向对齐静止姿势，再套全局旋转，
手腕、脚踝用两段骨 IK 拉到动捕位置（角色臂长腿长和动捕人体不同也能对上）。
--clip_y：摄影机退到墙外时，把 y 小于它的部分裁掉不渲（墙仍然挡光）。
"""
import argparse
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mm_stage import gauss, stage  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--motion", required=True)
ap.add_argument("--legs_from", type=int, required=True)
ap.add_argument("--char", action="append", required=True)
ap.add_argument("--tint", action="append", default=[])
ap.add_argument("--at", default="0,0,0")
ap.add_argument("--clip_y", type=float)
ap.add_argument("--cam_dz", type=float, default=0, help="机位整体升降（米），角色和动捕人体身高比例不同时微调构图")
ap.add_argument("--out", required=True)
ap.add_argument("--frames")
ap.add_argument("--spp", type=int, default=64)
ap.add_argument("--size", default="1280x549")
ap.add_argument("--engine", default="cycles")
ap.add_argument("--exposure", type=float)
ap.add_argument("--key", type=float, default=0, help="人物补光瓦数（暖色面光），0 不加")
ap.add_argument("--look", default="AgX - Medium High Contrast")
ap.add_argument("--blur", type=float, default=.5, help="运动模糊快门（帧），0 关")
ap.add_argument("--save")
a = ap.parse_args(sys.argv[sys.argv.index("--") + 1:])
os.makedirs(a.out, exist_ok=True)

MAP = {"Hips": "pelvis", "Spine": "spine1", "Spine1": "spine2", "Spine2": "spine3", "Neck": "neck", "Head": "head"}
for X, s in (("Left", "left"), ("Right", "right")):
    MAP.update({X + "Shoulder": s + "_collar", X + "Arm": s + "_shoulder", X + "ForeArm": s + "_elbow", X + "Hand": s + "_wrist",
                X + "UpLeg": s + "_hip", X + "Leg": s + "_knee", X + "Foot": s + "_ankle", X + "ToeBase": s + "_foot"})
    for F in ("Index", "Middle", "Ring", "Pinky", "Thumb"):
        for i in (1, 2, 3):
            MAP[f"{X}Hand{F}{i}"] = f"{s}_{F.lower()}{i}"
# 只有四肢和手指按骨头方向对齐；躯干、头、脚两边静止时都是直立/平放，直接套旋转
NEXT = {}
for X in ("Left", "Right"):
    NEXT.update({X + "Arm": X + "ForeArm", X + "ForeArm": X + "Hand", X + "Hand": X + "HandMiddle1", X + "UpLeg": X + "Leg", X + "Leg": X + "Foot"})
    for F in ("Index", "Middle", "Ring", "Pinky", "Thumb"):
        NEXT.update({f"{X}Hand{F}1": f"{X}Hand{F}2", f"{X}Hand{F}2": f"{X}Hand{F}3"})
C = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0.]])  # SMPL 静止（Y 上，面朝 +Z）-> Blender（Z 上，面朝 -Y）


def unit(v):
    return v / max(np.linalg.norm(v), 1e-9)


def between(x, y):
    x, y = unit(x), unit(y)
    return np.array(Vector(x).rotation_difference(Vector(y)).to_matrix())


def ik(root, mid, end, goal, l1, l2):
    """两段骨：保持肘/膝原来的朝向，把末端放到 goal。返回新的 mid、end"""
    d = goal - root
    L = np.clip(np.linalg.norm(d), abs(l1 - l2) + 1e-3, (l1 + l2) * .999)
    d = unit(d)
    pole = mid - root
    pole = unit(pole - (pole @ d) * d)
    c = np.clip((l1 * l1 + L * L - l2 * l2) / (2 * l1 * L), -1, 1)
    return root + l1 * (c * d + math.sqrt(1 - c * c) * pole), root + L * d


def load_char(path, name):
    old = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in old]
    arm = next(o for o in new if o.type == "ARMATURE")
    meshes = []
    for o in new:
        if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers):
            meshes.append(o)
        elif o is not arm and (o.type != "MESH" or o.parent is None or "Icosphere" in o.name) and not o.children:
            bpy.data.objects.remove(o)  # 骨头显示用的小球、末端空物体
    arm.animation_data_clear()
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix()
        pb.rotation_mode = "QUATERNION"
        pb.custom_shape = None
    arm.name = name + "_char"
    return arm, meshes


def bone(arm, n):
    return next((b for b in arm.data.bones if b.name.replace("mixamorig", "").lstrip(":") == n), None)


def retarget(arm, names, J, P, G, F):
    bpy.context.view_layer.update()
    ix = {n: i for i, n in enumerate(names)}
    M0 = np.array(arm.matrix_world)
    W = M0[:3, :3]
    s0 = np.cbrt(np.linalg.det(W))
    b = {n: bone(arm, n) for n in MAP}
    miss = [n for n in b if b[n] is None]
    print("[retarget]", arm.name, "缺骨头：", miss or "无")
    b = {n: x for n, x in b.items() if x}
    head = {n: (M0 @ np.array([*x.head_local, 1]))[:3] for n, x in b.items()}
    R0 = {n: W @ np.array(x.matrix_local.to_3x3()) / s0 for n, x in b.items()}
    if head["LeftArm"][0] < head["RightArm"][0]:  # 有的角色静止时背对，转 180 度
        Z = np.diag([-1., -1, 1])
        head = {n: Z @ h for n, h in head.items()}
        R0 = {n: Z @ r for n, r in R0.items()}
    Jb = J @ C.T
    # 整体缩放：按腿长对齐
    leg = lambda h, t: np.linalg.norm(h[0] - h[1]) + np.linalg.norm(h[1] - h[2])  # noqa: E731
    k = leg([Jb[ix[x]] for x in ("left_hip", "left_knee", "left_ankle")], 0) / leg([head[x] for x in ("LeftUpLeg", "LeftLeg", "LeftFoot")], 0)
    head = {n: h * k for n, h in head.items()}
    print(f"[retarget] {arm.name} 缩放 {k:.3f}")
    sole = head["LeftFoot"][2]  # 角色脚踝离地高度
    sm_sole = .09
    A = {}
    for n in b:
        if n in NEXT and NEXT[n] in b:
            A[n] = between(head[NEXT[n]] - head[n], Jb[ix[MAP[NEXT[n]]]] - Jb[ix[MAP[n]]])
        elif n[-1] == "3" and n[:-1] + "2" in A:
            A[n] = A[n[:-1] + "2"]
        else:
            A[n] = np.eye(3)
    order = [x for x in arm.data.bones if x.name in {y.name for y in b.values()}]
    short = {x.name: n for n, x in b.items()}
    par = {}
    for x in order:
        q = x.parent
        while q and q.name not in short:
            q = q.parent
        par[short[x.name]] = short[q.name] if q else None
    feet = {X: gauss(P[:, ix[X.lower() + "_ankle"]], 1.5) for X in ("Left", "Right")}
    arm.matrix_world = Matrix.Diagonal((1, 1, 1, 1))
    sc = s0 * k
    arm.scale = (sc,) * 3
    bpy.context.view_layer.update()
    prev = {}
    for f in range(F):
        R = {n: G[f, ix[MAP[n]]] @ C.T @ A[n] @ R0[n] for n in b}
        pos = {}
        for x in order:
            n = short[x.name]
            if par[n] is None:
                # 两套骨架的盆骨点位置不同，按两侧髋关节的中点对齐
                hips = P[f, [ix["left_hip"], ix["right_hip"]]].mean(0)
                pos[n] = hips + R[n] @ R0[n].T @ (head[n] - (head["LeftUpLeg"] + head["RightUpLeg"]) / 2)
            else:
                q = par[n]
                pos[n] = pos[q] + R[q] @ R0[q].T @ (head[n] - head[q])
        for X in ("Left", "Right"):
            s = X.lower()
            foot = feet[X][f].copy()
            foot[2] = sole + max(0, foot[2] - sm_sole - .12)  # 贴地的脚压平到地面，真抬起来的才离地
            for (u, m, e), goal in (((X + "Arm", X + "ForeArm", X + "Hand"), P[f, ix[s + "_wrist"]]), ((X + "UpLeg", X + "Leg", X + "Foot"), foot)):
                l1, l2 = np.linalg.norm(head[m] - head[u]), np.linalg.norm(head[e] - head[m])
                nm, ne = ik(pos[u], pos[m], pos[e], goal, l1, l2)
                R[u] = between(pos[m] - pos[u], nm - pos[u]) @ R[u]
                R[m] = between(pos[e] - pos[m], ne - nm) @ R[m]
                old = pos[e].copy()
                pos[m], pos[e] = nm, ne
                for n in b:  # 手指/脚趾跟着平移
                    if n.startswith(e) and n != e or (e.endswith("Foot") and n == X + "ToeBase"):
                        pos[n] = pos[n] + ne - old
            ft = X + "Foot"
            if foot[2] < sole + .02:  # 脚掌放平：只留水平朝向
                up = R[ft] @ R0[ft].T @ np.array([0, 0, 1.])
                Q = between(up, [0, 0, 1])
                for n in (ft, X + "ToeBase"):
                    if n in R:
                        R[n] = Q @ R[n]
        for x in order:
            n = short[x.name]
            pb = arm.pose.bones[x.name]
            # 骨架空间里的目标旋转 -> 局部
            par_b = x.parent
            if par_b and par_b.name in short:
                pr, p0 = R[short[par_b.name]], np.array(par_b.matrix_local.to_3x3())
                L = (p0.T @ np.array(x.matrix_local.to_3x3())).T @ pr.T @ R[n]
            else:
                L = np.array(x.matrix_local.to_3x3()).T @ R[n]
            q = Matrix(L.tolist()).to_quaternion().normalized()
            if n in prev and prev[n].dot(q) < 0:
                q.negate()
            prev[n] = q.copy()
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=f + 1)
            if par[n] is None:
                loc = np.array(x.matrix_local.to_3x3()).T @ (pos[n] / sc - np.array(x.head_local))
                pb.location = loc.tolist()
                pb.keyframe_insert("location", frame=f + 1)
    return sc


scn = bpy.context.scene
d = np.load(a.motion)
people = [c.split("=", 1) for c in a.char]
tint = dict(t.split("=", 1) for t in a.tint)
S, cam_pos, cam_R = stage(d, [p for p, _ in people], a.legs_from)
at = np.array([float(x) for x in a.at.split(",")])
F = len(cam_pos)
names = list(d["names"])
root = bpy.data.objects.new("actors", None)
scn.collection.objects.link(root)
rigs = []
for p, path in people:
    arm, meshes = load_char(path, p)
    retarget(arm, names, d[p + "_J"], S[p][0] + at, S[p][1], F)
    rigs.append((p, arm, meshes))
    if p in tint:
        col = [float(x) for x in tint[p].split(",")]
        for o in meshes:
            for sl in o.material_slots:
                m = sl.material = sl.material.copy()
                bs = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bs:
                    for lk in list(bs.inputs["Base Color"].links):
                        m.node_tree.links.remove(lk)
                    bs.inputs["Base Color"].default_value = (*col, 1)
                m.diffuse_color = (*col, 1)

# 核对：角色手腕、脚踝离动捕目标多远
for p, arm, _ in rigs:
    e = []
    for f in range(1, F + 1, 6):
        scn.frame_set(f)
        for X, j in (("LeftHand", "left_wrist"), ("RightHand", "right_wrist"), ("LeftFoot", "left_ankle"), ("RightFoot", "right_ankle")):
            e.append(np.linalg.norm(np.array(arm.matrix_world @ arm.pose.bones[bone(arm, X).name].head) - S[p][0][f - 1, names.index(j)] - at))
    e = np.array(e).reshape(-1, 4)
    print(f"[check] {p}: 手腕最大偏差 {e[:, :2].max() * 100:.1f} cm，脚踝最大偏差 {e[:, 2:].max() * 100:.1f} cm")

for p, arm, meshes in rigs:
    q = {n: [] for n in ("LeftHand", "RightHand", "Head", "LeftFoot", "RightFoot")}
    low = []
    for f in range(1, F + 1):
        scn.frame_set(f)
        for n in q:
            q[n].append(np.array(arm.matrix_world @ arm.pose.bones[bone(arm, n).name].head))
        if f % 5 == 0:
            dg = bpy.context.evaluated_depsgraph_get()
            z = []
            for o in meshes:
                e = o.evaluated_get(dg)
                co = np.empty(len(e.data.vertices) * 3, np.float32)
                e.data.vertices.foreach_get("co", co)
                z.append((co.reshape(-1, 3) @ np.array(e.matrix_world.to_3x3()).T + np.array(e.matrix_world.translation))[:, 2].min())
            low.append((f, round(float(min(z)) * 100)))
    print(f"[check] {p} 逐帧抖动(二阶差,cm,最大@帧):", {n: (round(float(x.max()) * 100, 1), int(x.argmax()) + 2) for n, v in q.items()
          for x in [np.linalg.norm(np.diff(np.array(v), 2, axis=0), axis=1)]})
    for n in ("LeftFoot", "RightFoot"):
        v = np.array(q[n])[a.legs_from + 8:, :2]
        print(f"[check] {p} {n} 站定后水平漂移 {np.ptp(v, 0).round(3) * 100} cm")
    print(f"[check] {p} 最低点离地(cm):", low)

cd = bpy.data.cameras.new("mocap_cam")
cd.sensor_width, cd.sensor_fit, cd.lens = 36, "HORIZONTAL", float(d["lens"])
cam = bpy.data.objects.new("mocap_cam", cd)
scn.collection.objects.link(cam)
cam.rotation_mode = "QUATERNION"
cam.rotation_quaternion = Matrix((cam_R @ np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0.]])).tolist()).to_quaternion()
fwd = cam_R @ np.array([0, 1., 0])
for f in range(F):
    cam.location = (cam_pos[f] + at + [0, 0, a.cam_dz]).tolist()
    cam.keyframe_insert("location", frame=f + 1)
    cd.clip_start = max(.1, (a.clip_y - cam.location[1]) * fwd[1]) if a.clip_y is not None else .1
    cd.keyframe_insert("clip_start", frame=f + 1)
scn.camera = cam
if a.key:
    L = bpy.data.lights.new("key", "AREA")
    L.energy, L.size, L.color = a.key, 2.5, (1, .78, .55)
    o = bpy.data.objects.new("key", L)
    o.location = (at + [-1.8, -1.6, 3.4]).tolist()
    o.rotation_euler = (Vector((at + [0, 0, 1.1]).tolist()) - o.location).to_track_quat("-Z", "Y").to_euler()
    scn.collection.objects.link(o)

scn.render.fps = 25
scn.frame_start, scn.frame_end = 1, F
W, H = (int(x) for x in a.size.split("x"))
scn.render.resolution_x, scn.render.resolution_y, scn.render.resolution_percentage = W, H, 100
scn.render.image_settings.file_format = "PNG"
scn.render.image_settings.color_mode = "RGB"
if a.exposure is not None:
    scn.view_settings.exposure = a.exposure
scn.view_settings.look = a.look
scn.render.use_motion_blur = a.blur > 0
scn.render.motion_blur_shutter = a.blur or .5
if a.engine == "workbench":
    scn.render.engine = "BLENDER_WORKBENCH"
    scn.display.shading.color_type = "MATERIAL"
    scn.display.shading.show_cavity = True
else:
    scn.render.engine = "CYCLES"
    pr = bpy.context.preferences.addons["cycles"].preferences
    pr.compute_device_type = "OPTIX"
    pr.get_devices()
    for x in pr.devices:
        x.use = x.type == "OPTIX"
    scn.cycles.device = "GPU"
    scn.cycles.samples = a.spp
    scn.cycles.use_denoising = True
    scn.cycles.denoiser = "OPTIX"
    scn.render.use_persistent_data = True
if a.save:
    bpy.ops.wm.save_as_mainfile(filepath=a.save, compress=True)
if a.frames:
    fr = []
    for x in a.frames.split(","):
        q = [int(y) for y in x.split("-")]
        fr += range(q[0], q[-1] + 1)
    import time
    for f in fr:
        t = time.time()
        scn.frame_set(f)
        scn.render.filepath = os.path.join(a.out, f"f_{f:04d}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {f} {time.time() - t:.1f}s", flush=True)
