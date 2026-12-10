#!/usr/bin/env bash
# 验收图：5fps 接触表、开头一段的脸部特写条、每秒一帧概览。
# 用法：qa_sheets.sh <视频> <输出目录> [脸部 x y 边长] [脸部条时长秒=1.6]
#   给了脸部框才出脸部条；框按视频像素，取一个正方形，盖住脸即可。
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 2 ] || { echo "用法：$0 <视频> <输出目录> [x y 边长] [脸部条秒数=1.6]" >&2; exit 1; }
IN="$1"; OUT="$2"; mkdir -p "$OUT"
NAME=$(basename "${IN%.*}")

ffmpeg -hide_banner -v error -y -i "$IN" \
  -vf "fps=5,scale=440:-2,$(ts_label 18),tile=5x$(rows_for "$IN" 5 5):padding=4:margin=4" -frames:v 1 "$OUT/${NAME}_5fps.png"
echo "接触表：$OUT/${NAME}_5fps.png"

ffmpeg -hide_banner -v error -y -i "$IN" \
  -vf "fps=1,scale=640:-2,$(ts_label 22),tile=4x$(rows_for "$IN" 1 4):padding=4:margin=4" -frames:v 1 "$OUT/${NAME}_1fps.png"
echo "概览：  $OUT/${NAME}_1fps.png"

if [ "$#" -ge 5 ]; then
  X="$3"; Y="$4"; S="$5"; T="${6:-1.6}"
  ffmpeg -hide_banner -v error -y -t "$T" -i "$IN" \
    -vf "crop=${S}:${S}:${X}:${Y},scale=260:260,fps=12.5,$(ts_label 16),tile=10x$(rows_for "$IN" 12.5 10 "$T"):padding=3:margin=3" \
    -frames:v 1 "$OUT/${NAME}_脸部_0-${T}s.png"
  echo "脸部条：$OUT/${NAME}_脸部_0-${T}s.png"
fi
echo "下一步：对着原片逐项查动作时间点、切点、红白分配、视线、道具、机位。"
