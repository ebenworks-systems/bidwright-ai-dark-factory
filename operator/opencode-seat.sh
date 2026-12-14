#!/bin/bash
# EBE-20418: starts OpenCode for a BAND seat without reading the operator's own Claude Code files
# (user-level instructions and skills), so a seat sees only its mandate and the room.
export OPENCODE_DISABLE_CLAUDE_CODE=1 OPENCODE_DISABLE_EXTERNAL_SKILLS=1 OPENCODE_DISABLE_AUTOUPDATE=1
# Band hands each seat a `band` command that is the x86 binary. This server is ARM, so without help a seat's `band` call fails with
# "Exec format error" and a haiku planner then waits for the CLI instead of replying in text (r8, 14 Dec: stalled after stage 1).
# Put the box64 wrapper first on the seats' PATH so `band` works, as it does on a judge's macOS machine. The mandates cover
# the other half (r7): the hand-off message must carry the whole brief, and the no-reply tool is not for a turn with work waiting.
export PATH=${FACTORY_HOME}/band/bin:$PATH
exec ${FACTORY_HOME}/opencode/node_modules/opencode-linux-arm64/bin/opencode "$@"
