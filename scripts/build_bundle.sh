#!/bin/sh
# Build the signed offline bundle (OPS-01). A person approves this step first (AGENTS.md, gate H3).
#   scripts/build_bundle.sh SIGNING_KEY.pem OUT_DIR [extra docker build options]
# Make a key once, and keep it off this machine:  openssl genpkey -algorithm ed25519 -out key.pem
set -eu
[ $# -ge 2 ] || { echo "usage: scripts/build_bundle.sh SIGNING_KEY.pem OUT_DIR [docker build options]" >&2; exit 2; }
key=$(realpath "$1"); mkdir -p "$2"; out=$(realpath "$2"); shift 2
cd "$(dirname "$0")/.."
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
dir="$out/mizan-$version"
[ ! -e "$dir" ] && [ ! -e "$dir.tar" ] || { echo "$dir already exists" >&2; exit 1; }
docker build -t "mizan:$version" "$@" .
docker build -t "mizan-db:$version" "$@" -f deploy/db.Dockerfile deploy
mkdir -p "$dir/sample"
docker save -o "$dir/images.tar" "mizan:$version" "mizan-db:$version"
chmod 644 "$dir/images.tar"
sed "s/MIZAN_VERSION:-[0-9.]*/MIZAN_VERSION:-$version/" deploy/compose.yaml > "$dir/compose.yaml"
cp deploy/install.sh deploy/restore.sh "$dir/"
cp docs/guides/*.md "$dir/"
python3 evals/generate_synthetic.py --out "$dir/sample" --seed 1
tar -C "$out" -cf "$out/mizan-$version.tar" "mizan-$version"
rm -r "$dir"
# The whole archive is signed, so nothing in it is trusted, or even unpacked, before the check.
cd "$out"
sha256sum "mizan-$version.tar" > "mizan-$version.tar.sha256"
openssl pkeyutl -sign -inkey "$key" -rawin -in "mizan-$version.tar.sha256" -out "mizan-$version.tar.sha256.sig"
ls -1 "$out/mizan-$version.tar"*
