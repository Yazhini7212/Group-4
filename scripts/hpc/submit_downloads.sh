#!/usr/bin/env bash
# Submit one download job per collection (they run in parallel), then a 100-image
# cache timing probe that starts once all downloads have finished successfully.
# Run on a login node, from the repo folder, after scripts/hpc/preflight.sh passed:
#     bash scripts/hpc/submit_downloads.sh                # all four
#     bash scripts/hpc/submit_downloads.sh covid kermany  # only some
set -euo pipefail

[ -f scripts/hpc/download.sbatch ] || { echo "run this from the Group-4 folder"; exit 1; }
mkdir -p logs

# Wall time per collection: NIH is ~45 GB plus extraction and checksums of 112k files.
declare -A TIME=([nih]=12:00:00 [rsna]=03:00:00 [covid]=02:00:00 [kermany]=02:00:00)

collections=("$@")
[ ${#collections[@]} -eq 0 ] && collections=(nih rsna covid kermany)

ids=()
for c in "${collections[@]}"; do
    [ -n "${TIME[$c]:-}" ] || { echo "unknown collection '$c' (nih rsna covid kermany)"; exit 1; }
    id=$(sbatch --parsable --job-name="cxr_dl_$c" --time="${TIME[$c]}" scripts/hpc/download.sbatch "$c")
    echo "submitted $c download: job $id  (log: logs/cxr_dl_${c}_${id}.out)"
    ids+=("$id")
done

dep=$(IFS=:; echo "${ids[*]}")
probe=$(sbatch --parsable --dependency="afterok:$dep" --time=00:30:00 \
        scripts/hpc/cache.sbatch --limit 100)
echo "submitted cache timing probe: job $probe (starts after $dep succeed)"
echo
echo "Watch:  squeue --me        Logs: ls -t logs/ | head"
