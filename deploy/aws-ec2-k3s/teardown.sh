#!/usr/bin/env bash
# Terminate the Trino servers of one deployment, or of a whole run when started by hand without
# LDBENCH_DEPLOYMENT_ID. Can be repeated; succeeds when there are none.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
terminate cluster
