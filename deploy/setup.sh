#!/usr/bin/env bash
# Oracle Cloud Ubuntu VM에서 한 번만 실행: 설치 → .env 만들기 → systemd 등록/시작
# 사용법: (저장소 폴더 안에서) bash deploy/setup.sh   ← sudo 없이 일반 계정으로 실행
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="$(id -un)"
SERVICE=maple-translate
cd "$APP_DIR"

if [ "$RUN_USER" = "root" ]; then
  echo "⚠️  root 말고 평소 계정(예: ubuntu)으로 실행해 주세요: bash deploy/setup.sh"
  exit 1
fi

echo "▶ 1/5 패키지 설치 (python3-venv, git, tzdata)"
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-pip git tzdata

echo "▶ 2/5 가상환경(.venv) 만들고 requirements.txt 설치"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "▶ 3/5 .env 준비 (이미 있으면 그대로 둠)"
if [ ! -f .env ]; then
  cat > .env <<'ENV'
# 디스코드 봇 토큰 (= 뒤에 붙여넣기, 따옴표 없이)
DISCORD_TOKEN=
DAEMON=1
POLL_SECONDS=20
# 노래신청 사용법을 맨 아래에 유지할 채널 ID (끄려면 off)
STICKY_CHANNEL=1583096256631152712
ENV
fi
chmod 600 .env
mkdir -p state

echo "▶ 4/5 systemd 서비스 등록"
sed -e "s#__APP_DIR__#${APP_DIR}#g" -e "s#__RUN_USER__#${RUN_USER}#g" \
  deploy/maple-translate.service | sudo tee /etc/systemd/system/${SERVICE}.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable ${SERVICE} >/dev/null

echo "▶ 5/5 시작"
if ! grep -qE '^DISCORD_TOKEN=.+' .env; then
  echo
  echo "⚠️  .env 에 DISCORD_TOKEN 이 비어 있어요. 아래처럼 넣은 뒤 다시 실행하세요:"
  echo "    nano ${APP_DIR}/.env      (DISCORD_TOKEN= 뒤에 토큰 붙여넣기 → Ctrl+O, Enter, Ctrl+X)"
  echo "    bash deploy/setup.sh"
  exit 0
fi
sudo systemctl restart ${SERVICE}
sleep 5
sudo systemctl --no-pager --lines=15 status ${SERVICE} || true
echo
echo "✅ 완료. 실시간 로그: journalctl -u ${SERVICE} -f"
