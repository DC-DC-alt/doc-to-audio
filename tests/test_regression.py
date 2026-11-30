#!/usr/bin/env python3
"""doc-to-audio 回归测试。

每条断言对应一个真实出现过的问题（修前红、修后绿）。不联网、不合成音频，
只验证文本提取、章节切分、段落边界与分块逻辑。

T1  编号列表项不得被标题判定吞掉
T2  页码行不得进入正文
T3  paragraph 模式保留段落边界
T4  keep 模式逐行保留
T5  merge 模式换行归零（兼容旧行为）
T6  章名默认进入朗读文本
T7  PDF 跨页重复页眉被剔除
T8  编号小节标题（1.1 / 附录A：）必须仍是标题          —— v2.1.0 回归
T9  并入上一章的小章节，章名只读一遍                     —— v2.1.0 回归
T10 无标题开头默认"前言"；末尾纯标题章节（后记）保留      —— v2.1.0 回归
T11 split_long 不把物理行当段落                          —— v2.1.0 回归
T12 分块：一段一块、keep 一行一块、硬切上限、分隔线剔除    —— v2.1.0 回归
T13 docx 每个段落都是段落边界                            —— v2.1.0 缺失
T14 PDF：偏移页码剔除、块→段落、跨页半句不被切开          —— v2.1.0 缺失
T15 txt 仅靠缩进分段也能识别                             —— v2.1.0 缺失
T16 Markdown 语法清洗、列表项各成一段
T17 章节内分轮重试只补失败的块

用法：
    python tests/test_regression.py
退出码 0 表示全部通过，1 表示有失败。
"""
import asyncio
import glob
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "fixed_width.txt"

sys.path.insert(0, str(SCRIPTS))
import extract_sections as ex   # noqa: E402
import synthesize_tts as sy     # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

WORK = Path(tempfile.mkdtemp(prefix="d2a_test_"))


def PARAS(text):
    """段落数 = 段落分隔符（\\n\\n）数 + 1。"""
    return text.count("\n\n") + 1


def write(name, text):
    p = WORK / name
    p.write_text(text, encoding="utf-8")
    return p


def run_extract(paths, mode="paragraph", *extra):
    """跑提取器 CLI，返回 sections 列表。"""
    out = WORK / f"o{len(list(WORK.iterdir()))}.json"
    cmd = [sys.executable, str(SCRIPTS / "extract_sections.py"), *map(str, paths),
           "--output", str(out), "--line-break-mode", mode, *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"extract 失败: {proc.stderr}")
    return json.loads(out.read_text(encoding="utf-8"))["sections"]


def all_text(sections):
    return "\n".join(s.get("text", "") for s in sections)


def _fixture(mode, *extra):
    return run_extract([FIXTURE], mode, "--min-section-chars", "0", *extra)


# ---------------------------------------------------------------- v2.0 时代的 7 条

def t1_list_items_kept():
    txt = all_text(_fixture("merge"))
    return "1、这是一个编号列表项" in txt and "2. 这是第二个列表项" in txt and "3、第三项" in txt


def t2_page_number_not_in_body():
    secs = _fixture("merge")
    return "12\n上面那行是页码" not in all_text(secs) and not any(s["text"].strip() == "12" for s in secs)


def t3_paragraph_mode_keeps_boundaries():
    return any("\n\n" in s["text"] for s in _fixture("paragraph"))


def t4_keep_mode_keeps_lines():
    return any(s["text"].count("\n") >= 2 for s in _fixture("keep"))


def t5_merge_mode_zero_newlines():
    return all("\n" not in s["text"] for s in _fixture("merge"))


def t6_title_in_spoken_text():
    return all(s["text"].startswith(s["title"].split(" / ")[0]) for s in _fixture("paragraph"))


def t7_pdf_header_removed():
    """跨页重复页眉被剔除，且不会把一章切成多章。"""
    try:
        import pymupdf
    except ImportError:
        return True
    fonts = glob.glob("C:/Windows/Fonts/msyh*.ttc") + glob.glob("C:/Windows/Fonts/simhei.ttf")
    pdf = WORK / "h.pdf"
    doc = pymupdf.open()
    for i in range(4):
        p = doc.new_page(width=595, height=842)
        if fonts:
            p.insert_font(fontname="CN", fontfile=fonts[0])
            p.insert_text((60, 30), "第一章 测试方法", fontsize=12, fontname="CN")
            p.insert_text((60, 100), f"这是第{i+1}页的正文内容，用于测试页眉剔除逻辑。",
                          fontsize=11, fontname="CN")
        else:
            p.insert_text((60, 30), "Chapter 1 Test")
            p.insert_text((60, 100), f"This is page {i+1} body content for header test.")
        p.insert_text((280, 820), str(i + 1), fontsize=10)
    doc.save(str(pdf))
    secs = run_extract([pdf], "merge", "--min-section-chars", "0")
    txt = " ".join(s["text"] for s in secs)
    header_ok = ("第一章 测试方法" not in txt) if fonts else True
    return header_ok and len(secs) <= 2 and "用于测试页眉剔除逻辑" in txt


