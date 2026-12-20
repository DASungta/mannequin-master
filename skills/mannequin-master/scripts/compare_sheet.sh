#!/usr/bin/env bash
# 逐帧对照图：同一时刻的原片和白模拼成一格，按时间排成一张图，用来核对某一拍的动作和时间点。
# 两条视频按秒对齐，帧率不同（比如 30fps 进、25fps 出）也不影响。
# 横幅：每格上原片、下白模；竖幅：每格左原片、右白模。
#
# 用法：compare_sheet.sh <原片> <白模> <输出.png> [起始秒=0] [时长=到结尾] [每秒几格=8] [每行几格=8]
# 例：compare_sheet.sh 素材/无声.mp4 视频/白模v1.mp4 分析/对比_全段.png 0 0 4      # 全段，每秒 4 格
#     compare_sheet.sh 素材/无声.mp4 视频/白模v1.mp4 分析/细查_接杖.png 0 1.2 15 6  # 0–1.2 秒，每秒 15 格
#   时长写 0 表示到结尾。整段看个大概用每秒 4 格；最快的一拍、接道具、切点前后，单独截 1–2 秒、每秒 12–15 格细看。
#   原片这一路要用交给模型的那条参考（或同样裁切的无声版），时间才对得上。
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 3 ] || { sed -n '2,11p' "$0" >&2; exit 1; }
A="$1"; B="$2"; OUT="$3"; SS="${4:-0}"; T="${5:-0}"; FPS="${6:-8}"; COLS="${7:-8}"
dur() { ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$1"; }
if [ "$T" = "0" ]; then
  T=$(awk -v a="$(dur "$A")" -v b="$(dur "$B")" -v s="$SS" 'BEGIN{d=(a<b)?a:b; printf "%.3f", d-s}')
fi
N=$(awk -v t="$T" -v f="$FPS" 'BEGIN{n=int(t*f+0.5); if(n<1)n=1; print n}')
ROWS=$(( (N + COLS - 1) / COLS ))
W=$(probe "$B" width); H=$(probe "$B" height)
if [ "$H" -gt "$W" ]; then
  PRE="scale=-2:420"; STACK="hstack"       # 竖幅：左右并排
else
  PRE="scale=360:-2"; STACK="vstack"       # 横幅：上下叠
fi
LABEL="null"
[ -n "$FONT" ] && LABEL="drawtext=fontfile='${FONT}':text='%{pts\\:hms\\:${SS}}':x=6:y=6:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.55"

mkdir -p "$(dirname "$OUT")"
ffmpeg -hide_banner -v error -y -ss "$SS" -t "$T" -i "$A" -ss "$SS" -t "$T" -i "$B" -filter_complex "\
[0:v]fps=${FPS},${PRE},setsar=1[a];[1:v]fps=${FPS},${PRE},setsar=1[b];\
[a][b]${STACK}=shortest=1,${LABEL},tile=${COLS}x${ROWS}:padding=6:margin=6:color=0x202020" -frames:v 1 "$OUT"
echo "对照图：${OUT}（${SS}–$(awk -v s="$SS" -v t="$T" 'BEGIN{printf "%.2f", s+t}') 秒，每秒 ${FPS} 格，共 ${N} 格；每格里 $([ "$STACK" = hstack ] && echo "左原片、右白模" || echo "上原片、下白模")）"
