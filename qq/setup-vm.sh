#!/usr/bin/env bash
# 在一台全新的 Ubuntu 云服务器上，一条命令把 QQ 采集 + 日报 + 网页装好。
#
# 适用：Oracle Cloud 永久免费档（Ubuntu ARM）/ 任何 Ubuntu 22.04+
# 用法：把整个项目传上去，然后 bash qq/setup-vm.sh
#
# 安全：NapCat 只绑 127.0.0.1，不暴露公网；access_token 必设。
set -euo pipefail

GROUP_ID="${1:-}"
if [ -z "$GROUP_ID" ]; then
  echo "用法: bash qq/setup-vm.sh <QQ群号>"
  exit 1
fi

echo "=== 1/5 装 Docker ==="
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER" || true
fi
sudo systemctl enable --now docker >/dev/null 2>&1 || true

echo "=== 2/5 生成 access_token ==="
TOKEN=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 32)
echo "  token: ${TOKEN:0:6}…（已写进配置，别泄露）"

echo "=== 3/5 写配置 ==="
cp qq/config.example.yaml qq/config.yaml
sed -i "s|^group_id: .*|group_id: $GROUP_ID|" qq/config.yaml
sed -i "s|^  token: .*|  token: \"$TOKEN\"|" qq/config.yaml
mkdir -p qq/napcat
cat > qq/napcat/onebot11.yml <<YML
# NapCat 的 OneBot 配置（由 setup-vm.sh 生成）
http:
  enable: false
ws:
  enable: false
reverseWs:
  - enable: true
    url: "ws://127.0.0.1:8090/ws"
    messagePostFormat: array
    reconnectInterval: 5000
    heartInterval: 30000
    token: "$TOKEN"
YML

echo "=== 4/5 起 NapCat ==="
# 官方 Docker 镜像；登录二维码会打在这里，用手机 QQ 扫
sudo docker rm -f napcat >/dev/null 2>&1 || true
sudo docker run -d --name napcat --restart unless-stopped \
  -p 127.0.0.1:3000:3000 \
  -p 127.0.0.1:3001:3001 \
  -p 127.0.0.1:8090:8090 \
  -v "$PWD/qq/napcat":/app/.config/QQ \
  -e ONEBOT_URL="ws://127.0.0.1:8090/ws" \
  -e ACCESS_TOKEN="$TOKEN" \
  mlikiowa/napcat-docker:latest

echo
echo "=== 5/5 装采集端 ==="
python3 -m pip install --quiet websockets requests pyyaml

# 采集器：systemd 常驻，掉线自动重连
cat > /tmp/qq-collector.service <<UNIT
[Unit]
Description=QQ group message collector
After=network.target docker.service

[Service]
WorkingDirectory=$PWD
ExecStart=/usr/bin/python3 -m qq.collector
Restart=always
RestartSec=5
Environment=FISH_API_KEY=${FISH_API_KEY:-}

[Install]
WantedBy=multi-user.target
UNIT
sudo mv /tmp/qq-collector.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now qq-collector

# 每天 10:00 整理日报 + 出网页
( crontab -l 2>/dev/null | grep -v 'qq.digest' ; \
  echo "0 10 * * * cd $PWD && FISH_API_KEY=${FISH_API_KEY:-} /usr/bin/python3 -m qq.digest >> $PWD/qq/digest.log 2>&1" ) | crontab -

echo
echo "============================================================"
echo "装好了。接下来："
echo
echo "1) 看登录二维码（用小号扫）："
echo "   sudo docker logs -f napcat"
echo "   扫完 Ctrl+C 退出日志即可，NapCat 会一直挂着"
echo
echo "2) 确认采集器在收消息："
echo "   python3 -m qq.collector --once"
echo
echo "3) 手动出一份日报试试："
echo "   FISH_API_KEY=你的key python3 -m qq.digest"
echo
echo "网页在 qq/site/index.html，是纯静态的，直接扔 Cloudflare Pages。"
echo "============================================================"
