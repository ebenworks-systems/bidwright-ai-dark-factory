#!/bin/bash
# EBE-20418: starts the builder seat's OpenCode. Its commits carry the seat's own name (the mandate says to leave the git identity alone).
export GIT_AUTHOR_NAME=builder GIT_COMMITTER_NAME=builder GIT_AUTHOR_EMAIL=builder@seat.invalid GIT_COMMITTER_EMAIL=builder@seat.invalid
exec ${FACTORY_HOME}/factory/opencode-seat.sh "$@"
