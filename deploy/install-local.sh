#!/usr/bin/env bash
# Install from a trusted checkout alongside any supported official OSS server.
set -euo pipefail
umask 077
[[ $EUID == 0 ]] || { echo '请使用 sudo bash deploy/install-local.sh'; exit 1; }
command -v python3 >/dev/null
python3 -c 'import sys; assert sys.version_info >= (3,11)'
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
app=/opt/rustdesk-oss-console
base=/var/lib/rustdesk-oss-console
etc=/etc/rustdesk-oss-console
port=8080
if [[ ${1:-} =~ ^[0-9]+$ ]]; then port=$1; shift; fi
if [[ ${1:-} == --port ]]; then
  [[ $# -ge 2 ]] || { echo '缺少控制台端口'; exit 1; }
  port=$2; shift 2
fi
[[ $port =~ ^[0-9]{4,5}$ ]] && ((10#$port>=1025 && 10#$port<=65535)) || { echo '端口无效'; exit 1; }
port=$((10#$port))
# List only; no writes and no system service changes.
if [[ ${1:-} == --discover ]]; then
  shift
  cd "$root"
  exec python3 -m console.discovery --list "$@"
fi
[[ $(cat /proc/1/comm) == systemd ]] || { echo '需要 systemd'; exit 1; }
exec 9>/run/lock/rd-oss-console-install.lock
flock -n 9 || { echo "控制台安装已在运行"; exit 1; }
# Deliberately fail on preexisting install rather than overwrite credentials.
for p in "$app" "$base" "$etc" /etc/systemd/system/rd-oss-console.service /etc/systemd/system/rd-oss-console-export.service /etc/systemd/system/rd-oss-console-export.timer; do
  [[ ! -e $p && ! -L $p ]] || { echo "已有路径 $p，停止以免覆盖"; exit 1; }
done
# No HDM-specific configuration, paths or names. Capture only validated,
# public connection information from local Docker inspection or manual input.
cfg_json=$(cd "$root" && python3 -m console.discovery "$@") || exit $?
mapfile -t cfg < <(printf '%s' "$cfg_json" | python3 -c 'import json,sys; c=json.load(sys.stdin); print(c["query_host"]); print(c["nat_port"]); print(c["id_server"]); print(c["relay_server"]); print(c["public_key"])')
[[ ${#cfg[@]} == 5 ]] || { echo '服务端配置无效'; exit 1; }
python3 - "$port" <<'PY'
import socket,sys
with socket.socket() as s: s.bind(("127.0.0.1",int(sys.argv[1])))
PY
read -rsp '设置控制台 admin 密码（至少 12 字符）：' password; echo
(( ${#password} >= 12 && ${#password} <= 256 )) || { echo '密码长度须为 12–256 字符'; exit 1; }
if getent passwd rdconsole >/dev/null || getent group rdconsole >/dev/null; then
  echo 'rdconsole 已存在，拒绝复用未知账号'; exit 1
fi
# The target paths and service account were checked absent above.
# On a failed first installation, stop only our newly created units and
# remove only the newly allocated paths, not the RustDesk server data.
created=0
rollback(){
  local rc=$?
  trap - EXIT
  if ((rc != 0 && created)); then
    systemctl disable --now rd-oss-console.service rd-oss-console-export.timer >/dev/null 2>&1 || :
    systemctl stop rd-oss-console-export.service >/dev/null 2>&1 || :
    rm -f /etc/systemd/system/rd-oss-console.service /etc/systemd/system/rd-oss-console-export.service /etc/systemd/system/rd-oss-console-export.timer
    systemctl daemon-reload || :
    rm -rf -- "$app" "$base" "$etc"
    userdel rdconsole 2>/dev/null || :
    groupdel rdconsole 2>/dev/null || :
    printf '初次安装失败，已尝试回收本次控制台资源；RustDesk 服务端数据未修改。\n' >&2
  fi
  exit "$rc"
}
trap rollback EXIT
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin rdconsole
created=1
install -d -m 755 "$app"
install -d -m 755 "$app/console" "$app/console/static"
install -m 644 "$root/VERSION" "$app/VERSION"
for f in "$root"/console/*.py; do install -m 644 "$f" "$app/console/"; done
for f in "$root"/console/static/*; do install -m 644 "$f" "$app/console/static/"; done
install -d -m 750 -o root -g rdconsole "$base" "$base/bridge" "$etc"
install -d -m 700 -o rdconsole -g rdconsole "$base/state"
printf '%s\n' "$password" > "$etc/password"
chown root:rdconsole "$etc/password"; chmod 640 "$etc/password"; unset password
printf '%s\n' "$cfg_json" > "$etc/connection.json"
chmod 600 "$etc/connection.json"
unset cfg_json
cat > /etc/systemd/system/rd-oss-console-export.service <<EOF
[Unit]
Description=RustDesk OSS Console read-only device export
[Service]
Type=oneshot
WorkingDirectory=$app
ExecStart=/usr/bin/python3 -m console.bridge --source-config $etc/connection.json --output $base/bridge/peers.sqlite3 --group rdconsole
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=no
ReadWritePaths=$base/bridge
EOF
cat > /etc/systemd/system/rd-oss-console-export.timer <<'EOF'
[Unit]
Description=Refresh RustDesk device snapshot
[Timer]
OnBootSec=5s
OnUnitActiveSec=15s
AccuracySec=1s
[Install]
WantedBy=timers.target
EOF
cat > /etc/systemd/system/rd-oss-console.service <<EOF
[Unit]
Description=RustDesk OSS Console local web
After=network.target rd-oss-console-export.service
[Service]
User=rdconsole
Group=rdconsole
WorkingDirectory=$app
ExecStart=/usr/bin/python3 -m console.web --db $base/bridge/peers.sqlite3 --state $base/state/state.sqlite3 --snapshot-max-age 60 --query-host ${cfg[0]} --nat-port ${cfg[1]} --port $port --id-server ${cfg[2]} --relay-server ${cfg[3]} --public-key ${cfg[4]} --password-file $etc/password
Restart=on-failure
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$base/state
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl start rd-oss-console-export.service
systemctl enable --now rd-oss-console-export.timer rd-oss-console.service
systemctl is-active --quiet rd-oss-console.service
systemctl is-active --quiet rd-oss-console-export.timer
printf '控制台：http://127.0.0.1:%s（admin）\n通过 SSH 本地端口转发访问，不直接公开 HTTP。\n' "$port"
