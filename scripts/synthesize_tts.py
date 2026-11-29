#!/usr/bin/env python3
"""逐章 TTS 合成（edge-tts）。

特性:
- 长章节自动按句子边界分块（约 1800 字/块），避免单次请求超时
- 每块失败自动重试 3 次；某章失败不影响其余章节，结尾汇总失败清单
- 断点续传：输出文件已存在则跳过（--overwrite 强制重做）
- 多块章节自动用 ffmpeg 无损拼接；无 ffmpeg 时按 _p01/_p02 分文件保留
- --merge-book 将全部章节合并为一个音频文件（需 ffmpeg）
"""
import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import edge_tts

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CHUNK_SIZE = 1800
SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")


def split_chunks(text, size=CHUNK_SIZE):
    """按句子边界切分长文本；超长单句兜底硬切。"""
    if len(text) <= size:
        return [text]
    chunks, buf = [], ""
    for s in (x for x in SENTENCE_SPLIT.split(text) if x):
        if buf and len(buf) + len(s) > size:
            chunks.append(buf)
            buf = s
        else:
            buf += s
    if buf:
        chunks.append(buf)
    # 兜底：异常超长单句按字符硬切
    final = []
    for c in chunks:
        while len(c) > size * 2:
            final.append(c[:size])
            c = c[size:]
        final.append(c)
    return final


def safe_filename(title, index):
    name = re.sub(r'[\\/:*?"<>|]', "_", title).strip()
    name = re.sub(r"\s+", "_", name)[:80] or "untitled"
    return f"{index:03d}_{name}.mp3"


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def ffmpeg_concat(files, out_path):
    """用 ffmpeg concat demuxer 无损拼接 mp3。"""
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


async def synth_chunk(text, voice, out_path, rate, volume, pitch, retries=3):
    """合成单个文本块，失败自动重试。"""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate,
                                               volume=volume, pitch=pitch)
            await communicate.save(str(out_path))
            return
        except Exception as e:  # 网络抖动等
            last_err = e
            await asyncio.sleep(min(2 * attempt, 6))
    raise RuntimeError(f"合成失败（已重试 {retries} 次）: {last_err}")


async def main_async():
    parser = argparse.ArgumentParser(description="按章节合成音频（edge-tts）")
    parser.add_argument("sections_json", help="extract_sections.py 生成的 JSON")
    parser.add_argument("--output-dir", default="audio_output")
    parser.add_argument("--voice", default="zh-CN-XiaoxiaoNeural")
    parser.add_argument("--rate", default="+0%", help="语速，如 +10%% / -10%%")
    parser.add_argument("--volume", default="+0%", help="音量，如 +20%%")
    parser.add_argument("--pitch", default="+0Hz", help="音调，如 +5Hz / -5Hz")
    parser.add_argument("--overwrite", action="store_true", help="重新合成已存在的文件")
    parser.add_argument("--merge-book", action="store_true",
                        help="全部章节合并为一个音频文件（需 ffmpeg）")
    args = parser.parse_args()

    data = json.loads(Path(args.sections_json).read_text(encoding="utf-8"))
    sections = data["sections"]
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    use_ffmpeg = has_ffmpeg()
    if args.merge_book and not use_ffmpeg:
        print("警告: 未检测到 ffmpeg，--merge-book 将被跳过", file=sys.stderr)

    tmp_dir = Path(tempfile.mkdtemp(prefix="tts_chunks_"))
    done = skipped = failed = 0
    generated_files, failed_titles = [], []

    try:
        for i, sec in enumerate(sections, 1):
            name = safe_filename(sec["title"], i)[:-4]  # 去掉 .mp3
            final_path = out_dir / (name + ".mp3")
            chunks = split_chunks(sec["text"])

            if final_path.exists() and not args.overwrite and (len(chunks) == 1 or not use_ffmpeg):
                print(f"[{i}/{len(sections)}] 已存在，跳过: {final_path.name}")
                skipped += 1
                generated_files.append(final_path)
                continue

            print(f"[{i}/{len(sections)}] 合成: {sec['title']}"
                  f"（{len(sec['text'])} 字，{len(chunks)} 块）")
            try:
                chunk_files = []
                for j, chunk in enumerate(chunks, 1):
                    cpath = tmp_dir / f"{i:03d}_{j:02d}.mp3"
                    await synth_chunk(chunk, args.voice, cpath,
                                      args.rate, args.volume, args.pitch)
                    chunk_files.append(cpath)

                if len(chunk_files) == 1:
                    shutil.move(str(chunk_files[0]), final_path)
                elif use_ffmpeg:
                    ffmpeg_concat(chunk_files, final_path)
                else:
                    # 无 ffmpeg：按分块命名保留
                    for j, cf in enumerate(chunk_files, 1):
                        part_path = out_dir / f"{name}_p{j:02d}.mp3"
                        shutil.move(str(cf), part_path)
                        generated_files.append(part_path)
                    done += 1
                    continue

                generated_files.append(final_path)
                done += 1
            except Exception as e:
                failed += 1
                failed_titles.append(sec["title"])
                print(f"  失败: {e}", file=sys.stderr)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if (args.merge_book and use_ffmpeg and failed == 0 and generated_files):
        book_path = out_dir / "00_全书合并.mp3"
        print(f"合并全书 → {book_path.name}")
        try:
            ffmpeg_concat(generated_files, book_path)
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
