#!/usr/bin/env bash
# Check everything the data download needs, BEFORE submitting hours of jobs.
# Run on a login node, from the repo folder:
#     bash scripts/hpc/preflight.sh            # all checks
#     bash scripts/hpc/preflight.sh --no-node  # skip the compute-node internet test
# Prints OK / FAIL per check and a summary. Changes nothing.
set -uo pipefail

ok()   { printf '  [OK]   %s\n' "$1"; }
fail() { printf '  [FAIL] %s\n' "$1"; FAILED=$((FAILED + 1)); }
warn() { printf '  [WARN] %s\n' "$1"; }
FAILED=0
VENV="${CHEST_OVERLAP_VENV:-$HOME/venvs/chest_overlap}"

echo "1) Where am I"
[ -f scripts/prepare_data.py ] && ok "in the repo folder ($(pwd))" || fail "run this from the Group-4 folder"
[ -n "${HPCWORK:-}" ] && ok "\$HPCWORK = $HPCWORK" || fail "\$HPCWORK is not set (are you on the RWTH cluster?)"
mkdir -p logs

echo "2) Python environment"
module load Python 2>/dev/null || warn "'module load Python' failed; using system python3"
if [ -f "$VENV/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$VENV/bin/activate"
    ok "environment $VENV"
    python -c "import chest_overlap" 2>/dev/null && ok "our package imports" \
        || fail "chest_overlap does not import - run: bash scripts/hpc/setup_env.sh"
    command -v kaggle >/dev/null && ok "kaggle CLI: $(kaggle --version 2>&1 | head -1)" \
        || fail "kaggle command missing - run: bash scripts/hpc/setup_env.sh"
else
    fail "no environment at $VENV - run: bash scripts/hpc/setup_env.sh"
fi

echo "3) Kaggle token"
if [ -z "${KAGGLE_API_TOKEN:-}" ] && [ -s "$HOME/.kaggle/access_token" ]; then
    KAGGLE_API_TOKEN="$(tr -d '[:space:]' < "$HOME/.kaggle/access_token")"
    export KAGGLE_API_TOKEN
fi
for f in "$HOME/.kaggle/access_token" "$HOME/.kaggle/kaggle.json"; do
    if [ -f "$f" ]; then
        perms=$(stat -c '%a' "$f")
        [ "$perms" = "600" ] && ok "$f (permissions 600)" || warn "$f has permissions $perms; run: chmod 600 $f"
    fi
done
if command -v kaggle >/dev/null; then
    if kaggle datasets files paultimothymooney/chest-xray-pneumonia >/dev/null 2>&1; then
        ok "Kaggle login works"
    else
        fail "Kaggle login failed - see docs/GETTING_STARTED.md section 5, step 2"
    fi
    if kaggle competitions files rsna-pneumonia-detection-challenge >/dev/null 2>&1; then
        ok "RSNA competition rules accepted"
    else
        fail "RSNA not accessible - accept the rules (logged in as the token's owner):
         https://www.kaggle.com/competitions/rsna-pneumonia-detection-challenge/rules"
    fi
fi

echo "4) Storage (need ~100 GB free in \$HPCWORK: NIH zip + extracted copy at the same time)"
if [ -n "${HPCWORK:-}" ]; then
    df -h "$HPCWORK" 2>/dev/null | tail -1 | awk '{print "  file system: " $4 " free of " $2}'
    command -v r_quota >/dev/null && { echo "  your quota (r_quota):"; r_quota 2>/dev/null | sed 's/^/    /'; }
fi

echo "5) Can compute nodes reach Kaggle? (short test job on 'devel', may wait in the queue)"
if [ "${1:-}" = "--no-node" ]; then
    warn "skipped (--no-node)"
elif command -v srun >/dev/null; then
    code=$(timeout 600 srun --partition=devel --time=00:02:00 --ntasks=1 --cpus-per-task=1 \
        --job-name=cxr_nettest --quiet \
        curl -s -o /dev/null -w '%{http_code}' --max-time 30 https://www.kaggle.com/api/v1/datasets/list 2>/dev/null)
    case "$code" in
        2??|3??|401|403) ok "compute nodes reach kaggle.com (HTTP $code) -> use the sbatch jobs" ;;
        *) fail "compute nodes could NOT reach kaggle.com (got '${code:-nothing}') -> use the login/copy-node route" ;;
    esac
else
    warn "srun not found; cannot test compute nodes"
fi

echo
if [ "$FAILED" -eq 0 ]; then
    echo "All checks passed. Next: bash scripts/hpc/submit_downloads.sh"
else
    echo "$FAILED check(s) failed. Fix them before downloading."
fi
exit "$FAILED"
