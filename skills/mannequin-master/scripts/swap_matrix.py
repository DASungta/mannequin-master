#!/usr/bin/env python3
"""白模后期：红白整镜对调（颜色矩阵 + 视频抠像），适合运动模糊镜头。

swap_colors.py 先用 YOLO 分割认出人物，再逐像素判断红/白。快速挥动、拖影很重的镜头里，
YOLO 抠不到糊掉的手臂；红白混在一起的像素也会被判成块。这里换一种做法：

1. 颜色分解：把每个像素看成 白素体 a + 红素体 b + 绿幕 g 的混合（3×3 矩阵直接解），按各自典型亮度归一后
   对调成 红 a + 白 b + 绿幕 g，明暗、拖影、半透明边缘原样保留。
   “原来是红还是白”不看分解出的红份量，而看饱和度加亮度：红素体连暗部都很饱和，
   白素体被红光映成棕色的暗部饱和度低。判出来的分数先模糊一下，再用 smoothstep 收紧，避免零星斑点。
2. 灰地面在分解里也算“白”，会被换成红，所以只在人物区域里换：人物区域取 RVM 视频抠像
   （带时序记忆，糊掉的手臂也有半透明 alpha），再取 R−G 偏暖的像素（素体偏暖，地面受绿幕反光偏绿）
   和够亮、又不是明显绿幕的像素（糊手臂叠在绿幕上），三者取并集，补上抠像的洞。
   绿幕本身经过分解和对调后仍是绿色，所以人物区域宁宽勿窄。

需要：torch（CUDA）、opencv-python-headless、numpy、ffmpeg，以及 RVM 权重
  https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_resnet50_fp32.torchscript
用法：
  python swap_matrix.py 白模.mp4 输出.mp4 --ranges 124-144 [--ranges 300-340] [--debug-dir dbg]
  帧段是左闭右开的帧号，按白模视频自己的帧率数；每个帧段开头重置抠像记忆（应当是镜头切点）。
"""
import argparse, json, os, subprocess, sys
import numpy as np
import cv2
import torch

# Windows 控制台不是 UTF-8 时，打印中文不要报错退出
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(errors="replace")

# 读写两边都要加，否则 RGB 往返一次整帧会暗约 1 个亮度单位
ACCURATE = "scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp"

RED_OUT = np.array([1.0, 0.143, 0.143], np.float32)  # 和其他镜头的红素体保持一致（≈ 210,30,30）


def channels(f):
    R, G, B = f[..., 0], f[..., 1], f[..., 2]
    r0 = np.clip((R - np.maximum(G, B)) / (0.75 * R + 1.0), 0, 1)
    greenness = np.clip((G - np.maximum(R, B)) / 110.0, 0, 1)
    return r0, greenness


def calibrate(frames, alphas):
    """从这一段的帧里量出红素体、绿幕的颜色方向，以及红/白的典型亮度。"""
    reds, greens, red_lv, white_lv = [], [], [], []
    # 帧段里量不到某种颜色时（单人镜头、帧段写错）用这些常见值兜底，并提示
    fallback = {"red_in": np.array([1.0, 0.14, 0.14], np.float32), "green": np.array([0.2, 1.0, 0.42], np.float32),
                "lv_r": 140.0, "lv_w": 215.0}
    for f, a in zip(frames, alphas):
        r0, g = channels(f)
        V = f.max(-1)
        m_red = (r0 > 0.6) & (a > 0.9)
        m_white = (r0 < 0.08) & (a > 0.9) & (g < 0.05) & (V > 60)
        m_green = (g > 0.5) & (a < 0.05)
        if m_red.any():
            p = f[m_red]; reds.append(p / p.max(-1, keepdims=True)); red_lv.append(p.max(-1))
        if m_white.any():
            white_lv.append(f[m_white].mean(-1))
        if m_green.any():
            p = f[m_green]; greens.append(p / p.max(-1, keepdims=True))
    def med(parts, key, axis=None):
        if parts:
            v = np.median(np.concatenate(parts), axis=axis)
            return v.astype(np.float32) if axis == 0 else float(v)
        print(f"警告：这个帧段里量不到 {key}，用默认值。检查帧段是否覆盖了两个素体。", flush=True)
        return fallback[key]
    return med(reds, "red_in", 0), med(greens, "green", 0), med(red_lv, "lv_r"), med(white_lv, "lv_w")


