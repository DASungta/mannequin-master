# 白模动捕：白模视频 → 3D 动作 → Blender

> **English**: Turns a red/white mannequin clip into 3D motion with free, local tools: GVHMR solves each figure's SMPL-X body pose, a 2D refit pulls it back onto the picture, hand-shape presets and wrist keyframes fill in what GVHMR does not solve, and Blender scripts build a rig with the original camera, export FBX/BVH, split camera motion from body motion, retarget onto Mixamo-rigged characters and render them in any Blender set. Non-commercial only: GVHMR and SMPL-X are both research-only licences.

白模是做动捕的好素材：红白两色、绿幕、没有衣服和布景遮挡，检测器很容易分清两个人、看清关节。这里把它变成可以套给任何角色、放进任何场景的 3D 动作。

```
白模镜头 mp4
  │ ① mm_gvhmr.py      GVHMR 解身体动作（按红/白分别选人）           GVHMR venv
  │ ② mm_fit.py        用 2D 关键点把姿势贴回画面                    GVHMR venv
  │ ③ hands.json       手标：手型时间轴 + 手腕朝向关键帧              人工
  │ ④ mm_to_blender.py SMPL-X 骨架 + 蒙皮 + 原片机位 → .blend/FBX/BVH  Blender
  ▼                    （mm_hands.py 被它调用，补手指和手腕）
mocap.blend ──────────▶ 动作资产（FBX/BVH 可以导进别的软件）
  │ ⑤ mm_dump.py       导出每帧关节位置和旋转 → motion.npz            Blender
  │ ⑥ mm_retarget.py   拆出人和机位（mm_stage.py），套 Mixamo 角色，  Blender
  ▼                    放进布景按原片机位渲染
成片
```

## 准备

需要一台 NVIDIA 显卡的机器（在 RTX 2070 8 GB 上验证过），以及：

