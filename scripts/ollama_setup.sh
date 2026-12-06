#!/usr/bin/env bash
# Optional: get the LOCAL AI research layer working.
# Any OpenAI-compatible server works; this just does Ollama.
set -euo pipefail
MODEL="${1:-llama3.1}"

if ! command -v ollama >/dev/null; then
  echo "Installing Ollama…"
  curl -fsSL https://ollama.com/install.sh | sh
fi
ollama serve >/dev/null 2>&1 &
sleep 3
ollama pull "$MODEL"

cat <<TIP

Local model ready. Point the pipeline at it:

  export LOCAL_LLM_URL=http://localhost:11434/v1
  export LOCAL_LLM_MODEL=$MODEL
  python -m engine.run --sims 8000

The AI layer uses the local model FIRST and only falls back to a web model
if you also set OPENAI_API_KEY. Nothing is required for the site to publish.
TIP