def basis(red_in, green):
    return np.linalg.inv(np.stack([np.ones(3, np.float32), red_in, green], 1)).astype(np.float32)


def smooth(x, lo, hi):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def swap_pixels(f, Binv, green, lv_r, lv_w, sh_lo, sh_hi, red_gain=1.0):
    """f: HxWx3 float。分解成 白 a、红 b、绿幕 g 三份，素体部分按亮度归一后红白对调。
    归属比例 fr 用 smoothstep 收紧：白素体表面的轻微偏粉不会被放大成灰白杂纹，真正的红白拖影仍是渐变。"""
    c = f @ Binv.T
    a, b, g = np.clip(c[..., 0], 0, None), np.clip(c[..., 1], 0, None), np.clip(c[..., 2], 0, None)
    na, nb = a / lv_w, b / lv_r                   # 相对亮度：1 = 该素体的典型亮度
    n = na + nb
    # 原来是红的比例。不能直接用分解出的红份量：白素体背光处被红光映成棕色（如 112,76,62），
    # 会被算成“一半红”。改看饱和度：红素体连暗部都很饱和（74,6,0），白素体的暖色暗部饱和度低；
    # 红素体高光会发白，所以亮的地方放宽一点。最后轻微模糊，去掉零星斑点。
    R, G, Bc = f[..., 0], f[..., 1], f[..., 2]
    mx = f.max(-1); mn = f.min(-1)
    sat = np.where(R >= np.maximum(G, Bc), (mx - mn) / (mx + 1.0), 0.0)
    score = sat + 0.5 * (mx / 255.0 - 0.5)
    fr = smooth(cv2.GaussianBlur(score.astype(np.float32), (0, 0), 6), sh_lo, sh_hi)
    body = n[..., None] * ((1 - fr)[..., None] * (RED_OUT * lv_r * red_gain) + fr[..., None] * np.full(3, lv_w, np.float32))
    return body + g[..., None] * green


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--ranges", action="append", required=True)
    ap.add_argument("--rvm", default="rvm_resnet50_fp32.torchscript")
    ap.add_argument("--downsample", type=float, default=0.25, help="RVM 内部缩放（2K 画面用 0.25）")
    ap.add_argument("--alpha-lo", type=float, default=0.04)
    ap.add_argument("--alpha-hi", type=float, default=0.3,
                    help="抠像 alpha 超过它就算全身。绿幕在换色里本来就保持绿色，所以抠像宁宽勿窄，只有灰地面怕被多抠")
    ap.add_argument("--alpha-dilate", type=int, default=15, help="抠像向外扩的像素，兜住拖影边缘")
    ap.add_argument("--warm-fill", default="3-12",
                    help="R−G 在这个区间里渐变算作人物，补抠像的洞：素体（含白素体）偏暖，灰地面受绿幕反光偏绿（G≥R）。"
                         "设为 off 关闭；地面偏暖的片子要关掉")
    ap.add_argument("--bright-fill", default="180-200",
                    help="最大通道亮度在这个区间里渐变算作人物：糊掉的白手臂叠在绿幕上会偏绿，但比灰地面亮。off 关闭；地面很亮时调高或关掉")
    ap.add_argument("--sharpen", default="0.52-0.7", help="红白归属判定区间（饱和度+亮度分数）；越窄越干净，越宽越保留红白混色拖影")
    ap.add_argument("--red-gain", type=float, default=1.2,
                    help="换出来的红素体亮度倍数（中位亮度对齐会被暗部拉低，略提亮才和其他镜头的红一致）")
    ap.add_argument("--debug-dir")
    a = ap.parse_args()
    spans = [tuple(int(x) for x in r.split("-")) for r in a.ranges]

    s = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                            "stream=width,height,r_frame_rate", "-of", "json", a.src]))["streams"][0]
    w, h, fps = s["width"], s["height"], s["r_frame_rate"]
    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.src, "-vf", ACCURATE + ",format=rgb24",
                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE)
    frames = []
    while True:
        buf = rd.stdout.read(w * h * 3)
        if len(buf) < w * h * 3:
            break
        frames.append(np.frombuffer(buf, np.uint8).reshape(h, w, 3))
    rd.wait()

    if not torch.cuda.is_available():
        print("警告：没有可用的 CUDA 显卡，改用 CPU，会慢很多。", flush=True)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    for lo, hi in spans:
        if not (0 <= lo < hi <= len(frames)):
            raise SystemExit(f"帧段 {lo}-{hi} 不对：要求 0 ≤ 起 < 止 ≤ 总帧数 {len(frames)}（左闭右开，按白模视频自己的帧号）")
    model = torch.jit.load(a.rvm).to(dev).eval()
    out = list(frames)
    if a.debug_dir:
        os.makedirs(a.debug_dir, exist_ok=True)
    for lo, hi in spans:
        hi = min(hi, len(frames))
        alphas = []
        with torch.no_grad():
            rec = [None] * 4
            # 先在第一帧上空转几次，让时序记忆稳定（RVM 作者建议）
            seq = [lo] * 4 + list(range(lo, hi))
            for k, i in enumerate(seq):
                x = torch.from_numpy(frames[i]).to(dev).permute(2, 0, 1)[None].float() / 255
                fgr, pha, *rec = model(x, *rec, a.downsample)
                if k >= 4:
                    alphas.append(pha[0, 0].cpu().numpy())
        span = [frames[i].astype(np.float32) for i in range(lo, hi)]
        red_in, green, lv_r, lv_w = calibrate(span, alphas)
        Binv = basis(red_in, green)
        sh_lo, sh_hi = (float(x) for x in a.sharpen.split("-"))
        print(json.dumps({"span": [lo, hi], "red_in": red_in.round(3).tolist(), "green": green.round(3).tolist(),
                          "lv_red": round(lv_r, 1), "lv_white": round(lv_w, 1)}, ensure_ascii=False), flush=True)
        for j, (f, al) in enumerate(zip(span, alphas)):
            sw = np.clip(swap_pixels(f, Binv, green, lv_r, lv_w, sh_lo, sh_hi, a.red_gain), 0, 255)
            if a.warm_fill != "off":
                wl, wh = (float(x) for x in a.warm_fill.split("-"))
                al = np.maximum(al, smooth(f[..., 0] - f[..., 1], wl, wh).astype(np.float32))
            if a.bright_fill != "off":
                bl, bh = (float(x) for x in a.bright_fill.split("-"))
                gx = f[..., 1] - np.maximum(f[..., 0], f[..., 2])   # 明显的绿幕不算（否则亮绿幕也被拿去换色，留下鬼影）
                al = np.maximum(al, (smooth(f.max(-1), bl, bh) * (1 - smooth(gx, 12, 30))).astype(np.float32))
            if a.alpha_dilate > 0:
                al = cv2.dilate(al, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (a.alpha_dilate, a.alpha_dilate)))
            al = cv2.GaussianBlur(smooth(al, a.alpha_lo, a.alpha_hi).astype(np.float32), (0, 0), 3)
            o = f * (1 - al[..., None]) + sw * al[..., None]
            out[lo + j] = np.clip(o, 0, 255).astype(np.uint8)
            if a.debug_dir:
                cv2.imwrite(os.path.join(a.debug_dir, f"alpha_{lo + j:04d}.png"), (al * 255).astype(np.uint8))

    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                           "-r", fps, "-i", "-", "-c:v", "libx264", "-crf", "14", "-preset", "slow",
                           "-vf", ACCURATE + ",format=yuv420p", "-pix_fmt", "yuv420p", a.dst], stdin=subprocess.PIPE)
    for f in out:
        wr.stdin.write(f.tobytes())
    wr.stdin.close(); wr.wait()


if __name__ == "__main__":
    main()
