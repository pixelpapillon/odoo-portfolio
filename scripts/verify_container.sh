#!/usr/bin/env bash
set -euo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root_dir"

baseline_ref="${ODOO_BASELINE_REF:-ee3bf725cf3aeb1a8b0f5430d6b5943f5db458c4}"
baseline_dir="$(mktemp -d)"
evidence_dir="${ODOO_EVIDENCE_DIR:-.verification}"
mkdir -p "$evidence_dir"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-portfolio_verify_$$}"
export ODOO_DB_PASSWORD="${ODOO_DB_PASSWORD:-$(openssl rand -hex 24)}"
export ODOO_PORTFOLIO_DEMO_PASSWORD="${ODOO_PORTFOLIO_DEMO_PASSWORD:-$(openssl rand -hex 24)}"
export ODOO_HTTP_PORT="${ODOO_HTTP_PORT:-8069}"
export ODOO_ADDONS_DIR="$root_dir/addons"

cleanup() {
    docker compose logs --no-color > "$evidence_dir/compose.log" 2>&1 || true
    docker compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    rm -r "$baseline_dir"
}
trap cleanup EXIT

git archive "$baseline_ref" addons scripts/seed_demo.py | tar -x -C "$baseline_dir"
modules=estate_practice,estate_desk,stock_allocation_workbench
tags=/estate_practice,/estate_desk,/stock_allocation_workbench
docker compose up -d --wait db

# 在空库中跑回归，再另外用基线源码制造真实历史记录并执行升级。
docker compose run --rm -T --no-deps odoo --no-http --stop-after-init --without-demo=all \
    -d portfolio_clean -i "$modules" --test-tags "$tags" 2>&1 | tee "$evidence_dir/clean-install.log"
grep -Eq '0 failed, 0 error\(s\) of [1-9][0-9]* tests' "$evidence_dir/clean-install.log"

ODOO_ADDONS_DIR="$baseline_dir/addons" docker compose run --rm -T --no-deps \
    odoo --no-http --stop-after-init --without-demo=all -d odoo_portfolio -i "$modules" \
    2>&1 | tee "$evidence_dir/baseline-install.log"

export ODOO_PORTFOLIO_VERIFY_PHASE=baseline
ODOO_ADDONS_DIR="$baseline_dir/addons" docker compose run --rm -T --no-deps \
    -e ODOO_PORTFOLIO_DEMO_PASSWORD odoo odoo shell --no-http -d odoo_portfolio \
    < "$baseline_dir/scripts/seed_demo.py" 2>&1 | tee "$evidence_dir/seed.log"
ODOO_ADDONS_DIR="$baseline_dir/addons" docker compose run --rm -T --no-deps \
    -e ODOO_PORTFOLIO_VERIFY_PHASE -e ODOO_PORTFOLIO_DEMO_PASSWORD \
    odoo odoo shell --no-http -d odoo_portfolio < scripts/verify_upgrade.py
export ODOO_ESTATE_LIFECYCLE_PHASE=baseline
ODOO_ADDONS_DIR="$baseline_dir/addons" docker compose run --rm -T --no-deps \
    -e ODOO_ESTATE_LIFECYCLE_PHASE odoo odoo shell --no-http -d odoo_portfolio \
    < scripts/verify_estate_lifecycle.py 2>&1 | tee "$evidence_dir/estate-legacy-fixtures.log"
docker compose run --rm -T --no-deps odoo --no-http --stop-after-init \
    -d odoo_portfolio -u "$modules" 2>&1 | tee "$evidence_dir/upgrade.log"
docker compose run --rm -T --no-deps -e ODOO_PORTFOLIO_DEMO_PASSWORD \
    odoo odoo shell --no-http -d odoo_portfolio < scripts/seed_demo.py \
    2>&1 | tee "$evidence_dir/upgrade-demo.log"
export ODOO_PORTFOLIO_VERIFY_PHASE=current
docker compose run --rm -T --no-deps -e ODOO_PORTFOLIO_VERIFY_PHASE \
    odoo odoo shell --no-http -d odoo_portfolio < scripts/verify_upgrade.py \
    2>&1 | tee "$evidence_dir/upgrade-check.log"
grep -Fq 'Upgrade verified the historical FIFO approval' "$evidence_dir/upgrade-check.log"

for phase in upgraded concurrency; do
    ODOO_ESTATE_LIFECYCLE_PHASE="$phase" docker compose run --rm -T --no-deps \
        -e ODOO_ESTATE_LIFECYCLE_PHASE odoo odoo shell --no-http -d odoo_portfolio \
        < scripts/verify_estate_lifecycle.py 2>&1 | tee "$evidence_dir/estate-$phase.log"
done
grep -Fq 'Estate lifecycle upgrade verified' "$evidence_dir/estate-upgraded.log"
grep -Fq 'Estate visit race verified' "$evidence_dir/estate-concurrency.log"

# Separate database exercises official Sales and Inventory, using only native reservation operations.
docker compose run --rm -T --no-deps odoo --no-http --stop-after-init --without-demo=all \
    -d portfolio_native_stock -i stock_allocation_native,purchase_stock,mrp \
    --test-tags /stock_allocation_native 2>&1 | tee "$evidence_dir/native-install.log"
grep -Eq '0 failed, 0 error\(s\) of [1-9][0-9]* tests' "$evidence_dir/native-install.log"
docker compose run --rm -T --no-deps odoo odoo shell --no-http -d portfolio_native_stock \
    < scripts/probe_odoo_reservation.py 2>&1 | tee "$evidence_dir/native-reservation.log"
grep -Fq 'Native reservation verified' "$evidence_dir/native-reservation.log"
docker compose run --rm -T --no-deps odoo odoo shell --no-http -d portfolio_native_stock \
    < scripts/verify_native_competition.py 2>&1 | tee "$evidence_dir/native-competition.log"
grep -Fq 'Native competing plans verified' "$evidence_dir/native-competition.log"

if [[ "${1:-}" == --browser ]]; then
    docker compose up -d odoo
    site="http://127.0.0.1:$ODOO_HTTP_PORT"
    for ((attempt = 0; attempt < 30; attempt++)); do
        if curl -fsS --max-time 3 "$site/web/login?db=odoo_portfolio" >/dev/null; then
            break
        fi
        sleep 2
    done
    python3 scripts/bench_e2e.py --base-url "$site" --db odoo_portfolio --samples 5 --warmup 2 \
        --output "$evidence_dir/e2e-performance.json" 2>&1 | tee "$evidence_dir/e2e-performance.log"
    python3 scripts/verify_browser.py "$site" 2>&1 | tee "$evidence_dir/browser.log"
fi
