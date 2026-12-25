#!/bin/bash
# The Python of an environment install_check.py's installer made: pip, the tagger export and the worker are stubs.
env=$(cd "$(dirname "$0")/.." && pwd)
case "$*" in
  "-m pip"*)
    echo "pip $*" >> "$FAKE/calls"
    [ -e "$FAKE/pip-fails" ] && { echo "ERROR: no matching distribution" >&2; exit 1; }
    mkdir -p "$env"/lib/python3.12/site-packages/nvidia/{cublas,cudnn}/lib ;;
  *export_timm_tagger.py*) mkdir -p "$4"; [ -s "$3/model.safetensors" ] && echo onnx > "$4/model.onnx"; cp "$3/selected_tags.csv" "$4/" ;;
  *vision_worker.py) exec "$REAL_PYTHON" "$FAKES/fake_worker.py" ;;
  "-c"*) echo "  PyTorch (fake)" ;;
esac
