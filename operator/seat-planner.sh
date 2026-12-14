#!/bin/bash
# EBE-20418: starts the planner seat's OpenCode. Its commits carry the seat's own name (the mandate says to leave the git identity alone).
export GIT_AUTHOR_NAME=planner GIT_COMMITTER_NAME=planner GIT_AUTHOR_EMAIL=planner@seat.invalid GIT_COMMITTER_EMAIL=planner@seat.invalid
exec ${FACTORY_HOME}/factory/opencode-seat.sh "$@"
