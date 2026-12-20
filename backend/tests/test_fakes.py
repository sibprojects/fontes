"""The in-memory fakes must behave like the real repositories: run the shared contracts on them."""

import pytest

from tests.chunk_repository_contract import (  # noqa: F401
    test_replace_for_missing_document_writes_nothing,
    test_replace_then_list_in_order,
    test_replace_twice_leaves_only_second,
    test_replace_with_mismatched_embeddings_raises,
    test_search_across_documents,
    test_search_hit_carries_citation_fields,
    test_search_orders_by_similarity,
    test_search_respects_limit,
    test_search_skips_documents_not_ready,
    test_text_with_unusual_characters_round_trips,
)
from tests.fakes import (
    FakeLLM,
    InMemoryChunkRepository,
    InMemoryDailyQuota,
    InMemoryDocumentRepository,
    InMemoryQuestionRepository,
)
from tests.question_repository_contract import (  # noqa: F401
    test_add_then_get_round_trips,
    test_delete_before_removes_only_older,
    test_follow_up_round_trips,
    test_get_unknown_is_none,
    test_list_newest_first_with_limit,
    test_not_found_answer_round_trips,
)
from tests.quota_contract import (  # noqa: F401
    test_a_new_day_starts_at_zero,
    test_forget_before_keeps_that_day,
    test_reserves_up_to_the_cap,
)
from tests.repository_contract import (  # noqa: F401
    test_list_by_status_oldest_first,
    test_list_unpublished_picks_old_queued_unpublished_only,
    test_published_at_round_trips,
    test_reset_for_retry_only_from_failed,
    test_return_attempt_only_from_processing,
    test_set_status_clears_error,
    test_set_status_missing_returns_false,
    test_set_status_with_error,
    test_start_processing_increments_attempts,
    test_start_processing_missing_returns_none,
    test_start_processing_skips_failed,
    test_start_processing_skips_ready,
)


@pytest.fixture
def repo() -> InMemoryDocumentRepository:
    return InMemoryDocumentRepository()


@pytest.fixture
def docs() -> InMemoryDocumentRepository:
    return InMemoryDocumentRepository()


@pytest.fixture
def chunks(docs: InMemoryDocumentRepository) -> InMemoryChunkRepository:
    return InMemoryChunkRepository(docs)


@pytest.fixture
def questions() -> InMemoryQuestionRepository:
    return InMemoryQuestionRepository()


async def test_fake_llm_streams_then_fails_after_n() -> None:
    llm = FakeLLM(["a", "b", "c"], fail=RuntimeError("boom"), fail_after=2)
    seen: list[str] = []
    with pytest.raises(RuntimeError, match="boom"):
        async for piece in llm.stream("sys", "user"):
            seen.append(piece)
    assert seen == ["a", "b"]
    assert llm.calls == [("sys", "user")]


@pytest.fixture
def quota() -> InMemoryDailyQuota:
    return InMemoryDailyQuota(2)