# ---------------------------------------------------------------- v2.1.0 回归

def t8_numbered_headings():
    p = write("numbered.txt",
              "第一章 绪论\n正文一。\n1.1 研究背景\n正文二。\n1.2 研究意义\n正文三。\n"
              "2.1 方法\n正文四。\n附录A：数据表\n正文五。\n1、列表项一，有逗号。\n2. 列表项二。\n")
    secs = run_extract([p], "paragraph", "--min-section-chars", "0")
    titles = [s["title"] for s in secs]
    ok_titles = titles == ["第一章 绪论", "1.1 研究背景", "1.2 研究意义", "2.1 方法", "附录A：数据表"]
    ok_lists = "1、列表项一，有逗号。" in all_text(secs) and "2. 列表项二。" in all_text(secs)
    return ok_titles and ok_lists


def t9_title_once():
    p = write("tiny.txt", "第一章 总论\n" + "甲" * 300 + "。\n第二章 短章\n只有一句。\n")
    return all_text(run_extract([p])).count("第二章 短章") == 1     # <200 字 → 并入上一章


def t10_default_title_and_trailing():
    p = write("notitle.txt", "没有标题的开头段落。\n第一章 正式章节\n正文。\n")
    secs = run_extract([p])
    ok_default = bool(secs) and secs[0]["title"] == "前言" and "正文。" in secs[0]["text"]
    p2 = write("tail.txt", "第一章 总论\n" + "甲" * 300 + "。\n后记\n")
    ok_tail = "后记" in all_text(run_extract([p2]))
    return ok_default and ok_tail


def t11_split_long():
    lines = "".join(f"第{i}行这是一段被折行拆开的正文内容，还没有结束\n" for i in range(40))
    parts = ex.split_long({"title": "x", "text": lines, "source": ""}, 400)
    ok_lines = len(parts) > 1 and all("\n\n" not in p["text"] for p in parts)   # 行不是段落
    paras = "\n\n".join(f"第{i}段。" + "字" * 120 for i in range(12))
    parts = ex.split_long({"title": "x", "text": paras, "source": ""}, 400)
    ok_paras = sum(PARAS(p["text"]) for p in parts) == 12 and all(len(p["text"]) <= 400 for p in parts)
    return ok_lines and ok_paras


def t12_split_chunks():
    def para(i):
        return f"这是第{i}段的内容，用来验证每个段落边界都能得到真正的停顿，第{i}段到这里结束。"
    t6 = "\n\n".join(para(i) for i in range(1, 7))
    t30 = "\n\n".join(f"第{i}句。" for i in range(30))
    ok_para = len(sy.split_chunks(t6)) == 6 and len(sy.split_chunks(t30)) == 30
    ok_merge = len(sy.split_chunks(t6.replace("\n\n", ""), "merge")) == 1
    ok_keep = len(sy.split_chunks("床前明月光\n疑是地上霜\n举头望明月\n低头思故乡", "keep")) == 4
    big = sy.split_chunks("无标点" * 3000)
    ok_cut = len(big) == 5 and all(len(c) <= 1800 for c in big)
    ok_sep = len(sy.split_chunks("第一段。\n\n***\n\n第二段。")) == 2
    return ok_para and ok_merge and ok_keep and ok_cut and ok_sep


def t13_docx_paragraphs():
    try:
        from docx import Document
    except ImportError:
        return True
    d = Document()
    d.add_heading("第一章 测试", 1)
    for i in range(5):
        d.add_paragraph(f"这是 Word 的第{i+1}个段落，每个段落都应该是一个段落边界。")
    d.add_paragraph("这是一个没有句号的短列表项")
    d.add_paragraph("1. 第二个列表项也没有句号")
    d.add_paragraph("作者手动在行尾按了回车导致这一行没有句号就断了" * 4)
    d.add_paragraph("接上面那一行的后半句，这里才结束。")
    dx = WORK / "t.docx"
    d.save(str(dx))
    secs = run_extract([dx])
    # 标题 + 5 段 + 2 个短列表项 + 1 个被手动折行但应合并的段落 = 9
    return len(secs) == 1 and PARAS(secs[0]["text"]) == 9


def _cjk_font():
    f = glob.glob("C:/Windows/Fonts/msyh*.ttc") + glob.glob("C:/Windows/Fonts/simhei.ttf")
    return f[0] if f else None


