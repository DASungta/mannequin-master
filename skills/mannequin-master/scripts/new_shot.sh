#!/usr/bin/env bash
# 新建一个白模工作文件夹：建好子目录，复制记录模板为 方案.md，加一份 .gitignore 防止原片和视频进版本库。
# 用法：new_shot.sh <镜头文件夹>
set -euo pipefail
[ "$#" -eq 1 ] || { echo "用法：$0 <镜头文件夹>" >&2; exit 1; }
D="$1"; HERE="$(cd "$(dirname "$0")" && pwd)"
[ -e "$D/方案.md" ] && { echo "已经存在：$D/方案.md，不覆盖" >&2; exit 1; }
mkdir -p "$D"/{源,素材,视频,分析,提示词}
cp "$HERE/../templates/shot-plan.md" "$D/方案.md"
cat > "$D/.gitignore" <<'G'
# 原片和生成视频都不进版本库
源/
素材/
视频/
*.mp4
*.mov
*.m4a
*.wav
G
echo "建好了：$D"
echo "下一步：把原片放进 $D/源/，运行 scene_cuts.sh 挑镜头，再填 $D/方案.md 的动作表。"
