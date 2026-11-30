#!/usr/bin/env bash
# Regenerate canonical TPC-H / TPC-DS queries and answer sets from the official generators.
# Output goes to src/ldbench/benchmarks/{tpch,tpcds}/{queries,answers}.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
raw=$(mktemp -d)
trap 'rm -rf "$raw"' EXIT

docker build -q -t ldbench-querygen "$here" >/dev/null
docker run --rm --user "$(id -u):$(id -g)" -v "$raw:/out" ldbench-querygen
python3 "$here/normalize.py" "$raw" "$repo/src/ldbench/benchmarks"
echo "queries written to $repo/src/ldbench/benchmarks"
