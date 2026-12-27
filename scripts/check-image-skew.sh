#!/usr/bin/env bash
# Training/serving skew guard at image level: both images must ship the same
# feature code, byte for byte.
set -euo pipefail

digest() {
  docker run --rm --entrypoint python "$1" -c \
    "import hashlib, mpp.features as f, mpp.schema as s; print(hashlib.sha256(open(f.__file__,'rb').read() + open(s.__file__,'rb').read()).hexdigest())"
}

pipeline="$(digest mpp-pipeline:dev)"
serving="$(digest mpp-serving:dev)"
if [ "$pipeline" != "$serving" ]; then
  echo "feature code differs between images: pipeline=$pipeline serving=$serving" >&2
  exit 1
fi
echo "feature code identical in both images (sha256 $pipeline)"
