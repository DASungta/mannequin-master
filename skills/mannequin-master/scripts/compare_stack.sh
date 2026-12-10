#!/usr/bin/env bash
# 把几条视频上下叠成一条对照视频：原片 / 白模 / 成片，或者白模 / 成片。
# 每条缩放到同一宽度；短的那条停在最后一帧，直到最长的那条放完。
# 用法：compare_stack.sh <输出.mp4> [选项] <视频1> <视频2> [视频3 …]
#   --audio <文件>      合上这条音轨（配音片段或带配音的视频）；不给就无声
#   --width <像素>      每层的宽度，默认 1280
#   --crop1 <w:h:x:y>   先裁第 1 条（原片常带黑边或字幕）
#   --ss1 <秒> --t1 <秒> 第 1 条只取这一段（直接用整部原片时）
# 例：compare_stack.sh 对比_原片vs白模.mp4 --audio 配音.m4a --ss1 297.28 --t1 11.52 --crop1 1662:712:129:144 原片.mp4 白模整段.mp4
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 3 ] || { sed -n '2,10p' "$0" >&2; exit 1; }
OUT="$1"; shift
AUDIO=""; WIDTH=1280; CROP1=""; SS1=""; T1=""; FILES=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --audio) AUDIO="$2"; shift 2 ;;
    --width) WIDTH="$2"; shift 2 ;;
    --crop1) CROP1="$2"; shift 2 ;;
    --ss1)   SS1="$2"; shift 2 ;;
    --t1)    T1="$2"; shift 2 ;;
    *) FILES+=("$1"); shift ;;
  esac
done
[ "${#FILES[@]}" -ge 2 ] || { echo "至少要两条视频" >&2; exit 1; }

FPS=$(probe "${FILES[${#FILES[@]}-1]}" r_frame_rate)   # 按最后一条（生成结果）的帧率
dur() { ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$1"; }
MAX=0; INPUTS=(); FC=""; LABELS=""; i=0
for F in "${FILES[@]}"; do
  [ -f "$F" ] || { echo "找不到：$F" >&2; exit 1; }
  if [ "$i" -eq 0 ] && [ -n "$T1" ]; then D="$T1"; else D=$(dur "$F"); fi
  MAX=$(awk -v a="$MAX" -v b="$D" 'BEGIN{print (b>a)?b:a}')
  if [ "$i" -eq 0 ]; then
    [ -n "$SS1" ] && INPUTS+=(-ss "$SS1")
    [ -n "$T1" ] && INPUTS+=(-t "$T1")
  fi
  INPUTS+=(-i "$F")
  PRE=""; [ "$i" -eq 0 ] && [ -n "$CROP1" ] && PRE="crop=${CROP1},"
  FC="${FC}[${i}:v]${PRE}scale=${WIDTH}:-2,setsar=1,fps=${FPS},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=60[v${i}];"
  LABELS="${LABELS}[v${i}]"; i=$((i + 1))
done
FC="${FC}${LABELS}vstack=inputs=${i},format=yuv420p[v]"

AMAP=(-an)
if [ -n "$AUDIO" ]; then INPUTS+=(-i "$AUDIO"); AMAP=(-map "${i}:a:0" -c:a aac -b:a 192k -af apad); fi
mkdir -p "$(dirname "$OUT")"

ffmpeg -hide_banner -v error -y "${INPUTS[@]}" -filter_complex "$FC" -map "[v]" "${AMAP[@]}" \
  -c:v libx264 -crf 18 -t "$MAX" -movflags +faststart "$OUT"
echo "完成：${OUT}（${i} 层，每层宽 ${WIDTH}，时长 ${MAX}s）"
