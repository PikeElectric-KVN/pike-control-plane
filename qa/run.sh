#!/usr/bin/env bash
# KBase QA runner — POSIX counterpart to run.ps1.
# Each phase is fail-soft (set +e) so the aggregated summary still produces.

set -u
QA_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$QA_ROOT/.." && pwd)"
RESULTS_DIR="$QA_ROOT/results/latest"
BACKEND_DIR="$REPO_ROOT/backend"
FRONTEND_DIR="$REPO_ROOT/frontend"

PHASE="${1:-all}"
SKIP_SERVICES="${SKIP_SERVICES:-0}"

mkdir -p "$RESULTS_DIR"

declare -A PHASE_STATUS

header() { echo; echo "── $1 ──"; }
record() { PHASE_STATUS["$1"]=$2; }

# One interpreter for every QA-owned python step (deps install, locust,
# summarize.py). Resolved explicitly rather than taken from PATH: the backend's
# own .venv is usually active in the shell this gets run from and sits ahead of
# the real interpreter while containing neither pip nor locust, so the phase
# fails with "No module named locust" and reads as a missing dependency rather
# than as the wrong python. Set QA_PYTHON to override. The backend's own steps
# go through `uv run --project backend` and are unaffected.
resolve_qa_python() {
  if [ -n "${QA_PYTHON:-}" ]; then echo "$QA_PYTHON"; return; fi
  local p
  while read -r p; do
    case "$p" in "$REPO_ROOT"/*/.venv/*) continue ;; esac
    "$p" -c 'import pip' >/dev/null 2>&1 && { echo "$p"; return; }
  done < <(command -v -a python3 python 2>/dev/null)
  echo "No python with pip outside the repo venvs — falling back to PATH" >&2
  echo python
}
QA_PYTHON_BIN="$(resolve_qa_python)"

export DATABASE_URL="postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test"
export SECRET_KEY="qa-secret-key-not-for-production"
export ALGORITHM="HS256"
export ACCESS_TOKEN_EXPIRE_MINUTES=60
export SUPER_ADMIN_EMAILS="superadmin@test.com"
export AZURE_KEYVAULT_URL=""
# Set PLAYWRIGHT_PORT when 3000 is taken by something else on the machine.
# playwright.config.ts starts vite on it with --strictPort and points baseURL at
# it, so the suite can never silently run against a foreign server on 3000.
export PLAYWRIGHT_PORT="${PLAYWRIGHT_PORT:-3000}"
export FRONTEND_URL="http://localhost:${PLAYWRIGHT_PORT}"
export BACKEND_URL="http://localhost:8000"

phase_deps() {
  header deps
  (cd "$BACKEND_DIR" && uv sync --group dev); record deps-backend $?
  "$QA_PYTHON_BIN" -m pip install -r "$QA_ROOT/requirements.txt" --quiet; record deps-python $?
  (cd "$FRONTEND_DIR" && (test -d node_modules || npm ci) && npx playwright install --with-deps chromium); record deps-frontend $?
}

phase_services() {
  header services
  [ "$SKIP_SERVICES" = "1" ] && { echo "skipped"; return; }
  (cd "$REPO_ROOT" && docker compose up -d postgres) ; record services-up $?
  # Wait for health
  for i in $(seq 1 30); do
    h=$(docker inspect --format '{{.State.Health.Status}}' "$(docker compose ps -q postgres)" 2>/dev/null || echo none)
    [ "$h" = "healthy" ] && break
    sleep 2
  done
  docker compose exec -T postgres psql -U pikeadmin -d pikedb -c "CREATE DATABASE pike_test;" >/dev/null 2>&1 || true
  (cd "$BACKEND_DIR" && uv run alembic upgrade head); record migrations $?
}

phase_backend() {
  header backend
  (cd "$REPO_ROOT" && "$QA_PYTHON_BIN" -m pytest qa/automation/backend/modules qa/automation/backend/services \
    --rootdir=qa \
    -c qa/pyproject.toml \
    --junitxml="$RESULTS_DIR/backend-junit.xml" \
    --html="$RESULTS_DIR/backend-report.html" \
    --self-contained-html \
    --tb=short -v); record backend $?
}

phase_evals() {
  header evals
  # Opt-in, and deliberately absent from `all` below: each brief runs the real
  # App Builder agent against a real model, so this phase costs API money and
  # does nothing without ANTHROPIC_API_KEY (it skips cleanly rather than
  # failing). See qa/automation/evals/README.md.
  #
  # The backend's uv environment rather than $QA_PYTHON_BIN, unlike every other
  # pytest phase: the judge metric needs `deepeval`, which is a backend dev
  # dependency and so lives in backend/.venv — the one place resolve_qa_python
  # deliberately refuses to look.
  (cd "$REPO_ROOT" && uv run --project backend python -m pytest qa/automation/evals \
    --rootdir=qa \
    -c qa/pyproject.toml \
    --junitxml="$RESULTS_DIR/evals-junit.xml" \
    --tb=short -v); record evals $?
  # No --html: pytest-html is a qa/requirements.txt package, not a backend one,
  # and junit is what summarize.py reads anyway.
}

phase_e2e() {
  header e2e
  # The backend tier drops the public schema on teardown, so pike_test is
  # usually empty by the time this phase runs. Migrating here keeps it out of
  # the server's startup lifespan, where it would blow the health wait below.
  (cd "$BACKEND_DIR" && uv run alembic upgrade head); record e2e-migrations $?

  # Start backend in background
  # --env-file: see qa/qa.env. Unnecessary on POSIX, where `export X=""` works,
  # but kept identical to run.ps1 so both runners start the same server.
  (cd "$BACKEND_DIR" && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file "$QA_ROOT/qa.env") &
  BACKEND_PID=$!

  for i in $(seq 1 90); do
    curl -sf http://127.0.0.1:8000/health >/dev/null && break || sleep 2
  done

  # No --reporter flag on purpose: it replaces the whole list in
  # playwright.config.ts, which would drop the JSON file summarize.py reads.
  (cd "$FRONTEND_DIR" && CI=true VITE_API_BASE_URL=http://127.0.0.1:8000/api/v1 \
     PLAYWRIGHT_HTML_REPORT="$RESULTS_DIR/e2e-report" \
     PLAYWRIGHT_JSON_REPORT="$RESULTS_DIR/e2e-results.json" \
     npx playwright test --config "$QA_ROOT/automation/e2e/playwright.config.ts"); record e2e $?

  kill "$BACKEND_PID" >/dev/null 2>&1 || true
}

phase_security() {
  header security
  (cd "$REPO_ROOT" && "$QA_PYTHON_BIN" -m pytest qa/automation/security \
    --rootdir=qa \
    -c qa/pyproject.toml \
    --junitxml="$RESULTS_DIR/security-junit.xml" \
    --html="$RESULTS_DIR/security-report.html" \
    --self-contained-html \
    --tb=short -v); record security $?
}

phase_performance() {
  header performance
  (cd "$BACKEND_DIR" && uv run alembic upgrade head); record performance-migrations $?
  (cd "$REPO_ROOT" && "$QA_PYTHON_BIN" -m locust \
    -f qa/automation/performance/locustfile.py \
    --headless -u 10 -r 2 -t 30s \
    --host http://127.0.0.1:8000 \
    --html "$RESULTS_DIR/performance-report.html" \
    --csv "$RESULTS_DIR/performance-stats"); record performance $?
}

phase_summarize() {
  header summarize
  "$QA_PYTHON_BIN" "$QA_ROOT/scripts/summarize.py" --results "$RESULTS_DIR"; record summarize $?
}

case "$PHASE" in
  deps)        phase_deps ;;
  services)    phase_services ;;
  backend)     phase_backend ;;
  evals)       phase_evals ;;
  e2e)         phase_e2e ;;
  security)    phase_security ;;
  performance) phase_performance ;;
  summarize)   phase_summarize ;;
  all)
    phase_deps
    phase_services
    phase_backend
    phase_e2e
    phase_security
    phase_performance
    phase_summarize
    ;;
esac

header "phase summary"
for k in "${!PHASE_STATUS[@]}"; do
  printf "  %-18s exit %s\n" "$k" "${PHASE_STATUS[$k]}"
done
