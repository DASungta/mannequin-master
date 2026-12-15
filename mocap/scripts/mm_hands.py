"""手型预设（纯 numpy，Blender 和普通 Python 都能用）。

GVHMR 只解到手腕，手指要另外给。这里用几种手型，按时间段指定（见各镜头的 hands.json）：
  {"red": {"left": [[1, 5, "palm"], [9, 35, "fist"]], "right": [...]}, "white": {...}}
  每段是 [起始帧, 结束帧, 手型]，帧号从 1 开始、含两端；两段之间的空当自动平滑过渡。
  "wrist": {"left": [[帧, [指根方向], [掌心方向]], ...]} 是手掌朝向的关键帧，方向按画面写：x 往右、y 往上、z 朝镜头。
手型：fist 握拳 | palm 并掌 | half 半握 | open 自然张开
"""
import numpy as np

FINGERS = ("index", "middle", "pinky", "ring", "thumb")  # SMPL-X 里的顺序
FIRST = {"left": 25, "right": 40}
WRIST = {"left": 20, "right": 21}

# 四指：(指根, 中节, 末节) 弯曲角度；close = 往中指并拢的程度，1=与中指平行，大于 1=收拢
# 拇指：三节骨头在手掌坐标里的朝向 (往指尖, 往掌心外, 往小指侧)
POSES = {
    "fist": {"curl": (88, 108, 75), "close": 1.7, "thumb": ((.75, .58, -.15), (.72, .42, .55), (.20, -.05, .95))},
    "palm": {"curl": (4, 6, 4), "close": 1.6, "thumb": ((.75, .30, -.55), (.95, .15, -.20), (.98, .10, -.05))},
    "half": {"curl": (32, 42, 25), "close": 0.8, "thumb": ((.65, .55, -.50), (.85, .45, -.15), (.90, .40, .10))},
    "open": {"curl": (8, 10, 6), "close": 0.4, "thumb": ((.65, .25, -.70), (.80, .15, -.55), (.85, .10, -.45))},
}


def unit(v):
    return v / max(np.linalg.norm(v), 1e-9)


def rot(axis, ang):
    x, y, z = unit(np.asarray(axis, float))
    K = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(ang) * K + (1 - np.cos(ang)) * K @ K


def align(a, b):
    """把方向 a 转到方向 b 的最小旋转"""
    a, b = unit(a), unit(b)
    ax = np.cross(a, b)
    return np.eye(3) if np.linalg.norm(ax) < 1e-8 else rot(ax, np.arctan2(np.linalg.norm(ax), a @ b))


def palm_frame(J, side):
    s, w = FIRST[side], WRIST[side]
    u = unit(J[s + 3] - J[w])  # 往中指根
    p = J[s + 6] - J[s]  # 食指根 -> 小指根
    p = unit(p - (p @ u) * u)
    n = np.cross(u, p)
    n = n if n[1] < 0 else -n  # T 姿势掌心朝下
    return u, n, p


def hand_rotations(J, side, pose):
    """返回 (15,3,3)：15 个手部关节相对静止姿势的局部旋转"""
    spec, s = POSES[pose], FIRST[side]
    u, n, p = palm_frame(J, side)
    out = np.tile(np.eye(3), (15, 1, 1))
    md = J[s + 4] - J[s + 3]
    md = unit(md - (md @ n) * n)
    for k, finger in enumerate(FINGERS):
        a, b, c = (J[s + 3 * k + i] for i in range(3))
        dirs = [b - a, c - b, c - b]
        if finger == "thumb":
            G = np.eye(3)
            for i in range(3):
                t = spec["thumb"][i]
                g = align(dirs[i], t[0] * u + t[1] * n + t[2] * p)
                out[3 * k + i] = G.T @ g
                G = g
            continue
        flat = unit(dirs[0] - (dirs[0] @ n) * n)
        ang = np.arctan2(np.cross(flat, md) @ n, flat @ md)
        C = rot(n, ang * (min(spec["close"], 1.15) if finger == "pinky" else spec["close"]))  # 小指收多了会压到无名指
        for i in range(3):
            d = C @ dirs[i] if i == 0 else dirs[i]
            R = rot(np.cross(d, n), np.radians(spec["curl"][i]))
            out[3 * k + i] = R @ C if i == 0 else R
    return out


def hand_track(segments, F):
    """时间段 -> 每帧 [(手型, 权重), ...]；空当用 smoothstep 过渡"""
    segs = sorted(segments, key=lambda x: x[0])
    for a, b in zip(segs, segs[1:]):
        if b[0] <= a[1]:
            raise ValueError(f"手型时间段重叠：{a} {b}")
    res = []
    for f in range(1, F + 1):
        prev = [x for x in segs if x[0] <= f]
        nxt = [x for x in segs if x[0] > f]
        if not prev or not nxt or f <= prev[-1][1]:
            res.append([((prev or nxt)[-1 if prev else 0][2], 1.0)])
            continue
        a, b = prev[-1], nxt[0]
        t = (f - a[1]) / (b[0] - a[1])
        t = t * t * (3 - 2 * t)
        res.append([(a[2], 1 - t), (b[2], t)])
    return res


