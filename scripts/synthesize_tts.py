#!/usr/bin/env python3
"""逐章 TTS 合成（edge-tts）——增强版。

特性:
- 一块 = 一个停顿单位：paragraph 模式每个段落一次请求、keep 模式每个物理行一次请求，
  块间用 ffmpeg 拼接（无 ffmpeg 时字节级拼接），拼接处天然静音 ~1s 充当段落/断行停顿。
  实测 edge-tts 在句末标点后忽略一切换行/空白标记，段落停顿只能在音频层实现
- 有限并发（默认 4）降低总耗时，同时控制 429 风险；失败自动退避重试
- 断点续传：输出文件已存在则跳过（--overwrite 强制重做）
- 5 种中文音色（--voice）、语境化语气（--tone）、背景音乐（--bgm）
- --line-break-mode 与提取端统一（默认取 JSON 里记录的值）
"""
import argparse
import asyncio
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import edge_tts

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tts_enhance as enh

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CHUNK_SIZE = 1800        # 单次请求的字符上限；超过的段落/行按句切分
MAX_CONCURRENCY = 4      # 有限并发，控制 429 风险
SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;])")


def safe_filename(title, index):
    name = re.sub(r'[\\/:*?"<>|]', "_", title).strip()
    name = re.sub(r"\s+", "_", name)[:80] or "untitled"
    return f"{index:03d}_{name}.mp3"


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def ffmpeg_concat(files, out_path):
    """用 ffmpeg concat demuxer 无损拼接 mp3（保留块首尾天然静音）。"""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8") as f:
        for p in files:
            f.write("file '" + str(p).replace("'", "'\\''") + "'\n")
        list_path = f.name
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
             "-c", "copy", str(out_path)],
            check=True, capture_output=True,
        )
    finally:
        Path(list_path).unlink(missing_ok=True)


def split_chunks(text, mode="paragraph", size=CHUNK_SIZE):
    """把一章文本切成 TTS 请求块。块与块之间拼接处有 ~1s 天然静音，所以
    "一块 = 一个朗读停顿单位"：

    - paragraph : 每个段落一块（段落停顿）；超过 size 的段落按句切，句子块紧接
    - keep      : 每个物理行一块（诗歌/歌词的断行节奏）
    - merge     : 没有段落信息，整章一块；超过 size 时按句切
    任何超过 size 的无标点长句都会硬切，保证单次请求不会过大。
    """
    text = (text or "").strip()
    if not text:
        return []
    if mode == "keep":
        units = [ln.strip() for ln in text.splitlines() if ln.strip()]
    elif mode == "paragraph":
        units = [enh.merge_lines(p) for p in re.split(r"\n\s*\n", text) if p.strip()]
    else:
        units = [text]
    units = [u for u in units if u and not enh.is_separator_line(u)]

    chunks = []
    for u in units:
        if len(u) <= size:
            chunks.append(u)
            continue
        buf = ""
        for s in (x for x in SENTENCE_SPLIT.split(u) if x):
            while len(s) > size:               # 无标点超长句兜底硬切
                if buf:
                    chunks.append(buf)
                    buf = ""
                chunks.append(s[:size])
                s = s[size:]
            if buf and len(buf) + len(s) > size:
                chunks.append(buf)
                buf = s
            else:
                buf += s
        if buf:
            chunks.append(buf)
    return chunks


def raw_concat(files, out_path):
    """无 ffmpeg 时的兜底：字节级拼接 MP3。

    edge-tts 各块格式一致（同采样率/声道/编码），顺序拼接帧即可播放；
    拼接点落在静音里，解码器位池不连续也不会有可听瑕疵。
    """
    with open(out_path, "wb") as fo:
        for p in files:
            fo.write(Path(p).read_bytes())


