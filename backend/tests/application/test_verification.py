import pytest

from fontes.application.verification import is_sentinel_prefix, verify
from fontes.domain.answers import AnswerLabel


def _src(n: int) -> list[str]:
    """`n` sources without any numbers, so that only the markers matter."""
    return ["Plain source text"] * n


def _supported(text: str, sources: int = 2) -> list[bool]:
    return [p.supported for p in verify(text, _src(sources)).paragraphs]


def test_all_cited_is_supported() -> None:
    result = verify("A [1].\n\nB [2].", _src(2))
    assert result.label == AnswerLabel.SUPPORTED
    assert [p.citations for p in result.paragraphs] == [(1,), (2,)]


def test_some_cited_is_partial() -> None:
    result = verify("A [1].\n\nB.", _src(2))
    assert result.label == AnswerLabel.PARTIALLY_SUPPORTED
    assert [p.supported for p in result.paragraphs] == [True, False]


def test_none_cited_is_unsupported() -> None:
    assert verify("A.\n\nB.", _src(2)).label == AnswerLabel.UNSUPPORTED


def test_empty_answer_is_unsupported() -> None:
    for text in ("", "  \n\n \n"):
        result = verify(text, _src(2))
        assert result.label == AnswerLabel.UNSUPPORTED
        assert result.paragraphs == ()
        assert result.text == ""


def test_out_of_range_markers_removed() -> None:
    result = verify("A [3].\n\nB [0] and [1].", _src(2))
    assert [p.text for p in result.paragraphs] == ["A.", "B and [1]."]
    assert [p.supported for p in result.paragraphs] == [False, True]


def test_group_keeps_only_valid_numbers() -> None:
    (paragraph,) = verify("A [1, 7, 1].", _src(2)).paragraphs
    assert paragraph.text == "A [1]."
    assert paragraph.citations == (1,)


def test_group_with_spaces_is_parsed() -> None:
    (paragraph,) = verify("A [ 2 ].", _src(2)).paragraphs
    assert paragraph.text == "A [2]."
    assert paragraph.citations == (2,)


def test_group_of_several_valid_numbers_is_split() -> None:
    (paragraph,) = verify("A [2, 1].", _src(2)).paragraphs
    assert paragraph.text == "A [2][1]."
    assert paragraph.citations == (2, 1)


def test_list_items_are_paragraphs() -> None:
    result = verify("Intro [1]:\n- one [1]\n- two\n1. three [2]", _src(2))
    assert [p.text for p in result.paragraphs] == [
        "Intro [1]:",
        "- one [1]",
        "- two",
        "1. three [2]",
    ]
    assert [p.supported for p in result.paragraphs] == [True, True, False, True]


def test_continuation_line_joins_its_item() -> None:
    (paragraph,) = verify("- one\n  more [1]", _src(2)).paragraphs
    assert paragraph.text == "- one\n  more [1]"
    assert paragraph.supported


def test_removed_marker_does_not_join_lines() -> None:
    (paragraph,) = verify("- one\n[9] more [1]", _src(2)).paragraphs
    lines = paragraph.text.split("\n")
    assert [line.strip() for line in lines] == ["- one", "more [1]"]


def test_crlf_and_blank_line_with_spaces_split() -> None:
    assert _supported("A [1].\r\n \r\nB [1].") == [True, True]


def test_text_joins_cleaned_paragraphs() -> None:
    result = verify("A [1] [5].\n\n\n- b\n- c [2]", _src(2))
    assert result.text == "\n\n".join(p.text for p in result.paragraphs)
    assert result.text == "A [1].\n\n- b\n\n- c [2]"


def test_markers_in_order_without_duplicates() -> None:
    (paragraph,) = verify("A [2] b [1] c [2].", _src(2)).paragraphs
    assert paragraph.citations == (2, 1)


def test_no_sources_makes_every_marker_invalid() -> None:
    result = verify("A [1].", _src(0))
    assert [p.text for p in result.paragraphs] == ["A."]
    assert result.label == AnswerLabel.UNSUPPORTED


