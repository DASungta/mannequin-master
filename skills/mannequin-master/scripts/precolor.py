#!/usr/bin/env python3
"""本地去肖像预着色：把视频里的人涂成红/白色块（保留明暗形体），头部抹平，背景换绿幕。

白模只要动作和形态。先在本地把演员的肖像和布景真正去掉，再交给视频参考模型做立体素体。
这一步的标准是“人看不出是谁”，不是“改到审核放行为止”。

做法：
  1. 按剪辑点分镜头；每个镜头里用 YOLO 分割 + 跟踪，给每个人一个轨迹号。
  2. 认人只看衣服：去掉头部（姿态关键点）和皮肤色后，统计浅色布料和深色布料的比例，
     整条轨迹投票，决定红还是白（--red bright：衣服浅的人涂红）。
  3. 两个人重叠的像素按该像素的衣服颜色归属；其余重叠小的在上（前景手臂通常更小）。
  4. 人物区域保留平滑后的明暗，换成纯红/纯白色调；头部整块抹平；背景整块绿。

两种模式：
  --mode face（推荐）：只把每个人的头部（脸和头发）糊成色块，其余画面原样保留。动作信息一点不丢，
                      视频参考模型自己做素体。成年演员近景被审核拦下时用它。
  --mode color：按上面的做法整个涂成红白色块。分割漏掉的手和手臂会直接从动作里消失，一般不用。
face 模式之后要逐镜头检查漏糊（侧脸、被手挡住的脸姿态常漏检），漏掉的段用 blur_face_span.sh 补。

需要：ultralytics、opencv-python-headless、numpy、ffmpeg（GPU 上快很多）。
用法：
  python precolor.py 输入.mp4 输出.mp4 --mode face --cuts 29,86,91 [--cache pass1.pkl]
  python precolor.py 输入.mp4 输出.mp4 --mode color --cuts 29,86,91 [--shot-color 0=red,3=white] [--debug 目录]
  --cuts        剪辑点帧号（新镜头的第一帧，按输入视频自己的帧率从 0 数），逗号分隔；不给就按帧差自动找
  默认 --mode face。有 CUDA 显卡时快很多，没有也能在 CPU 上跑（慢）。
  --shot-color  强制某个镜头（从 0 数）里所有人用同一种颜色，用来修单人镜头的误判

face 模式常用的调整（都只改第 2 遍，配合 --cache 可以反复试，不用重新检测）：
  --pose-sizes 640,960,1280   多个输入尺寸各检测一遍再合并。人物占满画面（近景、竖幅半身）时，
                              只用 1280 反而会漏掉最大的那个人。换这个参数要删掉旧缓存。
  --fill-gap 25               同一个头前后两次检测之间的缺口（不超过这么多帧）按直线补上；0 为关闭
  --face-scale-shot 2=0.95    某个镜头单独收小或放大头部圆（举在耳边的手、手机被一起糊掉时收小）
  --head-zone x0,y0,x1,y1     只保留中心落在这个框里的头，用来去掉误检到身体上的“头”
跑完会打印“没有任何头部的帧”，对着接触表核实这些帧是真的没人，还是漏检。
"""
import argparse, json, os, subprocess, sys
import numpy as np
import cv2
from ultralytics import YOLO

# Windows 控制台不是 UTF-8 时，打印中文不要报错退出
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(errors="replace")

# 读写两边都要加，否则 RGB 往返一次整帧会暗约 1 个亮度单位
ACCURATE = "scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp"

GREEN = np.array([0, 177, 64], np.float32)
RED = np.array([210, 30, 30], np.float32)
WHITE = np.array([230, 230, 230], np.float32)


def probe(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                   "-show_entries", "stream=width,height,r_frame_rate",
                                   "-of", "json", path])
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], s["r_frame_rate"]


def read_frames(path, w, h):
    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vf", ACCURATE + ",format=rgb24",
                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE)
    while True:
        buf = rd.stdout.read(w * h * 3)
        if len(buf) < w * h * 3: break
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    rd.wait()


