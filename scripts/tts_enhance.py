#!/usr/bin/env python3
"""doc-to-audio 增强模块：文本规范化、音色预设、语境语气、背景音乐。

被 extract_sections.py 与 synthesize_tts.py 共同调用，集中实现：
1. 物理换行规范化（merge/paragraph/keep 三模式，唯一实现）
2. 5 种中文音色预设（含别名）
3. 基于文本语境的语气自动调整（语速/音调/音量）
4. 基于语境的氛围背景音生成（ffmpeg 程序化合成，无版权问题）
"""
import math
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# ---------------------------------------------------------------- 文本规范化

_ASCII_WORD = re.compile(r"[A-Za-z0-9]")

# 段落边界标记：paragraph 模式下用 \n\n 连接段落；keep 模式保留原始逐行
PARA_SEP = "\n\n"


def normalize_for_tts(text, mode="merge"):
    """规范化物理换行，供 TTS 使用（唯一实现）。

    mode:
    - merge     : 合并所有换行（默认）。中文直接拼接，ASCII 词间补空格。
                  适用于大多数散文/社科书籍，避免句中换行产生停顿。
    - paragraph : 保留段落边界为 \\n\\n，段内换行合并。edge-tts 会忽略
                  句末标点后的 \\n，段落停顿需由合成阶段插静音实现。
    - keep      : 逐行原样保留（诗歌/歌词等需保留断行节奏时使用）。
    """
    if mode == "keep":
        lines = [ln.rstrip() for ln in text.splitlines()]
        return "\n".join(lines).strip("\n")
    if mode == "paragraph":
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        return PARA_SEP.join(merge_lines(p) for p in paras)
    return merge_lines(text)


