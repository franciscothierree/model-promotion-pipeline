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

# The model is written by one image and read by the other: the libraries that
# serialise it must be present in both, at the same versions.
libraries() {
  docker run --rm --entrypoint python "$1" -c \
    "import numpy, sklearn, skops; print('numpy', numpy.__version__, 'scikit-learn', sklearn.__version__, 'skops', skops.__version__)"
}

pipeline="$(libraries mpp-pipeline:dev)"
serving="$(libraries mpp-serving:dev)"
if [ "$pipeline" != "$serving" ]; then
  echo "model libraries differ between images: pipeline=[$pipeline] serving=[$serving]" >&2
  exit 1
fi
echo "model libraries identical in both images ($pipeline)"
