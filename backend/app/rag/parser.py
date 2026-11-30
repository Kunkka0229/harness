"""文档解析：bytes → 清洗后的纯文本。按扩展名分派解析器。"""

import io
import re
from dataclasses import dataclass

import docx
import pymupdf
from docx.oxml.ns import qn

SCANNED_AVG_CHARS = 20  # 平均每页少于 20 个字符，判定为扫描件（页面是图片）

_INVISIBLE = re.compile(r"[​‌‍﻿]")  # 零宽字符
_MULTI_SPACE = re.compile(r"[ \t　]+")  # 连续空白（含全角空格）
_MULTI_NEWLINE = re.compile(r"\n{3,}")  # 3 个及以上换行 → 压成一个空行（保留段落边界）
# 独占一行的页码；只认 1~3 位，避免把简历里单独一行的年份（如 2023）当页码删掉
_PAGE_NUMBER = re.compile(r"^\s*[-—]?\s*\d{1,3}\s*[-—]?\s*$")
# 匹配 Word 样式名里的标题级别：英文版 "Heading 1"、中文版 "标题 1"，捕获组是级别数字
_HEADING_STYLE = re.compile(r"(?:heading|标题)\s*(\d)", re.IGNORECASE)

class UnsupportedDocumentError(Exception):
    """无法解析的文档（类型不支持、扫描件暂不支持等），不需要重试。"""
    
@dataclass
class ParsedDocument:
    """解析结果：文本 + 页数 + 是否疑似扫描件，供 extract_text 决定后续走向。"""
    
    text: str
    pages: int
    is_scanned: bool = False
    
def normalize(text: str) -> str:
    """去零宽字符、删独立页码行、合并空白、压缩多余空行。保留段落边界（空行）。"""
    
    text = _INVISIBLE.sub("", text)
    lines = [ln.strip() for ln in text.splitlines()]
    # 空行要保留（段落边界），只删“非空且整行是页码”的行
    lines = [ln for ln in lines if not (ln and _PAGE_NUMBER.match(ln))]
    text = _MULTI_SPACE.sub(" ", "\n".join(lines))
    return _MULTI_NEWLINE.sub("\n\n", text).strip()

def _parse_pdf(data: bytes) -> ParsedDocument:
    """用 PyMuPDF 逐页抽取文字，并按平均每页字符数判断是否为扫描件。"""

    # stream= 直接从内存字节打开，不用落盘；with 保证文档句柄及时释放
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pages = [page.get_text("text") for page in doc]
    # 页与页之间用空行隔开，后面切片时能当作段落边界
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    avg_chars = len(text) / max(len(pages), 1)  # max(..., 1) 防止 0 页 PDF 除零
    return ParsedDocument(text=text, pages=len(pages), is_scanned=avg_chars < SCANNED_AVG_CHARS)

def _heading_level(paragraph) -> int:
    """识别 Word 标题级别：优先看样式名（Heading 1 / 标题 1），其次看大纲级别。"""
    
    style_name = paragraph.style.name if paragraph.style is not None else ""

    if m := _HEADING_STYLE.search(style_name or ""):
        return min(int(m.group(1)), 3)  # 最多到三级：切片器只认 # / ## / ###
    # 样式名不规范时，退而看段落属性里的大纲级别（直接读底层 XML：<w:pPr><w:outlineLvl w:val="0"/>）
    ppr = paragraph._p.pPr
    outline = ppr.find(qn("w:outlineLvl")) if ppr is not None else None
    if outline is not None:
        # Word 的大纲级别从 0 开始，所以 +1 对齐到 Markdown 的 # 数量
        return min(int(outline.get(qn("w:val"))) + 1, 3)
    return 0  # 0 表示普通正文

def _parse_docx(data: bytes) -> ParsedDocument:
    """解析 .docx：段落（标题转成 Markdown #）+ 表格内容；Word 没有“页”的概念，页数记为 1。"""
    
    document = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    for p in document.paragraphs:
        text = p.text.strip()
        if not text:
            lines.append("")  # 空段落保留成空行，维持段落边界
            continue
        level = _heading_level(p)
        # 标题转成 Markdown 标记，切片时可以按标题切分
        lines.append(f"{'#' * level} {text}" if level else text)
    for table in document.tables:  # 简历里经常用表格排版
        for row in table.rows:
            # 一行表格拼成 “单元格 | 单元格”，保留同一行内容的关联
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return ParsedDocument(text="\n".join(lines), pages=1)

def _parse_text(data: bytes) -> ParsedDocument:
    """解析纯文本 / Markdown：依次尝试常见编码解码。"""
    # gb18030 是 GBK 的超集，能兼容 GBK / GB2312 编码的文件
    for encoding in ("utf-8", "gb18030"):  # Windows 记事本保存的中文文件常常是 GBK
        try:
            return ParsedDocument(text=data.decode(encoding), pages=1)
        except UnicodeDecodeError:
            continue
    # 兜底：丢弃无法解码的字节，宁可少几个字也不让整个文件解析失败
    return ParsedDocument(text=data.decode("utf-8", errors="ignore"), pages=1)

# 扩展名 → 解析函数的分派表；新增格式只要在这里加一项（类似前端的策略对象映射）
_PARSERS = {
    ".pdf": _parse_pdf, 
    ".docx": _parse_docx, 
    ".txt": _parse_text, 
    ".md": _parse_text
}

def parse_document(data: bytes, ext: str) -> ParsedDocument:
    """按扩展名选择解析器并统一清洗文本；返回完整结果（含是否扫描件），由调用方决定怎么处理。"""
    
    parser = _PARSERS.get(ext.lower())  # 统一转小写，兼容 .PDF 这类大写扩展名
    if parser is None:
        raise UnsupportedDocumentError(f"不支持解析 {ext} 文件")
    
    doc = parser(data)
    doc.text = normalize(doc.text)
    return doc

def extract_text(data: bytes, ext: str) -> str:
    """对外入口：解析出文本；扫描件自动走 OCR。"""
    
    doc = parse_document(data, ext)
    if doc.is_scanned:
        from app.rag.ocr import ocr_pdf  # 延迟导入：Web 进程永远不会走到这里

        # OCR 结果同样要走一遍清洗，和普通解析的文本保持一致
        return normalize(ocr_pdf(data))
    return doc.text

