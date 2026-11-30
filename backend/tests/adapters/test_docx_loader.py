import io
import zipfile

import pytest

from fontes.adapters.loaders import docx
from fontes.adapters.loaders.docx import parse_docx
from fontes.application.ports.ingestion import PermanentIngestionError
from fontes.domain.chunks import Segment
from tests.docx_factory import W, make_docx, p, stored_zip, style, table


def test_headings_start_sections() -> None:
    data = make_docx(
        p("Setup", "Heading1")
        + p("Fill it.")
        + p("Pair it.")
        + p("Care", "Heading2")
        + p("Descale monthly.")
    )
    assert parse_docx(data) == [
        Segment("Setup\nFill it.\nPair it.", section="Setup"),
        Segment("Care\nDescale monthly.", section="Care"),
    ]


def test_text_before_any_heading_has_no_section() -> None:
    segments = parse_docx(make_docx(p("Intro.") + p("Guide", "Title") + p("Body.")))
    assert segments[0] == Segment("Intro.", section=None)
    assert segments[1] == Segment("Guide\nBody.", section="Guide")


def test_runs_tabs_and_breaks_join() -> None:
    body = "<w:p><w:r><w:t>Hel</w:t></w:r><w:r><w:t>lo</w:t><w:tab/><w:t>x</w:t><w:br/></w:r></w:p>"
    assert parse_docx(make_docx(body)) == [Segment("Hello\tx", section=None)]


def test_table_rows_become_lines() -> None:
    data = make_docx(p("Prices", "Heading1") + table(("a", "b"), ("c", "d")))
    assert parse_docx(data) == [Segment("Prices\na | b\nc | d", section="Prices")]


@pytest.mark.parametrize(("style_id", "expected"), [("heading3", True), ("Normal", False)])
def test_heading_ids_without_styles_part(style_id: str, expected: bool) -> None:
    segments = parse_docx(make_docx(p("Intro.") + p("Part", style_id) + p("Text.")))
    assert (segments[-1].section == "Part") is expected


@pytest.mark.parametrize(
    "styles",
    [
        # Russian Word: the id is a bare number, the built-in name stays English.
        style("1", "heading 1"),
        # German Word strips the umlaut from the id.
        style("berschrift1", "heading 1"),
        # A custom style based on a heading.
        style("1", "heading 1") + style("MyHead", "My Head", based_on="1"),
        # A custom style with an outline level, as the navigation pane uses.
        style("MyHead", "My Head", outline=0),
    ],
    ids=["ru", "de", "based-on", "outline"],
)
def test_headings_found_through_styles(styles: str) -> None:
    style_id = "MyHead" if "MyHead" in styles else styles.split('w:styleId="', 1)[1].split('"')[0]
    segments = parse_docx(make_docx(p("Intro.") + p("Part", style_id) + p("Text."), styles))
    assert segments[-1] == Segment("Part\nText.", section="Part")


def test_a_normal_style_is_not_a_heading() -> None:
    styles = style("a", "Normal") + style("a0", "Body", based_on="a", outline=9)
    segments = parse_docx(make_docx(p("Intro.") + p("Body", "a0") + p("Text."), styles))
    assert segments == [Segment("Intro.\nBody\nText.", section=None)]


def test_a_paragraph_outline_level_makes_a_heading() -> None:
    body = (
        p("Intro.")
        + '<w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>Part</w:t></w:r></w:p>'
        + p("Text.")
    )
    assert parse_docx(make_docx(body))[-1].section == "Part"


def test_content_controls_are_read() -> None:
    body = (
        "<w:sdt><w:sdtPr/><w:sdtContent>"
        + p("Cover", "Heading1")
        + p("Inside a control.")
        + "</w:sdtContent></w:sdt>"
        + "<w:customXml>"
        + p("Inside custom XML.")
        + "</w:customXml>"
        + p("After.")
    )
    assert parse_docx(make_docx(body)) == [
        Segment("Cover\nInside a control.\nInside custom XML.\nAfter.", section="Cover")
    ]


def test_nested_tables_are_read_once() -> None:
    inner = table(("inner a", "inner b"))
    body = f"<w:tbl><w:tr><w:tc>{p('outer')}{inner}</w:tc><w:tc>{p('x')}</w:tc></w:tr></w:tbl>"
    assert parse_docx(make_docx(body)) == [Segment("outer inner a | inner b | x", section=None)]


def test_text_boxes_are_not_read() -> None:
    mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
    box = f"<w:txbxContent>{p('In a box.')}</w:txbxContent>"
    body = (
        f'<w:p xmlns:mc="{mc}"><w:r><w:t>Body.</w:t></w:r><w:r><mc:AlternateContent>'
        f"<mc:Choice><w:drawing>{box}</w:drawing></mc:Choice>"
        f"<mc:Fallback><w:pict>{box}</w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r></w:p>"
    )
    assert parse_docx(make_docx(body)) == [Segment("Body.", section=None)]


def _patched(data: bytes, local_offset: int, central_offset: int, value: bytes) -> bytes:
    """`data` with `value` written at that offset of the local and the central header."""
    out = bytearray(data)
    local = out.index(b"PK\x03\x04")
    central = out.index(b"PK\x01\x02")
    out[local + local_offset : local + local_offset + len(value)] = value
    out[central + central_offset : central + central_offset + len(value)] = value
    return bytes(out)


def _document(xml: str) -> bytes:
    return f'<w:document xmlns:w="{W}"><w:body>{xml}</w:body></w:document>'.encode()


@pytest.mark.parametrize(
    "data",
    [
        # Compression method 99: zipfile raises NotImplementedError.
        _patched(stored_zip("word/document.xml", _document(p("x"))), 8, 10, b"\x63\x00"),
        # Deflate method on bytes that are not deflate data: zlib.error.
        _patched(stored_zip("word/document.xml", b"\xff" * 64), 8, 10, b"\x08\x00"),
        # An encoding expat does not know: LookupError.
        stored_zip(
            "word/document.xml",
            b'<?xml version="1.0" encoding="x-unknown"?>' + _document(p("x")),
        ),
    ],
    ids=["compression", "deflate", "encoding"],
)
def test_a_damaged_package_fails_permanently(data: bytes) -> None:
    with pytest.raises(PermanentIngestionError, match="Could not read the DOCX"):
        parse_docx(data)


def test_styles_over_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    data = make_docx(p("Hi"), style("1", "heading 1") * 20)
    monkeypatch.setattr(docx, "DOCX_MAX_XML_BYTES", 600)
    with pytest.raises(PermanentIngestionError, match="too large"):
        parse_docx(data)


def test_not_a_zip() -> None:
    with pytest.raises(PermanentIngestionError, match="not a Word .docx file"):
        parse_docx(b"plain text")


def test_zip_without_document() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("other.xml", "<a/>")
    with pytest.raises(PermanentIngestionError, match="not a Word .docx file"):
        parse_docx(buffer.getvalue())


def test_xml_over_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docx, "DOCX_MAX_XML_BYTES", 10)
    with pytest.raises(PermanentIngestionError, match="too large"):
        parse_docx(make_docx(p("Hello")))


def test_bad_xml() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("word/document.xml", "<w:document><unclosed>")
    with pytest.raises(PermanentIngestionError, match="Could not read the DOCX"):
        parse_docx(buffer.getvalue())


def test_empty_document() -> None:
    assert parse_docx(make_docx(p("  "))) == []
