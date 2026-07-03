"""KB 文档存储层 — docs/ 目录是唯一事实源。

只负责源文件的进出与格式转换（PDF/DOCX → MD），不知道索引的存在。
索引层永远可以由本层的内容完整重建。
"""
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)

# 支持的导入格式。旧版二进制 Office（.doc/.xls/.ppt）不在此列——对应解析库打不开，
# 列进来只会诱导用户上传后必然失败（见 add_document 的 legacy_office 特判，给"另存为"提示）。
#: 图片格式：OCR 识别图中文字入库（身份证/证书/截图等含文字的图片）。引擎平台分流、lazy-install。
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
DOC_EXTS = (".md", ".pdf", ".docx", ".txt", ".csv", ".xlsx", ".pptx") + IMAGE_EXTS
SUPPORTED_LABEL = (
    "Markdown（.md）、PDF（.pdf）、Word（.docx）、文本（.txt）、"
    "表格（.csv/.xlsx）、幻灯片（.pptx）、图片（.jpg/.png 等，OCR 识别文字）"
)

#: 每页少于该字符数的 PDF 视为疑似扫描件/图片型（无文本层，需 OCR）。
_SCANNED_PDF_CHARS_PER_PAGE = 10

#: 导入上限防护（W13）：源文件 / 解析后文本超限直接拒绝并给中文提示，
#: 避免超大文件把解析、embedding、索引拖垮（OOM / 长时间卡死）。
MAX_SOURCE_BYTES = 50 * 1024 * 1024        # 单源文件 50MB
MAX_EXTRACTED_CHARS = 1_500_000            # 解析后约 150 万字符（≈数千 chunk）


def _classify_extract_error(exc: Exception, name: str) -> tuple:
    """把解析底层异常映射为 (reason, 中文友好消息)，杜绝英文堆栈冒泡到用户。"""
    s = str(exc).lower()
    if "password" in s or "encrypt" in s:
        return "encrypted", f"「{name}」已加密，请去除密码后重试。"
    if any(k in s for k in ("zip", "damaged", "cannot open", "format error", "broken")):
        return "corrupt", f"「{name}」可能已损坏或不是有效的文档文件，无法解析。"
    return "parse_failed", f"「{name}」解析失败：{exc}"


def _pdf_page_count(path: str) -> int:
    try:
        import pymupdf
        with pymupdf.open(path) as doc:
            return doc.page_count
    except Exception:
        return 0


def _table_rows_to_markdown(rows: List[List]) -> str:
    """把 find_tables 的 extract() 行列转为 Markdown 表格。

    关键处理：extract() 用 None 标记被合并单元格覆盖的"延续格"。按
    跨行合并的真实语义做**纵向前向填充**（继承同列上一行的值）；首行
    （表头跨列合并）退而继承左侧。真正的空字符串单元格保持为空，
    不做填充——避免无中生有。
    """
    filled: List[List[str]] = []
    for ri, row in enumerate(rows):
        out: List[str] = []
        for ci, cell in enumerate(row):
            if cell is None:
                if ri > 0 and ci < len(filled[ri - 1]):
                    # 跨行合并：继承上方的真实值——包括空值。父格为空时
                    # 不得向左借值（否则无中生有，见单测 P6 案例）。
                    value = filled[ri - 1][ci]
                elif ci > 0:
                    value = out[ci - 1]
                else:
                    value = ""
            else:
                value = str(cell)
            out.append(value.replace("\n", " ").replace("|", "／").strip())
        filled.append(out)
    if not filled:
        return ""

    # 伪表头清理：首行是跨列合并的大标题（去重后唯一值很少）时，
    # 上提为表格前的标题文本，让真正的列名行充当表头——双表头行
    # 会让严谨模型怀疑表格结构而拒答。
    title = ""
    if len(filled) > 2:
        uniq = {v for v in filled[0] if v}
        if len(uniq) <= 2:
            title = " / ".join(sorted(uniq))
            filled = filled[1:]

    ncol = max(len(r) for r in filled)
    pad = lambda r: r + [""] * (ncol - len(r))  # noqa: E731
    lines = ["| " + " | ".join(pad(filled[0])) + " |", "|" + "---|" * ncol]
    lines += ["| " + " | ".join(pad(r)) + " |" for r in filled[1:]]
    table_md = "\n".join(lines)
    return f"【{title}】\n{table_md}" if title else table_md


