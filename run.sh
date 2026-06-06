#!/usr/bin/env bash
# FlowGuard — start all three services
# Usage: ./run.sh [--start "D/M/YYYY H:MMAM"]
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
START="${1:-9/4/2026 7:00AM}"   # default: 9 Apr 2026 07:00, a nice morning→evening arc

echo "=== FlowGuard startup ==="
echo "  Replay start: $START"
echo ""

# ── 1. Historical replay loop ────────────────────────────────────────────────
echo "[1/3] Historical replay  (one 15-min step every 3 min)..."
cd "$ROOT"
nohup python scripts/replay_history.py \
  --start    "$START" \
  --interval 180 \
  > /tmp/flowguard_replay.log 2>&1 &
echo "  PID $!  —  tail -f /tmp/flowguard_replay.log"

# ── 2. Backend ───────────────────────────────────────────────────────────────
echo "[2/3] Backend  (FastAPI :8000)..."
cd "$ROOT/backend"
source .venv/bin/activate 2>/dev/null || true
nohup uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload \
  > /tmp/flowguard_backend.log 2>&1 &
echo "  PID $!  —  http://127.0.0.1:8000/forecast"

sleep 5   # let first inference run complete before browser opens

# ── 3. Frontend ──────────────────────────────────────────────────────────────
echo "[3/3] Frontend  (Next.js :3000)..."
cd "$ROOT/frontend"
npm run dev
