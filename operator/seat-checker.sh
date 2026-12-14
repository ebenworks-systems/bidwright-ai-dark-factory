#!/bin/bash
# EBE-20418: starts the checker seat's OpenCode. Its commits carry the seat's own name (the mandate says to leave the git identity alone).
export GIT_AUTHOR_NAME=checker GIT_COMMITTER_NAME=checker GIT_AUTHOR_EMAIL=checker@seat.invalid GIT_COMMITTER_EMAIL=checker@seat.invalid
exec ${FACTORY_HOME}/factory/opencode-seat.sh "$@"
