"""`python -m fontes.seed <directory>`: upload the documents of a directory, once each."""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from fontes.application.documents import AddResult, DocumentService
from fontes.config import Settings
from fontes.container import build_documents
from fontes.domain.documents import DocumentError

log = logging.getLogger("fontes.seed")


def _files(directory: Path) -> list[Path]:
    return sorted((p for p in directory.iterdir() if p.is_file()), key=lambda p: p.name)


async def seed(documents: DocumentService, directory: Path) -> list[AddResult]:
    """Upload each regular file, sorted by name. Content already there is not added twice."""
    results: list[AddResult] = []
    for path in await asyncio.to_thread(_files, directory):
        result = await documents.upload(path.name, await asyncio.to_thread(path.read_bytes))
        log.info(("seeded %s" if result.created else "already there: %s"), path.name)
        results.append(result)
    return results


async def _main(directory: Path) -> None:
    documents, close = build_documents(Settings())
    try:
        await seed(documents, directory)
    finally:
        await close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m fontes.seed", description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        asyncio.run(_main(args.directory))
    except (OSError, DocumentError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
