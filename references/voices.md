# 音色速查（edge-tts）

> 何时读：用户要挑选音色（男/女、叙述/新闻/活泼），或要手动调 `--rate` / `--pitch` / `--volume`、问"语气档位有什么区别"时读；默认音色 + `--tone auto` 时无需读本文件。

## 推荐的 5 种中文音色（--voice 可用别名或完整 ID）

| 别名 | 音色 ID | 名称 | 适用风格 |
|---|---|---|---|
| `xiaoxiao` | `zh-CN-XiaoxiaoNeural` | 晓晓·温柔女声 | 温和叙述，通用首选（默认） |
| `xiaoyi` | `zh-CN-XiaoyiNeural` | 晓伊·活泼女声 | 轻快活泼，青春/生活题材 |
| `yunxi` | `zh-CN-YunxiNeural` | 云希·阳光男声 | 自然亲切，小说叙事 |
| `yunjian` | `zh-CN-YunjianNeural` | 云健·浑厚男声 | 沉稳有力，解说/纪录片 |
| `yunyang` | `zh-CN-YunyangNeural` | 云扬·新闻男声 | 庄重专业，资讯/评论 |

命令行示例：

```bash
--voice xiaoxiao          # 别名
--voice zh-CN-YunxiNeural # 完整 ID（也支持直接传完整 ID）
```

## 其他音色

| 音色 ID | 说明 |
|---|---|
| `zh-CN-XiaoxiaoMultilingualNeural` | 中英混读女声 |
| `zh-CN-YunxiaNeural` | 云夏·少年男声（卡通/小说） |
| `zh-CN-liaoning-XiaobeiNeural` | 东北方言女声 |
| `zh-CN-shaanxi-XiaoniNeural` | 陕西方言女声 |
| `en-US-AriaNeural` / `en-US-GuyNeural` | 英文男女声 |

完整列表（数百个）：`edge-tts --list-voices`

## 语境语气（--tone）

引擎当前不支持 SSML `express-as` style，采用语速/音调/音量组合实现可感知的语气差异。
默认 `auto` 按语境关键词自动选择，也可手动指定：

| 值 | 含义 | 语气基调 |
|---|---|---|
| `auto` | 自动分析（默认） | 按文本语境智能匹配 |
| `neutral` | 平实叙述 | 原速原调 |
| `cheerful` | 明快喜悦 | 语速+8%，音调+12Hz |
| `excited` | 激昂振奋 | 语速+14%，音调+18Hz |
| `serious` | 严肃庄重 | 语速-6%，音调-6Hz |
| `sad` | 低沉感伤 | 语速-12%，音调-14Hz |
| `gentle` | 轻柔舒缓 | 语速-4%，音调+4Hz |
| `tense` | 紧张悬疑 | 语速+6%，音调-8Hz |

## 背景音乐（--bgm）

程序化生成轻柔氛围音（ffmpeg 正弦波和弦，无版权问题），按语境匹配和弦：

- `--bgm`：添加背景音乐（默认不添加，会先询问用户）
- `--bgm-volume`：背景音音量倍率（默认 1.0，对应基础音量 0.12）

## 参数微调

| 参数 | 说明 | 示例 |
|---|---|---|
| `--rate` | 语速（覆盖语气预设） | `+10%` / `-10%` |
| `--volume` | 音量（覆盖语气预设） | `+20%` |
| `--pitch` | 音调（覆盖语气预设） | `+5Hz` / `-5Hz` |
