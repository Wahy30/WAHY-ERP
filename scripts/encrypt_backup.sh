#!/usr/bin/env bash
# Encrypt an already consistent snapshot using an age public recipient.
# No private key is required here. Never delete the input snapshot automatically.
set -euo pipefail
umask 077
if [[ $# != 3 ]]; then
  echo "Usage: $0 SNAPSHOT_DIRECTORY OUTPUT.age AGE_PUBLIC_RECIPIENT" >&2
  exit 2
fi
source_dir="$1"
output="$2"
recipient="$3"
[[ "$output" == *.age && "$recipient" == age1* ]]
[[ ! -e "$output" && ! -L "$output" ]]
for file in database.dump filestore.tar SHA256SUMS; do
  [[ -f "$source_dir/$file" && ! -L "$source_dir/$file" && -s "$source_dir/$file" ]]
done
(cd "$source_dir" && sha256sum -c SHA256SUMS)
temp="$(mktemp "${output}.tmp.XXXXXX")"
trap 'rm -f -- "$temp"' EXIT
tar -C "$source_dir" -cf - database.dump filestore.tar SHA256SUMS |
  age --encrypt --recipient "$recipient" --output "$temp"
test -s "$temp"
# Atomic creation, refusing an existing destination (same filesystem).
ln -- "$temp" "$output"
echo "Encrypted backup created"