1. **GVHMR**：按 [zju3dv/GVHMR](https://github.com/zju3dv/GVHMR) 的说明装环境、下权重。经验：
   - 这些脚本不用 pytorch3d 的渲染，只用它纯 Python 的 `transforms`。Windows 上编译不了 C++ 扩展时，可以只下源码，设环境变量 `PYTORCH3D_SRC` 指向源码目录；GVHMR 自己 import 时如果要 `_C`，放一个空的桩模块即可。
   - 官方权重在 Google Drive，经常超配额。镜像要自己核对 sha256 与官方一致再用。
2. **SMPL-X 模型**：在 [smpl-x.is.tue.mpg.de](https://smpl-x.is.tue.mpg.de) 注册并同意许可后下载。要用 `models_smplx_v1_1.zip` 里的 `SMPLX_NEUTRAL.npz`；单独提供的精简版缺 `hands_mean`，GVHMR 会报错。放到 `GVHMR/inputs/checkpoints/body_models/smplx/`。
3. **Blender**：在 5.2 上验证过。④⑤⑥ 用 Blender 自带的 Python（自带 numpy），不需要额外装包。
4. **角色（⑥ 才用）**：带 Mixamo 骨架（骨骼名 `mixamorig:*`）的 GLB。

## 步骤

下面的 `<GVHMR>` 是 GVHMR 目录，`<scripts>` 是本目录下的 `scripts/`。

### ① 解身体动作

```bash
cd <GVHMR>
.venv/Scripts/python -X utf8 <scripts>/mm_gvhmr.py --video shot.mp4 --out out/shot --person red   --static_cam
.venv/Scripts/python -X utf8 <scripts>/mm_gvhmr.py --video shot.mp4 --out out/shot --person white --static_cam
```

- `--person red|white` 按衣服红度挑人。两个人共用同一份跟踪缓存，第二次很快。
- **白模建议加 `--static_cam`。** 绿幕没纹理，GVHMR 的视觉里程计（SimpleVO）在我们试的镜头上失败了。加了这个参数，镜头运动会算进人的位移，⑥ 再把它拆出来。
- 输出：`out/shot/<person>/smplx_params.npz`、`vitpose.pt` 等。

### ② 贴回画面

```bash
.venv/Scripts/python -X utf8 <scripts>/mm_fit.py --dir out/shot/red   --smplx <SMPLX_NEUTRAL.npz>
.venv/Scripts/python -X utf8 <scripts>/mm_fit.py --dir out/shot/white --smplx <SMPLX_NEUTRAL.npz>
```

近景里腿出画时，GVHMR 的手臂和站位会偏几十到一百多像素。这一步以 GVHMR 的结果为起点，让关节投影贴住 ViTPose 的 2D 点。在测试镜头上，手腕中位误差约从 45 px 降到 10 px，代价是动作稍微多一点抖。输出 `smplx_params_fit.npz`。

### ③ 标手

GVHMR 不解手指，手腕也总是顺着小臂垂下去。写一个 `hands.json`（格式见 [examples/hands.example.json](examples/hands.example.json) 和 `mm_hands.py` 开头的说明）：

- **手型时间轴**：每段 `[起始帧, 结束帧, 手型]`，帧号从 1 开始、含两端，空当自动过渡。手型有 `fist` 握拳、`palm` 并掌、`half` 半握、`open` 张开。
- **手腕朝向**（`wrist`）：`[帧, [指根方向], [掌心方向]]`，方向按画面写：x 往右、y 往上、z 朝镜头。约每 3 帧标一个，逐手放大原片看。翻掌的扭转会分一部分给小臂。

这一步要人看，最花时间；不标也能跑，只是手是张开的。

### ④ 建 Blender 场景

```bash
blender -b --factory-startup --python-exit-code 1 -P <scripts>/mm_to_blender.py -- \
  --smplx <SMPLX_NEUTRAL.npz> \
  --person red=out/shot/red/smplx_params_fit.npz --person white=out/shot/white/smplx_params_fit.npz \
  --hands hands.json --out out/shot/blender [--render]
```

输出 `mocap.blend` 和每人一份 FBX、BVH。场景里每人两套：

- **incam**：在原片摄影机坐标里，摄影机和原片同焦距，用来叠回原片验收，两人相对站位也保留着。
- **global**：重力对齐、Z 向上，各自从原点出发，用来导出和套角色。

骨架是 SMPL-X 的 55 个关节，骨头指向子关节，方便重定向。`--render` 会出叠在原片上的验收帧。

### ⑤ 导出动作数据

```bash
blender -b out/shot/blender/mocap.blend --python-exit-code 1 -P <scripts>/mm_dump.py -- out/shot/motion.npz
```

### ⑥ 套角色、进场景、渲染

```bash
blender -b 布景.blend --python-exit-code 1 -P <scripts>/mm_retarget.py -- \
  --motion out/shot/motion.npz --legs_from 68 \
  --char red=Soldier.glb --char white=Michelle.glb \
  --at 0,2.2,0 --out out/shot/final --frames 1-91 --spp 64 --save out/shot/final/scene.blend
```

- `--legs_from`：从第几帧起腿完整入画。之前的脚位是猜的，不拿来把人钉在地上。
- `--at`：两人中点放在布景的哪个位置（米）。
- `--clip_y`：摄影机退到墙外时，把 y 小于这个值的部分裁掉不渲。
- `--cam_dz`：角色和动捕人体身高比例不同时，整体升降机位来对构图。
- `--key`、`--exposure`、`--look`、`--blur`：补光、曝光、色调、运动模糊。`--engine workbench` 可以快速出灰模预览。
- `--tint red=r,g,b`：给角色染色，方便分清两人。

`mm_stage.py` 负责拆机位，原理是：用重力方向扶正相机俯仰，用两人的共同位移反推摄影机走位，再用相邻帧里动得少的那只脚当支撑脚，扣掉滑步。`mm_retarget.py` 按骨骼名对应，先按骨头方向对齐静止姿势，再套全局旋转，手腕和脚踝用两段骨 IK 拉到动捕位置，角色臂长和腿长不同也能对上。

## 已知局限

- **画外是猜的**：近景里出画的腿、被挡住的手都没有依据。
- **深度不准**：单目视频，人往镜头方向的移动误差最大。镜头急推急拉时，拆出来的机位会有残余抖动。
- **手的接触**：角色和动捕人体比例不同，测试中手腕最多偏 10–20 cm，格挡可能错开或穿过。
- **滑步**：站定后脚仍可能挪 10–20 cm。
- **没有表情、手指只有预设**：手指没有解算，脸保持静止。
- `mm_fit.py` 冻结了手腕和脚掌的朝向，这两处没有 2D 依据。

## 许可

**这套流程只能用于非商业用途。**

- `scripts/mm_gvhmr.py` 改编自 GVHMR 的 `tools/demo/demo.py`，按 GVHMR 的许可发布：仅限教育、科研和非营利用途，基于它的修改必须开源且禁止商用。它不适用本仓库的 MIT 许可。
- 其余脚本（`mm_fit.py`、`mm_hands.py`、`mm_to_blender.py`、`mm_dump.py`、`mm_stage.py`、`mm_retarget.py`）为原创，按本仓库的 MIT 许可发布。但它们要配合 GVHMR 的输出和 SMPL-X 模型才能用，所以实际用途同样受这两者的非商用限制。
- **SMPL-X 模型**不随本仓库分发，许可仅限非商业科研。用它做出来的 FBX 里带 SMPL-X 网格，不要再分发；商用授权要找 Meshcapade。
- **动作来源**：用电影片段做的白模，导出的动作只能个人非商用。想把动作当资产出售，需要原创表演、可商用的解算工具，并且不带 SMPL-X 网格。
- **Mixamo 角色**可以用在自己的作品里，但不能当素材单独转卖。

以各项目官网的最新条款为准，详见 [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。
