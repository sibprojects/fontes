#!/usr/bin/env bash
# End-to-end smoke test of a running stack: health, upload, ingestion through the worker
# (parse, chunk, embed with Ollama, store), the stored chunks, then one question through
# POST /ask (SSE) and its entry in the history.
# Usage: scripts/smoke.sh [base-url] [ui-url]   (defaults http://127.0.0.1:8000 and
# http://127.0.0.1:28080). Needs curl, grep, sed.
set -euo pipefail

BASE="${1:-http://127.0.0.1:8000}"
UI="${2:-http://127.0.0.1:28080}"
# The first embedding loads the model into memory, which can take a while on CPU.
TIMEOUT_SECONDS=180
# The first answer also loads the chat model.
ASK_TIMEOUT_SECONDS=300

echo "health: $(curl -fsS "$BASE/health")"

# The UI is served, and its /api proxy reaches the API.
if [[ "$(curl -fsS "$UI/")" != *'<div id="root">'* ]]; then
  echo "the UI at $UI/ did not serve the app" >&2
  exit 1
fi
echo "ui proxy health: $(curl -fsS "$UI/api/health")"

cd "$(mktemp -d)"  # a relative path also works for the Windows build of curl
file=smoke.md
# A random line, so the upload is never deduplicated against an earlier run.
line="$(date +%s)-$RANDOM$RANDOM"
printf '# Smoke test\n\n%s\n' "$line" > "$file"
created="$(curl -fsS -F "file=@$file;type=text/markdown" "$BASE/documents")"
id="$(printf '%s' "$created" | sed -n 's/.*"id":"\([^"]*\)".*/\1/p')"
if [[ -z "$id" ]]; then
  echo "upload returned no id: $created" >&2
  exit 1
fi
echo "uploaded $id"

status=unknown
deadline=$((SECONDS + TIMEOUT_SECONDS))
while ((SECONDS < deadline)); do
  doc="$(curl -fsS "$BASE/documents" | grep -o "\"id\":\"$id\"[^}]*" || true)"
  status="$(printf '%s' "$doc" | sed -n 's/.*"status":"\([a-z]*\)".*/\1/p')"
  case "$status" in
    ready)
      echo "document $id is ready after $((SECONDS))s"
      chunks="$(curl -fsS "$BASE/documents/$id/chunks")"
      if [[ "$chunks" != *'"ordinal":0'* ]]; then
        echo "document $id is ready but has no chunks: $chunks" >&2
        exit 1
      fi
      echo "chunks: $chunks"
      break
      ;;
    failed)
      echo "document $id failed: $(printf '%s' "$doc" | sed -n 's/.*"error":\(.*\),"attempts".*/\1/p')" >&2
      exit 1
      ;;
  esac
  sleep 1
done
if [[ "$status" != ready ]]; then
  echo "document $id is still '${status:-missing}' after ${TIMEOUT_SECONDS}s" >&2
  exit 1
fi

# Ask about the random line. Any answer will do: this checks the wiring (embed, search, stream
# from the chat model, verify, store), not the answer. The question names a line of the document
# just uploaded, so a working stack finds it and asks the model. A refusal from the model is a
# valid not_found; a stored answer with no provider means the model was never asked.
question="What does the smoke test say about $line?"
echo "asking: $question"
answer="$(curl -fsS -N --max-time "$ASK_TIMEOUT_SECONDS" -H 'content-type: application/json' \
  -d "{\"question\":\"$question\"}" "$BASE/ask")"
echo "$answer"
if [[ "$answer" == *'event: error'* || "$answer" != *'event: verdict'* ]]; then
  echo "asking did not end with a verdict" >&2
  exit 1
fi
question_id="$(printf '%s' "$answer" | sed -n 's/.*"question_id": "\([^"]*\)".*/\1/p')"
if [[ -z "$question_id" ]]; then
  echo "the verdict has no question_id" >&2
  exit 1
fi
stored="$(curl -fsS "$BASE/questions/$question_id")"
if [[ "$stored" == *'"provider":null'* ]]; then
  echo "the chat model was never asked (no provider on the stored answer)" >&2
  exit 1
fi
history="$(curl -fsS "$BASE/questions")"
if [[ "$history" != *"$question"* ]]; then
  echo "the question is missing from history: $history" >&2
  exit 1
fi
echo "history has the question"
