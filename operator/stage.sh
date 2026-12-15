#!/bin/bash
# EBE-20418: start the dark-factory run of one stage in a fresh room.   stage.sh N [MODEL]
#   MODEL (default haiku) is the engine tier every seat runs; it must match the Model line of the mandates.
# Needs factory-up.sh to have run. The only message a person sends the room is the dispatch text written here.
set -e
F=${FACTORY_HOME}/factory; export PATH=${FACTORY_HOME}/band/bin:$PATH
N=${1:?stage number}; MODEL=${2:-haiku}
WS=$F/kickoff; RES=$WS/band-work/result; ENTRY=${ENTRY_REPO}
[ -e $F/s$N.room ] && { echo "s$N already started: $(cat $F/s$N.room)"; exit 1; }
# an earlier room keeps its seats working in the shared folder after the operator has moved on from it: export it, delete it, then start the next
[ "$(band room list | grep -c '^[0-9a-f]\{8\}-')" = 0 ] || { echo "a room still exists: export and delete it first (band room delete ROOM --yes)"; exit 1; }
if [ ! -d $RES/.git ]; then
  git clone -q $ENTRY $RES
  git -C $RES config user.name factory; git -C $RES config user.email factory@seat.invalid
else
  git -C $RES pull -q --ff-only || { echo "result clone cannot fast-forward"; exit 1; }
fi
[ -z "$(git -C $RES status --porcelain)" ] || { echo "result clone is not clean"; exit 1; }
for s in planner builder checker releaser; do
  cmp -s $RES/mandates/$s.md $ENTRY/mandates/$s.md || { echo "mandate $s differs between the result clone and the files the seats read"; exit 1; }
  grep -q "^Model: .*claude-haiku-5-5" $RES/mandates/$s.md || { echo "mandate $s names another model than the one the seats run"; exit 1; }
done
# reading discipline: a stage's specification sits in the working folder only from the start of its stage, so no seat can open a later one
SP=$WS/starfield-buildathon-2026/challenges/exposure/spec; HOLD=$WS/held-specs; mkdir -p $HOLD
for k in 1 2 3 4; do
  if [ $k -le $N ]; then if [ -f $HOLD/stage-$k.md ]; then mv $HOLD/stage-$k.md $SP/; fi
  else if [ -f $SP/stage-$k.md ]; then mv $SP/stage-$k.md $HOLD/; fi; fi
done
[ -f $SP/stage-$N.md ] || { echo "specification of stage $N is missing"; exit 1; }
if [ "$N" = 1 ]; then FROM="The folder stage-1/ does not exist yet: build it from the specification."
else P=$((N-1)); FROM="Stage $P is complete and final in $RES/stage-$P/. Copy that folder to stage-$N/ (remove any .git folder in the copy) and widen the copy to the specification. Keep the earlier stage folders unchanged."; fi
JOB=$F/jobs/stage-$N.md
cat > $JOB <<JOB
You are the lead seat for our factory. Build stage $N of the track below, coordinating the other seats and keeping the stage in its own complete, buildable folder.

Workspace root: $WS
Working folder: $WS/starfield-buildathon-2026
Track: exposure
Result repository: $RES
Stage folder: $RES/stage-$N/
Specification: $WS/starfield-buildathon-2026/challenges/exposure/spec/stage-$N.md

$FROM

Build the stage from its own specification, read when the stage starts. Do not open another stage's specification or any file of another stage. The service needs its own Dockerfile, RUN.md and source. Commit in the result repository and nowhere else. The planner keeps the stage ledger in the result repository as ledger/stage-$N.md and commits it there.

Check the stage with the event's harness, from the working folder, with the Python environment there:

  . .venv/bin/activate && python -m harness run --track exposure --repo $RES --stage $N --out $WS/band-work/checks/s$N-01

Use a new --out folder for each run (s$N-02, s$N-03 and so on). The final check of the stage is the same command with --mode isolated added, for example:

  . .venv/bin/activate && python -m harness run --track exposure --repo $RES --stage $N --mode isolated --out $WS/band-work/checks/s$N-final

Its last lines say which stage the folder claims: you want "claimed stage: $N". Run one check at a time, since parallel checks overload the machine and time out.

Hand the builder one small work item at a time: a part of the stage that can be written, run and committed in one turn. Hand over the next item when the last one is committed and checked.

Save wall-clock time: run independent work in parallel, such as reviewing while checks run. Avoid repeating work another seat has already verified. When the final isolated check claims stage $N and the checker has also tested the specification beyond the shipped checks, post the final report in the room.
JOB
for s in planner builder checker releaser; do
  band runtime template set --as ${BAND_OWNER}/$s --spawn-cwd $WS --spawn-command $F/seat-$s.sh --runtime-model engine/$MODEL >/dev/null
done
grep -c . $F/gateway-usage.jsonl > $F/s$N.usagestart 2>/dev/null || echo 0 > $F/s$N.usagestart
date -u +%Y-%m-%dT%H:%M:%SZ > $F/s$N.started
R=$(band chat new --as ${BAND_OWNER}/planner --with ${BAND_OWNER}/builder --with ${BAND_OWNER}/checker --with ${BAND_OWNER}/releaser | tail -1)
band chat add "$R" ${BAND_USER_ID} --as ${BAND_OWNER}/planner >/dev/null
PID=$(band room participants "$R" | grep '${BAND_OWNER}/planner' | sed -E 's/.*id=([0-9a-f-]+)\).*/\1/')
band room send "$R" "$(cat $JOB)" --mention "$PID" >/dev/null
band room rename "$R" "Exposure, stage $N" >/dev/null 2>&1 || true
echo "$R" > $F/s$N.room
echo "stage $N room $R at $(date +%T) KST; model $MODEL; result $RES; job $JOB"