# 结构起始标记：第X章/条/节/款、（一）、(1)、一、、1. 等。命中即视为新段落开头。
_STRUCT_START = re.compile(
    r"^\s*("
    r"第[一二三四五六七八九十百千零〇\d]+[章节条款]"
    r"|[（(][一二三四五六七八九十\d]+[)）]"
    r"|[一二三四五六七八九十]+[、．.]\s*\S"
    r"|\d+[、.．)）]\s*\S"
    r")"
)


def _reflow_blocks(blocks: List[str]) -> List[str]:
    """把 PDF 硬换行打散的碎片行合并回完整段落。

    根因：部分 PDF 的 get_text('blocks') 把每个视觉换行当成独立块，导致
    "第一条……制定本办法"被拆成多段 ~20 字碎片（实测某制度库 9.6K 字 393
    个空行、0 标题）。下游 chunk 只能凑字数硬切，块边界与"条/章"完全错位，
    展示原文像被随机截取。

    规则（中文无空格，连续行直接拼接）：碰到结构标记（第X条/章、（一）、编号）
    才另起一段，否则视为上一段的续行拼接。这样每个"条/章"成为完整一段，
    下游按段落分块即落在自然语义边界上。表格块由调用方隔离，不进本函数。
    """
    raw: List[str] = []
    for block in blocks:
        for line in block.split("\n"):
            line = line.strip()
            if line:
                raw.append(line)

    paras: List[str] = []
    current = ""
    for line in raw:
        if not current:
            current = line
        elif _STRUCT_START.match(line):
            paras.append(current)
            current = line
        else:
            current += line  # 续行：中文直接拼接，不加空格
    if current:
        paras.append(current)
    return paras


def _nz_ocr(s) -> str:
    # 去空白 + 标点/符号，只留中英文与数字——消除 OCR 与文本层的全半角/引号/括号差异，
    # 否则正文会因标点不同被判成"新增"而重复入库。
    return re.sub(r"[^一-鿿a-zA-Z0-9]", "", str(s))


def _ocr_novel_part(sent: str, existing_nz: str) -> str:
    """OCR 句子里文本层没有的新增部分（图片标题等）。整句已在文本层→''；
    句子=新前缀+文本层已有后缀（如"第一条 为进一步…"，正文在文本层、标题不在）→
    只返回新前缀"第一条"，避免重复正文。"""
    s = sent.strip()
    nzs = _nz_ocr(s)
    if len(nzs) < 2 or nzs in existing_nz:
        return ""
    # 前缀从短到长：找第一个"后缀已在文本层"的切点 = 最长已知后缀，剩最短新前缀（=标题）。
    for cut in range(1, len(s)):
        tail = _nz_ocr(s[cut:])
        if len(tail) >= 4 and tail in existing_nz:
            prefix = s[:cut].strip()
            return prefix if len(_nz_ocr(prefix)) >= 2 else ""
    return s  # 整句都是新的（扫描页）


def _ocr_novel_lines(page, items) -> List[str]:
    """页面有图片时 OCR，返回文本层没有的新增句子（图片标题/扫描内容，已去重）。
    OCR 引擎不可用 → []（降级，不影响文本层）。"""
    from tui_gateway.kb import ocr as kb_ocr

    if not kb_ocr.available():
        return []
    import os
    import tempfile

    pix = page.get_pixmap(dpi=200)
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        pix.save(tmp)
        lines = kb_ocr.ocr_image(tmp)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not lines:
        return []
    existing = _nz_ocr("".join(str(x[2]) for x in items if x[1] == "text"))
    out: List[str] = []
    seen: set = set()
    for sent in re.split(r"[。；！？\n]", " ".join(lines)):
        part = _ocr_novel_part(sent, existing)
        key = _nz_ocr(part)
        if part and key not in seen:
            seen.add(key)
            out.append(part)
    return out


_CJK_INNER_SPACE = re.compile(r"(?<=[一-鿿])[ \t　\xa0]+(?=[一-鿿])")


