#!/usr/bin/env bash
# FlowGuard — start backend + frontend
#
# The backend loads ae_history_detailed.csv at startup and replays it
# automatically — no separate replay process, no internet, no ML models needed.
#
# Usage:
#   ./run.sh                   # default: 20s per step
#   REPLAY_INTERVAL=10 ./run.sh  # faster replay (10s per 15-min step)
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
export REPLAY_INTERVAL="${REPLAY_INTERVAL:-20}"

echo "=== FlowGuard startup ==="
echo "  Replay interval: ${REPLAY_INTERVAL}s per 15-min historical step"
echo "  Data: data/raw/ae_history_detailed.csv (local, no internet needed)"
echo ""

# ── 1. Backend ───────────────────────────────────────────────────────────────
echo "[1/2] Backend  (FastAPI :8000, loads CSV + starts replay)..."
cd "$ROOT/backend"
source .venv/bin/activate 2>/dev/null || true
nohup uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  > /tmp/flowguard_backend.log 2>&1 &
BACKEND_PID=$!
echo "  PID $BACKEND_PID  —  http://127.0.0.1:8000/health"
echo "  Logs: tail -f /tmp/flowguard_backend.log"

# Wait for backend to finish loading the CSV before opening the browser
echo "  Waiting for CSV load..."
for i in $(seq 1 30); do
  sleep 2
  STATUS=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health 2>/dev/null || echo "000")
  if [ "$STATUS" = "200" ]; then
    echo "  Backend ready."
    break
  fi
done

# ── 2. Frontend ──────────────────────────────────────────────────────────────
echo "[2/2] Frontend  (Next.js :3000)..."
cd "$ROOT/frontend"
npm run dev