def t14_pdf():
    try:
        import pymupdf
    except ImportError:
        return True
    font = _cjk_font()
    if not font:
        return True
    doc = pymupdf.open()
    for i in range(6):
        p = doc.new_page(width=595, height=842)
        p.insert_font(fontname="CN", fontfile=font)
        for k in range(3):
            p.insert_text((60, 100 + k * 60), f"这是第{i+1}页的第{k+1}个文本块，块与块之间应当是段落边界。",
                          fontsize=11, fontname="CN")
        p.insert_text((280, 820), str(i - 1), fontsize=10, fontname="CN")   # 印刷页码比页序小 2
    pdf = WORK / "off.pdf"
    doc.save(str(pdf))
    secs = run_extract([pdf])
    flat = all_text(secs).replace("\n", "")
    ok_nums = not any(f"边界。{n}这是" in flat for n in ("-1", "0", "1", "2", "3"))   # 页码全部剔除
    ok_paras = PARAS(secs[0]["text"]) == 18                                 # 6 页 × 3 块
    # 跨页的半句话不能被切成两段
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_font(fontname="CN", fontfile=font)
    p.insert_text((60, 100), "这句话在这一页的末尾还没有说完，它在六个月时", fontsize=11, fontname="CN")
    p = doc.new_page(width=595, height=842)
    p.insert_font(fontname="CN", fontfile=font)
    p.insert_text((60, 100), "间被翻页切断了，下一页开头没有缩进也没有句号所以不该分段。", fontsize=11, fontname="CN")
    p.insert_text((81, 160), "　　这一行有缩进而且上一行以句号结束，所以是新段落。", fontsize=11, fontname="CN")
    pdf2 = WORK / "span.pdf"
    doc.save(str(pdf2))
    secs2 = run_extract([pdf2])
    ok_span = PARAS(secs2[0]["text"]) == 2 and "六个月时间被翻页切断了" in secs2[0]["text"]
    return ok_nums and ok_paras and ok_span


def t15_txt_indent():
    p = write("indent.txt", "第一章 缩进\n第一段第一行没有讲完\n　　第二段以全角缩进开头。\n　　第三段也缩进。\n")
    secs = run_extract([p], "paragraph", "--min-section-chars", "0")
    return PARAS(secs[0]["text"]) == 4       # 标题 + 3 段


def t16_markdown():
    p = write("t.md", "# 第一章\n\n**粗体**和`代码`以及[链接](http://x.y)。\n\n- 项目一\n- 项目二\n\n"
                     "1. 第一点\n2. 第二点\n\n| 列A | 列B |\n|---|---|\n| 1 | 2 |\n")
    txt = all_text(run_extract([p], "paragraph", "--min-section-chars", "0"))
    ok_clean = not any(tok in txt for tok in ("**", "`", "http", "---", "| 列A", "\n- "))
    ok_list = "\n\n项目一\n\n项目二" in txt and "\n\n1. 第一点\n\n2. 第二点" in txt
    return ok_clean and ok_list


def t17_retry_only_failed():
    calls = {}

    async def fake(text, voice, out_path, *a, **k):
        j = Path(out_path).stem
        calls[j] = calls.get(j, 0) + 1
        Path(out_path).write_bytes(b"x")
        if j.endswith("_002") and calls[j] == 1:
            raise RuntimeError("No audio was received")

    real_sleep = asyncio.sleep

    async def no_wait(_):
        await real_sleep(0)

    saved_chunk, saved_sleep = sy.synth_chunk, asyncio.sleep
    sy.synth_chunk, asyncio.sleep = fake, no_wait
    try:
        paths = asyncio.run(sy.synth_chapter(
            ["a", "b", "c", "d"], "v", WORK, 1,
            {"rate": "+0%", "volume": "+0%", "pitch": "+0Hz"}, 2))
    finally:
        sy.synth_chunk, asyncio.sleep = saved_chunk, saved_sleep
    return all(p.exists() for p in paths) and calls.get("001_002") == 2 \
        and all(c == 1 for j, c in calls.items() if j != "001_002")


CHECKS = [
    ("T1 编号列表项不得丢失", t1_list_items_kept),
    ("T2 页码行不得进入正文", t2_page_number_not_in_body),
    ("T3 paragraph 模式保留段落边界", t3_paragraph_mode_keeps_boundaries),
    ("T4 keep 模式逐行保留", t4_keep_mode_keeps_lines),
    ("T5 merge 模式换行归零", t5_merge_mode_zero_newlines),
    ("T6 章名默认进入朗读文本", t6_title_in_spoken_text),
    ("T7 PDF 跨页重复页眉被剔除", t7_pdf_header_removed),
    ("T8 编号小节标题仍是标题", t8_numbered_headings),
    ("T9 并入的小章节章名只读一遍", t9_title_once),
    ("T10 默认标题前言 + 末尾纯标题保留", t10_default_title_and_trailing),
    ("T11 split_long 不把行当段落", t11_split_long),
    ("T12 分块粒度/硬切/分隔线", t12_split_chunks),
    ("T13 docx 段落边界", t13_docx_paragraphs),
    ("T14 PDF 偏移页码/块→段落/跨页半句", t14_pdf),
    ("T15 txt 缩进分段", t15_txt_indent),
    ("T16 Markdown 清洗与列表", t16_markdown),
    ("T17 分轮重试只补失败块", t17_retry_only_failed),
]


def main():
    results = {}
    for name, fn in CHECKS:
        try:
            ok = bool(fn())
        except Exception as e:
            ok = False
            print(f"       {type(e).__name__}: {e}")
        results[name] = ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    passed = sum(results.values())
    print(f"\n{passed}/{len(CHECKS)} 通过")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
