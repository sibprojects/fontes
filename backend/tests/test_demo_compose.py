"""The public-demo overlay: only Caddy is exposed, the api answers with a local model."""

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "docker-compose.demo.yml"
CADDYFILE = ROOT / "deploy" / "Caddyfile"
ENV_EXAMPLE = ROOT / ".env.demo.example"


class _Loader(yaml.SafeLoader):
    """Accepts Compose's `!reset` and `!override` tags by keeping the node's value."""


def _keep_value(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_Loader.add_constructor("!reset", _keep_value)
_Loader.add_constructor("!override", _keep_value)


def _services() -> dict[str, dict[str, Any]]:
    doc = yaml.load(OVERLAY.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506
    services: dict[str, dict[str, Any]] = doc["services"]
    return services


def test_only_caddy_publishes_ports() -> None:
    services = _services()
    for name in ("postgres", "rabbitmq", "ollama", "api", "frontend"):
        assert services[name]["ports"] == [], name
    assert "!reset []" in OVERLAY.read_text(encoding="utf-8")
    caddy = services["caddy"]
    assert caddy["image"].startswith("caddy:2.10@sha256:")
    assert caddy["ports"] == ["${DEMO_HTTP_PORT:-80}:80", "${DEMO_HTTPS_PORT:-443}:443"]
    assert "./deploy/Caddyfile:/etc/caddy/Caddyfile:ro" in caddy["volumes"]
    assert caddy["restart"] == "unless-stopped"
    assert caddy["depends_on"]["frontend"]["condition"] == "service_healthy"
    assert caddy["environment"]["DEMO_DOMAIN"] == "${DEMO_DOMAIN:?set it in .env}"


def test_api_runs_the_demo_on_a_local_model() -> None:
    env = _services()["api"]["environment"]
    assert env["DEMO_MODE"] == "true"
    assert env["LLM_PROVIDER"] == "${LLM_PROVIDER:-ollama}"
    assert env["CHAT_MODEL"] == "${CHAT_MODEL:-qwen2.5:3b}"
    assert env["LLM_MAX_TOKENS"] == "512"
    assert env["ANTHROPIC_API_KEY"] == "${ANTHROPIC_API_KEY:-}"
    assert env["CLAUDE_MODEL"] == "claude-haiku-5-5"
    assert env["CLAUDE_EFFORT"] == "low"
    assert env["CLAUDE_MAX_TOKENS"] == "4000"
    assert env["QUESTION_MAX_CHARS"] == "500"
    assert env["DEMO_DAILY_QUESTIONS"] == "${DEMO_DAILY_QUESTIONS:-300}"


def test_passwords_are_required() -> None:
    services = _services()
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD"] == (
        "${POSTGRES_PASSWORD:?set it in .env}"
    )
    assert services["rabbitmq"]["environment"]["RABBITMQ_DEFAULT_PASS"] == (
        "${RABBITMQ_PASSWORD:?set it in .env}"
    )
    for name in ("migrate", "api", "worker", "seed"):
        env = services[name]["environment"]
        assert "${POSTGRES_PASSWORD:?set it in .env}" in env["DATABASE_URL"], name
        if name != "migrate":
            assert "${RABBITMQ_PASSWORD:?set it in .env}" in env["RABBITMQ_URL"], name


def test_seed_mounts_the_samples_read_only() -> None:
    seed = _services()["seed"]
    assert seed["image"] == "fontes-backend"
    assert seed["command"] == ["python", "-m", "fontes.seed", "/samples"]
    assert "./docs/samples:/samples:ro" in seed["volumes"]
    assert "uploads:/data/uploads" in seed["volumes"]
    assert seed["environment"]["STORAGE_DIR"] == "/data/uploads"
    assert seed["restart"] == "no"
    assert seed["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert seed["depends_on"]["rabbitmq"]["condition"] == "service_healthy"


def test_embedding_model_stays_loaded() -> None:
    # Ollama unloads a model after 5 idle minutes; a visitor must not wait for bge-m3 to reload.
    assert _services()["ollama"]["environment"]["OLLAMA_KEEP_ALIVE"] == "-1"


def test_ollama_answers_one_question_at_a_time() -> None:
    env = _services()["ollama"]["environment"]
    assert env["OLLAMA_NUM_PARALLEL"] == "1"
    assert env["OLLAMA_MAX_LOADED_MODELS"] == "2"


def test_preloaded_model_has_the_context_the_api_asks_for() -> None:
    # `ollama run` preloads with the server default (4096). The api asks with LLM_NUM_CTX
    # (8192); a different context makes Ollama reload the model on the first question.
    env = _services()["ollama"]["environment"]
    base = yaml.load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"), Loader=_Loader)
    assert env["OLLAMA_CONTEXT_LENGTH"] == base["services"]["api"]["environment"]["LLM_NUM_CTX"]
    assert env["OLLAMA_CONTEXT_LENGTH"] == "${LLM_NUM_CTX:-8192}"


def test_embedding_model_is_loaded_after_the_pull() -> None:
    # Otherwise the first question pays for loading bge-m3 before the search can run.
    command = " ".join(_services()["ollama-pull"]["command"])
    assert "ollama pull bge-m3" in command
    # A failed warm-up must not fail the pull: the worker waits for it to succeed.
    assert "ollama pull bge-m3 && { ollama run bge-m3 warm > /dev/null || true; }" in command


def test_every_ollama_start_preloads_the_models() -> None:
    # The one-shot pulls do not run again after a host reboot or an Ollama restart, so the
    # ollama service itself loads the models that are already downloaded.
    ollama = _services()["ollama"]
    assert ollama["entrypoint"] == ["sh", "-c"]
    assert ollama["environment"]["CHAT_MODEL"] == "${CHAT_MODEL:-qwen2.5:3b}"
    assert ollama["environment"]["LLM_PROVIDER"] == "${LLM_PROVIDER:-ollama}"
    command = " ".join(ollama["command"])
    serve = command.index("ollama serve &")
    wait_for_server = command.index("until ollama list >/dev/null 2>&1; do sleep 1; done")
    embed = command.index("ollama show bge-m3 >/dev/null 2>&1 &&")
    assert serve < wait_for_server < embed
    assert "{ ollama run bge-m3 warm >/dev/null || true; }" in command
    # Only models already present, so the first start does not race the one-shot pulls.
    assert 'ollama show $${CHAT_MODEL} >/dev/null 2>&1 && { ollama run $${CHAT_MODEL} ""' in command
    assert '[ "$${LLM_PROVIDER}" = claude ] ||' in command
    assert command.rstrip().endswith("wait")


def test_chat_model_is_pulled_and_loaded() -> None:
    pull = _services()["ollama-pull-chat"]
    assert "profiles" not in pull
    assert pull["environment"]["CHAT_MODEL"] == "${CHAT_MODEL:-qwen2.5:3b}"
    assert pull["environment"]["LLM_PROVIDER"] == "${LLM_PROVIDER:-ollama}"
    command = " ".join(pull["command"])
    assert '[ "$${LLM_PROVIDER}" = claude ] ||' in command
    assert "ollama pull" in command
    # Loading it after the pull spares the first visitor the wait.
    assert "ollama run $${CHAT_MODEL}" in command


def test_every_service_has_a_memory_limit() -> None:
    services = _services()
    for name in (
        "postgres",
        "rabbitmq",
        "ollama",
        "migrate",
        "api",
        "worker",
        "frontend",
        "caddy",
        "seed",
        "ollama-pull-chat",
    ):
        assert re.fullmatch(r"\d+[mg]", str(services[name]["mem_limit"])), name


def test_caddy_does_not_trust_forwarded_headers_and_streams() -> None:
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "trusted_proxies" not in text
    assert "flush_interval -1" in text
    assert "{$DEMO_DOMAIN}" in text
    assert "reverse_proxy frontend:80" in text


def test_env_example_holds_no_secret() -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert not re.search(r"sk-ant-.{4}", text)
    for name in (
        "DEMO_DOMAIN",
        "POSTGRES_PASSWORD",
        "RABBITMQ_PASSWORD",
        "DEMO_DAILY_QUESTIONS",
    ):
        assert re.search(rf"^{name}=", text, re.M), name


def test_env_example_needs_no_key() -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert not re.search(r"^ANTHROPIC_API_KEY=", text, re.M)


def test_long_running_services_restart_and_one_shots_do_not() -> None:
    services = _services()
    base = yaml.load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"), Loader=_Loader)

    def restart(name: str) -> str | None:
        merged = {**base["services"].get(name, {}), **services.get(name, {})}
        value: str | None = merged.get("restart")
        return value

    for name in ("postgres", "rabbitmq", "ollama", "api", "worker", "frontend", "caddy"):
        assert restart(name) == "unless-stopped", name
    for name in ("migrate", "ollama-pull", "ollama-pull-chat", "seed"):
        assert restart(name) in (None, "no"), name
