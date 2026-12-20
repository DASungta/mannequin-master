# mannequin-master · 白模制作

> **English**: An agent skill and toolkit that turns a film or video clip (dialogue, fight, dance, fast multi-shot edits) into a "mannequin master": red/white matte plaster figures on a green screen. It keeps only the motion, blocking, timing, gaze and camera cuts, and removes the original actors' likeness, costumes and set. The workflow assumes a single model capability, video-reference generation, rather than any specific platform. Per-platform details live in adapter docs. Local scripts (ffmpeg, OpenCV, YOLO, RobustVideoMatting) handle shot detection, turning dissolves into hard cuts, head-only de-identification, frame-by-frame QA sheets, correcting an off-hue red, fixing shots whose red/white roles came out swapped, multi-segment stitching, shot removal and audio muxing. The `mocap/` folder adds a downstream step: it turns a finished mannequin clip into 3D motion (GVHMR → Blender FBX/BVH) and retargets it onto rigged characters in any Blender set (non-commercial only; see [mocap/README.md](mocap/README.md)). Docs are in Chinese; the MiniMax H3 adapter includes an [English checklist](skills/mannequin-master/references/adapters/minimax-h3.md#english-checklist).

把电影或视频里的一段表演做成**白模**：红白两色的哑光石膏素体，站在绿幕前，只保留动作、走位、节奏、视线和剪辑点。原演员的长相、服装和布景全部去掉。

白模可以直接用作动作参考、分镜预演、动作分析，也可以交给视频参考模型换人换景。

## 流程

```
原片 ─① 取源─▶ 片段 + 切点表 + 逐帧动作表（叠化转场先换成硬切）
                  │
                  ▼ ② 去肖像（近景看得清脸时：只糊头）
                  │
                  ▼ ③ 写提示词（单镜头 / 多镜头快切 / 群戏、道具、镜头运动）
                  │
                  ▼ ④ 视频参考生成
             红白模绿幕白模
                  │
                  ▼ ⑤ 验收和修正（逐帧对照；红色偏橙、红白对调 → 本地修）
                  │
                  ▼ ⑥ 拼接、剪镜、合回原配音、原片对照
```

## 不绑定平台

整个流程只依赖一种生成能力：**视频参考生成**。输入参考视频和文字，输出严格跟随参考视频动作和剪辑点的新视频。每个平台怎么调用、多少钱、有哪些坑，写在 `references/adapters/` 下。目前已跑通的：

- YouArt 的 MAGI-2 Reference：单镜头、多镜头快切、一条 15 秒的多人群舞和二十多人的群戏，横幅和竖幅。
- MiniMax H3：单镜头（在 YouArt 上验证）。直接调官方 API 的写法和排查清单见 [minimax-h3.md](skills/mannequin-master/references/adapters/minimax-h3.md)。

## 做过哪些片子

都是实际跑通、和原片逐帧对照过的类型：

| 类型 | 情况 |
|---|---|
| 单镜头对话、施法这类小幅度动作 | 口型节奏、视线、道具时机都能跟上 |
| 多镜头快切的打斗（10 秒 8 个镜头） | 剪辑点全部保留；个别镜头红白整镜对调，用 `swap_matrix.py` 在本地换回 |
| 俯拍长镜头群戏（14 秒，1 个主角加约 25 人） | 一条跑完，一次做对，全程只有 1 个红色素体 |
| 竖幅群舞（15 秒，6–7 人，镜头快速推拉） | 一条跑完，一次做对；每人一根拐杖的那条，道具数量和轨迹也对 |
| 翻越栏杆、楼梯扶手 | 栏杆和扶手保留成灰色简模，动作有着力点 |

做不到、要事先知道的：

- 糊过头的片段，表情和口型不跟原片，只能照提示词来。
- 红色素体几乎每次都偏砖红或偏橙，要用 `fix_red.sh` 在本地校。
- 后排的小人，手型和手里的道具偶尔和原片有出入。
- 头发、裙摆这类甩动的东西会被去掉，只剩身体的动作。

## 脚本速查

