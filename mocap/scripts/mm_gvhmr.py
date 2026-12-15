"""本文件改编自 GVHMR 的 tools/demo/demo.py，按 GVHMR 许可发布（仅限教育、科研、非营利用途，禁止商用），
不适用仓库的 MIT 许可。见 mocap/README.md 的“许可”一节。

白模单镜头 -> GVHMR 3D 人体动作（SMPL-X 参数）。在 Windows 渲染机的 GVHMR venv 里跑。

和官方 tools/demo/demo.py 的区别：
  - 画面里有红、白两个素体，按颜色挑人（--person red|white），不是只取面积最大的那个；
  - 不出 pytorch3d 渲染预览（Windows 上没编译它的 C++ 扩展），预览交给 Blender 脚本；
  - 同一镜头的 YOLO 跟踪结果缓存一次，两个人共用。

用法（在 GVHMR 目录下）：
  GVHMR_ROOT=<GVHMR 目录> .venv/Scripts/python -X utf8 <本目录>/mm_gvhmr.py --video shot.mp4 --out out/shot --person red
输出：<out>/<person>/hmr4d_results.pt（smpl_params_incam / smpl_params_global / K_fullimg），以及 meta.json。
"""
import argparse
import json
import os
import sys
from pathlib import Path

GVHMR = Path(os.environ.get("GVHMR_ROOT", os.getcwd()))
os.chdir(GVHMR)
sys.path.insert(0, str(GVHMR))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
import hydra  # noqa: E402
from hydra import initialize_config_module, compose  # noqa: E402

from hmr4d.configs import register_store_gvhmr  # noqa: E402
from hmr4d.model.gvhmr.gvhmr_pl_demo import DemoPL  # noqa: E402,F401  导入时注册 model/gvhmr/gvhmr_pl_demo 配置
from hmr4d.utils.video_io_utils import get_video_lwh, get_video_reader, get_writer  # noqa: E402
from hmr4d.utils.preproc import Tracker, Extractor, VitPoseExtractor, SimpleVO  # noqa: E402
from hmr4d.utils.geo.hmr_cam import get_bbx_xys_from_xyxy, estimate_K, create_camera_sensor  # noqa: E402
from hmr4d.utils.geo_transform import compute_cam_angvel  # noqa: E402
from hmr4d.utils.net_utils import detach_to_cpu, moving_average_smooth  # noqa: E402
from hmr4d.utils.seq_utils import (  # noqa: E402
    get_frame_id_list_from_mask,
    linear_interpolate_frame_ids,
    frame_id_to_mask,
    rearrange_by_mask,
)


def redness(video_path, frame_ids, boxes, n=12):
    """在框的中间一块取平均“红度”= R - (G+B)/2。红素体明显为正，白素体接近 0。"""
    cap = cv2.VideoCapture(str(video_path))
    picks = np.linspace(0, len(frame_ids) - 1, min(n, len(frame_ids))).astype(int)
    vals = []
    for p in picks:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_ids[p]))
        ok, img = cap.read()
        if not ok:
            continue
        x0, y0, x1, y1 = boxes[p]
        w, h = x1 - x0, y1 - y0
        crop = img[int(y0 + 0.25 * h): int(y0 + 0.6 * h), int(x0 + 0.3 * w): int(x1 - 0.3 * w)]
        if crop.size == 0:
            continue
        b, g, r = [crop[..., i].astype(np.float32).mean() for i in range(3)]
        vals.append(r - (g + b) / 2)
    cap.release()
    return float(np.mean(vals)) if vals else 0.0


def pick_track(video_path, person, cache):
    if cache.exists():
        hist = torch.load(cache)
    else:
        hist = Tracker().track(str(video_path))
        torch.save(hist, cache)
    id2f, id2b, ids = Tracker.sort_track_length(hist, str(video_path))
    L = get_video_lwh(str(video_path))[0]
    # 只看覆盖了至少 30% 帧的轨迹
    cands = [k for k in ids if len(id2f[k]) >= 0.3 * L]
    info = []
    for k in cands:
        info.append({"id": int(k), "frames": len(id2f[k]), "red": redness(video_path, id2f[k], id2b[k])})
    if person in ("red", "white"):
        info.sort(key=lambda d: d["red"], reverse=(person == "red"))
        tid = info[0]["id"]
    else:
        tid = int(ids[int(person)])
    frame_ids = torch.tensor(id2f[tid])
    boxes = torch.tensor(id2b[tid])
    mask = frame_id_to_mask(frame_ids, L)
    bb = rearrange_by_mask(boxes, mask)
    missing = get_frame_id_list_from_mask(~mask)
    bb = linear_interpolate_frame_ids(bb, missing)
    # 镜头开头/结尾没检测到的帧：用最近的一帧补
    valid = (bb.sum(1) != 0).nonzero().flatten()
    bb[: valid[0]] = bb[valid[0]]
    bb[valid[-1] + 1:] = bb[valid[-1]]
    bb = moving_average_smooth(bb, window_size=5, dim=0)
    bb = moving_average_smooth(bb, window_size=5, dim=0)
    return bb.float(), tid, info, int(mask.sum())