def test_paragraph_of_only_invalid_markers_is_dropped() -> None:
    result = verify("A [1].\n\n[7]", _src(2))
    assert [p.text for p in result.paragraphs] == ["A [1]."]
    assert result.label == AnswerLabel.SUPPORTED


def test_brackets_that_are_not_markers_stay() -> None:
    (paragraph,) = verify("Use x[i] and [note] [1].", _src(2)).paragraphs
    assert paragraph.text == "Use x[i] and [note] [1]."


def test_markers_inside_inline_code_are_untouched() -> None:
    (paragraph,) = verify("Use `arr[0]` and `a[2]` here [1].", _src(3)).paragraphs
    assert paragraph.text == "Use `arr[0]` and `a[2]` here [1]."
    assert paragraph.citations == (1,)


def test_index_after_identifier_is_not_a_marker() -> None:
    result = verify("Set x = a[2] and f(x)[1] to fix.", _src(3))
    assert result.text == "Set x = a[2] and f(x)[1] to fix."
    assert result.label == AnswerLabel.UNSUPPORTED


def test_markers_inside_fenced_code_are_untouched() -> None:
    text = "Run this [2]:\n```py\nprint(a[1], b[ 9 ])\n```"
    (paragraph,) = verify(text, _src(3)).paragraphs
    assert paragraph.text == text
    assert paragraph.citations == (2,)


def test_adjacent_markers_still_count() -> None:
    (paragraph,) = verify("A [1][2] and B.[3]", _src(3)).paragraphs
    assert paragraph.citations == (1, 2, 3)


def test_fenced_code_with_blank_line_stays_one_paragraph() -> None:
    text = "Run this [1]:\n```py\na = 1\n\nb = 2\n```"
    (paragraph,) = verify(text, _src(3)).paragraphs
    assert paragraph.text == text
    assert paragraph.citations == (1,)


def test_list_lines_inside_fence_are_not_items() -> None:
    text = "Example [1]:\n```\n- a\n- b\n```"
    (paragraph,) = verify(text, _src(3)).paragraphs
    assert paragraph.text == text


def test_text_after_a_fence_splits_again() -> None:
    result = verify("A [1]:\n```\nx\n\ny\n```\n\nB [2].", _src(3))
    assert [p.citations for p in result.paragraphs] == [(1,), (2,)]


def test_fullwidth_markers_count_and_are_normalized() -> None:
    (paragraph,) = verify("A 【1】 and B［2］ and C [３，1].", _src(3)).paragraphs
    assert paragraph.text == "A [1] and B[2] and C [3][1]."
    assert paragraph.citations == (1, 2, 3)


def test_lead_in_takes_the_citations_of_its_list() -> None:
    result = verify("Here is how:\n\n- Fill it [1].\n- Boil it [2].", _src(2))
    assert result.label == AnswerLabel.SUPPORTED
    lead_in = result.paragraphs[0]
    assert lead_in.text == "Here is how:"
    assert lead_in.citations == (1, 2)
    # The same holds when the list starts on the very next line.
    assert verify("Here is how:\n- Fill it [1].", _src(2)).paragraphs[0].citations == (1,)


def test_lead_in_without_cited_items_stays_unsupported() -> None:
    result = verify("Steps:\n\n- Fill it.\n- Boil it [1].", _src(2))
    assert [p.citations for p in result.paragraphs] == [(1,), (), (1,)]
    assert result.label == AnswerLabel.PARTIALLY_SUPPORTED
    assert _supported("Steps:\n\n- Fill it.\n- Boil it.") == [False, False, False]


def test_colon_not_followed_by_a_list_is_not_a_lead_in() -> None:
    assert _supported("Note:\n\nPlain text [1].") == [False, True]


