#!/bin/bash
# same 2 modes as the class's entrypoint:
#   1. via docker-shell.sh w no arguments: open a shell, then run `python cli.py --score` etc yourself
#   2. w arguments, e.g. `docker run ... cli.py --pipeline`: run that python command and exit

echo "Workflow container is running!!!"
echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

if [ $# -eq 0 ]; then
    # Mode 1: keep a shell open
    exec /bin/bash
else
    # Mode 2: run the given cli.py command; the container exits when it finishes
    exec python "$@"
fi