def _collapse_cjk_spaces(text: str) -> str:
    """折叠两个中文字之间的空白——PDF 抽取常把表格单元格里的中文拆开
    （"认定职 级"、"第一 档"），导致"职级""第一档"等关键词 token 断裂、
    含答案的表格块词法命中不到查询词、召回排到注入窗口外（实测薪档表
    rank 7→3）。只折叠 CJK|空白|CJK，不碰中英/数字边界（" | "分隔、
    "P7 职级"等保持原样），与分词器的 CJK-Latin 切分互不干扰。"""
    return _CJK_INNER_SPACE.sub("", text)


def extract_pdf(path: str) -> str:
    """PDF → Markdown：表格区域结构化提取，其余按文本块原序输出。

    纯 get_text() 会把表格拍平成一格一行、丢失行列对应（合并单元格
    尤其灾难——值只出现一次，模型无从对位）。这里先用 find_tables
    识别表格区域并转 Markdown 网格，再取表格区域之外的文本块，
    按页面纵向位置交错拼接，保持阅读顺序。
    """
    import pymupdf

    doc = pymupdf.open(path)
    try:
        # 第一遍：每页收集 (y0, kind, payload)，表格保留原始行列。
        pages: List[List] = []
        for page in doc:
            items: List = []
            table_rects = []
            try:
                tabs = page.find_tables()
            except Exception:
                tabs = None
            if tabs:
                for t in tabs.tables:
                    rows = t.extract()
                    if rows:
                        rect = pymupdf.Rect(t.bbox)
                        table_rects.append(rect)
                        items.append([rect.y0, "table", rows])
            for block in page.get_text("blocks"):
                rect = pymupdf.Rect(block[:4])
                if any(rect.intersects(tr) for tr in table_rects):
                    continue
                text = (block[4] or "").strip()
                if text:
                    items.append([rect.y0, "text", text])
            items.sort(key=lambda x: x[0])
            # 过滤孤立页码（短纯数字文本块）：本身是噪声，且会卡在
            # 跨页表格两段之间使合并失效。
            items = [
                x for x in items
                if not (x[1] == "text" and x[2].strip().isdigit() and len(x[2].strip()) <= 4)
            ]
            # OCR 补图片内容：页面有图片时，把文本层抓不到的图片标题/扫描内容追加到页末。
            try:
                if page.get_images():
                    for s in _ocr_novel_lines(page, items):
                        items.append([1e9, "text", s])
            except Exception as ocr_exc:
                logger.warning("页面 OCR 跳过: %s", ocr_exc)
            pages.append(items)

        # 第二遍：跨页表格合并——上一页末尾的表格与下一页开头的表格
        # 列数相同、且续表首行像数据行（含数字）时视为同一张被分页
        # 截断的表，拼接行（实测案例：绩效系数表跨页断裂，续段把数据行
        # 当表头，严谨模型据此拒答）。中间夹着的纯页码文本块跳过。
        flat: List = []
        for items in pages:
            if flat and items:
                first = items[0]
                # 上一页以表格收尾、本页以表格开头、列数一致、续段首行像
                # 数据行（含数字）→ 视为同一张被分页截断的表，拼接行。
                if first[1] == "table" and flat[-1][1] == "table":
                    prev_rows, next_rows = flat[-1][2], first[2]
                    same_cols = prev_rows and next_rows and len(prev_rows[0]) == len(next_rows[0])
                    looks_data = next_rows and any(
                        any(ch.isdigit() for ch in str(c or "")) for c in next_rows[0]
                    )
                    if same_cols and looks_data:
                        flat[-1][2] = prev_rows + next_rows
                        flat.extend(items[1:])
                        continue
            flat.extend(items)

        # 连续文本块先攒起来一起重排（碎片行合并回完整段落），表格作为
        # 原子块隔开文本流——表格不进 reflow，避免被当续行拼坏。
        parts: List[str] = []
        text_buf: List[str] = []

        def _flush_text():
            if text_buf:
                parts.extend(_reflow_blocks(text_buf))
                text_buf.clear()

        for _, kind, payload in flat:
            if kind == "table":
                _flush_text()
                md = _table_rows_to_markdown(payload)
                if md:
                    parts.append(md)
            else:
                text_buf.append(payload)
        _flush_text()
        return _collapse_cjk_spaces("\n\n".join(parts))
    finally:
        doc.close()


