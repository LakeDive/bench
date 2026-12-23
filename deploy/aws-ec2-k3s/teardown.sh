#!/usr/bin/env bash
# Terminate the Trino servers of one run. Can be repeated; succeeds when there are none.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
terminate cluster
