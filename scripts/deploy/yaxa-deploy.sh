#!/bin/bash
# Deploy this checkout to the Yaxa VPS with a short outage (the backend start, ~1-3 min)
# instead of the old 10-15 min: the new frontend is built in a staging copy while the
# live site keeps serving, then swapped in. During the gap Caddy shows updating.html.
# Usage (from the repo root): scripts/deploy/yaxa-deploy.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# keep quiet connections open (the build prints nothing for minutes)
ssh() { command ssh -o ServerAliveInterval=20 -o ServerAliveCountMax=6 "$@"; }
export RSYNC_RSH="ssh -o ServerAliveInterval=20"
LIVE=/home/yaxa/yaxa
STAGE=/home/yaxa/yaxa-stage
DIST=web/.next-deeptutor
PUSH=(-a --filter=':- .gitignore' --exclude .git --exclude .superpowers --exclude 'web/node_modules' --exclude 'web/.next*' --exclude .venv)

echo "1/4 staging copy of the live code"
ssh yaxa "mkdir -p $STAGE && rsync -a --delete --exclude .git --exclude .venv --exclude web/node_modules --exclude 'web/.next*' $LIVE/ $STAGE/ \
  && rm -rf $STAGE/web/node_modules $STAGE/$DIST && cp -al $LIVE/web/node_modules $STAGE/web/node_modules"
rsync "${PUSH[@]}" ./ yaxa:$STAGE/

echo "2/4 building the frontend beside the live site (6-10 min; the site stays up)"
# Runs detached on the server, so a dropped connection can't kill it; we poll for build.exit.
ssh yaxa "rm -f $STAGE/build.exit && chown -R yaxa:yaxa $STAGE && nohup setsid $STAGE/scripts/deploy/build-stage.sh >/dev/null 2>&1 < /dev/null &"
until ssh yaxa "test -f $STAGE/build.exit"; do sleep 30; done
[ "$(ssh yaxa "cat $STAGE/build.exit")" = 0 ] || { echo "Build failed; the live site is untouched. See $STAGE/build.log on the server."; exit 1; }

echo "3/4 swapping in the new code and frontend, restarting"
ssh yaxa "systemctl stop yaxa-library"
rsync "${PUSH[@]}" ./ yaxa:$LIVE/
ssh yaxa "rm -rf $LIVE/$DIST.old && mv $LIVE/$DIST $LIVE/$DIST.old && mv $STAGE/$DIST $LIVE/$DIST && chown -R yaxa:yaxa $LIVE && systemctl restart yaxa"

echo "4/4 waiting for the site"
ssh yaxa 's=$(date +%s); until [ "$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://127.0.0.1:3792/learn)" = 307 ]; do
  [ $(( $(date +%s)-s )) -gt 1200 ] && { echo "Site not up after 20 min: check journalctl -u yaxa"; exit 1; }; sleep 10; done
  echo "site up after $(( $(date +%s)-s ))s"; rm -rf '"$LIVE/$DIST"'.old; systemctl start yaxa-library'