def extract_docx(path: str) -> str:
    try:
        from docx import Document
    except ImportError:
        raise ImportError(
            "python-docx is required for DOCX support. Install: pip install python-docx"
        )
    doc = Document(path)
    parts: List[str] = []
    for p in doc.paragraphs:
        if p.text.strip():
            parts.append(p.text.strip())
    # 简历/报名表常是表格布局——内容全在 table cells 里，只读 paragraphs 会空或不全。
    for tbl in doc.tables:
        rows_md = []
        seen_tc: set = set()  # 合并单元格在多个 row.cells 位置重复返回，按底层 _tc 去重避免重复多遍
        for row in tbl.rows:
            cells = []
            for c in row.cells:
                key = id(c._tc)
                if key in seen_tc:
                    cells.append("")  # 合并单元格的延续位置留空（内容已在首次出现处）
                else:
                    seen_tc.add(key)
                    cells.append(c.text.strip().replace("\n", " "))
            if any(cells):
                rows_md.append("| " + " | ".join(cells) + " |")
        if rows_md:
            parts.append("\n".join(rows_md))
    # 文本框（排版型 docx——简历常把整页内容放文本框，python-docx 不暴露，遍历 XML 取文字）。
    from docx.oxml.ns import qn

    seen_txbx: set = set()
    for txbx in doc.element.body.iter(qn("w:txbxContent")):
        txt = "".join(t.text or "" for t in txbx.iter(qn("w:t"))).strip()
        if txt and txt not in seen_txbx:  # mc:AlternateContent 会让同一框出现两次，去重
            seen_txbx.add(txt)
            parts.append(txt)
    return "\n\n".join(parts)


def _read_text_any_encoding(path: str) -> str:
    """读纯文本，UTF-8 失败时退回 GBK（中文 Windows 常见）再退 latin-1。"""
    raw = Path(path).read_bytes()
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def extract_txt(path: str) -> str:
    return _read_text_any_encoding(path)


def _rows_to_md_table(rows: List[List[str]]) -> str:
    """二维行列 → Markdown 表格（首行表头）。空表返回空串。"""
    rows = [[("" if c is None else str(c)).replace("\n", " ").replace("|", "／").strip()
             for c in r] for r in rows if any(c is not None and str(c).strip() for c in r)]
    if not rows:
        return ""
    ncol = max(len(r) for r in rows)
    pad = lambda r: r + [""] * (ncol - len(r))  # noqa: E731
    out = ["| " + " | ".join(pad(rows[0])) + " |", "|" + "---|" * ncol]
    out += ["| " + " | ".join(pad(r)) + " |" for r in rows[1:]]
    return "\n".join(out)


def extract_csv(path: str) -> str:
    import csv
    import io

    text = _read_text_any_encoding(path)
    rows = list(csv.reader(io.StringIO(text)))
    return _rows_to_md_table(rows)


def extract_xlsx(path: str) -> str:
    try:
        import openpyxl
    except ImportError:
        raise ImportError("openpyxl is required for XLSX support.")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    parts = []
    try:
        for ws in wb.worksheets:
            rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
            table = _rows_to_md_table(rows)
            if table:
                # 多 sheet 时标出工作表名，避免数据串台。
                parts.append(f"## {ws.title}\n\n{table}" if len(wb.worksheets) > 1 else table)
    finally:
        wb.close()
    return "\n\n".join(parts)


def extract_pptx(path: str) -> str:
    try:
        from pptx import Presentation
    except ImportError:
        raise ImportError("python-pptx is required for PPTX support.")
    prs = Presentation(path)
    parts = []
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    line = "".join(run.text for run in para.runs).strip()
                    if line:
                        texts.append(line)
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                t = _rows_to_md_table(rows)
                if t:
                    texts.append(t)
        if texts:
            parts.append(f"## 幻灯片 {i}\n\n" + "\n\n".join(texts))
    return "\n\n".join(parts)


class OcrUnavailableError(RuntimeError):
    """OCR 引擎不可用（依赖未装/lazy-install 失败/网络）——图片无法识别。add_document 据此给友好提示。"""


