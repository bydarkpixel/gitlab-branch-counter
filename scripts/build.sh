#!/bin/sh
# Writes the template with the script inside. Usage: scripts/build.sh [output file]
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
output=${1:-$root/templates/branch-counter.yml}

awk -v script="$root/src/branch-counter.sh" '
    $0 != "@SCRIPT@" { print; next }
    {
        while ((getline line < script) > 0) {
            print (line == "" ? "" : "      " line)
        }
    }
' "$root/src/template.yml" > "$output"
