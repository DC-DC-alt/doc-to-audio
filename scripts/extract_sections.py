#!/usr/bin/env python3
"""文档解析与章节切分。

支持格式:
- PDF (.pdf)          -- PyMuPDF 行级坐标 + 启发式标题识别，剔除页眉页码，推断段落起点

每个解析器返回三元组 [(is_heading, text, para_start), ...]；para_start=True 表示该行是一个
段落的开始，assemble_sections 据此在正文中插入段落边界（\\n\\n）。
- Word (.docx)        -- 按 Heading/标题 样式切分，表格文本保留
- TXT (.txt/.text)    -- 按标题正则切分，自动识别 utf-8/gbk/utf-16 编码
- Markdown (.md)      -- 按 # 标题切分（优先），兼容"第X章"式标题
- EPUB (.epub)        -- 按 OPF spine 顺序解析，h1/h2 直接作为章节标题
- 图片 (.png/.jpg/.jpeg/.bmp/.webp/.tif/.tiff) -- RapidOCR 识别文字后按标题正则切分

输出 JSON:
{"sources": [...], "sections": [{"title":..., "text":..., "source":...}, ...]}
"""
import argparse
import json
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

# Windows 控制台/管道输出统一为 UTF-8，避免中文乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tts_enhance as enh

# 默认章节标题模式（匹配行首）
DEFAULT_HEADING_PATTERN = (
    r"^(第[一二三四五六七八九十百千0-9]+[章节篇部回卷]"
    r"|Chapter\s+\d+"
    r"|\d+[\.、]\s*\S"
    r"|序章|序言|前言|引言|后记|尾声|结语|附录)"
)

# 目录页引导线（如 "第一章 绪论......... 5"），不能当作标题
TOC_LINE = re.compile(r"[.·…]{3,}\s*\d+\s*$")
MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}

# 句读标点
_SENT_PUNCT = re.compile(r"[。！？；，、,.!?;:：…]")


