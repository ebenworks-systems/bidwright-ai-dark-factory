#!/bin/bash
# EBE-20418: starts the releaser seat's OpenCode. Its commits carry the seat's own name (the mandate says to leave the git identity alone).
export GIT_AUTHOR_NAME=releaser GIT_COMMITTER_NAME=releaser GIT_AUTHOR_EMAIL=releaser@seat.invalid GIT_COMMITTER_EMAIL=releaser@seat.invalid
exec ${FACTORY_HOME}/factory/opencode-seat.sh "$@"
