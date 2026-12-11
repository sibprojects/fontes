# Deploying the public demo

The demo is `docker-compose.yml` plus `docker-compose.demo.yml`: Caddy serves HTTPS, the app is read-only, and `qwen2.5:3b` answers on the server's CPU. No API key is needed. Nothing here is needed to run Fontes locally.

## Steps

1. **A server.** A VPS with x86, 4 vCPUs and 8 GB of RAM (the two models are kept loaded, and the answers run on the CPU), and Docker with Compose 2.24 or later (the overlay uses `!reset`).
2. **DNS.** An A record for your domain pointing at the server, and no AAAA record: Docker's userland proxy hides an IPv6 visitor's address behind the gateway address, so all IPv6 visitors would share one per-visitor bucket. Ports 80 and 443 must be open: Caddy needs them to get its certificate.
3. **The code and the settings.** On the server:

   ```bash
   git clone https://github.com/sibprojects/fontes.git && cd fontes
   cp .env.demo.example .env
   ```

   Edit `.env`: the domain and two passwords (letters and digits only, they go into URLs). `.env` is not committed. The passwords apply only when the Postgres and RabbitMQ volumes are first created; changing them later needs `down -v` (add the same `-f` files), which wipes the demo data, harmless because `seed` loads it again on the next `up`. It also wipes the `ollama` volume, so the models are downloaded again on that `up`.
4. **Start it.**

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d
   ```

   The first start downloads `bge-m3` and `qwen2.5:3b` (about 3.1 GB together) and builds the images, so it takes a while. A visitor's answer starts in roughly 10-20 s on a small VPS, and one answer is written at a time.
5. **Check.** `docker compose -f docker-compose.yml -f docker-compose.demo.yml logs seed` should show the two sample documents as `seeded`. Then open `https://<your domain>`: the banner, the suggested questions and both documents as `ready`.
6. **Update.** `git pull`, then the same command with `--build` added (`up -d --build`). It rebuilds `migrate` and `frontend`; `seed` runs again and adds nothing.

   Seeding skips a file whose content is already there (by content hash), not by name. If a sample is edited, the next `up` adds the new version next to the old one. To replace a sample, delete the old document, for example with `down -v` and `up`.
7. **Backups.** None needed: the demo holds no data worth keeping. Questions are deleted after `DEMO_RETENTION_DAYS`.

## Answering with Claude instead

In `.env`, uncomment `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY`, then run the `up -d` command again. The key never leaves the server. The chat model is then not downloaded. If the demo was already running, `qwen2.5:3b` stays loaded in memory: free it by restarting `ollama` or with `docker compose -f docker-compose.yml -f docker-compose.demo.yml exec ollama ollama stop qwen2.5:3b`.

Set a spend limit: in the Anthropic Console, put a monthly spend limit on the workspace that holds the key. `DEMO_DAILY_QUESTIONS` caps the questions per day, but the limit is the hard stop. Claude Haiku 5.5 costs $0.10 per million input tokens and $0.50 per million output tokens. A typical question is about 3-5K input and a few hundred output tokens, roughly $0.001. The worst case per question is `CLAUDE_MAX_TOKENS` (4000) output tokens, $0.002, plus about 10K input tokens with follow-up history, $0.001: $0.003. Times `DEMO_DAILY_QUESTIONS` (300) that is $0.60 + $0.30, about $1 a day and about $30 a month at most. Size the monthly limit accordingly, for example $10 to $30.

## Why Caddy must stay as it is

In demo mode the api takes the first `X-Forwarded-For` entry as the visitor's address, to apply the per-visitor limits. nginx in the `frontend` container appends to the header it receives, so that is safe only if the first entry is real. Caddy, with no `trusted_proxies` in `deploy/Caddyfile`, replaces any `X-Forwarded-For` a visitor sends with the address it saw. Do not add `trusted_proxies`, and do not put another proxy in front of Caddy without rethinking this.
