#!/usr/bin/env python3
"""文档解析与章节切分。

支持格式:
- PDF (.pdf)          -- PyMuPDF 优先，pypdf 兜底，启发式标题识别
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
from html.parser import HTMLParser
from pathlib import Path

# Windows 控制台/管道输出统一为 UTF-8，避免中文乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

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


def read_text_auto(path: Path) -> str:
    """自动识别编码读取文本：utf-8-sig / utf-8 / utf-16 / gbk 依次尝试。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gbk"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="ignore")


def compile_heading(pattern):
    return re.compile(pattern) if pattern else re.compile(DEFAULT_HEADING_PATTERN)


# ---------------------------------------------------------------- 章节组装

def assemble_sections(items, source):
    """items: [(is_heading, text), ...] -> 章节列表。连续标题只保留最后一个。"""
    sections = []
    current = {"title": "前言", "text": "", "source": source}
    for is_heading, text in items:
        text = (text or "").strip()
        if not text:
            continue
        if is_heading:
            if current["text"].strip():
                sections.append(current)
            # 截断到 100 字符并非冗余：DOCX 标题来自样式判断、无长度上限，
            # 其余格式在判定 heading 时已限 80 字符以内
            current = {"title": text[:100], "text": "", "source": source}
        else:
            current["text"] += text + "\n"
    if current["text"].strip():
        sections.append(current)
    return sections


# 句读标点：用于区分"真实正文碎片"与"目录页纯标题碎片"
_SENT_PUNCT = re.compile(r"[。！？；，、,.!?;:：…]")


def merge_tiny(sections, min_chars):
    """过短章节（通常是目录页误判的碎片）并入上一章。

    碎片标题分三种情况：
    - 目录引导线样式（如"第二章 方法....... 15"）：标题不可信，丢弃只拼正文
    - 纯标题碎片（无引导线，正文 <20 字且无句读标点）：排版粗糙的 PDF 目录页
      常见（如"第二章 方法研究"单独成行后跟零散文字），同样丢弃标题
    - 其余标题保留——诗集/语录集等真实短篇的标题属于正文内容，需要朗读
      （诗句几乎必有句读标点，不会被误判为碎片）
    """
    out = []
    for sec in sections:
        if out and sec["title"] != "前言" and len(sec["text"].strip()) < min_chars:
            text = sec["text"]
            is_fragment = (bool(TOC_LINE.search(sec["title"]))
                           or (len(text.strip()) < 20 and not _SENT_PUNCT.search(text)))
            if is_fragment:
                out[-1]["text"] += "\n" + text
            else:
                out[-1]["text"] += "\n" + sec["title"] + "\n" + text
        else:
            out.append(sec)
    return out


def split_long(sec, max_chars):
    """按段落行切分超长章节。"""
    if len(sec["text"]) <= max_chars:
        return [sec]
    parts, buf, num = [], "", 1
    for para in sec["text"].split("\n"):
        if buf and len(buf) + len(para) + 1 > max_chars:
            parts.append({"title": f"{sec['title']}（第{num}部分）", "text": buf.strip(),
                          "source": sec.get("source", "")})
            buf, num = para, num + 1
        else:
            buf += ("\n" if buf else "") + para
    if buf.strip():
        parts.append({"title": f"{sec['title']}（第{num}部分）", "text": buf.strip(),
                      "source": sec.get("source", "")})
    return parts


# ---------------------------------------------------------------- 各格式解析

def extract_docx(path):
    """Word：按正文顺序遍历段落与表格；Heading/标题/Title 样式视为章节标题。"""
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
            items.append((is_heading, text))
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            rows = [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
            items.append((False, "\n".join(rows)))
    return items


def _pdf_lines_fitz(path):
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:
        import fitz
    doc = fitz.open(str(path))
    lines = []
    for page in doc:
        for line in (page.get_text("text") or "").splitlines():
            line = line.strip()
            if line:
                lines.append(line)
    doc.close()
    return lines


def _pdf_lines_pypdf(path):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    lines = []
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            line = line.strip()
            if line:
                lines.append(line)
    return lines


def extract_pdf(path, heading_re):
    try:
        lines = _pdf_lines_fitz(path)
    except ImportError:
        lines = _pdf_lines_pypdf(path)
    items = []
    for line in lines:
        is_heading = (bool(heading_re.match(line))
                      and len(line) < 80
                      and not TOC_LINE.search(line))
        items.append((is_heading, line))
    return items


def extract_txt(path, heading_re):
    items = []
    for line in read_text_auto(path).splitlines():
        line = line.strip()
        if not line:
            continue
        is_heading = bool(heading_re.match(line)) and len(line) < 80
        items.append((is_heading, line))
    return items


def extract_md(path, heading_re):
    items = []
    for line in read_text_auto(path).splitlines():
        s = line.strip()
        if not s:
            continue
        m = MD_HEADING.match(s)
        if m:  # Markdown 标题优先，去掉 # 号
            items.append((True, m.group(2).strip()))
            continue
        items.append((bool(heading_re.match(s)) and len(s) < 80, s))
    return items


# ---------------------------------------------------------------- EPUB

BLOCK_TAGS = {"p", "li", "blockquote", "div", "td", "th", "figcaption"}


class _EPUBTextParser(HTMLParser):
    """抽取 XHTML 中按块级元素组织的文本；h1-h6 标记级别。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []   # [(kind, text)]，kind 为 "h1".."h6" 或 "p"
        self._cur = None  # [kind, [chars]]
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
                    is_heading = level <= 2 or bool(heading_re.match(text)) and len(text) < 80
                else:
                    is_heading = False
                items.append((is_heading, text))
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
    items = []
    for item in (result or []):
        line = item[1].strip()
        if not line:
            continue
        is_heading = bool(heading_re.match(line)) and len(line) < 80
        items.append((is_heading, line))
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
        all_sections.extend(assemble_sections(items, path.name))

    if not all_sections:
        raise SystemExit(
            "未能提取到任何文本。可能原因：扫描版 PDF（图片型，需 OCR）、"
            "文档为空，或标题正则不匹配导致全部内容被当作标题。"
        )

    if args.min_section_chars > 0:
        all_sections = merge_tiny(all_sections, args.min_section_chars)
    if args.max_chars_per_section > 0:
        expanded = []
        for sec in all_sections:
            expanded.extend(split_long(sec, args.max_chars_per_section))
        all_sections = expanded

    out = {"sources": sources, "sections": all_sections}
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
