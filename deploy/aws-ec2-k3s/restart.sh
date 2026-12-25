#!/usr/bin/env bash
# The next configuration on the servers of this run: new image and settings, a new engine, maybe another one.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
apply_engine