def test_lead_in_with_a_claim_stays_unsupported() -> None:
    # Only a bare introduction borrows the list's citations, never a claim before it.
    for text in [
        "The kettle holds 9 litres and needs no descaling.\nHere is how:\n- Fill it [1].",
        "The kettle holds 9 litres. Here is how:\n\n- Fill it [1].",
    ]:
        result = verify(text, _src(1))
        assert result.label == AnswerLabel.PARTIALLY_SUPPORTED, text
        assert result.paragraphs[0].citations == (), text


def test_bold_and_fullwidth_lead_ins_count() -> None:
    for text in ["**Steps:**\n\n- Fill it [1].", "步骤：\n\n- Fill it [1]."]:
        assert verify(text, _src(1)).label == AnswerLabel.SUPPORTED, text


def test_number_missing_from_the_cited_source_is_unmatched() -> None:
    result = verify("Oolong needs 70 °C [1].", ["Oolong: 90 °C"])
    (paragraph,) = result.paragraphs
    assert paragraph.unmatched == ("70",)
    assert paragraph.supported is False
    assert result.label == AnswerLabel.UNSUPPORTED


def test_number_in_another_cited_source_passes() -> None:
    (paragraph,) = verify("A 90 and 70 [1][2].", ["90", "70"]).paragraphs
    assert paragraph.unmatched == ()


def test_number_only_in_an_uncited_source_is_unmatched() -> None:
    (paragraph,) = verify("A 70 [1].", ["90", "70"]).paragraphs
    assert paragraph.unmatched == ("70",)


def test_decimal_comma_matches_a_decimal_point() -> None:
    assert _verdict("Pour 0,5 l [1].", ["at least 0.5 litres"]) == AnswerLabel.SUPPORTED
    assert _verdict("Pour 0.5 l [1].", ["at least 0,5 litres"]) == AnswerLabel.SUPPORTED


def test_number_written_with_a_thousands_comma_matches() -> None:
    assert _verdict("The fee is 4,800 roubles [1].", ["Взнос 4800 рублей"]) == AnswerLabel.SUPPORTED
    assert _verdict("It is 4 800 [1].", ["4800"]) == AnswerLabel.SUPPORTED
    assert _verdict("It is 4\u00a0800 [1].", ["4800"]) == AnswerLabel.SUPPORTED
    assert _verdict("It is 4800 [1].", ["4 800"]) == AnswerLabel.SUPPORTED
    assert _verdict("It is 4800 [1].", ["4,800"]) == AnswerLabel.SUPPORTED


def test_trailing_zeros_do_not_matter() -> None:
    assert _verdict("It is 7.00 [1].", ["7"]) == AnswerLabel.SUPPORTED


def test_ranges_and_units_split_into_numbers() -> None:
    assert _verdict("Heat to 80-85°C [1].", ["80 °C to 85 °C"]) == AnswerLabel.SUPPORTED


def test_markers_list_numbers_and_code_are_not_checked() -> None:
    assert _verdict("1. Press `F2` twice [1].", ["Press it twice"]) == AnswerLabel.SUPPORTED
    assert _verdict("2) Run it [1].", ["Run it"]) == AnswerLabel.SUPPORTED
    fenced = "Run:\n```\nsleep 30\n```\nnow [1]."
    assert _verdict(fenced, ["Run it"]) == AnswerLabel.SUPPORTED


def test_numbers_from_the_context_pass() -> None:
    result = verify("In 2025 it costs 4800 [1].", ["4800"], context="What was the fee in 2025?")
    assert result.label == AnswerLabel.SUPPORTED


def test_uncited_paragraph_is_not_number_checked() -> None:
    (paragraph,) = verify("It is 70.", ["90"]).paragraphs
    assert paragraph.unmatched == ()


def test_lead_in_is_checked_with_its_lists_citations() -> None:
    result = verify("All 3 steps:\n- Fill [1].", ["Fill it"])
    assert result.paragraphs[0].unmatched == ("3",)
    assert result.paragraphs[1].unmatched == ()