def extract_image(path: str) -> str:
    """OCR 图片中的文字入库（身份证/证书/截图等）。引擎不可用时 raise OcrUnavailableError；
    图中无文字则返回空串（由 add_document 提示"未识别到文字"）。"""
    from tui_gateway.kb import ocr as kb_ocr

    if not kb_ocr.available():
        raise OcrUnavailableError("ocr_unavailable")
    lines = kb_ocr.ocr_image(path)
    text = "\n".join(s for s in (str(x).strip() for x in lines) if s)
    return _collapse_cjk_spaces(text)


def _extract_by_ext(path: str, ext: str) -> str:
    """按扩展名分发到对应解析器。.md 不在此列（直接读取/拷贝）。"""
    if ext == ".pdf":
        return extract_pdf(path)
    if ext == ".docx":
        return extract_docx(path)
    if ext == ".txt":
        return extract_txt(path)
    if ext == ".csv":
        return extract_csv(path)
    if ext == ".xlsx":
        return extract_xlsx(path)
    if ext == ".pptx":
        return extract_pptx(path)
    if ext in IMAGE_EXTS:
        return extract_image(path)
    return ""


class DocumentStore:
    """单个知识库的文档目录管理。"""

    def __init__(self, docs_dir: Path):
        self.docs_dir = docs_dir

    def list_documents(self) -> List[Dict[str, Any]]:
        docs = []
        if not self.docs_dir.exists():
            return docs
        for f in sorted(self.docs_dir.rglob("*")):
            if f.is_file() and f.suffix.lower() in DOC_EXTS:
                rel = f.relative_to(self.docs_dir)
                docs.append({
                    "name": str(rel),
                    "path": str(f),
                    "size": f.stat().st_size,
                    "type": f.suffix.lower().lstrip("."),
                    "modified": f.stat().st_mtime,
                })
        return docs

    def md_files(self) -> List[Path]:
        if not self.docs_dir.exists():
            return []
        return sorted(self.docs_dir.rglob("*.md"))

    def total_md_bytes(self) -> int:
        """全部 MD 文件字节数 — engine 据此决定全文注入还是检索。

        注意口径是字节（UTF-8 中文约 3 字节/字），不是字符数；
        阈值换算见 engine.FULLTEXT_BUDGET_BYTES 的注释。
        """
        total = 0
        for f in self.md_files():
            try:
                total += f.stat().st_size
            except OSError:
                pass
        return total

    def add_document(self, source_path: str, overwrite: bool = False) -> Dict[str, Any]:
        """复制源文件进 docs/ 并生成同名 .md。返回结构化 status dict，不触索引。

        失败一律返回 {status:"error", reason, message(中文)}，reason 供前端
        归类展示：not_found / legacy_office / unsupported / exists / scanned_pdf /
        encrypted / corrupt / parse_failed / empty。
        overwrite=False 时同名文档返回 exists（不静默覆盖）；前端确认后用
        overwrite=True 重试。
        """
        import shutil

        src = Path(source_path)
        if not src.exists():
            return {"status": "error", "reason": "not_found",
                    "message": f"文件不存在：{source_path}"}
        ext = src.suffix.lower()
        # 旧版二进制 Office 格式（.doc/.xls/.ppt）：对应解析库（python-docx/openpyxl/
        # python-pptx）都打不开，给"另存为新格式"的精确提示，而非笼统的"不支持"。
        _LEGACY_OFFICE = {
            ".doc": ".docx（Word）", ".xls": ".xlsx（Excel）", ".ppt": ".pptx（PowerPoint）",
        }
        if ext in _LEGACY_OFFICE:
            return {"status": "error", "reason": "legacy_office",
                    "message": f"「{src.name}」是旧版 {ext} 格式，暂不支持；"
                               f"请用 Office/WPS 另存为 {_LEGACY_OFFICE[ext]} 后重试。"}
        if ext not in DOC_EXTS:
            return {"status": "error", "reason": "unsupported", "ext": ext,
                    "message": f"「{src.name}」暂不支持该格式（当前支持 {SUPPORTED_LABEL}）。"}
        try:
            if src.stat().st_size > MAX_SOURCE_BYTES:
                return {"status": "error", "reason": "too_large",
                        "message": f"「{src.name}」体积超过 {MAX_SOURCE_BYTES // 1024 // 1024}MB 上限，"
                                   "请拆分后再导入。"}
        except OSError:
            pass

        self.docs_dir.mkdir(parents=True, exist_ok=True)
        target_file = self.docs_dir / src.name
        md_path = self.docs_dir / (src.stem + ".md")
        if not overwrite and (target_file.exists() or md_path.exists()):
            return {"status": "error", "reason": "exists",
                    "message": f"「{src.name}」同名文档已存在，未覆盖。"}

        try:
            if ext == ".md":
                shutil.copy2(str(src), str(target_file))
                md_content = target_file.read_text(encoding="utf-8", errors="replace")
            elif ext == ".pdf":
                md_content = extract_pdf(str(src))
                pages = _pdf_page_count(str(src))
                if pages > 0 and len(md_content.strip()) < pages * _SCANNED_PDF_CHARS_PER_PAGE:
                    return {"status": "error", "reason": "scanned_pdf",
                            "message": f"「{src.name}」疑似扫描件/图片型 PDF，"
                                       "暂不能自动识别文字，请提供文本版 PDF 或转换后重试。"}
                shutil.copy2(str(src), str(target_file))
            elif ext == ".docx":
                md_content = extract_docx(str(src))
                shutil.copy2(str(src), str(target_file))
            elif ext == ".txt":
                md_content = extract_txt(str(src))
                shutil.copy2(str(src), str(target_file))
            elif ext == ".csv":
                md_content = extract_csv(str(src))
                shutil.copy2(str(src), str(target_file))
            elif ext == ".xlsx":
                md_content = extract_xlsx(str(src))
                shutil.copy2(str(src), str(target_file))
            elif ext == ".pptx":
                md_content = extract_pptx(str(src))
                shutil.copy2(str(src), str(target_file))
            else:  # 图片：OCR 识别文字
                md_content = extract_image(str(src))
                shutil.copy2(str(src), str(target_file))
        except OcrUnavailableError:
            logger.warning("kb add_document OCR 引擎不可用: %s", src.name)
            return {"status": "error", "reason": "ocr_unavailable",
                    "message": f"「{src.name}」是图片，需要文字识别（OCR）组件。"
                               "组件正在后台安装或安装失败（需联网），请稍后重试；"
                               "或先提供文本/PDF 版。"}
        except Exception as exc:
            reason, message = _classify_extract_error(exc, src.name)
            logger.warning("kb add_document parse failed: %s (%s)", src.name, exc)
            return {"status": "error", "reason": reason, "message": message}

        if not md_content or not md_content.strip():
            if ext in IMAGE_EXTS:
                return {"status": "error", "reason": "image_no_text",
                        "message": f"「{src.name}」未识别到文字（可能是纯照片/无文字内容的图片），未入库。"}
            return {"status": "error", "reason": "empty",
                    "message": f"「{src.name}」未提取到任何文本内容，文件可能为空。"}
        if len(md_content) > MAX_EXTRACTED_CHARS:
            return {"status": "error", "reason": "too_large",
                    "message": f"「{src.name}」解析出的文本超过 {MAX_EXTRACTED_CHARS // 10000} 万字符上限，"
                               "请拆分为多个文档后再导入。"}

        md_path.write_text(md_content, encoding="utf-8")
        return {
            "status": "ok",
            "message": f"已导入 {src.name}",
            "md_file": str(md_path),
            "char_count": len(md_content),
        }

    def add_text(self, title: str, text: str, overwrite: bool = False) -> Dict[str, Any]:
        """无源文件、直接把一段文字落成 .md 入库（文字笔记 / 网页译文等）。
        title 为空时用时间戳命名。返回结构同 add_document（不触索引，调用方负责）。"""
        import datetime

        if not text or not text.strip():
            return {"status": "error", "reason": "empty", "message": "内容为空，未入库。"}
        if len(text) > MAX_EXTRACTED_CHARS:
            return {"status": "error", "reason": "too_large",
                    "message": f"内容超过 {MAX_EXTRACTED_CHARS // 10000} 万字符上限，请拆分后再入库。"}

        # 文件名：清洗标题非法字符；为空则时间戳兜底。
        stem = re.sub(r'[\\/:*?"<>|\r\n\t]', "", (title or "").strip())[:80].strip()
        if not stem:
            stem = datetime.datetime.now().strftime("笔记-%Y%m%d-%H%M%S")
        md_path = self.docs_dir / (stem + ".md")
        if not overwrite and md_path.exists():
            return {"status": "error", "reason": "exists",
                    "message": f"「{stem}」同名文档已存在，未覆盖。"}

        title_clean = (title or "").strip()
        md_content = f"# {title_clean}\n\n{text.strip()}" if title_clean else text.strip()
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md_content, encoding="utf-8")
        return {
            "status": "ok",
            "message": f"已入库「{stem}」",
            "md_file": str(md_path),
            "name": md_path.name,
            "char_count": len(md_content),
        }

    def reparse_all(self, progress=None) -> Dict[str, Any]:
        """对 docs/ 里每个保留的原始文件（非 .md）用当前解析器重新提取、覆盖
        同名 .md。让已建库享受解析器升级（如 PDF 段落重排）而无需重新上传。
        纯 .md 文档（无原始件）天然跳过。返回 {reparsed, skipped, failed, details}。
        progress(stage, current, total, detail)：逐文件上报进度（#36），可空。"""
        result = {"reparsed": 0, "skipped": 0, "failed": 0, "details": []}
        if not self.docs_dir.exists():
            return result
        files = [
            f for f in sorted(self.docs_dir.rglob("*"))
            if f.is_file() and f.suffix.lower() != ".md" and f.suffix.lower() in DOC_EXTS
        ]
        total = len(files)
        for idx, f in enumerate(files, 1):
            ext = f.suffix.lower()
            if progress:
                try:
                    progress("parsing", idx, total, f.name)
                except Exception:
                    pass
            try:
                content = _extract_by_ext(str(f), ext)
                if content and content.strip():
                    f.with_suffix(".md").write_text(content, encoding="utf-8")
                    result["reparsed"] += 1
                else:
                    result["skipped"] += 1
                    result["details"].append(f"「{f.name}」未提取到内容，跳过")
            except Exception as exc:  # noqa: BLE001 — 单文件失败不中断整批
                result["failed"] += 1
                _, message = _classify_extract_error(exc, f.name)
                result["details"].append(message)
                logger.warning("kb reparse failed: %s (%s)", f.name, exc)
        return result

    def read_md(self, filename: str) -> "str | None":
        """读某文档解析出的 Markdown 文本（供"查看解析结果"预览）。filename 可为
        源文件名或 .md，统一映射到同名 .md。路径穿越防护，找不到返回 None。"""
        rel = Path(filename)
        if rel.is_absolute() or ".." in rel.parts:
            return None
        md_path = self.docs_dir / rel.with_suffix(".md")
        if md_path.exists() and md_path.is_file():
            return md_path.read_text(encoding="utf-8", errors="replace")
        return None

    def delete_document(self, filename: str) -> Dict[str, Any]:
        """删除源文件及派生 MD。返回 status dict，不触索引。"""
        rel = Path(filename)
        if rel.is_absolute() or ".." in rel.parts:
            return {"status": "error", "message": "非法文件名"}
        if not self.docs_dir.exists():
            return {"status": "error", "message": f"未找到文档: {filename}"}

        stem = rel.stem
        candidates = [self.docs_dir / rel, self.docs_dir / rel.parent / (stem + ".md")]
        if rel.suffix == ".md":
            candidates.extend(
                self.docs_dir / rel.parent / (stem + ext)
                for ext in (".pdf", ".docx", ".doc")
            )
        removed = False
        for c in candidates:
            if c.exists() and c.is_file():
                c.unlink()
                removed = True
        if not removed:
            return {"status": "error", "message": f"未找到文档: {filename}"}
        return {"status": "ok", "message": f"Deleted {filename}"}

    def read_corpus(self) -> List[Dict[str, Any]]:
        """读出全部 MD 文档（id/title/folder/path/content），供索引层消费。"""
        out = []
        for md_file in self.md_files():
            rel_path = str(md_file.relative_to(self.docs_dir))
            folder = (
                str(md_file.parent.relative_to(self.docs_dir))
                if md_file.parent != self.docs_dir
                else ""
            )
            out.append({
                "id": rel_path,
                "title": md_file.stem,
                "folder": folder,
                "path": rel_path,
                "content": md_file.read_text(encoding="utf-8", errors="replace"),
            })
        return out
