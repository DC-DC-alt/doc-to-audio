---
name: doc-to-audio
version: 2.1.1
license: MIT
description: 将 PDF、Word、TXT、Markdown、EPUB 文档及图片（OCR 识别）按章节切分，逐章生成 MP3 音频文件（有声书）。当用户要求把文档或图片转成音频、按章节朗读文档、制作有声书、文档转语音、朗读文章时使用此技能。支持 5 种音色、语境化语气、背景音乐。Use when converting documents to audiobooks or reading text aloud. Do NOT use for 视频配音、实时语音流、音频转文字（ASR）、音乐/音效生成。
agent_created: true
allowed-tools: Bash, Read, Write, AskUserQuestion
---

# 文档转音频（doc-to-audio）

> v2.1.1：修复 v2.1.0 引入的编号小节标题失效（`1.1 研究背景` 被当正文）、章名读两遍、
> `split_long` 把行当段落等回归；段落边界对 docx/epub/pdf/缩进 txt 真正生效；分块改为
> "一个段落一次请求"，段落边界停顿因音色而异（云希 ~1.1s，晓晓 ~0.75s），均能区分段落；
> PDF 页码支持封面/目录造成的偏移。
> 详见 `CHANGELOG.md`，测试记录见 `tests/TESTLOG.md`。

将 PDF / Word / TXT / Markdown / EPUB / 图片（OCR）按章节切分，逐章合成 MP3 有声书。
Skill 负责调度与决策，重计算由 `scripts/` 下的 Python 脚本完成。

## 依赖

首次使用前检查并安装（缺什么装什么）：

```bash
python -m pip install pymupdf python-docx edge-tts pypdf
```

注意：统一用 `python -m pip` 而非裸 `pip`——本机存在多个 Python 环境，裸 `pip` 可能装到与执行脚本不一致的解释器里。

- 图片 OCR 额外需要 `python -m pip install rapidocr-onnxruntime`（体积较大，仅在处理图片时安装）
- 语境语气无需额外依赖；背景音乐需要 ffmpeg；`--merge-book` 与章节内拼接无 ffmpeg 时自动退化为字节级拼接（仍可用）

### 前置检查（每次任务开始前执行）

```bash
python --version                                   # 需 3.10+
python -c "import edge_tts, pymupdf, docx; print('deps ok')"   # 按输入格式缺什么装什么
ffmpeg -version | head -1                          # 可选；缺失时仅背景音乐不可用
```

检查结果决定后续：缺 Python 包 → 先按上面命令安装再继续；无 ffmpeg → 告知用户背景音乐不可用、其余正常；
输入文件不存在或不支持 → 直接告知，不要尝试转换。

## 工作流

### 第一步：确认输入与输出

确认文档路径（`extract_sections.py` 支持一次传多个文件）。支持 `.pdf`、`.docx`、`.txt`、`.md`、`.epub` 及常见图片格式（`.png`/`.jpg` 等，走 OCR）。
未指定输出目录时，默认使用文档同级的 `audio_output/`。
扫描版 PDF（图片型）无法直接提取文本——告知用户需要 OCR，可让用户把页面截图为图片后走图片 OCR 路径，或提供文字版。

### 第二步：确认三项偏好（音色 / 语气 / 背景音乐）

合成前用 AskUserQuestion 一次性询问用户以下偏好（若用户已明确指定则跳过）：

1. **音色**：5 种可选，详见 `references/voices.md`

   | 别名 | 音色 | 适用 |
   |---|---|---|
   | `xiaoxiao`（默认） | 晓晓·温柔女声 | 通用叙述 |
   | `xiaoyi` | 晓伊·活泼女声 | 青春/生活 |
   | `yunxi` | 云希·阳光男声 | 小说叙事 |
   | `yunjian` | 云健·浑厚男声 | 解说/纪录片 |
   | `yunyang` | 云扬·新闻男声 | 资讯/评论 |

2. **语气**：默认 `auto`（按语境关键词自动调整语速/音调/音量）；也可手动指定 `neutral`/`cheerful`/`serious`/`excited`/`sad`/`gentle`/`tense`。引擎不支持 SSML style，采用 prosody 参数组合实现可感知的语气差异。

3. **背景音乐**：**必须先询问用户是否需要**。若需要则加 `--bgm`，脚本按每章语境生成轻柔氛围音并混音；不需要则不加（默认不加）。背景音为程序化合成（ffmpeg 正弦波和弦，无版权问题），音量已压低避免盖过人声。

### 第三步：提取章节