def merge_lines(text):
    """把一段内的物理换行合并为单行。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    out = lines[0]
    for ln in lines[1:]:
        if _ASCII_WORD.fullmatch(out[-1]) and _ASCII_WORD.match(ln[0]):
            out += " " + ln
        else:
            out += ln
    return out


def split_paragraphs(text):
    """按段落边界切分文本，兼容 merge/paragraph/keep 三种模式的产物。"""
    return [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]


# 标题编号前缀："1.1" / "2、" / "第一章" / "Chapter 3" / "一、"——判定正文时先剥掉它，
# 否则 "1.1 研究背景" 会因为编号里的 "." 被误判成正文句子
_HEADING_NUM_PREFIX = re.compile(
    r"^\s*(?:第[一二三四五六七八九十百千0-9]+[章节篇部回卷]"
    r"|Chapter\s+\d+"
    r"|\d+(?:[\.、]\d+)*[\.、]?"
    r"|[一二三四五六七八九十]+[、\.．])\s*"
)
# 正文句子才有的标点（"、"与"：" 不算——"绪论、方法与结论" "附录A：数据表" 都是标题）
_SENTENCE_PUNCT = re.compile(r"[。！？!?；;，,\.]")
# 行/段结尾若是这些字符，视为"一句说完了"：其后的换行/新块才是真实段落边界
_TERMINAL_END = re.compile(r"[。！？!?…：:;；\.」』”’）)\]】》]$")


def is_body_line(line, heading_match=True):
    """判断一行是否应视为正文而非标题。

    规则：先剥掉标题编号前缀，再看剩余部分——
    - 含句子标点（。！？；，及 ASCII 对应）→ 正文（列表项"1、先安装依赖，再运行"）
    - 剥掉编号后仍超过 40 字 → 正文（以数字开头的长句子）
    - 其余 → 标题（"1.1 研究背景" "附录A：数据表" "第一章 绪论、方法与结论"）
    """
    if not heading_match:
        return False
    rest = _HEADING_NUM_PREFIX.sub("", line, count=1)
    if _SENTENCE_PUNCT.search(rest):
        return True
    return len(rest) > 40


def ends_sentence(text):
    """文本是否以句末/收尾标点结束（用于推断段落边界）。"""
    return bool(text) and bool(_TERMINAL_END.search(text.rstrip()))


# 仅由装饰字符组成的行（"***" "* * *" "---"），朗读没有意义
_SEPARATOR_LINE = re.compile(r"^[\s\*\-–—_=~·•\^#]+$")


def is_separator_line(text):
    return bool(_SEPARATOR_LINE.fullmatch(text or "")) and bool((text or "").strip())



# ---------------------------------------------------------------- 音色预设

# 5 种风格各异的中文音色。key 为别名，value 为 (voice_id, 说明, 适用语气基调)
VOICE_PRESETS = {
    "xiaoxiao": ("zh-CN-XiaoxiaoNeural", "晓晓·温柔女声", "温和叙述，通用首选"),
    "xiaoyi": ("zh-CN-XiaoyiNeural", "晓伊·活泼女声", "轻快活泼，青春题材"),
    "yunxi": ("zh-CN-YunxiNeural", "云希·阳光男声", "自然亲切，小说叙事"),
    "yunjian": ("zh-CN-YunjianNeural", "云健·浑厚男声", "沉稳有力，解说纪录片"),
    "yunyang": ("zh-CN-YunyangNeural", "云扬·新闻男声", "庄重专业，资讯评论"),
}

DEFAULT_VOICE = "xiaoxiao"


def resolve_voice(name):
    """把别名或完整 voice id 解析为 edge-tts 可用的 voice id。"""
    if not name:
        return VOICE_PRESETS[DEFAULT_VOICE][0]
    key = name.strip().lower()
    if key in VOICE_PRESETS:
        return VOICE_PRESETS[key][0]
    # 用户直接传了完整 voice id
    if name.startswith("zh-") or name.startswith("en-"):
        return name
    # 容错：允许用中文名的一部分匹配
    for _alias, (vid, desc, _tone) in VOICE_PRESETS.items():
        if name in desc:
            return vid
    # 未知别名回退默认
    return VOICE_PRESETS[DEFAULT_VOICE][0]


def voice_help():
    """返回可供命令行展示的音色说明文本。"""
    lines = ["可选音色（--voice 接别名或完整 ID）："]
    for alias, (vid, desc, tone) in VOICE_PRESETS.items():
        lines.append(f"  {alias:<10} {desc:<14} {tone}  [{vid}]")
    return "\n".join(lines)


# ---------------------------------------------------------------- 语境语气

# 语气档位：每个档位定义语速、音调、音量偏移，供 prosody 使用。
# 说明：edge-tts 当前接口不支持 SSML express-as style（微软已限制），
#       因此用 prosody 三参数组合实现可感知的语气差异。
TONE_PROFILES = {
    "neutral": {"rate": "+0%", "pitch": "+0Hz", "volume": "+0%", "label": "平实叙述"},
    "cheerful": {"rate": "+8%", "pitch": "+12Hz", "volume": "+8%", "label": "明快喜悦"},
    "serious": {"rate": "-6%", "pitch": "-6Hz", "volume": "+0%", "label": "严肃庄重"},
    "excited": {"rate": "+14%", "pitch": "+18Hz", "volume": "+12%", "label": "激昂振奋"},
    "sad": {"rate": "-12%", "pitch": "-14Hz", "volume": "-8%", "label": "低沉感伤"},
    "gentle": {"rate": "-4%", "pitch": "+4Hz", "volume": "-4%", "label": "轻柔舒缓"},
    "tense": {"rate": "+6%", "pitch": "-8Hz", "volume": "+6%", "label": "紧张悬疑"},
}

# 情绪关键词 → 语气档位。命中数越多权重越高。
KEYWORD_RULES = {
    "cheerful": ["高兴", "快乐", "喜悦", "欢笑", "欣喜", "愉快", "美好", "幸福",
                 "庆祝", ".success", "成功", "欢快", "笑容", "称赞", "赞美"],
    "excited": ["激动", "兴奋", "热烈", "欢呼", "激情", "沸腾", "震撼", "惊叹",
                "惊人", "狂热", "猛烈", "激增", "飞跃"],
    "serious": ["必须", "应当", "严肃", "重要", "严重", "严重", "指出", "强调", "认为",
                "政治", "制度", "法律", "宪法", "政府", "历史", "原则", "结论", "事实"],
    "sad": ["悲伤", "哀痛", "遗憾", "失落", "孤独", "忧郁", "死亡", "灾难", "贫困",
            "苦难", "危机", "衰落", "绝望", "哭泣"],
    "gentle": ["温柔", "宁静", "平静", "安静", "优美", "宁静", "细腻", "轻柔",
               "温暖", "舒适", "田园", "风景", "自然"],
    "tense": ["危险", "紧张", "危机", "冲突", "战争", "恐惧", "害怕", "威胁", "紧急",
              "斗争", "对抗", "矛盾", "激烈"],
}

# 标点线索：感叹号偏向激昂，问号偏向严肃/疑问，省略号偏向低沉
PUNCT_HINTS = {"！": "excited", "!": "excited", "?": "serious", "？": "serious"}


def analyze_tone(text, base="serious"):
    """分析一段文本的语境，返回语气档位名。

    策略：统计各情绪关键词命中数，结合标点线索，取权重最高者；
    无明显倾向时返回 base（默认 serious，适合社科/纪实类文本）。
    """
    if not text:
        return base
    scores = {k: 0 for k in TONE_PROFILES}
    sample = text[:1500]  # 只取开头部分，避免长文本被后段冲淡
    for tone, words in KEYWORD_RULES.items():
        for w in words:
            if w in sample:
                scores[tone] += sample.count(w)
    # 标点线索（权重较低）
    for ch, tone in PUNCT_HINTS.items():
        cnt = sample.count(ch)
        if cnt:
            scores[tone] += min(cnt, 5) * 0.4
    best = max(scores, key=scores.get)
    if scores[best] < 1:
        return base
    return best


def tone_params(tone_name, rate_override=None, volume_override=None, pitch_override=None):
    """把语气档位转换为 prosody 参数字典。

    用户通过 --rate/--volume/--pitch 显式给定值时优先使用显式值。
    """
    prof = TONE_PROFILES.get(tone_name, TONE_PROFILES["neutral"])
    return {
        "rate": rate_override or prof["rate"],
        "pitch": pitch_override or prof["pitch"],
        "volume": volume_override or prof["volume"],
        "label": prof["label"],
    }


# ---------------------------------------------------------------- 背景音乐

# 不同语境对应的和弦频率（Hz）。大三和弦=明亮，小三和弦=柔和/低沉，
# 纯五度=空灵。程序化正弦波叠加，轻柔无侵入感。
CHORDS = {
    "cheerful": [261.63, 329.63, 392.00],        # C 大三和弦：明亮
    "excited": [293.66, 369.99, 440.00],          # D 大三和弦：昂扬
    "gentle": [220.00, 261.63, 329.63],           # Am 系：柔和
    "serious": [196.00, 293.66, 392.00],          # G 纯五度：庄重空灵
    "sad": [174.61, 220.00, 261.63],              # F 小调色彩：低沉
    "tense": [155.56, 233.08, 277.18],            # 半音倾向：紧张
    "neutral": [220.00, 277.18, 329.63],          # Am 大调：中性
}

BGM_VOLUME = 0.12  # 背景音相对音量（避免盖过人声）


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def generate_bgm(tone, duration_sec, out_path, volume=BGM_VOLUME):
    """用 ffmpeg 生成指定语境、指定时长的轻柔背景音（MP3）。

    以三个正弦波构成和弦，经低通使音色柔和，整体音量压低。
    生成失败时返回 False，不阻断主流程。
    """
    if not has_ffmpeg():
        return False
    freqs = CHORDS.get(tone, CHORDS["neutral"])
    # 循环生成足够长度（ffmpeg sine 可一次生成任意时长）
    inputs, filters = [], []
    for i, f in enumerate(freqs):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={f}:duration={duration_sec}"]
        filters.append(f"[{i}:a]volume=0.33[a{i}]")
    mix_inputs = "".join(f"[a{i}]" for i in range(len(freqs)))
    fc = ";".join(filters) + ";" + f"{mix_inputs}amix=inputs={len(freqs)},lowpass=f=1200,volume={volume}[out]"
    cmd = ["ffmpeg", "-y"] + inputs + [
        "-filter_complex", fc, "-map", "[out]",
        "-c:a", "libmp3lame", "-q:a", "6", str(out_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        return Path(out_path).exists() and Path(out_path).stat().st_size > 1000
    except Exception:
        return False


def mix_bgm(speech_path, bgm_path, out_path, bgm_volume=1.0):
    """将背景音与朗读混音，输出最终 MP3。失败返回 False。"""
    if not has_ffmpeg():
        return False
    cmd = [
        "ffmpeg", "-y", "-i", str(speech_path), "-i", str(bgm_path),
        "-filter_complex",
        f"[1:a]volume={bgm_volume}[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=0[out]",
        "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "4", str(out_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        return Path(out_path).exists() and Path(out_path).stat().st_size > 1000
    except Exception:
        return False
