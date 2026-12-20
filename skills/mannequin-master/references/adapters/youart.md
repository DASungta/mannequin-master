# YouArt 适配器（MCP）

数据截至 2026-12。平台更新后，以 `download_project_canvas_schemas` 返回的节点定义为准。

## 模型和参数

| 用途 | 节点 class_type | 关键参数 | 输入口（target_handle） | 验证状态 |
|---|---|---|---|---|
| 视频参考生成 | `Magi2ReferenceGenerate` | `prompt`、`resolution=1080p`、`aspect_ratio`（如 `21:9`）、`duration`（字符串，如 `"10"`；可选 4–30 秒）、`enable_audio=false`、`seed=-1` | `edge-in-video_1`（参考视频） | 已验证：单镜头、多镜头快切、去肖像版；横幅 16:9、21:9 和竖幅 9:16；一条 14–15 秒的群戏和群舞 |
| 视频参考生成（备选） | `MinimaxH3ReferenceGenerate` | `prompt`、`resolution=768p`、`aspect_ratio`、`duration`（字符串，可选 5–15 秒） | `edge-in-video_1` | 已验证：单镜头。写法见 [minimax-h3.md](minimax-h3.md) |
| 素材 | `LoadVideo` | `source`（上传后自动填） | — | — |
| 不推荐 | `SeedanceFlash25OmniReferenceGenerate` | `use_assets=true`、`resolution=480p` | `edge-in-video_1` | 拒绝电影片段 |

所有节点的输出口都是 `edge-out`。

## 怎么调用

1. **改画布之前先拉最新画布**：调用 `download_project_canvas`，节点 id、版本号都以它为准。
2. **建节点**：`add_nodes`，参数为 `class_type`、`display_name`、`position`、`params`。`display_name` 写清段落和版本，比如“白模 段1 v2（只糊头）”。
3. **上传参考视频**，分三步：
   - 调用 `create_asset_upload`，参数为 `files: [{filename, content_type, file_size, media_type: VIDEO, project_id, node_id}]`；
   - 用返回的预签名地址上传：`curl -sS -X PUT -H 'Content-Type: <同上>' -H 'Content-Length: <字节数>' --data-binary @文件 '<地址>' -w 'HTTP %{http_code}\n'`；
   - 调用 `set_upload_node_asset`，参数为 `assignments: [{node_id, source_url, content_type, file_size, filename, media_type}]`。

   文件名用英文或拼音，不带片名和演员名。
4. **连线**：`add_edges`，参数为 `{source, target, target_handle}`。
5. **改提示词或参数**：`update_node_params`，参数为 `assignments: [{node_id, params}]`。
6. **运行**：`run_project_workflow`，参数为 `scope="node_ids"`、`node_ids=[…]`、`idempotency_key`（每次换一个有意义的名字）、`expected_canvas_version`。
   - **`scope` 默认是 `"all"`。只传 `node_ids` 不传 `scope`，会把整张画布重跑一遍。** 每次都显式写 `scope="node_ids"`。
   - 开跑后看返回的 `scoped_node_count` 是不是你要的数量，不对马上 `cancel_workflow_run`。
7. **等结果**：`get_workflow_run` 的 `wait_seconds` 实际最多等 5 秒左右，不要连续轮询，后台等几分钟再查。
   - MAGI-2 1080p 的出片时间（2026-12-20）：5 秒的约 3–4 分钟，14–15 秒的约 8–10 分钟。
   - 被审核拦下的，开跑半分钟左右就会失败。开跑一两分钟后还是 RUNNING，基本就是过审了。
   - 判断“卡住了”之前，先看当前真实时间（`date -u`）和发起时间，算清楚到底过了多久。
   - 状态显示 RUNNING 不一定还在跑，完成后有时好几个小时还显示 RUNNING。先用 `list_workflow_run_results` 看有没有产出、产出的 `created_at`，再下结论。
