#!/usr/bin/env bash
# Start (or stop) every backend service on the host with uvicorn.
#
#   scripts/run_services.sh               start all services, logs in .run/logs/
#   scripts/run_services.sh --stop        stop the services started by this script
#   scripts/run_services.sh --foreground  supervise: (re)start all services, stay
#                                         in the foreground, restart any service
#                                         that exits, stop them all on SIGTERM
#
# --foreground is for a process supervisor such as launchd or systemd. To
# restart one supervised service (e.g. after a code change), kill its pid
# (.run/pids/<name>.pid); it comes back within SUPERVISE_INTERVAL_S. A service
# that keeps exiting is retried at most once per RESTART_BACKOFF_S. A port held
# by a process this script did not start is reported, not fought over.
# Written for bash 3.2 (macOS /bin/bash): no associative arrays, no wait -n.
#
# PORT_OFFSET (default 0) shifts every service port, e.g. PORT_OFFSET=10000
# runs market-data-svc on 18001. Inter-service URLs follow the offset, so a
# shifted stack never talks to another one running on the default ports.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT/.run"
LOG_DIR="$RUN_DIR/logs"
PID_DIR="$RUN_DIR/pids"
mkdir -p "$LOG_DIR" "$PID_DIR"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

OFFSET="${PORT_OFFSET:-0}"
SUPERVISE_INTERVAL_S="${SUPERVISE_INTERVAL_S:-5}"
RESTART_BACKOFF_S="${RESTART_BACKOFF_S:-30}"
port() { echo $(( $1 + OFFSET )); }

# name | uvicorn target | base port | factory (1 = --factory)
SERVICES=(
  "market-data-svc|market_data_svc.main:app|8001|0"
  "risk-engine-svc|risk_engine_svc.main:app|8006|0"
  "paper-execution-svc|paper_execution_svc.main:app|8008|0"
  "evaluation-svc|evaluation_svc.main:app|8009|0"
  "promotion-svc|promotion_svc.main:app|8011|0"
  "strategy-registry-svc|strategy_registry_svc.main:app|8012|0"
  "backtest-engine-svc|backtest_engine_svc.main:app|8013|0"
  "audit-svc|audit_svc.main:app|8014|0"
  "api-gateway|api_gateway.main:app|8016|0"
  "portfolio-state-svc|portfolio_state_svc.main:app|8017|0"
  "notification-svc|notification_svc.main:app|8019|0"
  "llm-research-svc|llm_research_svc.main:app|8020|0"
  "narrative-svc|narrative_svc.api:build_app_from_env|8080|1"
  "advisor-agent|advisor_agent.cli:build_app_from_env|8021|1"
  "strategy-runner-svc|strategy_runner_svc.main:app|8022|0"
)