def head_cands(pose_res, scale, box_floor):
    """每个人一条：(置信度, 人框, (cx, cy, 半径))。"""
    out = []
    if pose_res.keypoints is None or len(pose_res.keypoints) == 0: return out
    kps = pose_res.keypoints.data.cpu().numpy()
    boxes = pose_res.boxes.xyxy.cpu().numpy(); confs = pose_res.boxes.conf.cpu().numpy()
    for k, b, cf in zip(kps, boxes, confs):
        pts = k[:5]; ok = pts[:, 2] > 0.3
        if ok.sum() < 2: continue
        c = pts[ok, :2].mean(0)
        spread = np.linalg.norm(pts[ok, :2] - c, axis=1).max()
        sh = k[5:7]
        sw = np.linalg.norm(sh[0, :2] - sh[1, :2]) if (sh[:, 2] > 0.3).all() else 0
        # 近景只露出两三个脸部关键点、肩膀又出画时，上面两项都会估小，按人框给一个下限
        floor = min((b[2] - b[0]) * 0.2, (b[3] - b[1]) * 0.1) if box_floor else 0
        rad = max(spread * 2.2, sw * 0.42, floor, 18) * scale
        out.append((float(cf) * float(pts[:, 2].mean()), b, (float(c[0]), float(c[1] - rad * 0.15), float(rad))))
    return out


def _iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    return inter / (area(a) + area(b) - inter + 1e-6)


def detect_heads(pose, bgr, sizes, scale):
    """一帧里所有头部圆 [(cx, cy, 半径)]。

    一个尺寸：和早期版本完全一样。多个尺寸：每个尺寸各检测一遍，同一个人只留置信度最高的那条。
    姿态模型对“占满画面的人”和“远处的小人”各有偏好的输入尺寸，合并后两头都不漏。
    """
    multi = len(sizes) > 1
    cands = []
    for s in sizes:
        cands += head_cands(pose.predict(bgr, conf=0.2, imgsz=s, verbose=False)[0], scale, multi)
    if not multi: return [c[2] for c in cands]
    cands.sort(key=lambda t: -t[0]); keep = []
    for x in cands:
        if all(_iou(x[1], y[1]) < 0.55 and
               np.hypot(x[2][0] - y[2][0], x[2][1] - y[2][1]) > 0.5 * max(x[2][2], y[2][2]) for y in keep):
            keep.append(x)
    return [k[2] for k in keep]


def fill_gaps(frames, max_gap):
    """把同一个头前后两次检测之间的缺口按直线补上（只在同一个镜头里，缺口不超过 max_gap 帧）。

    侧脸、转身、被手挡住时姿态会连着漏几帧到十几帧；前后都检测到了，中间的位置就能补出来。
    返回补了多少处。
    """
    live, done = [], []   # 每条轨迹：[(帧号, (cx, cy, 半径)), …]
    for n, f in enumerate(frames):
        hs = [tuple(h) for h in f["heads"]]; used = set()
        still = []
        for t in live: (still if n - t[-1][0] <= max_gap else done).append(t)
        live = still
        for t in sorted(live, key=lambda t: n - t[-1][0]):   # 刚断的轨迹先挑
            ln, lh = t[-1]; gap = n - ln
            if frames[ln]["shot"] != f["shot"]: continue
            best = min(((np.hypot(x[0] - lh[0], x[1] - lh[1]), i) for i, x in enumerate(hs)
                        if i not in used and 0.5 < x[2] / lh[2] < 2), default=None)
            if best and best[0] < lh[2] * (0.8 + 0.12 * gap):
                t.append((n, hs[best[1]])); used.add(best[1])
        for i, x in enumerate(hs):
            if i not in used: live.append([(n, x)])
    filled = 0
    for t in live + done:
        for (a, p), (b, q) in zip(t, t[1:]):
            for j in range(a + 1, b):
                u = (j - a) / (b - a)
                frames[j]["heads"] = list(frames[j]["heads"]) + [tuple(p[i] * (1 - u) + q[i] * u for i in range(3))]
                filled += 1
    return filled


