"""Word .docx files: the main document part only, with headings as sections.

The standard library is enough. A .docx is a zip holding `word/document.xml`, and usually
`word/styles.xml`; each part's uncompressed size is checked before reading (a zip bomb guard),
and expat refuses entity expansion attacks. Text boxes, footnotes, headers, footers and
comments are not read.
"""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator

from fontes.application.ports.ingestion import PermanentIngestionError
from fontes.domain.chunks import Segment

DOCX_MAX_XML_BYTES = 50 * 1024 * 1024

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_DOCUMENT = "word/document.xml"
_STYLES = "word/styles.xml"
# Built-in style names are English whatever the language of Word ("heading 1", "Title"); the
# ids are localised ("1" in Russian Word, "berschrift1" in German). Without a styles part the
# id is all there is, and the English ids are matched.
_HEADING_NAME = re.compile(r"^(?:title|heading\s*[1-9])$", re.IGNORECASE)
# Outline level 9 means body text; 0-8 are the levels the navigation pane shows.
_BODY_LEVEL = 9
# Wrappers whose content counts as body: content controls and custom XML.
_WRAPPERS = {f"{_W}sdt": f"{_W}sdtContent", f"{_W}customXml": None}
# Not read: text boxes, and the fallback copy of content Word stores twice.
_SKIPPED = {f"{_W}txbxContent", f"{_MC}Fallback"}


def parse_docx(data: bytes) -> list[Segment]:
    """One segment per heading section; text before the first heading has no section."""
    try:
        document, styles = _parts(data)
        headings = _heading_styles(styles)
        return _segments(_body(document), headings)
    except PermanentIngestionError:
        raise
    except Exception as exc:
        # A damaged package fails in many ways (zlib, unknown compression or encoding); none
        # of them gets better on a retry.
        raise PermanentIngestionError(f"Could not read the DOCX: {exc}") from exc


def _segments(body: ET.Element, headings: set[str]) -> list[Segment]:
    segments: list[Segment] = []
    section: str | None = None
    lines: list[str] = []

    def flush() -> None:
        content = "\n".join(lines).strip()
        if content:
            segments.append(Segment(content, section=section))

    for block in _blocks(body):
        if block.tag == f"{_W}p":
            text = _paragraph_text(block)
            if text.strip() and _is_heading(block, headings):
                flush()
                section = text.strip()
                lines = [section]
            elif text.strip():
                lines.append(text.rstrip())
        else:
            lines.extend(_table_lines(block))
    flush()
    return segments


def _parts(data: bytes) -> tuple[bytes, bytes | None]:
    try:
        package = zipfile.ZipFile(io.BytesIO(data))
        info = package.getinfo(_DOCUMENT)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise PermanentIngestionError("The file is not a Word .docx file") from exc
    with package:
        document = _read(package, info)
        try:
            styles_info = package.getinfo(_STYLES)
        except KeyError:
            return document, None
        return document, _read(package, styles_info)


def _read(package: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    if info.file_size > DOCX_MAX_XML_BYTES:
        raise PermanentIngestionError(
            f"The DOCX text is too large ({info.filename}: {info.file_size} bytes "
            f"uncompressed; the limit is {DOCX_MAX_XML_BYTES})"
        )
    return package.read(info)


def _body(xml: bytes) -> ET.Element:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise PermanentIngestionError(f"Could not read the DOCX: {exc}") from exc
    body = root.find(f"{_W}body")
    return body if body is not None else ET.Element("body")


def _heading_styles(xml: bytes | None) -> set[str]:
    """The ids of the paragraph styles that are headings, following `basedOn` chains."""
    if xml is None:
        return set()
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return set()  # Headings are a nicety; the text is still read.
    own: dict[str, bool | None] = {}  # id -> heading, not, or "ask the base style"
    based_on: dict[str, str] = {}
    for item in root.iter(f"{_W}style"):
        style_id = item.get(f"{_W}styleId")
        if style_id is None:
            continue
        name = item.find(f"{_W}name")
        level = item.find(f"{_W}pPr/{_W}outlineLvl")
        if name is not None and _HEADING_NAME.match(name.get(f"{_W}val", "")):
            own[style_id] = True
        elif level is not None:
            own[style_id] = _level(level) < _BODY_LEVEL
        else:
            own[style_id] = None
        base = item.find(f"{_W}basedOn")
        if base is not None and base.get(f"{_W}val"):
            based_on[style_id] = base.get(f"{_W}val", "")

    def heading(style_id: str) -> bool:
        seen: set[str] = set()
        current: str | None = style_id
        while current is not None and current not in seen:  # a loop in the data ends it
            seen.add(current)
            verdict = own.get(current)
            if verdict is not None:
                return verdict
            current = based_on.get(current)
        return False

    return {style_id for style_id in own if heading(style_id)}


def _level(element: ET.Element) -> int:
    try:
        return int(element.get(f"{_W}val", _BODY_LEVEL))
    except ValueError:
        return _BODY_LEVEL


def _is_heading(paragraph: ET.Element, headings: set[str]) -> bool:
    level = paragraph.find(f"{_W}pPr/{_W}outlineLvl")
    if level is not None:
        return _level(level) < _BODY_LEVEL
    style = paragraph.find(f"{_W}pPr/{_W}pStyle")
    if style is None:
        return False
    style_id = style.get(f"{_W}val", "")
    return style_id in headings or bool(_HEADING_NAME.match(style_id))


def _blocks(container: ET.Element) -> Iterator[ET.Element]:
    """The paragraphs and tables directly in `container`, looking through wrappers."""
    for element in container:
        if element.tag in (f"{_W}p", f"{_W}tbl"):
            yield element
        elif element.tag in _WRAPPERS:
            inner = _WRAPPERS[element.tag]
            content = element.find(inner) if inner else element
            if content is not None:
                yield from _blocks(content)


def _paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        for child in node:
            if child.tag in _SKIPPED:
                continue
            if child.tag == f"{_W}t":
                parts.append(child.text or "")
            elif child.tag == f"{_W}tab":
                parts.append("\t")
            elif child.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
            else:
                walk(child)

    walk(paragraph)
    return "".join(parts)


def _table_lines(table: ET.Element) -> list[str]:
    lines: list[str] = []
    for row in _children(table, "tr"):
        cells = [_cell_text(cell) for cell in _children(row, "tc")]
        if any(cells):
            lines.append(" | ".join(cells))
    return lines


def _cell_text(cell: ET.Element) -> str:
    """A cell on one line; a table nested in it is flattened in place."""
    parts: list[str] = []
    for block in _blocks(cell):
        if block.tag == f"{_W}p":
            parts.append(_paragraph_text(block).strip())
        else:
            parts.extend(_table_lines(block))
    return " ".join(part for part in parts if part)


def _children(element: ET.Element, tag: str) -> Iterator[ET.Element]:
    """Direct `tag` children, looking through wrappers (a row or cell in a content control)."""
    for child in element:
        if child.tag == f"{_W}{tag}":
            yield child
        elif child.tag in _WRAPPERS:
            inner = _WRAPPERS[child.tag]
            content = child.find(inner) if inner else child
            if content is not None:
                yield from _children(content, tag)