stop_all() {
  for pidfile in "$PID_DIR"/*.pid; do
    [[ -e "$pidfile" ]] || continue
    pid="$(cat "$pidfile")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" && echo "stopped $(basename "$pidfile" .pid) ($pid)"
    fi
    rm -f "$pidfile"
  done
}


# Inter-service URLs, shifted with the services.
export SERVICE_URL_RISK_ENGINE="http://localhost:$(port 8006)"
export SERVICE_URL_STRATEGY_REGISTRY="http://localhost:$(port 8012)"
export SERVICE_URL_PAPER_EXECUTION="http://localhost:$(port 8008)"
export SERVICE_URL_PORTFOLIO_STATE="http://localhost:$(port 8017)"
export SERVICE_URL_MARKET_DATA="http://localhost:$(port 8001)"
export SERVICE_URL_EVALUATION="http://localhost:$(port 8009)"
export SERVICE_URL_BACKTEST_ENGINE="http://localhost:$(port 8013)"
export SERVICE_URL_LLM_RESEARCH="http://localhost:$(port 8020)"
export SERVICE_URL_AUDIT="http://localhost:$(port 8014)"
export SERVICE_URL_NOTIFICATION="http://localhost:$(port 8019)"
export SERVICE_URL_PROMOTION="http://localhost:$(port 8011)"
export SERVICE_URL_NARRATIVE="http://localhost:$(port 8080)"
export SERVICE_URL_ADVISOR="http://localhost:$(port 8021)"
export SERVICE_URL_STRATEGY_RUNNER="http://localhost:$(port 8022)"
export STRATEGY_RUNNER_STRATEGY_REGISTRY_URL="http://localhost:$(port 8012)"
export STRATEGY_RUNNER_MARKET_DATA_URL="http://localhost:$(port 8001)"
export STRATEGY_RUNNER_PORTFOLIO_STATE_URL="http://localhost:$(port 8017)"
export STRATEGY_RUNNER_RISK_ENGINE_URL="http://localhost:$(port 8006)"
export RISK_ENGINE_PORTFOLIO_STATE_URL="http://localhost:$(port 8017)"
export PORTFOLIO_WATCHDOG_RISK_ENGINE_URL="http://localhost:$(port 8006)"
export BACKTEST_ENGINE_STRATEGY_REGISTRY_URL="http://localhost:$(port 8012)"
export PROMOTION_STRATEGY_REGISTRY_URL="http://localhost:$(port 8012)"
export PROMOTION_BACKTEST_ENGINE_URL="http://localhost:$(port 8013)"
export LLM_RESEARCH_MARKET_DATA_URL="http://localhost:$(port 8001)"
export API_GATEWAY_CORS_ORIGINS="[\"http://localhost:$(port 3000)\"]"
export PYTHONPATH="$(printf '%s:' "$ROOT"/apps/*/src "$ROOT"/libs/*/src)${PYTHONPATH:-}"

start_one() {
  local name target base factory p
  IFS='|' read -r name target base factory <<<"$1"
  p="$(port "$base")"
  local flags=()
  [[ "$factory" == "1" ]] && flags+=(--factory)
  "$ROOT/.venv/bin/uvicorn" "$target" ${flags[@]+"${flags[@]}"} --host 127.0.0.1 --port "$p" --log-level info \
    >>"$LOG_DIR/$name.log" 2>&1 &
  echo $! >"$PID_DIR/$name.pid"
  echo "$(date -u +%FT%TZ) started $name on :$p (pid $!)"
}

is_running() {
  local pidfile="$PID_DIR/$1.pid"
  [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null
}

# The pid listening on 127.0.0.1:<port>, or nothing. A listener this script did
# not start (left over from an earlier run) would make every restart fail with
# "address already in use" while it keeps serving old code.
port_holder() {
  lsof -nP -t -iTCP:"$1" -sTCP:LISTEN 2>/dev/null | head -n 1 || true
}

# How often a held port is reported, so the log says it without filling up.
HELD_PORT_REPORT_S="${HELD_PORT_REPORT_S:-3600}"

supervise() {
  local restart_dir="$RUN_DIR/restarts" entry name now last base holder
  mkdir -p "$restart_dir"
  # Wait for the services to finish their graceful shutdown before exiting:
  # a supervisor kills whatever is left of the job once this shell is gone.
  trap 'echo "$(date -u +%FT%TZ) stopping"; stop_all; wait; exit 0' TERM INT
  while true; do
    for entry in "${SERVICES[@]}"; do
      name="${entry%%|*}"
      is_running "$name" && continue
      now="$(date +%s)"
      base="$(echo "$entry" | cut -d'|' -f3)"
      holder="$(port_holder "$(port "$base")")"
      if [[ -n "$holder" ]]; then
        last="$(cat "$restart_dir/$name.held" 2>/dev/null || echo 0)"
        if (( now - last >= HELD_PORT_REPORT_S )); then
          echo "$(date -u +%FT%TZ) $name is not running but :$(port "$base") is held by pid $holder," \
            "which this supervisor did not start; it may serve old code. Kill it to let $name restart."
          echo "$now" >"$restart_dir/$name.held"
        fi
        continue
      fi
      last="$(cat "$restart_dir/$name" 2>/dev/null || echo 0)"
      if (( now - last >= RESTART_BACKOFF_S )); then
        echo "$(date -u +%FT%TZ) $name is not running; restarting"
        echo "$now" >"$restart_dir/$name"
        start_one "$entry"
      fi
    done
    # Backgrounded so a SIGTERM is handled at once, not after the sleep.
    sleep "$SUPERVISE_INTERVAL_S" &
    wait $! || true
  done
}

main() {
  if [[ "${1:-}" == "--stop" ]]; then
    stop_all
    exit 0
  fi
  cd "$ROOT"
  if [[ "${1:-}" == "--foreground" ]]; then
    stop_all
    for entry in "${SERVICES[@]}"; do
      start_one "$entry"
    done
    supervise
  fi

  for entry in "${SERVICES[@]}"; do
    start_one "$entry"
  done
}

# Sourced (by a test) it only defines the functions; run, it starts the services.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
