#!/bin/bash
# Runs ON THE SERVER (started detached by yaxa-deploy.sh): builds the frontend in the staging copy
# exactly as `deeptutor start` would, so the live restart finds a matching build and skips its own.
STAGE=/home/yaxa/yaxa-stage
LIVE=/home/yaxa/yaxa
cd "$STAGE/web" || exit 1
runuser -u yaxa -- env NODE_OPTIONS=--max-old-space-size=3584 nice -n 10 "$LIVE/.venv/bin/python" - > "$STAGE/build.log" 2>&1 <<'PY'
import shutil
from pathlib import Path
from deeptutor.runtime.launcher import _ensure_source_production_build
_ensure_source_production_build(Path("/home/yaxa/yaxa-stage/web"), shutil.which("npm"),
                                api_base="http://127.0.0.1:8011", auth_enabled=True)
PY
echo $? > "$STAGE/build.exit"
