"""把 incam 动作拆成“人站在地上 + 摄影机在动”（纯 numpy）。

incam 里相机固定、镜头的推拉全算在人身上。这里：
  1. 用重力方向把相机的俯仰扶正；2. 用两个人的共同位移反推摄影机走位；3. 用落地的脚把每个人钉住。
从反推出来的摄影机看，画面和原片的构图一致。
"""
import numpy as np


def gauss(x, s):
    if s <= 0:
        return x
    r = int(3 * s)
    k = np.exp(-.5 * (np.arange(-r, r + 1) / s) ** 2)
    k /= k.sum()
    x = np.asarray(x, float)
    f = x.reshape(len(x), -1)
    return np.stack([np.convolve(np.pad(f[:, i], r, mode="edge"), k, "valid") for i in range(f.shape[1])], 1).reshape(x.shape)


def level(up):
    """把 up 转到 +Z 的最小旋转"""
    a, b = up / np.linalg.norm(up), np.array([0, 0, 1.])
    v, c = np.cross(a, b), a @ b
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K / (1 + c)


def stage(d, people, legs_from, ankle_h=.09, lock=.9):
    """d: mm_dump 的 npz。legs_from: 从第几帧起腿在画面里（之前脚的位置是猜的，不拿来钉人）。
    返回 {人: (P, G)}（世界坐标，地面 z=0，两人中点在原点附近）、相机位置 (F,3)、相机旋转 3x3"""
    names = list(d["names"])
    an = [names.index("left_ankle"), names.index("right_ankle")]
    f0 = legs_from - 1
    R0 = level(np.concatenate([d[p + "_up"][f0:] for p in people]).mean(0))
    P = {p: d[p + "_P"] @ R0.T for p in people}
    G = {p: R0 @ d[p + "_G"] for p in people}
    mid = np.mean([P[p][:, 0] for p in people], 0)
    c = gauss(mid, 2.5)
    c[:, 1] = gauss(mid[:, 1], .7)  # 纵深紧跟：镜头急推急拉时，跟不上的部分会变成人在地上窜
    low = gauss(np.min([P[p][:, an, 2].min(1) for p in people], 0), 3)
    T = -c
    T[:, 2] = ankle_h - low
    for p in people:
        P[p] = P[p] + T[:, None]
        A = gauss(P[p][:, an], 1.0)
        # 相邻帧里动得少的那只脚当支撑脚，它的位移算成滑步，从整个人身上扣掉
        v = np.diff(A[:, :, :2], axis=0)
        n = np.linalg.norm(v, axis=2)
        w = 1 / (n + .004) ** 3
        w /= w.sum(1, keepdims=True)
        slip = (v * w[..., None]).sum(1)
        slip[:f0] = 0
        D = np.concatenate([np.zeros((1, 2)), -np.cumsum(slip, 0)]) * lock
        P[p][:, :, :2] += gauss(D, 1.0)[:, None]
        dz = gauss(ankle_h - P[p][:, an, 2].min(1), 2.5)  # 较低的脚贴地
        P[p][:, :, 2] += dz[:, None]
    return {p: (P[p], G[p]) for p in people}, T, R0


if __name__ == "__main__":
    import sys
    d = np.load(sys.argv[1])
    S, T, R0 = stage(d, ["red", "white"], int(sys.argv[2]))
    an = [list(d["names"]).index(x) for x in ("left_ankle", "right_ankle")]
    print("相机 y", T[::10, 1].round(2), "z", T[::10, 2].round(2))
    for p in S:
        for f in range(len(T) * 2 // 3, len(T), 3):
            print(p, f + 1, "盆骨", S[p][0][f, 0].round(2), "左踝", S[p][0][f, an[0]].round(2), "右踝", S[p][0][f, an[1]].round(2))