一条片子从头到尾大致是这几条命令（`S` 是 `skills/mannequin-master/scripts`）：

```bash
bash $S/new_shot.sh 我的白模                      # 建目录和记录模板
bash $S/scene_cuts.sh 源/原片.mp4 分析            # 列切点、出接触表，对着画面核实
python $S/hard_cut.py 素材/无声.mp4 素材/无声_硬切.mp4 --drop 130-132   # 有叠化转场时；硬切落在第 131 帧
python $S/precolor.py 素材/无声_硬切.mp4 素材/糊头.mp4 --cuts 131 --cache 分析/heads.pkl \
       --pose-sizes 640,960,1280                  # 近景看得清脸时：只糊头（GPU）
# ……把参考视频和提示词交给视频参考模型，拿回 视频/白模v1.mp4……
bash $S/compare_sheet.sh 素材/无声_硬切.mp4 视频/白模v1.mp4 分析/对比.png 0 0 4   # 逐帧对照
bash $S/fix_red.sh 视频/白模v1.mp4 分析/试样 --preview 6       # 先看一帧校色效果
bash $S/fix_red.sh 视频/白模v1.mp4 视频/白模_无声.mp4 --frames 375   # 校红并剪回原长
bash $S/mux_audio.sh 视频/白模_无声.mp4 素材/带原声.mp4 视频/白模_带原声.mp4
bash $S/compare_stack.sh 视频/对比.mp4 --audio 素材/带原声.mp4 素材/带原声.mp4 视频/白模_无声.mp4
```

每一步什么时候需要、参数怎么定、出了问题怎么查，见 [SKILL.md](skills/mannequin-master/SKILL.md) 和 [pitfalls.md](skills/mannequin-master/references/pitfalls.md)。

## 下游：白模动捕

白模做好之后，可以用 [`mocap/`](mocap/README.md) 把它变成 3D 动作：GVHMR 在本地解出两个人的身体动作，贴回画面、补手型，导出 Blender 工程和 FBX、BVH，再套到 Mixamo 骨架的角色上，放进任意 Blender 场景按原片机位渲染。全部用免费工具在本地跑，需要 NVIDIA 显卡；因为 GVHMR 和 SMPL-X 的许可，只能非商业使用。

## 目录

```
skills/mannequin-master/
├── SKILL.md                    主流程（给 AI 助手读，也可以当操作手册）
├── references/
│   ├── capability.md           视频参考生成的要求、试新模型的方法、退路
│   ├── prompt-templates.md     单镜头、多镜头快切的白模提示词，群戏、道具、镜头运动的补充句，连戏表
│   ├── pitfalls.md             按症状查问题
│   └── adapters/               平台适配器（README.md 是模板；youart.md、minimax-h3.md）
├── scripts/
│   ├── new_shot.sh             新建工作目录和记录模板
│   ├── scene_cuts.sh           列切点、出接触表
│   ├── hard_cut.py             把叠化、虚焦转场换成硬切，总时长不变
│   ├── precolor.py             （GPU）去肖像：只糊头部（默认），或整个涂成红白色块
│   ├── blur_face_span.sh       某一段时间里糊掉一个框（补糊漏检的脸）
│   ├── qa_sheets.sh            验收图：接触表、每秒概览
│   ├── compare_sheet.sh        逐帧对照图：同一时刻的原片和白模拼成一格
│   ├── fix_red.sh              把偏砖红、偏橙的红校成正红，绿幕和白色素体不变
│   ├── swap_matrix.py          （GPU）红白整镜对调时换回来，保留明暗和运动拖影
│   ├── swap_colors.py          （GPU）旧版红白对调，没有 RVM 时的退路
│   ├── concat_shots.sh         按帧截取、统一尺寸、拼接；也用来剪掉一镜
│   ├── compare_stack.sh        原片 / 白模拼成对照视频（横幅上下叠，竖幅左右并排）
│   └── mux_audio.sh            合回原配音
└── templates/shot-plan.md      记录模板（切点表、动作表、连戏表、每轮记录）

mocap/                          白模动捕（说明见 mocap/README.md）
├── scripts/                    mm_gvhmr / mm_fit / mm_hands / mm_to_blender / mm_dump / mm_stage / mm_retarget
└── examples/hands.example.json 手型和手腕朝向的标注示例
```

