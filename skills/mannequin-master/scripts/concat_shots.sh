#!/usr/bin/env bash
# 多镜头拼接：每个镜头按帧截取，尺寸统一到第一段，按顺序接成一条无声视频。
# 用法：concat_shots.sh <输出.mp4> <帧率> <片段1> <起始帧> <结束帧> [<片段2> <起始帧> <结束帧> …]
#   起始帧、结束帧都包含在内，从 0 数。比如 0 64 就是前 65 帧。
#   生成结果比原片整体滞后时，把起始帧设成偏移量（例：滞后 1.6 秒、25fps → 起始帧 40）。
# 例：concat_shots.sh 整段_无声.mp4 25 A.mp4 40 100 B.mp4 0 64 C.mp4 0 61 D.mp4 0 99
# 拼好后用 mux_audio.sh 合回原配音。
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 5 ] && [ $(( ($# - 2) % 3 )) -eq 0 ] || { sed -n '2,8p' "$0" >&2; exit 1; }
OUT="$1"; FPS="$2"; shift 2

W=$(probe "$1" width); H=$(probe "$1" height)
INPUTS=(); FC=""; LABELS=""; i=0; TOTAL=0
while [ "$#" -gt 0 ]; do
  F="$1"; S="$2"; E="$3"; shift 3
  [ -f "$F" ] || { echo "找不到：$F" >&2; exit 1; }
  [ "$S" -ge 0 ] && [ "$E" -ge "$S" ] || { echo "帧号不对：${F} 第 ${S}–${E} 帧（要求 0 ≤ 起始 ≤ 结束，两端都包含）" >&2; exit 1; }
  INPUTS+=(-i "$F")
  FC="${FC}[${i}:v]trim=start_frame=${S}:end_frame=$((E + 1)),setpts=PTS-STARTPTS,scale=${W}:${H}:flags=lanczos,setsar=1,fps=${FPS}[v${i}];"
  LABELS="${LABELS}[v${i}]"
  printf "段 %d：%s 第 %d–%d 帧（%d 帧）\n" "$((i + 1))" "$F" "$S" "$E" "$((E - S + 1))"
  TOTAL=$((TOTAL + E - S + 1)); i=$((i + 1))
done
FC="${FC}${LABELS}concat=n=${i}:v=1:a=0,format=yuv420p[v]"
mkdir -p "$(dirname "$OUT")"

ffmpeg -hide_banner -v error -y "${INPUTS[@]}" -filter_complex "$FC" -map "[v]" \
  -c:v libx264 -preset slow -crf 15 -r "$FPS" -an "$OUT"

N=$(ffprobe -v error -select_streams v:0 -count_packets -show_entries stream=nb_read_packets -of default=nw=1:nk=1 "$OUT")
D=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$OUT")
echo "完成：${OUT}（${W}x${H}，${N} 帧，${D}s；预计 ${TOTAL} 帧）"
echo "切点（秒）：每段的累计帧数 ÷ ${FPS}。每个切点都出一张接缝图检查，例："
echo "  ffmpeg -ss <切点-0.8> -t 1.6 -i \"$OUT\" -vf fps=10,scale=480:-2,tile=4x4 -frames:v 1 接缝.png"