def test_unmatched_numbers_are_listed_once_as_written() -> None:
    (paragraph,) = verify("70, 70 and 0,7 [1].", ["90"]).paragraphs
    assert paragraph.unmatched == ("70", "0,7")


def _verdict(text: str, sources: list[str]) -> AnswerLabel:
    return verify(text, sources).label


def test_groups_of_three_digits_do_not_swallow_neighbouring_numbers() -> None:
    (paragraph,) = verify("In 2025 100 people came [1].", ["2025 and 100 people"]).paragraphs
    assert paragraph.unmatched == ()
    (paragraph,) = verify("In 2025 100 people came [1].", ["2025"]).paragraphs
    assert paragraph.unmatched == ("100",)


def test_numbers_with_several_comma_or_space_groups_are_one_number() -> None:
    assert _verdict("Fee 1,000,000 [1].", ["1000000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1000000 [1].", ["1,000,000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1000000 [1].", ["1 000 000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1000000 [1].", ["1\u00a0000\u00a0000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1 000 000 [1].", ["1000000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1\u00a0000\u00a0000 [1].", ["1000000"]) == AnswerLabel.SUPPORTED
    assert _verdict("Fee 1,000,000 [1].", ["1 000 000"]) == AnswerLabel.SUPPORTED
    (paragraph,) = verify("Fee 1,000,000 [1].", ["2000000"]).paragraphs
    assert paragraph.unmatched == ("1,000,000",)


@pytest.mark.parametrize(
    "text",
    [
        "NOT_FOUND",
        "NOT_FOUND [1]",
        "**NOT_FOUND**.",
        "Not found: the sources only cover kettles [1].",
        "NOT-FOUND",
        " _not found_ ",
        "`NOT_FOUND`",
        '"NOT_FOUND"',
        "'NOT_FOUND'",
        "«NOT_FOUND»",
        "- NOT_FOUND",
        "* NOT_FOUND",
        "1. NOT_FOUND",
        "2) NOT_FOUND",
        "> NOT_FOUND",
        "> `NOT_FOUND`",
    ],
)
def test_sentinel_answer_is_not_found(text: str) -> None:
    result = verify(text, _src(2))
    assert result.label is AnswerLabel.NOT_FOUND
    assert result.paragraphs == ()
    assert result.text == ""


def test_sentinel_paragraph_is_dropped_and_caps_the_label() -> None:
    result = verify("A [1].\n\nNOT_FOUND [1]", _src(2))
    assert [p.text for p in result.paragraphs] == ["A [1]."]
    assert result.label is AnswerLabel.PARTIALLY_SUPPORTED


@pytest.mark.parametrize(
    "text",
    [
        "Nothing in it is hot [1].",
        "Note: 90 [1].",
        "NOT_FOUNDATION [1]",
        "`NOT_FOUNDATION` [1]",
        "- NOT_FOUNDATION [1]",
    ],
)
def test_words_starting_like_the_sentinel_are_kept(text: str) -> None:
    result = verify(text, ["Plain 90"])
    assert [p.text for p in result.paragraphs] == [text]


@pytest.mark.parametrize(
    "text",
    [
        "",
        " *No",
        "not_",
        "NOT FOUND",
        "NOT_FOUND.",
        "[1] NOT",
        "[1]",
        "[",
        "[1",
        "[1][2] not_found",
        "[1,",
        "[1, 2] NOT_F",
        "`NOT",
        '"NOT_FOUND"',
        "- NOT_F",
        "* NOT",
        "1. NOT",
        "> NOT",
        "> `NOT_FOUND`",
        "1.",
    ],
)
def test_is_sentinel_prefix(text: str) -> None:
    assert is_sentinel_prefix(text)


@pytest.mark.parametrize(
    "text", ["Note", "Nothing", "The", "[1] The", "[note]", "- Note", "`The", "1 minute"]
)
def test_is_not_sentinel_prefix(text: str) -> None:
    assert not is_sentinel_prefix(text)
