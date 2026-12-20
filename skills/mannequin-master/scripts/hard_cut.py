#!/usr/bin/env python3
"""把参考视频里的叠化、虚焦转场换成干净的硬切，总帧数和时长不变。

视频参考模型会照着叠化的那几帧画出重影的素体。上传前先把转场帧去掉：
转场帧整段丢弃，切点前后各取一小段干净画面稍微放慢，把空出来的位置补满，
所以转场以外的画面一帧不动，配音和卡点照常对得上；被放慢的那一小段，动作和原片最多差零点几秒。

用法：
  python hard_cut.py 输入.mp4 输出.mp4 --drop 130-132
  python hard_cut.py 输入.mp4 输出.mp4 --drop 49-64@56 --before 15 --after 23

  --drop A-B[@C]  第 A 到 B 帧（两端都包含，按输入视频的帧号从 0 数）是转场帧，丢弃。
                  @C：新镜头从输出的第 C 帧开始，默认取 A 和 B 的正中间。可以写多个 --drop。
  --before N      切点前拿多少帧干净画面来拉长，默认是丢弃帧数的 2 倍、至少 8 帧
  --after N       切点后同理

注意：
  - 先逐帧确认那真的是转场。镜头快速推近时的失焦看着像转场，其实动作是连续的，不要切。
  - 拉长的范围不要跨过别的剪辑点，转场离别的切点很近时把 --before / --after 调小。
  - 只需要 ffmpeg，不用显卡。输出没有声音。
  - 提示词里要写明这个切点是“干净的直接切换，没有叠化、重影和虚焦过渡”。
"""
import argparse, json, subprocess, sys

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(errors="replace")


def probe(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                                   "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames,"
                                   "color_space,color_primaries,color_transfer,color_range", "-of", "json", path])
    return json.loads(out)["streams"][0]


def main():
    if len(sys.argv) < 4:
        print(__doc__); sys.exit(1)
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--drop", action="append", required=True)
    ap.add_argument("--before", type=int, default=None)
    ap.add_argument("--after", type=int, default=None)
    a = ap.parse_args()

    s = probe(a.src)
    w, h, total = s["width"], s["height"], int(s["nb_read_frames"])
    num, den = (int(x) for x in s["r_frame_rate"].split("/"))
    fps = num / den

    # 输出帧 → 取输入的哪一帧
    src_of = list(range(total))
    for spec in a.drop:
        rng, _, cut = spec.partition("@")
        A, B = (int(x) for x in rng.split("-"))
        C = int(cut) if cut else (A + B + 1) // 2
        n = B - A + 1
        nb = a.before if a.before is not None else max(8, 2 * n)
        na = a.after if a.after is not None else max(8, 2 * n)
        lo, hi = max(A - nb, 0), min(B + na, total - 1)
        if not (0 <= A <= B < total and A <= C <= B + 1 and lo < A and hi > B):
            sys.exit(f"--drop {spec} 不合理：视频共 {total} 帧；切点 C 要落在 A 到 B+1 之间，转场前后都要有干净画面")
        for o in range(lo, C):          # 切点前：输入 lo..A-1 拉长到输出 lo..C-1
            src_of[o] = round(lo + (o - lo) * (A - 1 - lo) / max(C - 1 - lo, 1))
        for o in range(C, hi + 1):      # 切点后：输入 B+1..hi 拉长到输出 C..hi
            src_of[o] = round(B + 1 + (o - C) * (hi - B - 1) / max(hi - C, 1))
        print(f"丢弃第 {A}–{B} 帧；硬切在输出第 {C} 帧（{C / fps:.3f} 秒）；"
              f"第 {lo}–{C - 1} 帧和第 {C}–{hi} 帧是放慢补上的（{lo / fps:.2f}–{(hi + 1) / fps:.2f} 秒）")
    if any(y < x for x, y in zip(src_of, src_of[1:])):
        sys.exit("几处 --drop 的拉长范围互相重叠了，把 --before / --after 调小")

    size = w * h * 3 // 2
    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.src, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                          stdout=subprocess.PIPE)
    tags = []
    for key, opt in (("color_space", "-colorspace"), ("color_primaries", "-color_primaries"),
                     ("color_transfer", "-color_trc"), ("color_range", "-color_range")):
        if s.get(key) and s[key] != "unknown": tags += [opt, s[key]]
    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}",
                           "-r", s["r_frame_rate"], "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "12",
                           "-pix_fmt", "yuv420p", *tags, "-an", a.dst], stdin=subprocess.PIPE)
    cur, buf = -1, None
    for o in range(total):
        while cur < src_of[o]:
            buf = rd.stdout.read(size); cur += 1
        if buf is None or len(buf) < size:
            sys.exit(f"读到第 {cur} 帧就没有数据了")
        wr.stdin.write(buf)
    wr.stdin.close(); wr.wait(); rd.kill()
    print(f"完成：{a.dst}（{total} 帧，{total / fps:.3f} 秒，和输入一样长）")
    print("检查：把切点前后各 0.5 秒逐帧拼成一张图，确认没有残留的重影帧。")


if __name__ == "__main__":
    main()
