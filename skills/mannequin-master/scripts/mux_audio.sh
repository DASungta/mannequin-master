#!/usr/bin/env bash
# 把原片配音合回生成的视频。生成模型关了音频也可能带一条音轨，这里一律换掉。
# 配音比画面短就在结尾补静音；比画面长就截到画面长度。
# 用法：mux_audio.sh <视频> <带配音的片段或音频文件> <输出>
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -eq 3 ] || { echo "用法：$0 <视频> <配音来源> <输出>" >&2; exit 1; }
V="$1"; A="$2"; OUT="$3"
HAS=$(ffprobe -v error -select_streams a:0 -show_entries stream=codec_name -of default=nw=1:nk=1 "$A" || true)
[ -n "$HAS" ] || { echo "配音来源里没有音轨：$A" >&2; exit 1; }
mkdir -p "$(dirname "$OUT")"

ffmpeg -hide_banner -v error -y -i "$V" -i "$A" -map 0:v:0 -map 1:a:0 \
  -c:v copy -af apad -c:a aac -b:a 192k -shortest -movflags +faststart "$OUT"

VD=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$V")
OD=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$OUT")
echo "完成：${OUT}（画面 ${VD}s，成片 ${OD}s）"