8. **取结果**：`list_workflow_run_results` 返回下载地址，用 curl 下到 `视频/`，按段落和版本号命名。
9. **查余额**：每轮开始前和结束后各调一次 `get_credit_balance`，报告这一轮的实际花费。
10. **画布登录链接**：`create_editor_signin_url` 返回的 `signin_url` 是一次性登录凭证，只能打开给用户本人看，不能写进文件、日志或聊天记录。

## 价格（积分）

| 项目 | 价格 | 记录日期 |
|---|---|---|
| MAGI-2 Reference，1080p | 每秒 8（5 秒 40，14 秒 112，15 秒 120） | 2026-12-20 |
| MAGI-2 Reference，1080p | 约每秒 7.5（4 秒 30，5 秒 37，10 秒 75，11 秒 82） | 2026-12-09 至 12-10 |
| MAGI-2 Reference，1080p | 每秒 4（5 秒 20） | 2026-12-05 |
| MiniMax H3 Reference，768p，参考 4 秒、输出 5 秒 | 88 | 2026-12-12 |
| Seedance 2.5 Flash Omni Reference，480p 5 秒 | 68 | 2026-12-04 |

两周里涨过两次，表里最新的一行也可能已经过期：估价以最近一次的实际扣费为准，开跑后马上核对预扣的数。竖幅和横幅同价。被审核拦下（`content.reference_blocked`、`content.copyright_blocked`）和取消的任务，预扣的积分会退回。

## 已知的坑

- **Seedance 拒绝电影画面**，报 `content.copyright_blocked`。MAGI-2 Reference 能接受同一段片子。
- **MAGI-2 Reference 会拦成年知名演员的脸部近景**，开跑几十秒内报 `content.reference_blocked`。
  - 同一部片里，双人中景为主的段落能过；儿童、无打斗的电影片段没被拦过；俯拍全景、脸很小的群戏不糊头也能过。
  - 只把头部（脸和头发）糊掉、其余画面不动之后，被拦的那一段就过了（主流程第 2 步）。
  - 这样做真正去掉了肖像；去掉肖像后还被拦，就停止试探。
- **MAGI-2 Reference 会保留参考视频里的剪辑点**：一条 10 秒、8 个镜头的快切参考，8 个切点全部对上。提示词按镜头逐条写时间和景别。
- **MAGI-2 可能把整镜的红白分配反过来**（多镜头快切时，某几个镜头整镜对调），提示词写“只按衣服认人”也压不住。不用重跑，用 `scripts/swap_matrix.py` 在后期换回。
- **输出帧率、尺寸、时长都会变**：30fps 的参考出来是 25fps；尺寸会和输入差几个像素（比如 1862×798 的参考出来 2206×946）；时长比要的多一点（5 秒给 5.2 秒，14 秒给 14.16 秒，15 秒给 15.12 秒）。切点按秒换算，成片按原片时长剪回。
- **输出不带色彩标签**：后期做任何 RGB 处理都要指明 bt709，见 `scripts/fix_red.sh`。
- **MAGI-2 的红色总是偏砖红、偏橙**，提示词压不住，用 `scripts/fix_red.sh` 在本地校（`--hue -12` 对两条片子都合适）。
- **一条跑完比分段稳**：一条 14 秒、约 25 人的俯拍群戏，一条 15 秒的 7 人群舞，一条 15 秒、每人一根拐杖的 6 人群舞，都是一次做对，人数、红白分配和道具数量全程没乱。时长上限 30 秒，15 秒以上还没试过。
- **压在画面上的水印、角标、贴纸、直播间图标**，在提示词里点名“彻底剥离”就会去掉，不用为它们把画面裁小。
- **MAGI-2 不认 `@Video1`**，提示词里写“参考视频”。
- **MAGI-2 关了音频也会输出一条有内容的音轨**，最后一律换成原片配音。
- **画布版本号**：`run_project_workflow` 带上 `expected_canvas_version`。版本对不上时，先重新拉一次画布。
