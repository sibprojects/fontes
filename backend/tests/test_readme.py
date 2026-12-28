"""The README is the portfolio's front page: its links must resolve and its diagram must exist."""

import re
from pathlib import Path

README = Path(__file__).resolve().parents[2] / "README.md"


def test_readme_links_point_at_files() -> None:
    text = README.read_text(encoding="utf-8")
    targets = re.findall(r"\]\(((?!https?://|#)[^)\s]+)\)", text)
    assert any(t.startswith("docs/screenshots/") for t in targets)
    missing = [t for t in targets if not (README.parent / t).exists()]
    assert missing == []


def test_readme_has_the_architecture_diagram() -> None:
    text = README.read_text(encoding="utf-8")
    assert "```mermaid" in text
    diagram = text.split("```mermaid", 1)[1].split("```", 1)[0]
    for node in ("nginx", "api", "worker", "RabbitMQ", "Postgres", "Ollama", "Claude"):
        assert node in diagram, node
    assert "Work in progress" not in text


def test_claude_section_says_where_the_startup_error_is() -> None:
    # Without a key the api restarts in a loop and the UI only sees 502s.
    text = README.read_text(encoding="utf-8")
    section = text.split("## Switch to Claude", 1)[1].split("\n## ", 1)[0]
    assert "docker compose logs api" in section
    assert "is not downloaded" in section


def test_readme_names_the_pgvector_version() -> None:
    # hnsw.iterative_scan, which the search sets, needs pgvector 0.8.
    assert "pgvector 0.8" in README.read_text(encoding="utf-8")


def test_ci_paragraph_matches_the_smoke() -> None:
    text = README.read_text(encoding="utf-8")
    ci = text.split("CI runs all of the above", 1)[1].split("\n\n", 1)[0]
    assert "not_found" in ci
    assert "chat model in a step of its own" in ci
    assert "A single line ending in `:`" in text


def test_error_example_matches_httpx() -> None:
    # httpx keeps the trailing slash of its base URL, so that is what the error says.
    text = README.read_text(encoding="utf-8")
    assert text.count("Cannot reach Ollama at http://ollama:11434/") == 2
    assert "Cannot reach Ollama at http://ollama:11434`" not in text


def test_readme_has_the_eval_section() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Answer quality", 1)[1].split("\n## ", 1)[0]
    assert "uv run python -m fontes.eval" in section
    assert "eval/cases.toml" in section
    assert "\n| facts |" in section


def test_eval_section_says_how_numbers_match() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Answer quality", 1)[1].split("\n## ", 1)[0]
    assert "`90` does not match `190`" in section
    assert "citation markers" in section


def test_readme_lists_docx() -> None:
    text = README.read_text(encoding="utf-8")
    assert "(PDF, Word, Markdown, HTML or a web page)" in text
    assert "`.pdf`, `.docx`, `.md`" in text
    assert "| Word (`.docx`) | the nearest heading above it" in text


def test_readme_documents_follow_ups_in_the_api() -> None:
    text = README.read_text(encoding="utf-8")
    assert '`{"question": "...", "follow_up_of": "<question id>"}`' in text
    assert "`ASK_FOLLOW_UP_TURNS` (2" in text
    assert "The earlier question was not found" in text


def test_eval_section_covers_follow_ups() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Answer quality", 1)[1].split("\n## ", 1)[0]
    assert "holds 32 questions" in section
    assert "follow-up" in section


def test_readme_shows_the_follow_up_button() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Frontend", 1)[1].split("\n## ", 1)[0]
    assert "- **Follow up:**" in section


def test_readme_question_rows_list_follow_up_of() -> None:
    text = README.read_text(encoding="utf-8")
    assert '`[{"id", "question", "label", "follow_up_of", "created_at"}]`' in text


def test_readme_points_to_the_deploy_runbook() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Public demo", 1)[1].split("\n## ", 1)[0]
    assert "(docs/deploy.md)" in section
    assert (README.parent / "docs" / "deploy.md").exists()


def test_eval_section_has_the_demo_model() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Answer quality", 1)[1].split("\n## ", 1)[0]
    assert "qwen2.5:3b" in section
    assert "25/32" in section
    assert "2026-12-18" in section


def test_eval_section_has_the_after_runs() -> None:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Answer quality", 1)[1].split("\n## ", 1)[0]
    assert section.count("27/32") >= 2
    assert "24/32" in section
    assert "NOT_FOUND" in section


def test_readme_admits_a_number_from_elsewhere_in_the_source_passes() -> None:
    text = README.read_text(encoding="utf-8")
    assert "from elsewhere in the same cited source still passes" in text
    assert '"unmatched": []' in text


def test_readme_names_the_relay_interval() -> None:
    assert "WORKER_RELAY_INTERVAL_SECONDS" in README.read_text(encoding="utf-8")


def test_readme_names_the_stop_grace() -> None:
    assert "WORKER_STOP_GRACE_SECONDS" in README.read_text(encoding="utf-8")


def test_readme_documents_the_retry_endpoint() -> None:
    assert "/documents/{id}/retry" in README.read_text(encoding="utf-8")


def test_readme_errors_sentence_covers_409_and_string_422() -> None:
    text = README.read_text(encoding="utf-8")
    sentence = next(s for s in text.split("\n") if "Errors come back as" in s)
    assert "`409`" in sentence
    assert "url: Field required" in sentence


def test_readme_explains_reaching_the_ui_from_another_device() -> None:
    text = README.read_text(encoding="utf-8")
    assert "127.0.0.1" in text
    assert "docker-compose.override.yml" in text
    assert "ports: !override" in text
    assert '"28080:80"' in text


def test_readme_limitations_match_follow_ups() -> None:
    text = README.read_text(encoding="utf-8")
    assert "Each question stands alone" not in text
    limits = text.split("### Known limits", 1)[1].split("\n## ", 1)[0]
    assert "Follow up" in limits
    assert "does not see the previous" in limits
