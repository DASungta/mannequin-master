# 第三方声明

## gnipbao/video-to-mannequin

`skills/mannequin-master/references/prompt-templates.md` 第 1 节（单镜头白模提示词）的骨架，包括素体材质、红白模区分、绿幕背景和分时动作的写法，改编自 gnipbao/video-to-mannequin。原模板里描写身体曲线的默认规格已经全部删除，改成按年龄写比例。

许可：MIT License，Copyright (c) 2026 gnipbao。全文见 `skills/mannequin-master/references/THIRD_PARTY_LICENSE_video-to-mannequin.txt`。

## 运行时下载的模型（不随本仓库分发）

- **Ultralytics 库和 YOLO11 分割、姿态权重**（`precolor.py`、`swap_colors.py` 用）：需要自行 pip 安装，权重首次运行时自动下载。许可为 AGPL-3.0，以 ultralytics 仓库的说明为准。
- **RobustVideoMatting 权重 `rvm_resnet50_fp32.torchscript`**（`swap_matrix.py` 用）：需要从 PeterL1n/RobustVideoMatting 的 GitHub Releases 自行下载，许可为 GPL-3.0，以该仓库的说明为准。
