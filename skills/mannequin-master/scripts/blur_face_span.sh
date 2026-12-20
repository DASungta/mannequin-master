#!/usr/bin/env bash
# 把视频某一段时间里、某个框内的脸糊掉（柔边椭圆模糊），动作和头部轮廓保留。
# 用途：
#   - 去肖像：precolor.py --mode face 漏检的几帧（侧脸、被手挡住），用它补糊；
#   - 下游拿白模去换人时，糊掉母版某一段的表情或脸型，模型就只参考动作。
#
# 用法：blur_face_span.sh <母版> <输出> <x> <y> <宽> <高> <结束秒> [开始秒=0] [模糊强度=30]
#   x y 宽 高：脸部框（像素，按母版尺寸）。框要盖住整张脸和下巴，头动的范围也要算进去。
#             脸贴着画面边缘时，框可以伸到画面外面（x、y 可以是负数），脚本只糊画面内的部分。
#             糊出来是柔边椭圆，不是硬边方块：硬边的色块可能被视频模型当成实物画出来。
#   结束秒：糊到哪一秒为止；要保留口型对配音时，糊到开口说话前一帧。
# 例：blur_face_span.sh 白模v2.mp4 白模v2_糊脸.mp4 1355 70 280 300 1.04
set -euo pipefail
source "$(dirname "$0")/_common.sh"

[ "$#" -ge 7 ] || { sed -n '2,12p' "$0" >&2; exit 1; }
IN="$1"; OUT="$2"; X="$3"; Y="$4"; W="$5"; H="$6"; END="$7"; START="${8:-0}"; BL="${9:-30}"
# yuv420 要求偶数
W=$(( W / 2 * 2 )); H=$(( H / 2 * 2 )); X=$(( X / 2 * 2 )); Y=$(( Y / 2 * 2 ))
HW=$(( W / 2 )); HH=$(( H / 2 ))
FPS=$(probe "$IN" r_frame_rate); VW=$(probe "$IN" width); VH=$(probe "$IN" height)

# 框伸出画面时（脸贴着画面边缘）：只处理画面内的那部分，椭圆的圆心仍按原来的框算。
# 不这样做的话 crop 会把框挤回画面里，糊的位置就偏了。
CX=$(( X < 0 ? 0 : X )); CY=$(( Y < 0 ? 0 : Y ))
CR=$(( X + W > VW ? VW : X + W )); CB=$(( Y + H > VH ? VH : Y + H ))
CW=$(( (CR - CX) / 2 * 2 )); CH=$(( (CB - CY) / 2 * 2 ))
[ "$CW" -gt 0 ] && [ "$CH" -gt 0 ] || { echo "框 ${W}x${H}+${X}+${Y} 完全在画面（${VW}x${VH}）外面" >&2; exit 1; }
OX=$(( CX - X )); OY=$(( CY - Y ))
# boxblur 的半径不能超过画面短边的一半（色度平面再减半），框很窄时自动收小
MINS=$(( CW < CH ? CW : CH ))
LR=$(( BL < MINS / 2 - 1 ? BL : MINS / 2 - 1 )); CRAD=$(( BL < MINS / 4 - 1 ? BL : MINS / 4 - 1 ))
[ "$LR" -ge 1 ] && [ "$CRAD" -ge 1 ] || { echo "画面内可糊的部分只有 ${CW}x${CH}，太小了，把框放大一点" >&2; exit 1; }

ffmpeg -hide_banner -v error -y -i "$IN" -filter_complex "\
[0:v]split[base][f];\
[f]crop=${CW}:${CH}:${CX}:${CY},boxblur=${LR}:4:${CRAD}:4,format=yuva420p,\
geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*clip((1-(pow((X+${OX}-${HW})/${HW},2)+pow((Y+${OY}-${HH})/${HH},2)))*3,0,1)'[b];\
[base][b]overlay=${CX}:${CY}:enable='gte(t,${START})*lt(t,${END})',format=yuv420p[v]" \
  -map "[v]" -c:v libx264 -preset slow -crf 14 -r "$FPS" -an "$OUT"

echo "完成：${OUT}（${START}–${END}s 糊脸，框 ${W}x${H}+${X}+${Y}）"
echo "检查：qa_sheets.sh \"$OUT\" <目录> ${X} ${Y} ${W}，看开头那张脸部条"
echo "交给视频参考模型时，在提示词里写明：参考视频 ${START}–${END} 秒里的脸是模糊的，那只是遮挡，不要照搬模糊。"