# ---------- 手腕朝向 ----------
ELBOW = {"left": 18, "right": 19}


def to_quat(R):
    """3x3 -> (w,x,y,z)"""
    K = np.array([[R[0, 0] - R[1, 1] - R[2, 2], 0, 0, 0], [R[0, 1] + R[1, 0], R[1, 1] - R[0, 0] - R[2, 2], 0, 0],
                  [R[0, 2] + R[2, 0], R[1, 2] + R[2, 1], R[2, 2] - R[0, 0] - R[1, 1], 0],
                  [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1], np.trace(R)]]) / 3
    q = np.linalg.eigh(K)[1][:, -1][[3, 0, 1, 2]]
    return q if q[0] >= 0 else -q


def to_aa(q):
    q = q if q[0] >= 0 else -q
    s = np.linalg.norm(q[1:])
    return np.zeros(3) if s < 1e-9 else q[1:] / s * 2 * np.arctan2(s, q[0])


def aa_rot(a):
    t = np.linalg.norm(a)
    return np.eye(3) if t < 1e-9 else rot(a, t)


def apply_wrist(J, parents, go, bp, side, keys, forearm=.6, max_bend=80, smooth=1.0):
    """按关键帧改手腕朝向。go/bp 用 incam 那套（方向是按画面标的），返回新的 bp。
    翻掌的扭转 forearm 这么多给小臂、其余给手腕；弯曲超过 max_bend 度就截住。关键帧之间插的是相对小臂的旋转。"""
    F, E, W = len(go), ELBOW[side], WRIST[side]
    L = bp.reshape(F, 21, 3).copy()
    chain = [E]
    while parents[chain[-1]] > 0:
        chain.append(parents[chain[-1]])
    u, n, _ = palm_frame(J, side)
    rest = np.stack([u, n, np.cross(u, n)], 1)
    axis = unit(J[W] - J[E])

    def split(q):  # q = 扭转(绕小臂) * 弯曲
        tw = np.array([q[0], *((q[1:] @ axis) * axis)])
        tw = unit(tw)
        T = aa_rot(to_aa(tw))
        return to_aa(tw) @ axis, to_aa(to_quat(T.T @ aa_rot(to_aa(q))))

    kf, tw, bend, clipped = [], [], [], []
    for f, d, m in keys:
        G = aa_rot(go[f - 1])
        for j in reversed(chain):
            G = G @ aa_rot(L[f - 1, j - 1])
        d, m = (np.array(x, float) * [1, -1, -1] for x in (d, m))  # 画面方向 -> OpenCV 相机坐标
        d = unit(d)
        m = unit(m - (m @ d) * d)
        t, w = split(to_quat(G.T @ np.stack([d, m, np.cross(d, m)], 1) @ rest.T))
        b = np.degrees(np.linalg.norm(w))
        if b > max_bend:
            clipped.append((f, round(b)))
            w = w * max_bend / b
        kf.append(f)
        tw.append(np.degrees(t))
        bend.append(w)
    # 前臂转不了整圈：把扭转角放进同一个 360 度窗口（窗口的断口选在没人用的最大空隙里），再按角度插值，不会越拧越多
    c = np.sort(np.mod(tw, 360))
    gaps = np.diff(np.append(c, c[0] + 360))
    cut = c[np.argmax(gaps)] + gaps.max() / 2
    tw = np.mod(np.array(tw) - cut, 360) + cut
    tw -= 360 * np.round(np.mean([tw.min(), tw.max()]) / 360)
    t = np.arange(1, F + 1)
    r = int(3 * smooth)
    k = np.exp(-.5 * (np.arange(-r, r + 1) / smooth) ** 2)
    sm = lambda x: np.convolve(np.pad(x, r, mode="edge"), k / k.sum(), "valid")  # noqa: E731
    tws = np.radians(sm(np.interp(t, kf, tw)))
    bend = np.stack([sm(np.interp(t, kf, np.array(bend)[:, i])) for i in range(3)], 1)
    for f in range(F):
        T = rot(axis, tws[f] * forearm)
        L[f, E - 1] = to_aa(to_quat(aa_rot(L[f, E - 1]) @ T))
        L[f, W - 1] = to_aa(to_quat(rot(axis, tws[f] * (1 - forearm)) @ aa_rot(bend[f])))
    print(f"[wrist] {side}: {len(keys)} 个关键帧，翻掌 {np.degrees(tws.min()):.0f}~{np.degrees(tws.max()):.0f} 度，"
          f"相邻帧最大 {np.degrees(np.abs(np.diff(tws)).max()):.0f} 度；弯曲被截：{clipped or '无'}")
    return L.reshape(F, 63)
