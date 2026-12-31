#!/bin/bash
# Sets up Where Is My Bus on a new Ubuntu server, or updates it. Safe to run again.
# On AWS, put this in "User data" when you launch the server:
#   #!/bin/bash
#   curl -fsSL https://raw.githubusercontent.com/gaolihao/where-is-my-bus/main/deploy/setup.sh | bash
set -euo pipefail

folder=${FOLDER:-/opt/where-is-my-bus}
code=${CODE:-https://github.com/gaolihao/where-is-my-bus.git}

if ! command -v docker > /dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
command -v git > /dev/null || { apt-get update && apt-get install -y git; }

if [ -d "$folder/.git" ]; then
  git -C "$folder" pull --ff-only
else
  git clone --depth 1 "$code" "$folder"
fi
cd "$folder"

# HTTPS needs a name. sslip.io gives every address one, such as 203-0-113-7.sslip.io.
if [ -z "${DOMAIN:-}" ]; then
  about=http://169.254.169.254/latest
  token=$(curl -fsS -X PUT "$about/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
  address=$(curl -fsS "$about/meta-data/public-ipv4" -H "X-aws-ec2-metadata-token: $token")
  DOMAIN=${address//./-}.sslip.io
fi

# Keep any language model settings that are already there.
kept=$(grep '^BUS_MODEL' .env 2> /dev/null || true)
umask 077
cat > .env << SETTINGS
DOMAIN=$DOMAIN
COMPOSE_FILE=compose.yaml:deploy/compose.online.yaml
$kept
SETTINGS

docker compose up --build --detach --wait --wait-timeout 1200
echo "Where Is My Bus is at https://$DOMAIN"
