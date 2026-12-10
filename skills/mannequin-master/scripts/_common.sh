#!/usr/bin/env bash
# 各脚本共用：找到 ffmpeg，挑一个给时间码用的字体。
# ffmpeg 不在 PATH 上时，设置 FFMPEG_DIR=<ffmpeg 和 ffprobe 所在目录>。
[ -n "${FFMPEG_DIR:-}" ] && export PATH="$FFMPEG_DIR:$PATH"
export PATH="$PATH:$HOME/.local/bin"

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "找不到 ffmpeg/ffprobe：请安装，或设置 FFMPEG_DIR 指向它们所在的目录" >&2
  exit 1
fi

FONT=""
for f in /System/Library/Fonts/Supplemental/Arial.ttf /System/Library/Fonts/Helvetica.ttc \
         /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf C:/Windows/Fonts/arial.ttf; do
  if [ -f "$f" ]; then FONT="$f"; break; fi
done

# 时间码叠字：有字体就画，没有就不画
ts_label() {
  if [ -n "$FONT" ]; then
    printf "drawtext=fontfile='%s':text='%%{pts\\:hms}':x=8:y=8:fontsize=%s:fontcolor=white:box=1:boxcolor=black@0.55" "$FONT" "${1:-22}"
  else
    printf "null"
  fi
}

probe() {  # probe <文件> <字段>  例：probe a.mp4 width
  ffprobe -v error -select_streams v:0 -show_entries "stream=$2" -of default=nw=1:nk=1 "$1"
}

rows_for() {  # rows_for <文件> <fps> <列数> [限时秒] → 拼图需要的行数
  local d; d=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$1")
  awk -v d="$d" -v f="$2" -v c="$3" -v t="${4:-0}" 'BEGIN{ if (t>0 && t<d) d=t; n=int(d*f+0.999); r=int((n+c-1)/c); if (r<1) r=1; print r }'
}
