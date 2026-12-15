"""拿 2D 关键点把 GVHMR 的姿势再贴合一遍（GVHMR venv 里跑，接在 mm_gvhmr.py 后面）。

近景里腿出画时 GVHMR 的站位和手臂会偏几十到一百多像素。这里以它的结果为初值，微调朝向/关节/位置，
让关节投影贴住 ViTPose 的 2D 点；同时约束不要偏离初值太远、前后帧加速度不要变大。
global 那套动作同步改（关节角相同，朝向按同一个相机->世界旋转换算，位移不变）。

  .venv/Scripts/python -X utf8 <本目录>/mm_fit.py --dir out/shot/red --smplx <SMPLX_NEUTRAL.npz>
输出：<dir>/smplx_params_fit.npz（字段和 smplx_params.npz 一样）
"""
import argparse
import os
import sys
from pathlib import Path

import numpy as np
import torch

if os.environ.get("PYTORCH3D_SRC"):  # 没装 pytorch3d 时，指向它的源码目录即可（只用纯 Python 的 transforms）
    sys.path.insert(0, os.environ["PYTORCH3D_SRC"])
from pytorch3d.transforms import axis_angle_to_matrix, matrix_to_axis_angle  # noqa: E402

# COCO 点 -> 关节号；脸上五个点用 SMPL-X 顶点，跟着头走
FACE = [(0, 9120), (1, 9448), (2, 9929), (3, 6), (4, 616)]  # 鼻、左眼、右眼、左耳、右耳
BODY = [(5, 16, 1.), (6, 17, 1.), (7, 18, 1.), (8, 19, 1.), (9, 20, 1.3), (10, 21, 1.3), (11, 1, .3), (12, 2, .3),
        (13, 4, 1.), (14, 5, 1.), (15, 7, 1.), (16, 8, 1.)]
FROZEN = [20, 21, 10, 11]  # 手腕和脚掌的朝向没有 2D 依据，不动


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--smplx", required=True)
    ap.add_argument("--iters", type=int, default=600)
    a = ap.parse_args()
    d = dict(np.load(Path(a.dir) / "smplx_params.npz"))
    kp = torch.load(Path(a.dir) / "vitpose.pt").float()
    m = np.load(a.smplx, allow_pickle=True)
    betas = d["incam_betas"].mean(0)
    v = m["v_template"] + m["shapedirs"][:, :, :10] @ betas
    J = torch.tensor(m["J_regressor"] @ v).float()
    par = m["kintree_table"][0].astype(int)
    face = torch.tensor(v[[x[1] for x in FACE]]).float() - J[15]
    T = lambda k: torch.tensor(d[k]).float()  # noqa: E731
    F = len(kp)
    R0 = axis_angle_to_matrix(torch.cat([T("incam_global_orient")[:, None], T("incam_body_pose").view(F, 21, 3)], 1))
    tr0, K = T("incam_transl"), T("K")

    def fk(R, tr):
        G, P = [R[:, 0]], [J[0] + tr]
        for j in range(1, 22):
            q = par[j]
            G.append(G[q] @ R[:, j])
            P.append(P[q] + G[q] @ (J[j] - J[q]))
        f3 = P[15][:, None] + torch.einsum("fab,nb->fna", G[15], face)
        return torch.stack(P, 1), f3

    ci = [x[0] for x in FACE] + [x[0] for x in BODY]
    ji = [x[1] for x in BODY]
    w0 = torch.tensor([.5] * 5 + [x[2] for x in BODY])
    conf = kp[:, ci, 2]
    W = w0 * conf * (conf > .5)

    def project(P, f3):
        X = torch.cat([f3, P[:, ji]], 1) @ K.T
        return X[..., :2] / X[..., 2:].clamp(min=.1)

    P0, f0 = fk(R0, tr0)
    ppm = (K[0, 0] / P0[:, 0, 2].clamp(min=.5))[:, None]  # 每米多少像素，用来把误差换成米
    rel0 = P0 - P0[:, :1]
    dr = torch.zeros(F, 22, 3, requires_grad=True)
    dt = torch.zeros(F, 3, requires_grad=True)
    free = torch.ones(22, 1)
    free[FROZEN] = 0
    stiff = torch.ones(22)
    stiff[[3, 6, 9, 12, 15]] = 3.  # 脊柱、颈、头
    stiff[[13, 14]] = 3.  # 锁骨
    stiff[0] = 2.
    opt = torch.optim.Adam([{"params": [dr], "lr": .01}, {"params": [dt], "lr": .01}])
    acc = lambda x: x[2:] - 2 * x[1:-1] + x[:-2]  # noqa: E731

    def report(tag, P, f3):
        e = (project(P, f3) - kp[:, ci, :2]).norm(dim=-1)
        ok = W > 0
        wr = [ci.index(9), ci.index(10)]
        jit = acc(P - P[:, :1]).norm(dim=-1)[:, :22].mean() * 1000
        print(f"[fit] {tag}: 全部关键点中位 {e[ok].median():.0f} px，手腕中位 {e[:, wr][ok[:, wr]].median():.0f} px，"
              f"帧间加速度 {jit:.1f} mm/帧²")

    report("之前", P0, f0)
    for it in range(a.iters):
        R = axis_angle_to_matrix(dr * free) @ R0
        P, f3 = fk(R, tr0 + dt)
        e = (project(P, f3) - kp[:, ci, :2]).norm(dim=-1) / ppm
        rob = e ** 2 / (e ** 2 + .15 ** 2) * .15 ** 2
        loss = (W * rob).sum() / F * 100
        loss = loss + .25 * (stiff[:, None] * (dr * free) ** 2).sum() / F
        loss = loss + .5 * (dt[:, 2] ** 2).mean()
        loss = loss + 30 * (acc(dr * free) ** 2).sum() / F + 30 * (acc(dt) ** 2).sum() / F
        loss = loss + 5 * (((P - P[:, :1]) - rel0)[:, :, 2] ** 2).sum() / F  # 深度方向 2D 管不了，拉住
        opt.zero_grad()
        loss.backward()
        opt.step()
    with torch.no_grad():
        R = axis_angle_to_matrix(dr * free) @ R0
        tr = tr0 + dt
        report("之后", *fk(R, tr))
        ang = (dr * free).norm(dim=-1) * 57.3
        print(f"[fit] 关节改动：平均 {ang.mean():.1f}°，最大 {ang.max():.0f}°；位置改动平均 {dt.norm(dim=-1).mean() * 100:.0f} cm")
        bp = matrix_to_axis_angle(R[:, 1:]).reshape(F, 63).numpy()
        Rg = axis_angle_to_matrix(T("global_global_orient")) @ R0[:, 0].transpose(1, 2) @ R[:, 0]
    d.update(incam_global_orient=matrix_to_axis_angle(R[:, 0]).numpy(), incam_body_pose=bp, incam_transl=tr.numpy(),
             global_global_orient=matrix_to_axis_angle(Rg).numpy(), global_body_pose=bp)
    np.savez(Path(a.dir) / "smplx_params_fit.npz", **d)


main()