@torch.no_grad()
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--person", default="red", help="red | white | 轨迹序号(按面积排序)")
    ap.add_argument("--static_cam", action="store_true", help="机位不动时用，跳过视觉里程计")
    ap.add_argument("--f_mm", type=int, default=None, help="等效全画幅焦距（毫米）；不给则按画幅估")
    a = ap.parse_args()

    src = Path(a.video)
    out = Path(a.out)
    pdir = out / a.person
    pdir.mkdir(parents=True, exist_ok=True)
    L, W, H = get_video_lwh(str(src))
    fps = cv2.VideoCapture(str(src)).get(cv2.CAP_PROP_FPS)

    # GVHMR 内部按逐帧处理，帧率只影响标签；拷一份成它习惯的 mp4（不改帧数）
    vid = out / "input.mp4"
    if not vid.exists():
        r = get_video_reader(str(src))
        w = get_writer(str(vid), fps=fps, crf=17)
        for img in r:
            w.write_frame(img)
        w.close()
        r.close()

    bbx_xyxy, tid, info, ndet = pick_track(vid, a.person, out / "tracks.pt")
    print(f"[track] 选中轨迹 {tid}（检测到 {ndet}/{L} 帧）；候选 {info}")
    bbx_xys = get_bbx_xys_from_xyxy(bbx_xyxy, base_enlarge=1.2).float()
    torch.save({"bbx_xyxy": bbx_xyxy, "bbx_xys": bbx_xys}, pdir / "bbx.pt")

    if (pdir / "vitpose.pt").exists() and (pdir / "vit_features.pt").exists():
        kp2d, feats = torch.load(pdir / "vitpose.pt"), torch.load(pdir / "vit_features.pt")
    else:
        kp2d = VitPoseExtractor().extract(str(vid), bbx_xys)
        torch.save(kp2d, pdir / "vitpose.pt")
        feats = Extractor().extract_video_features(str(vid), bbx_xys)
        torch.save(feats, pdir / "vit_features.pt")

    if a.static_cam:
        R_w2c = torch.eye(3).repeat(L, 1, 1)
    else:
        slam = out / "simplevo.pt"
        if slam.exists():
            vo = torch.load(slam)
        else:
            vo = SimpleVO(str(vid), scale=0.5, step=8, method="sift", f_mm=a.f_mm).compute()
            torch.save(vo, slam)
        R_w2c = torch.from_numpy(vo[:, :3, :3]).float()
    if a.f_mm is not None:
        K = create_camera_sensor(W, H, a.f_mm)[2].repeat(L, 1, 1)
    else:
        K = estimate_K(W, H).repeat(L, 1, 1)

    data = {
        "length": torch.tensor(L),
        "bbx_xys": bbx_xys,
        "kp2d": kp2d,
        "K_fullimg": K,
        "cam_angvel": compute_cam_angvel(R_w2c),
        "f_imgseq": feats,
    }

    with initialize_config_module(version_base="1.3", config_module="hmr4d.configs"):
        register_store_gvhmr()
        cfg = compose(config_name="demo", overrides=[f"video_name={src.stem}", f"static_cam={a.static_cam}"])
    model = hydra.utils.instantiate(cfg.model, _recursive_=False)
    model.load_pretrained_model(cfg.ckpt_path)
    model = model.eval().cuda()
    pred = detach_to_cpu(model.predict(data, static_cam=a.static_cam))
    pred.pop("net_outputs", None)
    pred["R_w2c"] = R_w2c
    torch.save(pred, pdir / "hmr4d_results.pt")

    # Blender 端没有 torch：另存一份 npz
    np.savez(
        pdir / "smplx_params.npz",
        fps=fps, width=W, height=H, K=K[0].numpy(), R_w2c=R_w2c.numpy(),
        **{f"incam_{k}": v.numpy() for k, v in pred["smpl_params_incam"].items()},
        **{f"global_{k}": v.numpy() for k, v in pred["smpl_params_global"].items()},
    )
    (pdir / "meta.json").write_text(json.dumps(
        {"video": str(src), "frames": L, "fps": fps, "size": [W, H], "track": tid, "detected": ndet,
         "candidates": info, "static_cam": a.static_cam, "f_mm": a.f_mm}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"[done] {pdir}")


if __name__ == "__main__":
    main()
