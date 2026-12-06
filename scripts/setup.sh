#!/usr/bin/env bash
# Runner setup shared by the workflows.
set -euo pipefail
sudo apt-get update -qq
sudo apt-get install -y -qq ffmpeg fonts-dejavu-core >/dev/null
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt
