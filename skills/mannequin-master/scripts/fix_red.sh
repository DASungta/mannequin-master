#!/usr/bin/env bash
# 把白模里偏砖红、偏橙、偏珊瑚色的红校成正红。只动红色，绿幕和白色素体不变。
# 视频参考模型常把源片真人的肤色带进红色素体，改提示词压不住；这一步在本地做，不花钱。
#
# 用法：fix_red.sh <输入> <输出.mp4> [选项]
#   --hue <度>        红色的色相偏移，默认 -12（往品红方向转，抵消偏橙）；偏得厉害用 -14 到 -16
#   --sat <量>        红色的饱和度增量，默认 0.25
#   --frames <N>      只输出前 N 帧（顺手把模型多给的零点几秒剪掉）
#   --preview <秒>    不出视频，只把这一秒的“校色前 | 校色后”并排存成 <输出>.png，先看效果再跑整段
# 例：fix_red.sh 白模v1.mp4 试样 --preview 6.0        → 试样.png
#     fix_red.sh 白模v1.mp4 白模_无声.mp4 --frames 375
#
# 为什么写得这么啰嗦：生成的视频一般不带色彩标签。不指明矩阵就做 YUV→RGB→YUV，
# 整个画面（包括白模和绿幕）都会变色。这里进出都按 bt709 换算，并给输出打上 bt709 标签。
# 只调红色（colors=r）；把黄色也算进去的话，白色素体的暖色暗部会跟着偏黄。
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 2 ] || { sed -n '2,14p' "$0" >&2; exit 1; }
IN="$1"; OUT="$2"; shift 2
HUE=-12; SAT=0.25; FRAMES=""; PREVIEW=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --hue) HUE="$2"; shift 2 ;;
    --sat) SAT="$2"; shift 2 ;;
    --frames) FRAMES="$2"; shift 2 ;;
    --preview) PREVIEW="$2"; shift 2 ;;
    *) echo "不认识的参数：$1" >&2; exit 1 ;;
  esac
done

ACC="flags=accurate_rnd+full_chroma_int+full_chroma_inp"
TO_RGB="scale=in_color_matrix=bt709:out_range=pc:${ACC},format=gbrp"
FIX="huesaturation=hue=${HUE}:saturation=${SAT}:colors=r:strength=3"
TO_YUV="scale=out_color_matrix=bt709:out_range=tv:${ACC},format=yuv420p"

if [ -n "$PREVIEW" ]; then
  PNG="${OUT%.png}.png"
  ffmpeg -hide_banner -v error -y -ss "$PREVIEW" -i "$IN" -frames:v 1 -filter_complex \
    "[0:v]${TO_RGB},split[a][b];[b]${FIX}[c];[a][c]hstack,scale=iw/2:-2" "$PNG"
  echo "试样：${PNG}（左：校色前，右：校色后；hue=${HUE} sat=${SAT}）"
  echo "看三样：红色是不是正红；白色素体有没有偏黄或偏粉；绿幕有没有变色。后两样变了就把 --hue 往 0 收一点。"
  exit 0
fi

LIMIT=(); [ -n "$FRAMES" ] && LIMIT=(-frames:v "$FRAMES")
ffmpeg -hide_banner -v error -y -i "$IN" -an -vf "${TO_RGB},${FIX},${TO_YUV}" ${LIMIT[@]+"${LIMIT[@]}"} \
  -c:v libx264 -preset slow -crf 14 \
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv -movflags +faststart "$OUT"
echo "完成：${OUT}（$(probe "$OUT" nb_frames) 帧，hue=${HUE} sat=${SAT}，无声）"
echo "模型的原始输出留着别删；校色版用 mux_audio.sh 合回配音。"