def frame_ranges(nums):
    """[3,4,5,9] → '3-5, 9'"""
    out = []
    for n in nums:
        if out and n == out[-1][1] + 1: out[-1][1] = n
        else: out.append([n, n])
    return ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--red", choices=["bright", "dark"], default="bright")
    ap.add_argument("--cuts", default=None)
    ap.add_argument("--shot-color", default="")
    ap.add_argument("--seg-model", default="yolo11x-seg.pt")
    ap.add_argument("--pose-model", default="yolo11x-pose.pt")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", type=int, default=1280)
    ap.add_argument("--head-scale", type=float, default=1.0)
    ap.add_argument("--shade-gain", type=float, default=1.6)
    ap.add_argument("--reassign-min", type=float, default=0.0,
                    help="像素级纠正（默认关）：成片布料才改颜色。实测会把对方的白袖口、本人的黑头发改错，慎用")
    ap.add_argument("--cache", default=None, help="第 1 遍结果缓存文件（.pkl），存在就直接读")
    ap.add_argument("--mode", choices=["color", "face"], default="face",
                    help="color：整个人涂红/白色块；face：只把头部（含头发）重度模糊，其余保留原画面")
    ap.add_argument("--face-scale", type=float, default=1.25, help="face 模式下头部圆的放大系数")
    ap.add_argument("--face-scale-shot", default="", help="按镜头（从 0 数）单独指定放大系数，例 2=0.95,3=0.8；"
                    "近景里默认的圆会盖住举在耳边的手和道具时，用它收小")
    ap.add_argument("--pose-sizes", default=None,
                    help="姿态检测的输入尺寸，逗号分隔，例 640,960,1280；默认只用 --imgsz。人物占满画面时用多个尺寸")
    ap.add_argument("--fill-gap", type=int, default=25,
                    help="同一个头前后两次检测之间不超过这么多帧的缺口，按直线补上；0 为关闭")
    ap.add_argument("--head-zone", default="",
                    help="x0,y0,x1,y1（像素）：只保留中心落在框里的头，用来去掉误检到身体上的头")
    ap.add_argument("--debug", default=None)
    a = ap.parse_args()
    pose_sizes = [int(x) for x in a.pose_sizes.split(",")] if a.pose_sizes else [a.imgsz]

    w, h, fps = probe(a.src)
    seg = YOLO(a.seg_model); pose = YOLO(a.pose_model)
    forced = {int(k): v for k, v in (x.split("=") for x in a.shot_color.split(",") if x)}

    # ---------- 第 1 遍：分割、跟踪、头部、衣服特征 ----------
    cuts = sorted(int(x) for x in a.cuts.split(",")) if a.cuts else None
    prev_small = None
    frames = []  # 每帧：dets [(packed_mask, key, score, area)], heads
    shot = 0; n = 0
    import pickle
    cached = a.cache and os.path.exists(a.cache)
    if cached:
        frames = pickle.load(open(a.cache, "rb"))
    for rgb in ([] if cached else read_frames(a.src, w, h)):
        small = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (64, 28)).astype(np.float32)
        is_cut = (n in cuts) if cuts is not None else (prev_small is not None and np.abs(small - prev_small).mean() > 40)
        prev_small = small
        if n > 0 and is_cut:
            shot += 1
            if getattr(seg, "predictor", None) is not None and getattr(seg.predictor, "trackers", None):
                for t in seg.predictor.trackers: t.reset()
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        # face 模式只用头部位置，跳过分割和跟踪（省一半时间）
        r = None if a.mode == "face" else seg.track(bgr, classes=[0], conf=a.conf, imgsz=a.imgsz, retina_masks=True,
                                                    persist=True, tracker="bytetrack.yaml", verbose=False)[0]
        heads = detect_heads(pose, bgr, pose_sizes, a.head_scale)
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        Hh, S, V = hsv[..., 0].astype(np.float32) * 2, hsv[..., 1] / 255.0, hsv[..., 2].astype(np.float32)
        headmask = np.zeros((h, w), np.uint8)
        for cx, cy, rad in heads: cv2.circle(headmask, (int(cx), int(cy)), int(rad), 1, -1)
        skin = (Hh >= 5) & (Hh <= 35) & (S > 0.28) & (S < 0.75) & (V > 70)
        cream = (V > 135) & (S < 0.45) & ~skin
        dark = V < 70
        dets = []
        if r is not None and r.masks is not None:
            ms = r.masks.data.cpu().numpy() > 0.5
            ids = r.boxes.id.cpu().numpy().astype(int) if r.boxes.id is not None else [None] * len(ms)
            for i, m in enumerate(ms):
                area = int(m.sum())
                if area < 400: continue
                body = m & (headmask == 0)
                nb = max(int(body.sum()), 1)
                score = float((cream & body).sum() - (dark & body).sum()) / nb
                key = f"{shot}:{ids[i]}" if ids[i] is not None else f"{shot}:f{n}_{i}"
                dets.append((np.packbits(m), key, score, area))
        frames.append({"shot": shot, "dets": dets, "heads": heads})
        n += 1
        if n % 50 == 0: print(f"pass1 {n}", file=sys.stderr, flush=True)

    if a.cache and not cached:
        pickle.dump(frames, open(a.cache, "wb"))

    # ---------- 头部清理：去误检、补缺口（缓存里存的是清理前的原始检测，可以换参数反复试） ----------
    if a.head_zone:
        zx0, zy0, zx1, zy1 = (float(v) for v in a.head_zone.split(","))
        dropped = 0
        for f in frames:
            keep = [hd for hd in f["heads"] if zx0 <= hd[0] <= zx1 and zy0 <= hd[1] <= zy1]
            dropped += len(f["heads"]) - len(keep); f["heads"] = keep
        print(f"--head-zone 去掉了 {dropped} 个框外的头", file=sys.stderr)
    if a.fill_gap > 0:
        print(f"--fill-gap 补了 {fill_gaps(frames, a.fill_gap)} 处", file=sys.stderr)
    empty = [i for i, f in enumerate(frames) if not f["heads"]]
    if empty:
        print(f"没有任何头部的帧（共 {len(empty)} 帧，对着接触表核实是没人还是漏检）：{frame_ranges(empty)}", file=sys.stderr)

    # ---------- 轨迹投票 ----------
    acc = {}
    for f in frames:
        for _, key, score, area in f["dets"]:
            s, wsum = acc.get(key, (0.0, 0.0)); acc[key] = (s + score * area, wsum + area)
    track_score = {k: s / max(wsum, 1) for k, (s, wsum) in acc.items()}

    def color_of(key, shot):
        if shot in forced: return forced[shot]
        bright = track_score[key] > 0
        return "red" if (bright if a.red == "bright" else not bright) else "white"

    if a.debug:
        os.makedirs(a.debug, exist_ok=True)
        summ = {}
        for f in frames:
            for _, key, score, area in f["dets"]:
                d = summ.setdefault(key, {"shot": f["shot"], "frames": 0, "area": 0})
                d["frames"] += 1; d["area"] += area
        for k, d in summ.items():
            d["score"] = round(track_score[k], 3); d["color"] = color_of(k, d["shot"]); d["area"] //= max(d["frames"], 1)
        json.dump(summ, open(os.path.join(a.debug, "tracks.json"), "w"), ensure_ascii=False, indent=1)
        print(json.dumps(summ, ensure_ascii=False), file=sys.stderr)

    # ---------- 第 2 遍：上色 ----------
    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{w}x{h}", "-r", fps, "-i", "-", "-c:v", "libx264", "-crf", "14",
                           "-preset", "medium", "-vf", ACCURATE + ",format=yuv420p", "-pix_fmt", "yuv420p", a.dst], stdin=subprocess.PIPE)
    if a.mode == "face":
        # 只遮脸：原画面不动，头部（含头发）圆内整块重度模糊成一团。
        # 姿态漏检某个人时（侧脸、被手挡住），逐个沿用同一镜头里前几帧这个头的位置，最多 6 帧，避免脸闪出来。
        shot_scale = {int(k): float(v) for k, v in (x.split("=") for x in a.face_scale_shot.split(",") if x)}
        kept, last_shot = [], -1   # [(cx, cy, rad, 已沿用帧数)]
        for f, rgb in zip(frames, read_frames(a.src, w, h)):
            cur = [tuple(hd) for hd in f["heads"]]
            if f["shot"] != last_shot:
                kept, last_shot = [], f["shot"]
            carry = [(cx, cy, rad, age + 1) for cx, cy, rad, age in kept
                     if age < 6 and all(np.hypot(cx - x, cy - y) > 1.5 * max(rad, r2) for x, y, r2 in cur)]
            kept = [(cx, cy, rad, 0) for cx, cy, rad in cur] + carry
            heads = [(cx, cy, rad) for cx, cy, rad, _ in kept]
            out = rgb.astype(np.float32)
            for cx, cy, rad in heads:
                R = rad * shot_scale.get(f["shot"], a.face_scale)
                blk = max(48, int(R / 2.5))   # 色块随头部大小放大，否则近景大脸还能看出眉眼
                x0, y0 = int(max(cx - 2 * R, 0)), int(max(cy - 2 * R, 0))
                x1, y1 = int(min(cx + 2 * R, w)), int(min(cy + 2 * R, h))
                if x1 <= x0 or y1 <= y0: continue
                patch = out[y0:y1, x0:x1]
                # 缩到很小再放大：等效于极重的模糊，但不受核大小拖慢
                ph, pw = patch.shape[:2]
                tiny = cv2.resize(patch, (max(pw // blk, 2), max(ph // blk, 2)), interpolation=cv2.INTER_AREA)
                flat = cv2.GaussianBlur(cv2.resize(tiny, (pw, ph), interpolation=cv2.INTER_LINEAR), (0, 0), 3)
                hm = np.zeros((y1 - y0, x1 - x0), np.float32)
                cv2.circle(hm, (int(cx - x0), int(cy - y0)), int(R), 1.0, -1)
                hm = cv2.GaussianBlur(hm, (0, 0), R * 0.12 + 1)[..., None]
                out[y0:y1, x0:x1] = patch * (1 - hm) + flat * hm
            wr.stdin.write(np.clip(out, 0, 255).astype(np.uint8).tobytes())
        wr.stdin.close(); wr.wait()
        print(f"done (face): {len(frames)} frames -> {a.dst}")
        return
    for f, rgb in zip(frames, read_frames(a.src, w, h)):
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        S, V = hsv[..., 1] / 255.0, hsv[..., 2].astype(np.float32)
        L = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 2.0)
        cream = (V > 135) & (S < 0.45)
        dark = V < 70
        owner = np.zeros((h, w), np.int8)  # 0 背景，1 红，2 白
        dets = sorted(f["dets"], key=lambda d: -d[3])  # 大的先画，小的覆盖
        for packed, key, score, area in dets:
            m = np.unpackbits(packed)[: h * w].reshape(h, w).astype(bool)
            c = 1 if color_of(key, f["shot"]) == "red" else 2
            other = (owner > 0) & (owner != c) & m
            owner[m & ~other] = c
            # 重叠处按像素衣服颜色归属
            if a.red == "bright":
                owner[other & cream] = 1; owner[other & dark] = 2
            else:
                owner[other & cream] = 2; owner[other & dark] = 1
            owner[other & ~cream & ~dark] = c
        # 像素级纠正：分割把对方的袖子并进来时，按成片的布料颜色改回去（头部不动）
        if a.reassign_min > 0:
            head = np.zeros((h, w), np.uint8)
            for cx, cy, rad in f["heads"]: cv2.circle(head, (int(cx), int(cy)), int(rad * 1.1), 1, -1)
            redc, whitec = (cream, dark) if a.red == "bright" else (dark, cream)
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
            for frm, to, sel in ((1, 2, whitec), (2, 1, redc)):
                cand = ((owner == frm) & sel & (head == 0)).astype(np.uint8)
                cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, k)
                cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, k)
                nlab, lab, st, _ = cv2.connectedComponentsWithStats(cand, 8)
                big = np.zeros(nlab, bool); big[1:] = st[1:, cv2.CC_STAT_AREA] > a.reassign_min * h * w
                owner[big[lab] & (owner == frm)] = to
        out = np.empty((h, w, 3), np.float32); out[:] = GREEN
        for c, base in ((1, RED), (2, WHITE)):
            m = owner == c
            if not m.any(): continue
            mu = float(L[m].mean())
            shade = np.clip(1.0 + a.shade_gain * (L - mu) / 255.0, 0.5, 1.25)[..., None]
            col = np.clip(base * shade, 0, 255)
            mf = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 1.0)[..., None]
            out = out * (1 - mf) + col * mf
        union = cv2.GaussianBlur((owner > 0).astype(np.float32), (0, 0), 1.0)
        for cx, cy, rad in f["heads"]:
            hm = np.zeros((h, w), np.float32)
            cv2.circle(hm, (int(cx), int(cy)), int(rad), 1.0, -1)
            hm = cv2.GaussianBlur(hm, (0, 0), rad * 0.15 + 1) * union
            if hm.max() < 0.1: continue
            x0, y0 = int(max(cx - 2 * rad, 0)), int(max(cy - 2 * rad, 0))
            x1, y1 = int(min(cx + 2 * rad, w)), int(min(cy + 2 * rad, h))
            patch = out[y0:y1, x0:x1]
            u = np.ascontiguousarray(union[y0:y1, x0:x1])
            sg = rad * 0.45 + 1
            flat = cv2.GaussianBlur(patch * u[..., None], (0, 0), sg) / np.maximum(
                cv2.GaussianBlur(u, (0, 0), sg)[..., None], 1e-3)
            hp = hm[y0:y1, x0:x1, None]
            out[y0:y1, x0:x1] = patch * (1 - hp) + flat * hp
        wr.stdin.write(out.astype(np.uint8).tobytes())
    wr.stdin.close(); wr.wait()
    print(f"done: {len(frames)} frames, {frames[-1]['shot'] + 1} shots -> {a.dst}")


if __name__ == "__main__":
    main()
