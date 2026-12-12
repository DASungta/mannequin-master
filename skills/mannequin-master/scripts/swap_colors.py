#!/usr/bin/env python3
"""白模后期：把指定帧段里红模和白模的颜色对调（保留明暗），修整镜颜色反了的情况。

视频参考模型偶尔会把某几个镜头的红白整体分配反了（不是乱串色，是整镜反）。
这时不用重跑：用 YOLO 找出素体所在区域，只在人物区域里 红→白、白→红；绿幕和灰地面不动。

需要：ultralytics、opencv-python-headless、numpy、ffmpeg。
用法：
  python swap_colors.py 白模.mp4 输出.mp4 --ranges 124-250 [--ranges 300-340]
  帧段是左闭右开的帧号，按白模视频自己的帧率数。
"""
import argparse, json, subprocess, sys
import numpy as np
import cv2
from ultralytics import YOLO

# Windows 控制台不是 UTF-8 时，打印中文不要报错退出
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(errors="replace")

# 读写两边都要加，否则 RGB 往返一次整帧会暗约 1 个亮度单位
ACCURATE = "scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp"

RED = np.array([210, 30, 30], np.float32)
WHITE_V = 232.0


def swap_blend(f, person):
    """连续对调：每个像素看成“红素体 × r + 白素体 × (1−r)”，对调后变成“白 × r + 红 × (1−r)”。
    r = 有多红（纯红≈1，纯白/灰≈0，粉色模糊过渡在中间），明暗用最大通道亮度。"""
    R, G, B = f[..., 0], f[..., 1], f[..., 2]
    V = f.max(-1)
    r0 = np.clip((R - np.maximum(G, B)) / (0.75 * R + 1.0), 0, 1)
    # 收陡：素体高光（r≈0.5–0.6）仍算纯红，只有真正的红白模糊过渡落在中间
    t = np.clip((r0 - 0.15) / (0.5 - 0.15), 0, 1)
    r = t * t * (3 - 2 * t)
    greenness = np.clip((G - np.maximum(R, B)) / 110.0, 0, 1)
    # 处理区域：人物分割（放大一圈）或任何明显带红的像素；灰地面和绿幕不动
    region = (cv2.dilate(person, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))) > 0) | (r0 > 0.2)
    m = region & (greenness < 0.5)
    if not m.any():
        return f.astype(np.uint8)
    med = float(np.median(V[m]))
    shade = np.clip(1.0 + 1.6 * (V - med) / 255.0, 0.45, 1.2)[..., None]
    rr = r[..., None]
    new = shade * (rr * np.full(3, WHITE_V, np.float32) + (1 - rr) * RED)
    # 地面：区域里的灰色像素如果不在人物分割里，就保持原样（避免放大的那一圈把地面染红）
    keep = (~(person > 0)) & (r0 < 0.2)
    a = ((1 - greenness) * region * ~keep)[..., None]
    out = f * (1 - a) + np.clip(new, 0, 255) * a
    return np.clip(out, 0, 255).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--ranges", action="append", required=True)
    ap.add_argument("--seg-model", default="yolo11x-seg.pt")
    ap.add_argument("--imgsz", type=int, default=1280)
    ap.add_argument("--method", choices=["blend", "hard"], default="blend",
                    help="blend：按“有多红”连续对调，运动模糊的粉色过渡不会变成斑块（默认）；hard：逐像素判红/白")
    a = ap.parse_args()
    spans = [tuple(int(x) for x in r.split("-")) for r in a.ranges]

    s = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                            "stream=width,height,r_frame_rate", "-of", "json", a.src]))["streams"][0]
    w, h, fps = s["width"], s["height"], s["r_frame_rate"]
    seg = YOLO(a.seg_model)
    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.src, "-vf", ACCURATE + ",format=rgb24",
                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE)
    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                           "-r", fps, "-i", "-", "-c:v", "libx264", "-crf", "14", "-preset", "medium",
                           "-vf", ACCURATE + ",format=yuv420p", "-pix_fmt", "yuv420p", a.dst], stdin=subprocess.PIPE)
    n = 0
    while True:
        buf = rd.stdout.read(w * h * 3)
        if len(buf) < w * h * 3: break
        rgb = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        if any(lo <= n < hi for lo, hi in spans):
            r = seg.predict(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), classes=[0], conf=0.2, imgsz=a.imgsz,
                            retina_masks=True, verbose=False)[0]
            person = np.zeros((h, w), np.uint8)
            if r.masks is not None:
                person = (r.masks.data.cpu().numpy() > 0.5).any(0).astype(np.uint8)
                person = cv2.dilate(person, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
            f = rgb.astype(np.float32)
            if a.method == "blend":
                rgb = swap_blend(f, person)
                wr.stdin.write(rgb.tobytes()); n += 1
                continue
            hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
            H, S, V = hsv[..., 0].astype(np.float32) * 2, hsv[..., 1] / 255.0, hsv[..., 2].astype(np.float32)
            f = rgb.astype(np.float32)
            # 1) 逐像素判红/白，再做中值滤波去掉零星斑点（高光、运动模糊、暗部偏色）
            red_raw = (((H < 25) | (H > 330)) & (S > 0.25)).astype(np.uint8) * 255
            strong_red = ((H < 25) | (H > 330)) & (S > 0.5) & (V > 50)
            red = (cv2.medianBlur(cv2.medianBlur(red_raw, 9), 9) > 127) | strong_red
            # 2) 和绿幕的混合比例（边缘抗锯齿）：越绿越透明
            greenness = np.clip((f[..., 1] - np.maximum(f[..., 0], f[..., 2])) / 110.0, 0, 1)
            alpha = ((1 - greenness) * (person > 0))[..., None]
            # 3) 明暗：两种素体都用最大通道 V，各自按区域中位数拉开对比
            out_col = f.copy()
            for src_red in (True, False):
                m = (red if src_red else ~red) & (person > 0) & (greenness < 0.5)
                if not m.any(): continue
                med = float(np.median(V[m]))
                shade = np.clip(1.0 + 1.6 * (V - med) / 255.0, 0.45, 1.2)[..., None]
                if src_red:   # 红→白
                    col = np.clip(np.full(3, WHITE_V, np.float32) * shade, 0, 255)
                else:         # 白→红
                    col = np.clip(RED * shade, 0, 255)
                sel = (red if src_red else ~red) & (person > 0)
                out_col[sel] = col[sel]
            bg = np.array([0, 177, 64], np.float32)
            out = np.where((person > 0)[..., None], out_col * alpha + bg * (1 - alpha), f)
            # 人物区域外不动；人物区域里原本是灰地面的像素（不红、不绿、很亮且低饱和但不在素体上）由分割决定，这里不额外处理
            rgb = np.clip(out, 0, 255).astype(np.uint8)
        wr.stdin.write(rgb.tobytes())
        n += 1
    wr.stdin.close(); wr.wait(); rd.wait()
    print(f"done: {n} frames, swapped {spans} -> {a.dst}")


if __name__ == "__main__":
    main()
