#!/usr/bin/env bash
# 列出视频的镜头切点，并出一张带时间码的接触表，用来挑单镜头片段。
# 用法：scene_cuts.sh <视频> <输出目录> [阈值，默认 6；越小切点越多] [接触表帧率，默认 2]
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 2 ] || { echo "用法：$0 <视频> <输出目录> [阈值=6] [接触表fps=2]" >&2; exit 1; }
IN="$1"; OUT="$2"; TH="${3:-6}"; FPS="${4:-2}"
mkdir -p "$OUT"

W=$(probe "$IN" width); H=$(probe "$IN" height); R=$(probe "$IN" r_frame_rate)
DUR=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$IN")
echo "尺寸 ${W}x${H}  帧率 ${R}  时长 ${DUR}s"

echo "== 切点（秒  分数；分数接近阈值的要对着接触表核实）=="
ffmpeg -hide_banner -nostats -i "$IN" -vf "scdet=threshold=${TH}" -an -f null - 2>&1 \
  | { grep -o 'lavfi.scd.score: [0-9.]*, lavfi.scd.time: [0-9.]*' || true; } \
  | awk -F'[:,] *' '{printf "%8.2f  %6.1f\n", $4, $2}' | tee "$OUT/切点.txt"

COLS=6
ffmpeg -hide_banner -v error -y -i "$IN" \
  -vf "fps=${FPS},scale=400:-2,$(ts_label 18),tile=${COLS}x$(rows_for "$IN" "$FPS" "$COLS"):padding=4:margin=4" \
  -frames:v 1 "$OUT/接触表_${FPS}fps.png"
echo "接触表：$OUT/接触表_${FPS}fps.png"
echo "挑好片段后导出（例）："
echo "  ffmpeg -ss 起 -to 止 -i \"$IN\" -vf crop=宽:高:x:y -an -c:v libx264 -crf 14 无声.mp4"
echo "  ffmpeg -ss 起 -to 止 -i \"$IN\" -vf crop=宽:高:x:y -c:v libx264 -crf 14 -c:a aac 带配音.mp4"
