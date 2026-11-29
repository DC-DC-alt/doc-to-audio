# doc-to-audio

按章节切分文档并逐章生成 MP3 有声书的工具，以 [WorkBuddy](https://www.workbuddy.cn) Skill 形式发布，也可作为独立的 Python CLI 使用。

一句话流程：**PDF / Word / TXT / Markdown / EPUB / 图片（OCR）→ 章节切分 → edge-tts 逐章合成 → MP3**

## 特性

- **六种输入格式**：PDF（PyMuPDF）、Word（含表格文字）、TXT/Markdown（多编码自动识别）、EPUB（纯标准库解析）、图片（RapidOCR 识别文字）
- **智能章节切分**：PDF/TXT 按标题启发式 + 目录页引导线过滤；Word 按 Heading 样式；EPUB 按 spine 顺序 + h1/h2；Markdown 按 `#` 标题
- **合成健壮性**：长章节按句子边界自动分块、每块失败重试 3 次、断点续传（中断后重跑自动跳过已生成文件）、单章失败不影响整体
- **可选增强**：ffmpeg 无损拼接超长章节、`--merge-book` 全书合并为一个 MP3（缺失时优雅降级，不阻塞）
- **零 API Key**：edge-tts 走微软免费接口，无需注册任何服务

## 安装

### 作为 WorkBuddy 技能（推荐 WorkBuddy 用户）

将 `doc-to-audio/` 目录放到 `~/.workbuddy/skills/` 下（或通过 WorkBuddy 技能安装入口导入 zip 分发包），然后在对话中说：

> 把这份文档按章节转成音频

WorkBuddy 会自动加载 SKILL.md 并调度脚本执行。

### 作为独立 CLI（任意环境）

```bash
git clone https://github.com/DC-DC-alt/doc-to-audio.git
cd doc-to-audio

# 统一用 python -m pip，避免多 Python 环境装错位置
python -m pip install pymupdf python-docx edge-tts pypdf
```

图片 OCR 为可选依赖：`python -m pip install rapidocr-onnxruntime`（体积较大，仅处理图片时需要）。
ffmpeg 为可选依赖：超长章节自动拼接与 `--merge-book` 需要系统 PATH 中有 ffmpeg。

## 快速开始

```bash
# 第一步：提取章节（可一次传多个文件）
python scripts/extract_sections.py "D:/books/xxx.pdf" --output sections.json

# 第二步：逐章合成 MP3
python scripts/synthesize_tts.py sections.json --output-dir audio_output
```

### 常用参数

**extract_sections.py**

| 参数 | 说明 |
|---|---|
| `paths`（可多个） | 输入文件，支持 pdf/docx/txt/md/epub/图片 |
| `--output` | 输出 JSON 路径（默认 sections.json） |
| `--heading-pattern` | 自定义标题正则，如 `"^第[一二三四五六七八九十百千0-9]+章"` |
| `--min-section-chars` | 短于此字数的章节并入上一章（默认 200，过滤目录页碎片） |
| `--max-chars-per-section` | 按段落切分超长章节 |

**synthesize_tts.py**

| 参数 | 说明 |
|---|---|
| `--voice` | 音色（默认 `zh-CN-XiaoxiaoNeural`，见 `references/voices.md`） |
| `--rate` / `--volume` / `--pitch` | 语速 / 音量 / 音调微调，如 `+10%`、`+5Hz` |
| `--overwrite` | 忽略断点续传，全部重做 |
| `--merge-book` | 全书合并为一个 MP3（需 ffmpeg） |

## 使用建议

- **首次处理新文档**，建议先加 `--min-section-chars 0` 跑一遍看真实切分，确认是目录页碎片问题后再用默认值——否则诗集体材、语录集等每"章"仅几十字的文档会被静默合并
- PDF 章节识别依赖标题格式（"第X章" / "Chapter X" / "1. 引言"），无编号纯文字标题可能漏切，可用 `--heading-pattern` 补充规则
- 合成速度约为实时时长，长书请耐心等待；中断后重跑同一命令即可续传

## 已知限制与说明

- 扫描版 PDF（图片型）无法直接提取文本，可将页面截图为图片走 OCR 路径，或提供文字版
- `edge-tts` 是微软 Edge 浏览器 TTS 服务的非官方接口，无需 API Key 但**需要网络**，且接口可能随微软策略变化而失效；本项目仅供学习与个人使用，请勿用于任何商业语音服务场景
- EPUB 解析覆盖标准结构（container.xml → OPF → spine），DRM 加密的电子书无法处理

## 项目结构

```
doc-to-audio/
├── SKILL.md                  # WorkBuddy 技能手册（AI 调度工作流）
├── scripts/
│   ├── extract_sections.py   # 文档解析 + 章节切分
│   └── synthesize_tts.py     # 逐章 TTS 合成
└── references/
    └── voices.md             # 常用音色速查表
```

架构原则：**Skill 管调度与决策，脚本管计算**——重计算全部在 Python 脚本中，AI 层只做流程控制。更换 TTS 引擎（豆包 / 腾讯云等）只需替换 `synthesize_tts.py` 中的合成部分。

## License

[MIT](LICENSE)