```bash
python ~/.workbuddy/skills/doc-to-audio/scripts/extract_sections.py "<文档路径>" --output sections.json
```

脚本会打印章节标题列表（前 15 条）及各章字数。向用户展示识别到的章节标题，确认切分是否合理。

**首次处理新文档时，建议先加 `--min-section-chars 0` 跑一遍看真实切分结果**，确认存在"目录页碎片"问题后再改回默认值。否则诗集体裁、语录集、短篇合集这类每"章"只有几十字的文档，会被默认的短章节合并规则静默捏成一章。

切分不合理时的调整手段（按场景选用）：

- 标题特征明确时用自定义正则：`--heading-pattern "^第[一二三四五六七八九十百千0-9]+章"`（注意中文数字，`[0-9]` 匹配不了"第一章"）
- 碎片章节太多（目录页误判）：调大 `--min-section-chars`（默认 200，短于此字数的章节并入上一章）
- 单章过长：用 `--max-chars-per-section 5000` 按段落再切
- Word 按 Heading/标题样式切分（含表格文本），EPUB 按 spine 顺序 + h1/h2 标题切分，Markdown 按 `#` 标题切分——这三种一般无需干预
- 图片走 OCR 后按标题正则切分，识别质量取决于图片清晰度
- 章标题为"一、XXX"中文数字顿号格式时默认正则匹配不到，需按页码范围手动切分，或用 `--heading-pattern "^[一二三四五六七八九十]+、"`

**换行处理（统一 `--line-break-mode`）**：固定行宽排版会把一句话拆成多行，换行点常落在词语中间（如"六个月时\n间"）。若把句中 `\n` 交给 TTS，edge-tts 会在每处插入 0.6–0.7 秒停顿（逗号后换行会让停顿翻倍）。三模式：
- `merge`：合并全部换行（最安全，无段落停顿）
- `paragraph`（默认）：段内换行合并、保留段落边界 `\\n\\n`；段落来源——txt/md 空行与缩进、docx 每个段落、epub 每个 `<p>`、PDF 文本块首行/缩进行（须上一行以句末标点结束，跨页半句不会被切开）
- `keep`：逐行保留（诗歌/歌词）

章名默认写入正文朗读（`--announce-title`）并自成一段；不需要时加 `--no-announce-title`。

### 第四步：合成音频

```bash
python ~/.workbuddy/skills/doc-to-audio/scripts/synthesize_tts.py sections.json \
  --output-dir audio_output \
  --voice yunxi \
  --tone auto \
  --concurrency 4 \
  --bgm \
  --bgm-volume 1.0
```

参数说明：

- `--voice`：音色别名或完整 ID；`--list-voices` 可列出推荐音色
- `--tone`：`auto`（默认，按语境自动）或具体语气档位；每章自动分析语境后套用对应语速/音调/音量
- `--concurrency`：有限并发（默认 4）；触发 429 时调低
- `--line-break-mode`：默认取提取端记录，一般无需重复传
- `--bgm`：添加按语境匹配的背景音乐（**用前须经用户确认**，需 ffmpeg）；`--bgm-volume` 调音量倍率
- `--rate`/`--volume`/`--pitch`：显式给定值时覆盖语气预设
- 分块与停顿：**一个段落一次请求**（keep 模式一行一次），块间拼接处天然静音 ~1.1s 就是段落停顿，句内停顿仍由标点驱动（0.2–0.7s）。实测 6 段章 6/6、22 段章 21/21 个边界都有停顿。超过 1800 字的段落按句切分，句子块紧接
- 请求量：约每 200–400 字一次请求，整本书可达数百到上千次；并发 4 下实测稳定，失败块自动分轮补试（最多 3 轮），再失败才计入失败章节
- 断点续传：章节文件已存在即跳过（多块章节同样跳过）；全部重做加 `--overwrite`
- `--merge-book`：全书合并为一个 MP3（无 ffmpeg 时字节级拼接）
- 章节多时耗时较长，建议后台运行；某章失败不影响其他章节，结尾列失败清单

### 第五步：交付

列出生成的音频文件路径。有失败章节时直接重跑同一命令，断点续传自动补齐。

## 脚本结构

```
scripts/
├── extract_sections.py   文档解析与章节切分（标题判定、页眉页码剔除、段落边界推断）
├── synthesize_tts.py     逐章合成（一段一请求/分轮重试/音色/语气/BGM/拼接）
├── tts_enhance.py        共享模块（文本规范化/标题判定/音色/语气/BGM，唯一实现）
references/
└── voices.md             音色与语气参数速查（选音色或调语速/音调时读）
tests/
├── test_regression.py    回归测试（17 条断言，不联网）
└── fixtures/fixed_width.txt  固定行宽夹具
CHANGELOG.md              版本变更
```

