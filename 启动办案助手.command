#!/bin/zsh
cd "${0:A:h}" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
set -e
if ! curl --silent --fail http://127.0.0.1:5178/api/list >/dev/null; then
    if [[ ! -x .venv/bin/python ]]; then
        uv venv --python 3.12
        uv pip install -r requirements.txt
    fi
    if [[ ! -x vision || vision.swift -nt vision ]]; then swiftc vision.swift -o vision; fi
    (sleep 1; open http://127.0.0.1:5178/) &
    exec .venv/bin/python app.py
else
    open http://127.0.0.1:5178/
fi
