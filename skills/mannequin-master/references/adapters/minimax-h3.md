# MiniMax H3 适配器（官方 API，以及其他平台上的 H3）

数据截至 2026-12-12。更新后以[官方接口文档](https://platform.minimax.io/docs/api-reference/video-generation-v2-create.md)为准。

> **English quick fix**: H3 gave you a real person in a random room instead of a mannequin? Your clip probably never reached the model. With no reference media in the request, H3 falls back to text-to-video. See [Checklist](#english-checklist) below.

**哪些是实测的**：单镜头双人对打，在 YouArt 的 `MinimaxH3ReferenceGenerate` 上跑过一条，白模成立。官方 API 的请求格式、限制和价格抄自官方文档，**没有直接调用过**。多镜头快切、去肖像版、红白会不会整镜对调，都**未验证**。

## 模型和参数

| 模型 / 接口 | 关键参数 | 时长范围 | 验证状态 |
|---|---|---|---|
| 官方 `POST https://api.minimax.io/v2/video_generation`，`model=MiniMax-H3` | `content[]`、`resolution`（`768P` / `2K`）、`ratio`、`duration`、`generate_audio=false` | 4–15 秒整数 | 未验证（按官方文档） |
| 官方 `MiniMax-H3-Highspeed`、`MiniMax-H3-Lite` | 同上，没有 2K；Lite 不支持 `ratio=adaptive` | 4–15 秒 | 未验证 |
| YouArt 节点 `MinimaxH3ReferenceGenerate` | `resolution`（`768p` / `2k`）、`aspect_ratio`、`duration`；没有音频开关 | 5–15 秒 | 已验证：单镜头 768p |

先用 768P 验证动作，对了再考虑 2K。

## 怎么调用（官方 API）

```json
{
  "model": "MiniMax-H3",
  "content": [
    {"type": "text", "text": "<白模提示词，参考视频写成 Video 1>"},
    {"type": "video_url", "video_url": {"url": "https://<可公开访问的地址>/clip.mp4"}, "role": "reference_video"}
  ],
  "resolution": "768P",
  "duration": 5,
  "ratio": "adaptive",
  "generate_audio": false
}
```

- 请求头：`Authorization: Bearer <API Key>`。返回 `task_id`。
- 查询：`GET https://api.minimax.io/v2/query/video_generation/<task_id>`，官方建议每 10 秒一次。`task.status` 为 `succeeded` 时，从 `task.content.url` 下载。
- **看一眼 `task.usage.input_seconds`**：它是计费的输入视频秒数。是 0 就说明参考视频没传进去。

参考视频的要求：

| 项目 | 限制 |
|---|---|
| 格式 | MP4、MOV；H.264 或 H.265 |
| 数量和时长 | 最多 3 段，每段 2–15 秒，合计不超过 15 秒 |
| 大小 | 单个文件不超过 50 MB；整个请求不超过 64 MB |
| 尺寸 | 宽、高都在 256–5760 像素；宽高比 0.4–2.5 |
| 帧率 | 23.976–60 |
| 地址 | 公开 URL、`mm_file://<file_id>`，或 `data:video/mp4;base64,…`（体积会增大约三分之一，大文件不要用） |

其他平台上的 H3 字段名不同，以那个平台的文档为准。比如 fal 的 `minimax/h3/reference-to-video` 用 `reference_video_urls` 数组。

## 提示词怎么写

- **参考视频写成 `Video 1`**，参考图写成 `Image 1`，编号按传入的顺序。官方示例写的是 “reference video 1”；实测成功的写法是 `Video 1`。不要写 `@Video1`。
- 开头先讲清楚 Video 1 管什么、要换掉什么。实测用的开头：

  ```text
  Video 1 是唯一的动作母版。对 Video 1 做逐帧重渲染：保留 Video 1 的人物动作、站位、镜头和节奏，只替换人物外观和背景。将 Video 1 中的【人数与外貌】重渲染为高质感 3D 哑光石膏/黏土素体模型，并将原始【场景】整体替换为标准哑光绿幕无缝影棚背景。
  ```

  后面接模板第 1 节的其余部分，把【参考视频】都填成 `Video 1`。
- 全文不超过 7000 个字符。

## 价格

| 项目 | 价格 | 记录日期 |
|---|---|---|
| 官方 MiniMax-H3，768P | 每秒 $0.08，**输入视频和输出视频都计费** | 2026-12-12，抄自官方价格页 |
| 官方 MiniMax-H3，2K | 每秒 $0.13，同上 | 2026-12-12，抄自官方价格页 |
| YouArt，768p，参考 4 秒、输出 5 秒 | 88 积分（同一镜头 MAGI-2 是 37） | 2026-12-12，实际扣费 |

官方 API 估价 =（参考秒数 + 输出秒数）× 单价。4 秒参考出 5 秒 768P，约 $0.72。

## 结果不对，按这个顺序查

1. **画面和参考视频毫无关系**（出现了别的人、别的房间）：参考视频没传进去。官方文档写明，没有图片、视频、音频输入时就是文生视频。
   - `content` 里要有 `type=video_url`、`role=reference_video` 的一项。只把链接写进提示词文字里不算。
   - 查 `task.usage.input_seconds` 是不是 0。
   - 用的是平台页面或节点时，确认选的是 “Reference” 模式，不是文生视频或首帧图生视频。
2. **接口报错**：对照上面的限制表。`first_frame` / `last_frame` 不能和 `reference_*` 出现在同一个请求里。网盘分享页不是视频直链。
3. **动作对，但人还是真人、背景没换**：视频传进去了，问题在提示词。开头用上面那一段，再检查参考视频是不是都写成了 `Video 1`。

## 和 MAGI-2 比（同一个镜头，各跑一条）

- 更好：素体更像石膏模特，没有带出原演员的长相；红色更正，没有串色；生成快，不到 2 分钟。
- 更差：手型和手的位置没那么准，比如原片握拳、结果是立掌；后段人物比原片小；绿幕偏暗、有暗角；快动作时前臂发糊；YouArt 上贵一倍多。
- 怎么选：在意手部动作和价格，用 MAGI-2。在意去掉演员长相、颜色干净，用 H3。

## 已知的坑

- **审核**：一段没有处理过的电影双人中景（成年演员、打斗）通过了。演员脸部近景没试过。官方接口对敏感内容报 422（内部码 1026）。
- **输出**（YouArt，768p、21:9）：1792×768、24fps，5 秒的任务实际出 5.17 秒。1862×798、30fps 的参考进去，尺寸和帧率都变了，切点按秒换算。
- **音轨**：YouArt 节点没有音频开关，实测结果自带音轨，最后换成原片配音。官方 API 用 `generate_audio=false` 关掉。

---

## English checklist

1. **Use reference-to-video**, not text-to-video or first-frame image-to-video.
2. **Send the clip as media, not as a link inside the prompt.** On the official API, `content[]` needs `{"type": "video_url", "video_url": {"url": "..."}, "role": "reference_video"}`. Don't mix it with `first_frame` / `last_frame`.
3. **Check the clip**: MP4/MOV, 2–15 s, up to 50 MB, aspect ratio 0.4–2.5, direct public URL.
4. **Check `task.usage.input_seconds`** in the query response. If it is 0, the clip was not used.
5. **Call the clip "Video 1" in the prompt** and say what it controls. Suggested opening (translated from the Chinese prompt that worked; the English version itself is untested):

   ```text
   Video 1 is the only motion source. Re-render Video 1 frame by frame: keep its motion, blocking, camera and timing, and replace only the people and the background. Turn the people in Video 1 into matte plaster mannequins, one solid red and the others solid white, bald, with no real skin, hair or original clothing, on a seamless matte green screen.
   ```

Tested so far: one 4-second, two-person single shot through YouArt. The official API request above follows MiniMax's docs but has not been run by us. Fast multi-cut clips are untested on H3.
