# doc-to-audio

按章节切分文档并逐章生成 MP3 有声书的工具，以 [WorkBuddy](https://www.workbuddy.cn) Skill 形式发布，也可作为独立的 Python CLI 使用。

一句话流程：**PDF / Word / TXT / Markdown / EPUB / 图片（OCR）→ 章节切分 → edge-tts 逐章合成 → MP3**

当前版本：**v2.1.1**（详见 [CHANGELOG.md](CHANGELOG.md)）。

## 特性

- **六种输入格式**：PDF（PyMuPDF 行级坐标，自动剔除页眉页码）、Word（含表格文字）、TXT/Markdown（多编码自动识别）、EPUB（纯标准库解析）、图片（RapidOCR 识别文字）
- **智能章节切分**：标题启发式 + 目录页引导线过滤；编号列表项不再被误判为标题；连续标题不丢失；章名可参与朗读
- **段落边界保留**：docx 每段、epub 每个 `<p>`、txt/md 空行与缩进、PDF 文本块首行、OCR 行距；PDF/OCR 推断有句末标点把关，跨页半句不被切开
- **自然段落停顿**：一个段落一次 TTS 请求，拼接处天然静音充当段落停顿（实测云希 ~1.1s、晓晓 ~0.75s）；无需 ffmpeg 滤镜
- **5 种中文音色**：晓晓 / 晓伊 / 云希 / 云健 / 云扬，别名或完整 ID 可选
- **语境化语气**：`--tone auto` 按文本关键词自动调整语速/音调/音量，也可手动指定 7 档
- **背景音乐**：`--bgm` 按语境生成轻柔氛围音并混音（ffmpeg 程序化合成，无版权风险）
- **合成健壮性**：有限并发控制 429、失败块分轮只补失败部分、断点续传、无 ffmpeg 时字节级拼接兜底、单章失败不影响整体
- **零 API Key**：edge-tts 走微软免费接口，无需注册任何服务
- **回归测试**：17 条断言，覆盖列表丢失、页码入正文、段落边界、PDF 页眉、分块粒度、重试等（见 [tests/TESTLOG.md](tests/TESTLOG.md)）

## 安装

### 作为 WorkBuddy 技能（推荐 WorkBuddy 用户）

将 `doc-to-audio/` 目录放到 `~/.workbuddy/skills/` 下，然后在对话中说：

> 把这份文档按章节转成音频

WorkBuddy 会自动加载 `SKILL.md` 并调度脚本执行。

### 作为独立 CLI（任意环境）

```bash
git clone https://github.com/DC-DC-alt/doc-to-audio.git
cd doc-to-audio

# 统一用 python -m pip，避免多 Python 环境装错位置
python -m pip install pymupdf python-docx edge-tts pypdf
```

可选依赖：图片 OCR 需 `python -m pip install rapidocr-onnxruntime`（体积较大）；ffmpeg 用于背景音乐、`--merge-book` 与无损拼接，缺失时自动降级为字节级拼接，不阻塞朗读。

## 快速开始

```bash
# 第一步：提取章节（可一次传多个文件）
python scripts/extract_sections.py "D:/books/xxx.pdf" --output sections.json

# 第二步：逐章合成 MP3
python scripts/synthesize_tts.py sections.json --output-dir audio_output \
  --voice yunxi --tone auto --concurrency 4
```

### 常用参数

**extract_sections.py**

| 参数 | 说明 |
|---|---|
| `paths`（可多个） | 输入文件，支持 pdf/docx/txt/md/epub/图片 |
| `--output` | 输出 JSON 路径（默认 sections.json） |
| `--heading-pattern` | 自定义标题正则，如 `"^第[一二三四五六七八九十百千0-9]+章"` |
| `--min-section-chars` | 短于此字数的章节并入上一章（默认 200，过滤目录页碎片） |
| `--max-chars-per-section` | 按段落边界切分超长章节 |
| `--line-break-mode` | `merge` / `paragraph`（默认）/ `keep`（诗歌逐行） |
| `--announce-title` / `--no-announce-title` | 章名是否写入朗读文本（默认写入） |

**synthesize_tts.py**

| 参数 | 说明 |
|---|---|
| `--voice` | 音色别名或完整 ID；`--list-voices` 列出 5 种推荐音色 |
| `--tone` | `auto`（按语境自动）或 neutral/cheerful/serious/excited/sad/gentle/tense |
| `--concurrency` | 有限并发（默认 4），触发 429 时调低 |
| `--bgm` / `--bgm-volume` | 背景音乐开关与音量倍率（需 ffmpeg） |
| `--rate` / `--volume` / `--pitch` | 参数微调，覆盖语气预设 |
| `--overwrite` | 忽略断点续传，全部重做 |
| `--merge-book` | 全书合并为一个 MP3 |

### 回归测试

```bash
python tests/test_regression.py   # 17 条断言，退出码 0 表示全绿
```

## 使用建议

- **首次处理新文档**，建议先加 `--min-section-chars 0` 跑一遍看真实切分，确认是目录页碎片问题后再用默认值
- PDF 章节识别依赖标题格式，无编号纯文字标题可能漏切，可用 `--heading-pattern` 补充
- `--line-break-mode keep` 用于诗歌/歌词；散文用默认 `paragraph` 即可获得自然段落停顿
- 段落停顿时长随音色变化：云希约 1.1s，晓晓（默认）约 0.75s；对段落感敏感时选云希
- 合成速度约为实时时长，长书请耐心等待；中断后重跑同一命令即可续传

## 已知限制与说明

- 扫描版 PDF（图片型）无法直接提取文本，可将页面截图走 OCR 路径，或提供文字版
- 双栏 PDF 可能乱序；真实长篇书籍的页眉变体（verso/recto 位置不同）需 ≥6 页才触发剔除
- `edge-tts` 是微软 Edge TTS 服务的非官方接口，无需 API Key 但**需要网络**，接口可能随微软策略变化；本项目仅供学习与个人使用
- DRM 加密的电子书无法处理

## 项目结构

```
doc-to-audio/
├── SKILL.md                  # WorkBuddy 技能手册（AI 调度工作流）
├── CHANGELOG.md              # 版本变更记录
├── LICENSE                   # MIT
├── scripts/
│   ├── extract_sections.py   # 文档解析 + 章节切分
│   ├── synthesize_tts.py     # 逐章 TTS 合成
│   └── tts_enhance.py        # 文本规范化/音色/语气/BGM 共享模块
├── references/
│   └── voices.md             # 音色与语气参数速查
└── tests/
    ├── test_regression.py    # 17 条回归断言
    ├── TESTLOG.md            # 测试记录
    └── fixtures/             # 测试夹具
```

架构原则：**Skill 管调度与决策，脚本管计算**。更换 TTS 引擎只需替换 `synthesize_tts.py` 中的 `synth_chunk`。

## License

[MIT](LICENSE)
