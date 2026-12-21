#!/usr/bin/env bash
# Install Microsoft ODBC Driver 18 for SQL Server on Ubuntu/Debian (CI runners and containers).
set -euo pipefail
SUDO=$([ "$(id -u)" = 0 ] && echo "" || echo "sudo")

if odbcinst -q -d 2>/dev/null | grep -q "ODBC Driver 18 for SQL Server"; then
  echo "ODBC Driver 18 already installed"; exit 0
fi

export DEBIAN_FRONTEND=noninteractive
$SUDO apt-get update -qq || true
$SUDO apt-get install -y -qq curl gnupg ca-certificates unixodbc >/dev/null

# GitHub's Ubuntu images already list packages.microsoft.com; adding it a second time with a
# different key file makes apt fail ("Conflicting values set for option Signed-By").
if ! grep -rqs "packages.microsoft.com" /etc/apt/sources.list /etc/apt/sources.list.d/; then
  . /etc/os-release
  curl -fsSL --retry 5 --retry-all-errors https://packages.microsoft.com/keys/microsoft.asc \
    | $SUDO gpg --dearmor --yes -o /usr/share/keyrings/microsoft-prod.gpg
  curl -fsSL --retry 5 --retry-all-errors "https://packages.microsoft.com/config/${ID}/${VERSION_ID}/prod.list" \
    | $SUDO tee /etc/apt/sources.list.d/microsoft-prod.list >/dev/null
fi

$SUDO apt-get update -qq || true      # unrelated third-party repos must not stop us
$SUDO env ACCEPT_EULA=Y apt-get install -y -qq msodbcsql18 >/dev/null
odbcinst -q -d
