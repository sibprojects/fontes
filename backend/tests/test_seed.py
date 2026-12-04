from pathlib import Path

import pytest

from fontes.application.documents import DocumentService
from fontes.domain.documents import UnsupportedSourceError
from fontes.seed import seed
from tests.fakes import (
    FakePublisher,
    InMemoryChunkRepository,
    InMemoryDocumentRepository,
    InMemoryFileStorage,
)

SAMPLES = Path(__file__).resolve().parents[2] / "docs" / "samples"


def make_service() -> tuple[DocumentService, FakePublisher]:
    repo = InMemoryDocumentRepository()
    publisher = FakePublisher()
    service = DocumentService(
        repo,
        InMemoryFileStorage(),
        InMemoryChunkRepository(repo),
        publisher,
        max_upload_bytes=1_000_000,
    )
    return service, publisher


async def test_seed_uploads_each_file_once(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# A\n\nalpha text", encoding="utf-8")
    (tmp_path / "b.md").write_text("# B\n\nbeta text", encoding="utf-8")
    service, publisher = make_service()

    first = await seed(service, tmp_path)
    second = await seed(service, tmp_path)

    assert [r.created for r in first] == [True, True]
    assert [r.created for r in second] == [False, False]
    assert len(publisher.published) == 2


async def test_seed_skips_directories(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# A\n\nalpha text", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "b.md").write_text("# B\n\nbeta", encoding="utf-8")
    service, _ = make_service()

    results = await seed(service, tmp_path)

    assert [r.document.title for r in results] == ["a.md"]


async def test_seed_fails_on_an_unsupported_file(tmp_path: Path) -> None:
    (tmp_path / "tool.exe").write_bytes(b"MZ")
    service, _ = make_service()

    with pytest.raises(UnsupportedSourceError):
        await seed(service, tmp_path)


async def test_seed_uploads_the_real_samples() -> None:
    service, _ = make_service()

    results = await seed(service, SAMPLES)

    assert [r.document.title for r in results] == ["lumen-kettle.md", "sad-pravila.md"]
    assert all(r.created for r in results)