def read_text_auto(path: Path) -> str:
    """自动识别编码读取文本：utf-8-sig / utf-8 / utf-16 / gbk 依次尝试。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="ignore")


def compile_heading(pattern):
    return re.compile(pattern) if pattern else re.compile(DEFAULT_HEADING_PATTERN)


def is_heading_line(line, heading_re):
    """统一标题判定：正则命中、够短、无引导线，且不是正文列表句。"""
    if not heading_re.match(line):
        return False
    if len(line) >= 80 or TOC_LINE.search(line):
        return False
    # 含句读标点的编号行是正文列表项，不能当标题吞掉
    if enh.is_body_line(line, True):
        return False
    return True


# ---------------------------------------------------------------- 章节组装

# 列表项开头："1." "2、" "（3）" "一、"
_LIST_MARKER = re.compile(r"^\s*(?:\d{1,3}[\.、]|[（(]\d{1,3}[)）]|[一二三四五六七八九十]{1,3}[、\.．])")
_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])")


def _para_boundary(prev_text, text, strict):
    """是否应把 text 当作新段落的开始。prev_text 是此前累积的正文（可含多个段落），
    这里只看其中最后一个段落。

    上一段以句末/收尾标点结束 → 一定是段落边界。
    否则分两档：
    - strict（PDF/OCR，边界是推断的）：不算，避免把跨页/跨块的半句话切成两段
    - 宽松（docx/epub/txt，边界是文档自带的）：上一段很短（列表项、独立短语）
      或本行以列表编号开头 → 仍算段落
    """
    prev = (prev_text or "").strip().split(enh.PARA_SEP)[-1].strip()
    if not prev:
        return False
    if enh.ends_sentence(prev):
        return True
    if strict:
        return False
    return len(prev) < 25 or bool(_LIST_MARKER.match(text))


def assemble_sections(items, source, announce_title=False, strict_paras=False):
    """items: [(is_heading, text[, para_start]), ...] -> 章节列表。

    - 连续标题不丢弃：没有正文的标题与下一个标题合并成"复合标题"（"第一章 方法 / 1. 引言"）
    - 空行（text 为空白）与 para_start=True 都会在正文中插入段落边界 \\n\\n
    - 首个无标题的正文段落使用默认标题"前言"
    - announce_title 开启时把标题写入 text 开头并自成一段，使章名/小节名参与朗读
    """
    sections, pending_titles = [], []
    current = None

    def new_current():
        return {"title": "前言", "text": "", "source": source}

    def flush():
        nonlocal current
        if current is None:
            return
        if pending_titles:
            titles = list(pending_titles)
            pending_titles.clear()
            current["title"] = " / ".join(titles)[:100]
            if announce_title:
                current["text"] = "。".join(titles) + "。" + enh.PARA_SEP + current["text"]
        if current["text"].strip():
            sections.append(current)
        current = None

    for it in items:
        is_heading, raw, para_start = (tuple(it) + (False, False))[:3]
        if not (raw or "").strip():
            # 空行 = 文档自带的显式段落边界
            if current is not None and current["text"].strip():
                current["text"] = current["text"].rstrip("\n") + enh.PARA_SEP
            continue
        text = raw.strip()
        if enh.is_separator_line(text):
            continue
        if is_heading:
            if current is not None and current["text"].strip():
                flush()
            pending_titles.append(text[:100])
        else:
            if current is None:
                current = new_current()
            if para_start and _para_boundary(current["text"], text, strict_paras):
                current["text"] = current["text"].rstrip("\n") + enh.PARA_SEP
            current["text"] += text + "\n"
    if pending_titles and current is None:   # 文档以没有正文的标题结尾（不能覆盖已累积的正文）
        current = new_current()
    flush()
    return sections


def merge_tiny(sections, min_chars, announce_title=False):
    """过短章节（通常是目录页误判的碎片）并入上一章。

    announce_title 开启时，被并入章节的标题已经在它自己的 text 开头，
    直接整段接上即可（否则会读两遍）；关闭时把标题作为普通正文接上，不让它消失。
    目录页碎片（标题带引导线、或正文 <20 字且无标点）连标题一起丢弃。
    """
    out = []
    for sec in sections:
        if out and sec["title"] != "前言" and len(sec["text"].strip()) < min_chars:
            text = sec["text"]
            head = "。".join(sec["title"].split(" / ")) + "。" + enh.PARA_SEP
            title_in_text = announce_title and text.startswith(head)
            body = text[len(head):] if title_in_text else text
            is_fragment = (bool(TOC_LINE.search(sec["title"]))
                           or (len(body.strip()) < 20 and body.strip() and not _SENT_PUNCT.search(body)))
            if not body.strip():
                is_fragment = False          # 只有标题没有正文（后记/尾声）：是章节，不是目录碎片
            if is_fragment:
                out[-1]["text"] = out[-1]["text"].rstrip("\n") + "\n" + body
            elif title_in_text:
                out[-1]["text"] = out[-1]["text"].rstrip("\n") + enh.PARA_SEP + text
            else:
                out[-1]["text"] = (out[-1]["text"].rstrip("\n") + enh.PARA_SEP
                                   + sec["title"] + enh.PARA_SEP + text)
            out[-1]["text"] += "\n"
        else:
            out.append(sec)
    return out


def split_long(sec, max_chars):
    """按段落边界切分超长章节（段落用 \\n\\n 分隔）。

    只在段落边界上切，不把物理行当成段落；单个段落本身超过 max_chars 时才退回按句切，
    同一段落切出的句子之间不加段落分隔（它们不是段落边界）。
    """
    if len(sec["text"]) <= max_chars:
        return [sec]

    def mk(t, num):
        return {"title": f"{sec['title']}（第{num}部分）", "text": t.strip(),
                "source": sec.get("source", "")}

    pieces = []  # (text, is_para_boundary)
    for para in re.split(r"\n\s*\n", sec["text"]):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            pieces.append((para, True))
            continue
        first = True
        for s in (x for x in _SENT_SPLIT.split(para) if x):
            while len(s) > max_chars:          # 无标点超长句兜底硬切
                pieces.append((s[:max_chars], first))
                s, first = s[max_chars:], False
            pieces.append((s, first))
            first = False
    parts, buf, num = [], "", 1
    for piece, is_para in pieces:
        sep = enh.PARA_SEP if (is_para and buf) else ""
        if buf and len(buf) + len(sep) + len(piece) > max_chars:
            parts.append(mk(buf, num))
            buf, num = piece, num + 1
        else:
            buf += sep + piece
    if buf.strip():
        parts.append(mk(buf, num))
    return parts


# ---------------------------------------------------------------- 各格式解析

def extract_docx(path):
    """Word：按正文顺序遍历段落与表格；Heading/标题/Title 样式视为章节标题。

    每个正文段落（w:p）都是一个真实段落边界（第三项 True）。
    """
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    items = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = para.style.name if para.style else ""
            is_heading = (style.startswith("Heading")
                          or style.startswith("标题")
                          or style == "Title")
            items.append((is_heading, text, True))
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            rows = [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
            items.append((False, "\n".join(rows), True))
    return items


PDF_EDGE = 0.10        # 页顶/页底 10% 视为页眉、页脚、页码候选区
# 页码行："12" "- 42 -" "第 42 页" "42 / 300"
PAGE_LINE = re.compile(r"^[\s\-–—·•|~]*(?:第\s*)?(\d{1,4})(?:\s*页|/\s*\d{1,4})?[\s\-–—·•|~]*$")
ROMAN_LINE = re.compile(r"^[ivxlcdm]{1,7}$", re.I)   # 罗马数字页码（前言页）


def _pick_page_offset(candidates):
    """candidates: {offset: {页序...}}，offset = 页码值 - 页序。≥3 页一致则返回该偏移。

    封面/目录会让印刷页码与 PDF 页序相差一个常数，所以不能只用 ±1 判断。
    """
    if not candidates:
        return None
    off, pages = max(candidates.items(), key=lambda kv: len(kv[1]))
    return off if len(pages) >= 3 else None


def _pdf_items_fitz(path, heading_re):
    """PyMuPDF：按行级坐标抽取文本，剔除页眉页脚与页码，推断段落起点。

    剔除（保守，只作用于页顶/页底 10% 区域）：
    - 页码行："页码值 - 页序" 的偏移在 ≥3 页上一致 → 整组删；不足 3 页时退回 ±1 判断
    - 罗马数字页码在 ≥3 页出现 → 删
    - 同一文本在同一相对 y（2% 分箱）出现于 ≥3 页 → 删（页眉/页脚）
    段落起点（第三项）：块首行，或 x 比本页最左正文缩进 >12pt 的行；
    是否真算边界还由 assemble_sections 用"上一行是否以句末标点结束"把关。
    """
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    doc = fitz.open(str(path))
    pages = []
    for page in doc:
        h = page.rect.height
        lines = []
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            first = True
            for ln in block.get("lines", []):
                text = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                if not text:
                    continue
                x0, y0 = ln["bbox"][0], ln["bbox"][1]
                yr = y0 / h if h else 0.0
                lines.append({"text": text, "x": x0, "y": round(yr, 3),
                              "edge": yr < PDF_EDGE or yr > 1 - PDF_EDGE,
                              "first": first})
                first = False
        pages.append(lines)
    doc.close()

    repeat = defaultdict(set)
    offsets = defaultdict(set)
    roman_pages = set()
    for pno, lines in enumerate(pages):
        for ln in lines:
            if not ln["edge"]:
                continue
            repeat[(ln["text"], round(ln["y"] / 0.02))].add(pno)
            m = PAGE_LINE.match(ln["text"])
            if m:
                offsets[int(m.group(1)) - (pno + 1)].add(pno)
            elif ROMAN_LINE.fullmatch(ln["text"]):
                roman_pages.add(pno)
    repeat_keys = {k for k, ps in repeat.items() if len(ps) >= 3}
    page_offset = _pick_page_offset(offsets)
    drop_roman = len(roman_pages) >= 3

    items = []
    for pno, lines in enumerate(pages):
        body_x = [ln["x"] for ln in lines if not ln["edge"]]
        base_x = min(body_x) if body_x else 0
        for ln in lines:
            text = ln["text"]
            if (text, round(ln["y"] / 0.02)) in repeat_keys:
                continue
            if ln["edge"]:
                m = PAGE_LINE.match(text)
                if m:
                    v = int(m.group(1))
                    if (page_offset is not None and v - (pno + 1) == page_offset) \
                            or abs(v - (pno + 1)) <= 1:
                        continue
                if drop_roman and ROMAN_LINE.fullmatch(text):
                    continue
            para_start = ln["first"] or (ln["x"] - base_x > 12)
            items.append((is_heading_line(text, heading_re), text, para_start))
    return items


def _pdf_items_pypdf(path, heading_re):
    """pypdf 兜底：无坐标信息，只按"纯数字行偏移"剔页码，按行首缩进推断段落。"""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        pages.append([l for l in (page.extract_text() or "").splitlines() if l.strip()])
    offsets = defaultdict(set)
    for pno, lines in enumerate(pages):
        for l in lines:
            s = l.strip()
            if re.fullmatch(r"\d{1,4}", s):
                offsets[int(s) - (pno + 1)].add(pno)
    page_offset = _pick_page_offset(offsets)
    items = []
    for pno, lines in enumerate(pages):
        for l in lines:
            s = l.strip()
            if re.fullmatch(r"\d{1,4}", s):
                v = int(s)
                if (page_offset is not None and v - (pno + 1) == page_offset) \
                        or abs(v - (pno + 1)) <= 1:
                    continue
            items.append((is_heading_line(s, heading_re), s,
                          l.startswith(("　", "    ", "\t"))))
    return items


def extract_pdf(path, heading_re):
    try:
        return _pdf_items_fitz(path, heading_re)
    except ImportError:
        return _pdf_items_pypdf(path, heading_re)


def extract_txt(path, heading_re):
    """空行是显式段落边界；行首全角/4 空格/Tab 缩进也标记为段落起点。"""
    items = []
    for line in read_text_auto(path).splitlines():
        if not line.strip():
            items.append((False, "", False))   # 空行 → 段落边界
            continue
        s = line.strip()
        items.append((is_heading_line(s, heading_re), s,
                      line.startswith(("　", "    ", "\t")) or bool(_LIST_MARKER.match(s))))
    return items


_MD_BULLET = re.compile(r"^(?:[-*+]\s+|>\s?)")       # 列表/引用标记，朗读没有意义
_MD_LIST_START = re.compile(r"^(?:[-*+]\s|\d{1,3}[.)]\s|>\s?)")


def extract_md(path, heading_re):
    """按 # 标题切分；空行是段落边界；列表项各成一段；清洗粗体/行内代码/链接语法。"""
    items = []
    for line in read_text_auto(path).splitlines():
        s = line.strip()
        if not s:
            items.append((False, "", False))
            continue
        m = MD_HEADING.match(s)
        if m:
            items.append((True, m.group(2).strip(), False))
            continue
        is_list = bool(_MD_LIST_START.match(s))
        s = _MD_BULLET.sub("", s)                     # 去掉 "- " "* " "> "，有序列表保留编号
        s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)   # 图片：只留 alt
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)    # 链接：只留文字
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"__(.+?)__", r"\1", s)
        s = re.sub(r"`([^`]+)`", r"\1", s)
        s = re.sub(r"^\|(.+)\|$", lambda mm: mm.group(1).strip(), s)   # 表格去掉外侧竖线
        s = s.strip()
        if not s or re.fullmatch(r"[\s:\-|]+", s):    # 表格分隔行 |---|---|
            continue
        items.append((False if is_list else is_heading_line(s, heading_re), s, is_list))
    return items


