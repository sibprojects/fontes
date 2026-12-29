"""Settings the README tells users to tune must actually reach the api container."""

import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"

TUNABLE = [
    "CHAT_MODEL",
    "LLM_TIMEOUT_SECONDS",
    "LLM_NUM_CTX",
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "ASK_TOP_K",
    "ASK_MIN_SCORE",
    "QUESTION_MAX_CHARS",
    "ASK_FOLLOW_UP_TURNS",
    "DEMO_MODE",
    "DEMO_IP_PER_MINUTE",
    "DEMO_IP_PER_DAY",
    "DEMO_DAILY_QUESTIONS",
    "DEMO_RETENTION_DAYS",
]


def _service(name: str) -> str:
    text = COMPOSE.read_text(encoding="utf-8")
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S|\Z)", text, re.M | re.S)
    assert match, name
    return match.group(1)


def test_api_forwards_every_ask_setting() -> None:
    api = _service("api")
    missing = [n for n in TUNABLE if not re.search(rf"^\s+{n}: \${{{n}(:-[^}}]*)?}}", api, re.M)]
    assert missing == []


def test_frontend_proxies_api_without_buffering() -> None:
    frontend = _service("frontend")
    assert "build: ./frontend" in frontend
    assert '"127.0.0.1:28080:80"' in frontend
    conf = (COMPOSE.parent / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    # The api's address is looked up per request through Docker's DNS, so a recreated api
    # container (new IP) is found again; the /api prefix is stripped, as the Vite proxy does.
    assert "resolver 127.0.0.11" in conf
    assert "set $api http://api:8000;" in conf
    assert "rewrite ^/api/(.*)$ /$1 break;" in conf
    assert "proxy_pass $api;" in conf
    # SSE tokens must reach the browser as they are written.
    assert "proxy_buffering off;" in conf
    # Above the 20 MiB upload limit, so a too-large file gets the API's JSON 413.
    body = re.search(r"client_max_body_size\s+(\d+)m;", conf)
    assert body
    assert int(body[1]) > 20


def test_frontend_index_is_revalidated() -> None:
    conf = (COMPOSE.parent / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    # index.html names the hashed assets of one build; a cached copy after a rebuild points
    # at files that no longer exist and the page is blank. Hashed assets may be cached.
    index = re.search(r"location = /index\.html \{(.*?)\}", conf, re.S)
    assert index
    assert 'add_header Cache-Control "no-cache";' in index[1]


def test_api_passes_the_provider_settings() -> None:
    api = _service("api")
    for line in [
        "LLM_PROVIDER: ${LLM_PROVIDER:-ollama}",
        "ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}",
        "CLAUDE_MODEL: ${CLAUDE_MODEL:-claude-opus-5-5}",
        "CLAUDE_EFFORT: ${CLAUDE_EFFORT:-low}",
        "CLAUDE_MAX_TOKENS: ${CLAUDE_MAX_TOKENS:-8000}",
    ]:
        assert line in api, line


def test_chat_model_is_not_pulled_for_claude() -> None:
    # Under Claude the ~4.7 GB chat model is never used.
    pull = _service("ollama-pull-chat")
    assert "LLM_PROVIDER: ${LLM_PROVIDER:-ollama}" in pull
    assert '[ "$${LLM_PROVIDER}" = claude ] || ollama pull $${CHAT_MODEL}' in pull


def test_worker_waits_for_the_embedding_model_only() -> None:
    # The worker needs bge-m3 only; the chat model keeps downloading while documents ingest.
    pull = _service("ollama-pull")
    assert "ollama pull bge-m3" in pull
    assert "CHAT_MODEL" not in pull
    worker = _service("worker")
    assert re.search(r"^      ollama-pull:$", worker, re.M)
    assert "ollama-pull-chat" not in worker
    assert "ollama-pull-chat" not in _service("api")


def test_ci_pulls_the_chat_model_before_the_smoke_test() -> None:
    # Nothing depends on ollama-pull-chat, so `up ... api worker frontend` never starts it.
    ci = (COMPOSE.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    pull = ci.index("run: docker compose run --rm ollama-pull-chat")
    assert ci.index("run: docker compose up -d --build --wait") < pull
    assert pull < ci.index("run: scripts/smoke.sh")


def test_smoke_fails_when_the_model_is_never_asked() -> None:
    smoke = (COMPOSE.parent / "scripts" / "smoke.sh").read_text(encoding="utf-8")
    lines = smoke.splitlines()
    (i,) = [n for n, line in enumerate(lines) if '"provider":null' in line]
    assert "exit 1" in "\n".join(lines[i : i + 4])


def test_smoke_checks_the_model_was_asked_not_the_label() -> None:
    # A refusal by the model is a valid not_found; only a null provider means it was never asked.
    smoke = (COMPOSE.parent / "scripts" / "smoke.sh").read_text(encoding="utf-8")
    assert "/questions/$question_id" in smoke
    assert '"provider":null' in smoke
    assert '"label": "not_found"' not in smoke


def test_ask_min_score_default() -> None:
    assert "ASK_MIN_SCORE: ${ASK_MIN_SCORE:-0.42}" in _service("api")


def test_worker_has_a_stop_grace_period() -> None:
    assert re.search(r"^    stop_grace_period: 30s$", _service("worker"), re.M)


def test_host_ports_bind_localhost_only() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    entries = re.findall(
        r'^\s+- "([^"]+)"$',
        "\n".join(m for m in re.findall(r"^    ports:\n((?:      - .*\n)+)", text, re.M)),
        re.M,
    )
    assert entries
    for entry in entries:
        assert re.fullmatch(r"127\.0\.0\.1:\d+:\d+", entry), entry
    assert {int(e.split(":")[1]) for e in entries} == {25432, 25672, 15672, 11434, 8000, 28080}


ROOT = Path(__file__).resolve().parents[2]
PINNED = re.compile(r"^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$")


def _image_refs() -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    for name in ("docker-compose.yml", "docker-compose.demo.yml", ".github/workflows/ci.yml"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for ref in re.findall(r"^\s+image:\s*(\S+)\s*$", text, re.M):
            if ref != "fontes-backend":
                refs.append((name, ref))
    for name in ("backend/Dockerfile", "frontend/Dockerfile"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for ref in re.findall(r"^FROM\s+(\S+)", text, re.M):
            if ref != "build":
                refs.append((name, ref))
        for ref in re.findall(r"^COPY\s+(?:--\S+\s+)*--from=(\S+)", text, re.M):
            if ref != "build":
                refs.append((name, ref))
    return refs


def test_images_are_pinned_by_digest() -> None:
    refs = _image_refs()
    assert len(refs) == 13
    unpinned = [(f, r) for f, r in refs if not PINNED.fullmatch(r)]
    assert unpinned == []
