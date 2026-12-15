# 第三方声明

## gnipbao/video-to-mannequin

`skills/mannequin-master/references/prompt-templates.md` 第 1 节（单镜头白模提示词）的骨架，包括素体材质、红白模区分、绿幕背景和分时动作的写法，改编自 gnipbao/video-to-mannequin。原模板里描写身体曲线的默认规格已经全部删除，改成按年龄写比例。

许可：MIT License，Copyright (c) 2026 gnipbao。全文见 `skills/mannequin-master/references/THIRD_PARTY_LICENSE_video-to-mannequin.txt`。

## 运行时下载的模型（不随本仓库分发）

- **Ultralytics 库和 YOLO11 分割、姿态权重**（`precolor.py`、`swap_colors.py` 用）：需要自行 pip 安装，权重首次运行时自动下载。许可为 AGPL-3.0，以 ultralytics 仓库的说明为准。
- **RobustVideoMatting 权重 `rvm_resnet50_fp32.torchscript`**（`swap_matrix.py` 用）：需要从 PeterL1n/RobustVideoMatting 的 GitHub Releases 自行下载，许可为 GPL-3.0，以该仓库的说明为准。

## zju3dv/GVHMR

`mocap/scripts/mm_gvhmr.py` 改编自 GVHMR 的 `tools/demo/demo.py`（改为按红白颜色选人、去掉 pytorch3d 渲染预览、缓存跟踪结果），运行时 import GVHMR 的代码和权重。GVHMR 不随本仓库分发。

许可：Copyright 2022-2023 3D Vision Group at the State Key Lab of CAD&CG, Zhejiang University. All Rights Reserved. 仅限教育、科研和非营利用途，基于它的修改必须开源且禁止商用；商用需联系原作者。因此 `mm_gvhmr.py` 按 GVHMR 的许可发布，不适用本仓库的 MIT 许可。

## SMPL-X 人体模型（不随本仓库分发）

`mocap/` 的脚本读取 SMPL-X 模型（`SMPLX_NEUTRAL.npz`），需要在 smpl-x.is.tue.mpg.de 注册并同意许可后自行下载。许可仅限非商业科研；用它导出的 FBX 含 SMPL-X 网格，不要再分发。商用授权由 Meshcapade 提供。`mm_fit.py` 里写了 5 个 SMPL-X 顶点序号，用来定位鼻、眼、耳，不含模型数据。

## 运行时依赖（不随本仓库分发）

- **ViTPose、YOLO 等**：由 GVHMR 调用，许可以 GVHMR 仓库的说明为准。
- **pytorch3d**（`mm_fit.py` 只用 `transforms`）：BSD 许可。
- **Blender**：GPL；脚本通过 Blender 自带的 Python 运行。