async def synth_chunk(text, voice, out_path, rate, volume, pitch, retries=3):
    """合成单个文本块，失败自动重试（指数退避 + 抖动，避免并发下同时重试）。"""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            c = edge_tts.Communicate(text, voice, rate=rate, volume=volume, pitch=pitch)
            await c.save(str(out_path))
            return
        except Exception as e:
            last_err = e
            await asyncio.sleep(min(2 * attempt, 6) + random.uniform(0, 1.5))
    raise RuntimeError(f"合成失败（已重试 {retries} 次）: {last_err}")


async def synth_chapter(chunks, voice, tmp_dir, i, params, concurrency, rounds=3):
    """有限并发合成一章的所有块，返回按原顺序排列的路径列表。

    某一轮里失败的块（服务端抖动、429）只在这些块上再试，最多 rounds 轮，
    已成功的块不重做；仍有失败则抛错，由调用方计入失败章节。
    """
    paths = [tmp_dir / f"{i:03d}_{j:03d}.mp3" for j in range(len(chunks))]
    pending = list(range(len(chunks)))
    last_err = None
    for rnd in range(rounds):
        sem = asyncio.Semaphore(concurrency)

        async def one(j):
            async with sem:
                await synth_chunk(chunks[j], voice, paths[j],
                                  params["rate"], params["volume"], params["pitch"])

        results = await asyncio.gather(*(one(j) for j in pending), return_exceptions=True)
        pending = [j for j, r in zip(pending, results) if isinstance(r, BaseException)]
        if not pending:
            return paths
        last_err = next(r for r in results if isinstance(r, BaseException))
        for j in pending:
            paths[j].unlink(missing_ok=True)
        if rnd < rounds - 1:
            print(f"  {len(pending)} 块失败，{4 * (rnd + 1)}s 后重试第 {rnd + 2} 轮", file=sys.stderr)
            await asyncio.sleep(4 * (rnd + 1))
    raise RuntimeError(f"{len(pending)}/{len(chunks)} 块合成失败（已重试 {rounds} 轮）: {last_err}")


