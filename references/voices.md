# 常用音色速查（edge-tts）

| 音色 ID | 语言 | 性别 | 风格 |
|---|---|---|---|
| `zh-CN-XiaoxiaoNeural` | 中文 | 女 | 温柔自然，通用默认 |
| `zh-CN-XiaoxiaoMultilingualNeural` | 中/英 | 女 | 多语言混读 |
| `zh-CN-XiaoyiNeural` | 中文 | 女 | 活泼年轻 |
| `zh-CN-YunxiNeural` | 中文 | 男 | 沉稳清晰 |
| `zh-CN-YunjianNeural` | 中文 | 男 | 浑厚有力，适合解说 |
| `zh-CN-YunyangNeural` | 中文 | 男 | 新闻播报风格 |
| `zh-CN-liaoning-XiaobeiNeural` | 中文 | 女 | 东北口音 |
| `en-US-AriaNeural` | 英文 | 女 | 自然流畅 |
| `en-US-GuyNeural` | 英文 | 男 | 自然流畅 |

完整音色列表（数百个，覆盖多语言多地区）：

```bash
edge-tts --list-voices
```

## 参数微调

| 参数 | 说明 | 示例 |
|---|---|---|
| `--rate` | 语速 | `+10%` 加快 / `-10%` 放慢 |
| `--volume` | 音量 | `+20%` |
| `--pitch` | 音调 | `+5Hz` / `-5Hz` |
