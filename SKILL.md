---
name: doc-to-audio
description: 将 PDF、Word、TXT、Markdown、EPUB 文档及图片（OCR 识别）按章节切分，逐章生成 MP3 音频文件（有声书）。当用户要求把文档或图片转成音频、按章节朗读文档、制作有声书、文档转语音时使用此技能。
agent_created: true
allowed-tools: Bash, Read, Write
---

# 文档转音频（doc-to-audio）

将 PDF / Word / TXT / Markdown / EPUB / 图片（OCR）按章节切分，逐章合成 MP3 有声书。
Skill 负责调度与决策，重计算由 `scripts/` 下的两个 Python 脚本完成。

## 依赖

首次使用前检查并安装（缺什么装什么）：

```bash
python -m pip install pymupdf python-docx edge-tts pypdf
```

注意：统一用 `python -m pip` 而非裸 `pip`——本机存在多个 Python 环境，裸 `pip` 可能装到与执行脚本不一致的解释器里。

- 图片 OCR 额外需要 `python -m pip install rapidocr-onnxruntime`（体积较大，仅在处理图片时安装）
- 超长章节自动拼接与 `--merge-book` 需要系统装有 ffmpeg（可选；没有时按分块输出多个文件，不阻塞主流程）

## 工作流

### 第一步：确认输入与输出

确认文档路径（`extract_sections.py` 支持一次传多个文件）。支持 `.pdf`、`.docx`、`.txt`、`.md`、`.epub` 及常见图片格式（`.png`/`.jpg` 等，走 OCR）。
未指定输出目录时，默认使用文档同级的 `audio_output/`。
扫描版 PDF（图片型）无法直接提取文本——告知用户需要 OCR，可让用户把页面截图为图片后走图片 OCR 路径，或提供文字版。

### 第二步：提取章节

```bash
python ~/.workbuddy/skills/doc-to-audio/scripts/extract_sections.py "<文档路径>" --output sections.json
```

脚本会打印章节标题列表（前 15 条）及各章字数。向用户展示识别到的章节标题，确认切分是否合理。

**首次处理新文档时，建议先加 `--min-section-chars 0` 跑一遍看真实切分结果**，确认存在"目录页碎片"问题后再改回默认值。否则诗集体裁、语录集、短篇合集这类每"章"只有几十字的文档，会被默认的短章节合并规则静默捏成一章。

切分不合理时的调整手段（按场景选用）：

- 标题特征明确时用自定义正则：`--heading-pattern "^第[一二三四五六七八九十百千0-9]+章"`（注意中文数字，`[0-9]` 匹配不了"第一章"）
- 碎片章节太多（目录页误判）：调大 `--min-section-chars`（默认 200，短于此字数的章节并入上一章）
- 单章过长：用 `--max-chars-per-section 5000` 按段落再切
- Word 按 Heading/标题 样式切分（含表格文本），EPUB 按 spine 顺序 + h1/h2 标题切分，Markdown 按 `#` 标题切分——这三种一般无需干预
- 图片走 OCR 后按标题正则切分，识别质量取决于图片清晰度

### 第三步：合成音频

```bash
python ~/.workbuddy/skills/doc-to-audio/scripts/synthesize_tts.py sections.json --output-dir audio_output --voice zh-CN-XiaoxiaoNeural
```

- 默认音色 `zh-CN-XiaoxiaoNeural`（温柔女声）。用户指定音色时替换 `--voice`，常用音色见 `references/voices.md`
- 脚本自带断点续传：中断后重跑同一命令会自动跳过已生成的文件；需要全部重做加 `--overwrite`
- 全书合并为一个 MP3：加 `--merge-book`（需 ffmpeg）
- 语速/音量/音调可用 `--rate +10%`、`--volume +20%`、`--pitch +5Hz` 微调
- 章节很多时耗时较长（约实时时长），建议后台运行并告知用户耐心等待；某章失败不影响其他章节，结尾会列出失败清单

### 第四步：交付

列出生成的音频文件路径。有失败章节时直接重跑同一命令，断点续传会自动补齐缺失文件。

## 注意事项

- edge-tts 走微软免费接口，需要网络，无需 API Key；接口不稳定时脚本会自动重试 3 次
- PDF 章节识别依赖标题格式（"第X章" / "Chapter X" / "1. 引言"），目录页引导线（"标题....... 5"）已自动过滤；无编号纯文字标题可能漏切，此时请用户描述标题特征后用 `--heading-pattern` 重切
- 更换 TTS 引擎（豆包/腾讯云等）只需替换 `synthesize_tts.py` 中的合成部分，其余流程不变
