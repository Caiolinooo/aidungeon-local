#!/usr/bin/env bash
# Run as the same Linux user as the game. Optional argument: llama.cpp checkout.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
dest="$HOME/.local/share/aidungeon-jev"
llama=$(realpath "${1:-$HOME/llama.cpp-upstream}")
base=https://huggingface.co/chaoliangUNSW/Jev-Style-0.8B-Decision-v3-GGUF/resolve/0afb4d7b29dbcffd0ca7d3b6c37fac56430b0b99
mkdir -p "$dest/tokenizer"
cd "$dest"

fetch() {
    local file=$1 sha=$2
    if echo "$sha  $file" | sha256sum --check --status; then return; fi
    curl --fail --location --retry 3 --silent --show-error "$base/$file" -o "$file.part"
    echo "$sha  $file.part" | sha256sum --check --status
    mv "$file.part" "$file"
}
fetch manifest.json 9d541bbf651e60dfbed11bc7e1c8b223737237b650a4b64272561b367c763411
for file in LICENSE NOTICE tokenizer/{tokenizer,tokenizer_config}.json readout_config.json \
        build_jev_score.sh jev_score.cpp jev_style_decision_gguf.py Jev-Style-0.8B-Decision-v3-Q4_K_M.gguf; do
    sha=$(python3 -c 'import json,sys; print(json.load(open("manifest.json"))["files"][sys.argv[1]]["sha256"])' "$file")
    fetch "$file" "$sha"
done
python3 -m venv venv
venv/bin/pip install -q numpy==2.5.5 tokenizers==0.23.3 fastapi==0.165.1 uvicorn==0.55.0
sh build_jev_score.sh "$llama"
install -m 644 "$src/jev_service.py" "$dest/jev_service.py"
install -Dm644 "$src/aidungeon-jev.service" "$HOME/.config/systemd/user/aidungeon-jev.service"
systemctl --user daemon-reload
systemctl --user enable aidungeon-jev.service
systemctl --user restart aidungeon-jev.service
curl --retry 15 --retry-delay 1 --retry-all-errors -fsS \
    --unix-socket "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/aidungeon-jev/model.sock" http://localhost/health