运行回归测试：`python tests/test_regression.py`（退出码 0 表示全绿）。改动 `scripts/` 后必须跑。

## 输出契约

- `extract_sections.py` 输出 JSON：`{"sources":[...], "options":{"line_break_mode","announce_title"}, "sections":[{"title","text","source"},...]}`；`text` 中的 `\n\n` 是段落边界
- `synthesize_tts.py` 输出：每章一个 `<序号>_<标题>.mp3`；`--merge-book` 时额外 `00_全书合并.mp3`
- 章节标题默认写入正文朗读（`--announce-title`），仅 `--no-announce-title` 时只作文件名；不足 `--min-section-chars`（默认 200）的小章节并入上一章，章名照读一次
- 有章节合成失败：退出码 1 并在结尾列出章节名；重跑同一命令只补失败章节

## 错误处理

- `extract_sections.py` 报"未能提取到任何文本" → 多为扫描版 PDF，告知用户走图片 OCR 或提供文字版
- 某章合成失败 → 先直接重跑同一命令（断点续传只补失败章）；连续失败再建议降低 `--concurrency` 或稍后重试（微软接口抖动）
- 章节切分不合理 → 用 `--heading-pattern` / `--min-section-chars` / `--max-chars-per-section` 重切，不要手改 JSON
- 无 ffmpeg → 告知用户背景音乐不可用，其余功能照常；不要擅自安装 ffmpeg

## 安全红线

- 本 skill 会执行 `pip install`（仅首次缺依赖时）、联网调用 edge-tts 微软接口、在输出目录写文件；不访问用户其他个人文件，不上传本地文档内容到第三方（除 TTS 接口必要的文本传输）
- 仅朗读用户显式指定的文档；不处理系统目录；输出目录默认在文档同级，不覆盖已有音频（除非显式 `--overwrite`）
- 背景音乐为程序化合成，不下载任何外部音频，无版权风险

## 注意事项

- edge-tts 走微软免费接口，需要网络，无需 API Key；每块失败自动退避重试 3 次，章节内再分 3 轮只补失败块；并发过高触发 429 时调低 `--concurrency`
- **换行与段落**：`--line-break-mode` 三模式（merge/paragraph/keep，默认 paragraph）。实测 edge-tts 在句末标点后忽略一切换行/空白标记（`\n`、`\n\n`、Tab、缩进、`……` 时长逐 0.01s 相同），段落停顿无法靠文本实现；本 skill 用"一个段落一次请求 + 拼接处天然静音（~1.1s）"实现，无需滤镜。诗歌用 keep（一行一次请求）
- **章节标题判定**：先剥掉编号前缀，剩余部分含句读标点或超过 40 字才算正文——`1、这是列表项，…` 是正文，`1.1 研究背景`、`附录A：数据表`、`第一章 绪论、方法` 都是标题；Markdown 列表项永远不是标题；连续标题合并成复合标题全部保留
- **PDF 页眉页码**：只看页顶/页底 10% 区域——同文本同位置出现 ≥3 页剔除；页码按"页码值 − 页序"偏移在 ≥3 页一致即整组剔除（兼容封面/目录造成的偏移），不足 3 页退回 ±1；罗马数字页码同法。保守策略，宁可多读一行也不误删正文。双栏 PDF 仍可能乱序
- 语气实现：edge-tts 7.x 不支持 SSML `express-as` style（微软已限制），故用 prosody 的 rate/pitch/volume 组合实现，效果稳定可靠
- 背景音乐：程序化正弦波和弦，按真实音频时长生成（不会因语速变化提前结束）；想要真实乐曲需自行提供音频并改 `tts_enhance.py`
- **段落边界来源**：txt/md 空行与缩进、docx 每个段落、epub 每个 `<p>`、PDF 文本块首行或缩进行、OCR 行距；PDF/OCR 的推断边界须上一行以句末标点结束才生效，跨页半句不会被切开
- PDF 章节识别依赖标题格式，目录页引导线已自动过滤；无编号纯文字标题可能漏切，用 `--heading-pattern` 重切
- 更换 TTS 引擎（豆包/腾讯云等）只需替换 `synthesize_tts.py` 中的 `synth_chunk` 部分，其余流程不变