# ---------------------------------------------------------------- EPUB

BLOCK_TAGS = {"p", "li", "blockquote", "div", "td", "th", "figcaption"}


class _EPUBTextParser(HTMLParser):
    """抽取 XHTML 中按块级元素组织的文本；h1-h6 标记级别。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self._cur = None
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("style", "script"):
            self._skip_depth += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._cur = [tag, []]
        elif tag in BLOCK_TAGS and self._cur is None:
            self._cur = ["p", []]

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("style", "script"):
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._cur and (tag == self._cur[0] or tag in BLOCK_TAGS or tag.startswith("h")):
            text = "".join(self._cur[1]).strip()
            if text:
                self.items.append((self._cur[0], text))
            self._cur = None

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._cur is not None:
            self._cur[1].append(data)


def extract_epub(path, heading_re):
    """纯标准库解析 EPUB：container.xml -> OPF -> spine 顺序逐文件抽取文本。"""
    with zipfile.ZipFile(str(path)) as z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        if rootfile is None:
            raise ValueError("无效的 EPUB：找不到 OPF 文件")
        opf_path = rootfile.get("full-path")
        opf = ET.fromstring(z.read(opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {item.get("id"): item.get("href")
                    for item in opf.findall(".//{*}manifest/{*}item")}
        spine = [ref.get("idref") for ref in opf.findall(".//{*}spine/{*}itemref")]

        items = []
        for idref in spine:
            href = manifest.get(idref)
            if not href or not href.lower().endswith((".xhtml", ".html", ".htm")):
                continue
            full = posixpath.join(base, href) if base else href
            try:
                raw = z.read(full)
            except KeyError:
                continue
            parser = _EPUBTextParser()
            parser.feed(raw.decode("utf-8", errors="ignore"))
            for kind, text in parser.items:
                if kind.startswith("h"):
                    level = int(kind[1])
                    is_heading = level <= 2 or is_heading_line(text, heading_re)
                else:
                    is_heading = False
                # 每个 <p>/<li>/<blockquote> 都是一个真实段落
                items.append((is_heading, text, True))
    return items


# ---------------------------------------------------------------- 图片 OCR

def extract_image(path, heading_re):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit(
            "图片 OCR 需要先安装 RapidOCR（体积较大，约数百 MB）：\n"
            "    pip install rapidocr-onnxruntime"
        )
    ocr = RapidOCR()
    result, _ = ocr(str(path))
    items, prev_bottom, prev_h = [], None, None
    for item in (result or []):
        line = item[1].strip()
        if not line:
            continue
        x0, y0, x1, y1 = item[0]
        h = max(y1 - y0, 1)
        # 与上一行的垂直间距明显大于行高（>1.5 倍）→ 新段落；是否成立仍由句末标点把关
        para_start = prev_bottom is not None and (y0 - prev_bottom) > 1.5 * max(h, prev_h or h)
        items.append((is_heading_line(line, heading_re), line, para_start))
        prev_bottom, prev_h = y1, h
    return items


# ---------------------------------------------------------------- 主入口

def main():
    parser = argparse.ArgumentParser(description="文档解析与章节切分（pdf/docx/txt/md/epub/图片）")
    parser.add_argument("paths", nargs="+", help="输入文件路径（可一次传多个）")
    parser.add_argument("--output", default="sections.json", help="输出 JSON 路径")
    parser.add_argument("--heading-pattern", default=None,
                        help="自定义章节标题正则（匹配行首），如 '^第[0-9]+章'")
    parser.add_argument("--min-section-chars", type=int, default=200,
                        help="短于此字符数的章节并入上一章（0 表示关闭），用于过滤目录页碎片")
    parser.add_argument("--max-chars-per-section", type=int, default=0,
                        help=">0 时按段落切分超长章节")
    parser.add_argument("--line-break-mode", choices=["merge", "paragraph", "keep"],
                        default="paragraph",
                        help="换行处理模式：merge=合并全部；paragraph=保留段落边界（默认）；"
                             "keep=逐行保留（诗歌/歌词）")
    parser.add_argument("--announce-title", action="store_true", default=True,
                        help="把章名/小节标题写入朗读文本（默认开启）")
    parser.add_argument("--no-announce-title", dest="announce_title", action="store_false",
                        help="不朗读章名，仅作文件名")
    args = parser.parse_args()

    heading_re = compile_heading(args.heading_pattern)
    all_sections, sources = [], []
    for p in args.paths:
        path = Path(p)
        if not path.exists():
            print(f"[跳过] 文件不存在: {path}", file=sys.stderr)
            continue
        suffix = path.suffix.lower()
        sources.append(str(path))
        # PDF/OCR 没有显式段落结构，边界是推断出来的 → strict（须上一行以句末标点结束）
        strict = suffix == ".pdf" or suffix in IMAGE_EXTS
        if suffix == ".pdf":
            items = extract_pdf(path, heading_re)
        elif suffix == ".docx":
            items = extract_docx(path)
        elif suffix == ".md":
            items = extract_md(path, heading_re)
        elif suffix in (".txt", ".text"):
            items = extract_txt(path, heading_re)
        elif suffix == ".epub":
            items = extract_epub(path, heading_re)
        elif suffix in IMAGE_EXTS:
            items = extract_image(path, heading_re)
        else:
            raise SystemExit(f"不支持的格式: {suffix}（支持 pdf/docx/txt/md/epub/图片）")
        all_sections.extend(assemble_sections(items, path.name, args.announce_title, strict))

    if not all_sections:
        raise SystemExit(
            "未能提取到任何文本。可能原因：扫描版 PDF（图片型，需 OCR）、"
            "文档为空，或标题正则不匹配导致全部内容被当作标题。"
        )

    if args.min_section_chars > 0:
        all_sections = merge_tiny(all_sections, args.min_section_chars, args.announce_title)
    if args.max_chars_per_section > 0:
        expanded = []
        for sec in all_sections:
            expanded.extend(split_long(sec, args.max_chars_per_section))
        all_sections = expanded

    # 统一换行规范化
    for sec in all_sections:
        sec["text"] = enh.normalize_for_tts(sec["text"], args.line_break_mode)

    out = {"sources": sources, "sections": all_sections,
           "options": {"line_break_mode": args.line_break_mode,
                       "announce_title": args.announce_title}}
    Path(args.output).write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已提取 {len(all_sections)} 个章节 → {args.output}")
    for i, sec in enumerate(all_sections[:15], 1):
        print(f"  {i:02d}. {sec['title']}（{len(sec['text'])} 字）")
    if len(all_sections) > 15:
        print(f"  ... 其余 {len(all_sections) - 15} 章见 JSON 文件")


if __name__ == "__main__":
    main()
