#!/usr/bin/env bash
# Start (or stop) every backend service on the host with uvicorn.
#
#   scripts/run_services.sh          start all services, logs in .run/logs/
#   scripts/run_services.sh --stop   stop the services started by this script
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

if [[ "${1:-}" == "--stop" ]]; then
  stop_all
  exit 0
fi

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
# Services this platform does not ship. Point them at the discard port so a
# leftover route can never reach a process from another stack.
for name in POSITION_SIZING LIVE_EXECUTION FEATURE_ENGINE CHART_BOT RECONCILIATION; do
  export "SERVICE_URL_${name}=http://127.0.0.1:9"
done
export RISK_ENGINE_PORTFOLIO_STATE_URL="http://localhost:$(port 8017)"
export PORTFOLIO_WATCHDOG_RISK_ENGINE_URL="http://localhost:$(port 8006)"
export BACKTEST_ENGINE_STRATEGY_REGISTRY_URL="http://localhost:$(port 8012)"
export LLM_RESEARCH_MARKET_DATA_URL="http://localhost:$(port 8001)"
export API_GATEWAY_CORS_ORIGINS="[\"http://localhost:$(port 3000)\"]"
export PYTHONPATH="$(printf '%s:' "$ROOT"/apps/*/src "$ROOT"/libs/*/src)${PYTHONPATH:-}"

cd "$ROOT"
for entry in "${SERVICES[@]}"; do
  IFS='|' read -r name target base factory <<<"$entry"
  p="$(port "$base")"
  flags=()
  [[ "$factory" == "1" ]] && flags+=(--factory)
  "$ROOT/.venv/bin/uvicorn" "$target" ${flags[@]+"${flags[@]}"} --host 127.0.0.1 --port "$p" --log-level info \
    >"$LOG_DIR/$name.log" 2>&1 &
  echo $! >"$PID_DIR/$name.pid"
  echo "started $name on :$p"
done