def probe_duration(path):
    """用 ffmpeg 探测音频时长（秒），失败返回 None。"""
    if not has_ffmpeg():
        return None
    try:
        p = subprocess.run(["ffmpeg", "-i", str(path)],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", p.stderr)
        if m:
            h, mi, s = m.groups()
            return int(h) * 3600 + int(mi) * 60 + float(s)
    except Exception:
        pass
    return None


async def main_async():
    parser = argparse.ArgumentParser(
        description="按章节合成音频（edge-tts，多音色/语境语气/背景音乐/段落成组）")
    parser.add_argument("sections_json", help="extract_sections.py 生成的 JSON")
    parser.add_argument("--output-dir", default="audio_output")
    parser.add_argument("--voice", default=enh.DEFAULT_VOICE,
                        help="音色别名或完整 ID：xiaoxiao/xiaoyi/yunxi/yunjian/yunyang")
    parser.add_argument("--list-voices", action="store_true", help="列出推荐音色后退出")
    parser.add_argument("--tone", default="auto",
                        help="语气：auto（按语境自动，默认）/ neutral/cheerful/"
                             "serious/excited/sad/gentle/tense")
    parser.add_argument("--rate", default=None, help="语速（覆盖语气预设），如 +10%% / -10%%")
    parser.add_argument("--volume", default=None, help="音量（覆盖语气预设），如 +20%%")
    parser.add_argument("--pitch", default=None, help="音调（覆盖语气预设），如 +5Hz / -5Hz")
    parser.add_argument("--bgm", action="store_true", help="添加背景音乐（按语境生成，需 ffmpeg）")
    parser.add_argument("--bgm-volume", type=float, default=1.0, help="背景音音量倍率")
    parser.add_argument("--line-break-mode", choices=["merge", "paragraph", "keep"],
                        default=None, help="换行模式（默认取 JSON 中提取端记录）")
    parser.add_argument("--concurrency", type=int, default=MAX_CONCURRENCY,
                        help=f"合成并发数（默认 {MAX_CONCURRENCY}，越低越不易 429）")
    parser.add_argument("--overwrite", action="store_true", help="重新合成已存在的文件")
    parser.add_argument("--merge-book", action="store_true", help="全书合并为一个 MP3（无 ffmpeg 时字节级拼接）")
    args = parser.parse_args()

    if args.list_voices:
        print(enh.voice_help())
        return

    voice = enh.resolve_voice(args.voice)
    data = json.loads(Path(args.sections_json).read_text(encoding="utf-8"))
    sections = data["sections"]
    mode = args.line_break_mode or data.get("options", {}).get("line_break_mode", "paragraph")
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    use_ffmpeg = has_ffmpeg()
    if not use_ffmpeg:
        print("提示: 未检测到 ffmpeg——背景音乐不可用；章节/全书合并改用字节级拼接", file=sys.stderr)
    use_bgm = args.bgm and use_ffmpeg

    print(f"音色: {voice} | 语气: {'自动分析语境' if args.tone == 'auto' else args.tone} "
          f"| 换行模式: {mode} | 并发: {args.concurrency}")
    if use_bgm:
        print(f"背景音乐: 开启（音量倍率 {args.bgm_volume}）")

    tmp_dir = Path(tempfile.mkdtemp(prefix="tts_chunks_"))
    done = skipped = failed = 0
    generated_files, failed_titles = [], []

    try:
        for i, sec in enumerate(sections, 1):
            name = safe_filename(sec["title"], i)[:-4]
            final_path = out_dir / (name + ".mp3")
            text = sec["text"]
            chunks = split_chunks(text, mode)

            if final_path.exists() and not args.overwrite:
                print(f"[{i}/{len(sections)}] 已存在，跳过: {final_path.name}")
                skipped += 1
                generated_files.append(final_path)
                continue

            tone_name = enh.analyze_tone(text) if args.tone == "auto" else args.tone
            params = enh.tone_params(tone_name, args.rate, args.volume, args.pitch)
            print(f"[{i}/{len(sections)}] 合成: {sec['title']}"
                  f"（{len(text)} 字，{len(chunks)} 块，语气={params['label']}）")
            try:
                chunk_files = await synth_chapter(chunks, voice, tmp_dir, i, params,
                                                  max(1, args.concurrency))
                if len(chunk_files) == 1:
                    shutil.move(str(chunk_files[0]), final_path)
                elif use_ffmpeg:
                    # 不裁静音：块首尾天然静音 (~1s) 充当段落停顿
                    ffmpeg_concat(chunk_files, final_path)
                else:
                    raw_concat(chunk_files, final_path)

                if use_bgm:
                    # 用真实音频时长生成等长 BGM，避免慢语速时背景音提前结束
                    dur = probe_duration(final_path)
                    if dur and dur > 1:
                        bgm_path = tmp_dir / f"bgm_{i:03d}.mp3"
                        mixed_path = tmp_dir / f"mixed_{i:03d}.mp3"
                        if enh.generate_bgm(tone_name, int(dur) + 1, bgm_path) and \
                           enh.mix_bgm(final_path, bgm_path, mixed_path, args.bgm_volume):
                            shutil.move(str(mixed_path), final_path)
                        else:
                            print(f"  提示: 第 {i} 章背景音生成失败，保留纯朗读", file=sys.stderr)

                generated_files.append(final_path)
                done += 1
            except Exception as e:
                failed += 1
                failed_titles.append(sec["title"])
                print(f"  失败: {e}", file=sys.stderr)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if args.merge_book and failed == 0 and generated_files:
        book_path = out_dir / "00_全书合并.mp3"
        print(f"合并全书 → {book_path.name}")
        try:
            (ffmpeg_concat if use_ffmpeg else raw_concat)(generated_files, book_path)
        except Exception as e:
            print(f"  合并失败: {e}", file=sys.stderr)

    print(f"\n完成: 成功 {done}，跳过 {skipped}，失败 {failed}。"
          f"输出目录: {out_dir.resolve()}")
    if failed_titles:
        print("失败章节: " + "、".join(failed_titles))
        sys.exit(1)


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
