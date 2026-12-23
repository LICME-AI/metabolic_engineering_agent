"""文件落盘、去重、文本提取。文件内容放磁盘(按用户分目录),元数据在 files 表。"""
from __future__ import annotations

import csv
import hashlib
import io
import mimetypes
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import new_id
from .models import FileObj

# 能上传哪些格式只在这里定义一次:上传接口按它校验,前端的选择框和提示也从 /api/files/formats 读它
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".yaml", ".yml", ".py", ".r", ".fasta", ".fa", ".gb", ".log", ".xml", ".html", ".svg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
DOC_EXT = {".pdf", ".docx", ".xlsx", ".pptx"}
ALLOWED_EXT = TEXT_EXT | IMAGE_EXT | DOC_EXT | {".zip"}
# 常见但读不了的老格式:给一句怎么办,而不是只说"不支持"
LEGACY_HINT = {".xls": "老版 Excel(.xls)读不了,请在 Excel 里另存为 .xlsx 再上传", ".doc": "老版 Word(.doc)读不了,请另存为 .docx 再上传",
               ".ppt": "老版 PPT(.ppt)读不了,请另存为 .pptx 再上传"}

TEXT_LIMIT = 2_000_000       # 一份材料最多提取这么多字;再长的部分读不到,会在文末明说
SHEET_ROWS = 20_000          # Excel 每张表最多读这么多行
CUT_MARK = "请把文件拆成几份再上传。)"
ROWS_MARK = "后面的行没有读到)"
A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:180] or "未命名"


def abs_path(f: FileObj) -> Path:
    return get_settings().files_dir / f.rel_path


def is_image(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXT


def store_bytes(db: Session, *, user_id: str, name: str, data: bytes, kind: str, project_id: str | None = None,
                conversation_id: str | None = None, run_id: str | None = None) -> FileObj:
    """保存文件。同一用户、同一用途、同名同内容的文件不重复保存,直接返回已有的那条。"""
    name = safe_name(name)
    sha = hashlib.sha256(data).hexdigest()
    dup = db.scalar(select(FileObj).where(FileObj.user_id == user_id, FileObj.sha256 == sha, FileObj.kind == kind, FileObj.name == name,
                                          FileObj.project_id == project_id, FileObj.conversation_id == conversation_id, FileObj.deleted.is_(False)))
    if dup is not None:
        return dup
    fid = new_id()
    rel = f"{user_id}/{fid[:2]}/{fid}{Path(name).suffix.lower()}"
    path = get_settings().files_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    f = FileObj(id=fid, user_id=user_id, project_id=project_id, conversation_id=conversation_id, run_id=run_id, kind=kind, name=name,
                rel_path=rel, size=len(data), sha256=sha, mime=mimetypes.guess_type(name)[0] or "application/octet-stream")
    db.add(f)
    db.commit()
    return f


def _pptx_text(path: Path) -> str:
    """PPT 里每页的文字。pptx 就是个压缩包,直接读里面每页的 XML,不依赖额外的库。"""
    import zipfile
    from xml.etree import ElementTree

    parts = []
    with zipfile.ZipFile(path) as z:
        slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
        for i, name in enumerate(slides):
            root = ElementTree.fromstring(z.read(name))
            lines = []
            for para in root.iter(A_NS + "p"):
                line = "".join(t.text or "" for t in para.iter(A_NS + "t")).strip()
                if line:
                    lines.append(line)
            parts.append(f"\n[第 {i + 1} 页]\n" + "\n".join(lines))
    return "".join(parts)


def extract_text(path: Path, name: str | None = None, limit: int = TEXT_LIMIT) -> str:
    """把常见格式转成纯文本给模型读。提取结果缓存在同目录的 .v2.txt 里。
    文件太长、只提取了一部分时,会在文末写明提取到哪里为止——不会悄悄截断。"""
    ext = Path(name or path.name).suffix.lower()
    cache = path.with_suffix(path.suffix + ".v2.txt")
    if cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime:
        return cache.read_text(encoding="utf-8")
    cut = ""            # 非空表示没读全,内容是给人和模型看的说明
    try:
        if ext in TEXT_EXT:
            raw = path.read_bytes()
            for enc in ("utf-8-sig", "gb18030", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
        elif ext == ".pdf":
            from pypdf import PdfReader

            parts, size = [], 0
            pages = PdfReader(str(path)).pages
            for i, page in enumerate(pages):
                parts.append(f"\n[第 {i + 1} 页]\n" + (page.extract_text() or ""))
                size += len(parts[-1])
                if size > limit and i + 1 < len(pages):
                    cut = f"这份 PDF 共 {len(pages)} 页,只提取到第 {i + 1} 页,后面的页没有读到"
                    break
            text = "".join(parts)
            if not re.sub(r"\[第 \d+ 页\]|\s", "", text):
                text = "(这份 PDF 里没有可以提取的文字,可能是扫描件。可以把关键页截成图片上传,或换成带文字层的 PDF。)"
        elif ext == ".docx":
            import docx

            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for row in t.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
            text = "\n".join(parts)
        elif ext == ".pptx":
            text = _pptx_text(path)
        elif ext == ".xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            buf = io.StringIO()
            for ws in wb.worksheets:
                buf.write(f"\n[工作表 {ws.title}]\n")
                w = csv.writer(buf)
                for n, row in enumerate(ws.iter_rows(values_only=True)):
                    if n >= SHEET_ROWS:
                        buf.write(f"…(这张表共 {ws.max_row or '很多'} 行,只读了前 {SHEET_ROWS} 行,{ROWS_MARK}\n")
                        break
                    w.writerow(["" if v is None else v for v in row])
            text = buf.getvalue()
        else:
            return ""
    except Exception as e:  # 损坏的文件不应让整次运行失败
        return f"(这个文件没能读出文本:{type(e).__name__})"
    if len(text) > limit:
        cut = cut or f"这份材料共 {len(text)} 字,只提取了前 {limit} 字,后面的内容没有读到"
        text = text[:limit]
    if cut:
        text += f"\n\n…({cut}。需要后面的部分,{CUT_MARK}"
    try:
        cache.write_text(text, encoding="utf-8")
    except OSError:
        pass
    return text


def was_cut(text: str) -> bool:
    """extract_text 的结果是不是没读全(文里带着那句说明)。"""
    return text.rstrip().endswith(CUT_MARK) or ROWS_MARK in text