## 安装

**作为 AI 助手的技能**（支持 `SKILL.md` 格式的工具，比如 Claude Code）：

```bash
git clone <本仓库> ~/projects/mannequin-master
ln -s ~/projects/mannequin-master/skills/mannequin-master ~/.claude/skills/mannequin-master
```

其他工具把 `skills/mannequin-master` 放进它们的技能目录即可。不支持技能的工具，把 `SKILL.md` 当作说明书交给它读。

**只用脚本**：每个脚本不带参数运行会打印用法。

## 依赖

- ffmpeg 和 ffprobe（建议 6.0 以上）。不在 `PATH` 上时，设置环境变量 `FFMPEG_DIR`。
- bash 3.2 以上（macOS 自带的就行）、Python 3.9 以上。大部分脚本只需要这两样加 ffmpeg，包括 `hard_cut.py`、`fix_red.sh`、`compare_sheet.sh`。
- GPU 脚本（`precolor.py`、`swap_matrix.py`、`swap_colors.py`）：
  - 需要 PyTorch、ultralytics、opencv-python-headless、numpy；
  - `swap_matrix.py` 另需 [RobustVideoMatting](https://github.com/PeterL1n/RobustVideoMatting) 的 `rvm_resnet50_fp32.torchscript`，自行下载；
  - 能在 CPU 上跑，但慢一个数量级，建议用 CUDA 显卡。本机没有显卡时，可以把脚本和视频传到有显卡的机器上，用 ssh 运行。

## 边界

- 白模的体型只按年龄写比例，不写身体性征。
- 电影片源只做个人、非商用。被平台以版权为由拦下时，换模型或自己拍动作，不要伪装片源去绕过审核。
- 唯一允许的预处理是在本地把片中人物的头部糊掉：它真正去掉了肖像，白模也不需要任何人的脸。片源里是普通人时，同样先糊头再上传。糊过仍被拦，就停止试探。
- 提示词里不写原作角色名和演员名。

这个仓库不包含任何电影画面或生成视频。用 `new_shot.sh` 建的目录自带 `.gitignore`，原片和视频不会进版本库。

## 更新记录

- **2026-12-20**：写回四条新片子的经验（两段翻栏杆、一段俯拍群戏、两段竖幅群舞）。
  - 新脚本：`hard_cut.py`（叠化改硬切）、`fix_red.sh`（红色校正）、`compare_sheet.sh`（逐帧对照图）。
  - `precolor.py`：多尺度检测、按轨迹补缺口、去掉身体上的误检、按镜头调糊头范围；近景大脸糊得更彻底。
  - `blur_face_span.sh`：框可以伸出画面；`compare_stack.sh`：竖幅自动左右并排。
  - 文档：能一条跑完就不分段；提示词模板新增群戏、手持道具、镜头推拉、舞台灯光的现成句子。
- **2026-12-15**：新增 `mocap/`，白模视频 → 3D 动作 → Blender。
- **2026-12-12**：新增 MiniMax H3 适配器；修正脚本的色彩偏差和 Windows 上的崩溃。
- **2026-12-11**：首个公开版本。

## 许可

MIT，见 [LICENSE](LICENSE)。白模提示词的骨架改编自 [gnipbao/video-to-mannequin](https://github.com/gnipbao/video-to-mannequin)（MIT）。运行时用到的 ultralytics（AGPL-3.0）和 RobustVideoMatting 权重（GPL-3.0）不随本仓库分发，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

`mocap/scripts/mm_gvhmr.py` 改编自 GVHMR，按 GVHMR 的非商用许可发布，不适用 MIT。`mocap/` 其余脚本按 MIT 发布，但运行依赖 GVHMR 和 SMPL-X，两者都只许非商业使用，见 [mocap/README.md](mocap/README.md#许可)。
