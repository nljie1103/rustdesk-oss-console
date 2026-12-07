#!/usr/bin/env bash
# RustDesk OSS Console: authorized fresh-client enrollment.
set -euo pipefail
umask 077
fail(){ printf '错误：%s\n' "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail '请使用 root 或 sudo 执行。'
[[ $# == 3 ]] || fail '需要 ID 服务器、中继服务器和公钥。'
id_server=$1 relay_server=$2 key=$3
[[ $id_server =~ ^[A-Za-z0-9.-]+:[0-9]+$ && $relay_server =~ ^[A-Za-z0-9.-]+:[0-9]+$ && $key =~ ^[A-Za-z0-9+/]{43}=$ ]] || fail '服务器配置格式无效。'
id_port=${id_server##*:}; relay_port=${relay_server##*:}
[[ ${#id_port} -le 5 && ${#relay_port} -le 5 ]] && ((10#$id_port>=1025 && 10#$id_port<=65532 && 10#$relay_port>=1025 && 10#$relay_port<=65533)) || fail '端口无效。'
[[ -r /etc/os-release ]] || fail '无法识别系统。'
. /etc/os-release
[[ $ID == ubuntu || $ID == debian ]] || fail '当前自动安装仅支持 Debian / Ubuntu。'
[[ $(cat /proc/1/comm) == systemd ]] || fail '需要正常运行的 systemd；不自动改造容器。'
case "$(dpkg --print-architecture)" in
  amd64) asset=rustdesk-1.5.4-x86_64.deb; sha=a211bbc1bc90c613fc337d3d93030f0e922a37bb6c53126f3a36a3c678f0a696;;
  arm64) asset=rustdesk-1.5.4-aarch64.deb; sha=501fe586cddfc6333c371ab16a91502f3607d11f5fe776110b82fe70b188d3ef;;
  *) fail '当前仅支持 amd64 / arm64。';;
esac
command -v timeout >/dev/null || fail '缺少 timeout。'
# Existing clients must not be silently reassigned to another server.
if command -v rustdesk >/dev/null || dpkg-query -W -f='${Status}' rustdesk 2>/dev/null | grep -qx 'install ok installed'; then
  fail '已安装 RustDesk；为避免覆盖现有服务器配置，请使用客户端手动配置。'
fi
# Check root and normal users for persisted profiles from earlier installs.
[[ ! -e /root/.config/rustdesk && ! -L /root/.config/rustdesk ]] || fail '存在旧 root 配置，拒绝覆盖。'
while IFS=: read -r user _ uid gid gecos home shell; do
  if [[ $uid =~ ^[0-9]+$ && $uid -ge 1000 && $uid -lt 65534 && $home == /* ]]; then
    [[ ! -e "$home/.config/rustdesk" && ! -L "$home/.config/rustdesk" ]] || fail "存在用户 $user 的旧配置，拒绝覆盖。"
  fi
done < <(getent passwd)
tmp=$(mktemp -d)
install_started=0
configured=0
cleanup(){
  local rc=$?
  trap - EXIT
  if ((rc != 0 && install_started && ! configured)); then
    systemctl disable --now rustdesk.service >/dev/null 2>&1 || :
    printf '配置未通过验证，已尝试停止并禁用本次新装客户端；请检查后手动恢复。\n' >&2
  fi
  rm -rf -- "$tmp"
  exit "$rc"
}
trap cleanup EXIT
export DEBIAN_FRONTEND=noninteractive
printf '1/5 安装下载依赖\n'
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl python3
printf '2/5 下载并校验官方客户端\n'
curl --fail --location --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 600 --retry 2 \
  "https://github.com/rustdesk/rustdesk/releases/download/1.5.4/$asset" -o "$tmp/$asset"
printf '%s  %s\n' "$sha" "$tmp/$asset" | sha256sum -c -
[[ $(dpkg-deb -f "$tmp/$asset" Package) == rustdesk && $(dpkg-deb -f "$tmp/$asset" Architecture) == "$(dpkg --print-architecture)" ]] || fail '安装包身份不匹配。'
printf '3/5 安装官方 RustDesk\n'
# No unattended password is set. Only package-managed service is enabled.
install_started=1
apt-get install -y "$tmp/$asset"
systemctl start rustdesk.service
systemctl is-active --quiet rustdesk.service || fail 'RustDesk 服务未启动。'
printf '4/5 写入并读回自建服务器配置\n'
for option in key custom-rendezvous-server relay-server api-server; do
  case "$option" in
    key) value=$key;;
    custom-rendezvous-server) value=$id_server;;
    relay-server) value=$relay_server;;
    api-server) value='';;
  esac
  timeout 15 rustdesk --option "$option" "$value" >/dev/null || fail "配置失败：$option"
done
verify(){
  local actual option expected
  for option in key custom-rendezvous-server relay-server api-server; do
    case "$option" in
      key) expected=$key;;
      custom-rendezvous-server) expected=$id_server;;
      relay-server) expected=$relay_server;;
      api-server) expected='';;
    esac
    actual=$(timeout 15 rustdesk --option "$option") || return 1
    [[ $actual == "$expected" ]] || return 1
  done
}
verify || fail '配置读回不一致，未确认上线。'
systemctl restart rustdesk.service
systemctl is-active --quiet rustdesk.service || fail '配置后服务未启动。'
verify || fail '重启后配置读回不一致。'
systemctl enable rustdesk.service
configured=1
printf '5/5 获取设备 ID 并查询服务器在线状态\n'
device=''
for i in {1..12}; do
  device=$(timeout 8 rustdesk --get-id 2>/dev/null || :)
  [[ $device =~ ^[A-Za-z0-9_-]{6,100}$ ]] && break
  sleep 2
done
[[ $device =~ ^[A-Za-z0-9_-]{6,100}$ ]] || fail '未取得有效设备 ID。'
printf '设备 ID：%s\nID 服务器：%s\n中继服务器：%s\n' "$device" "$id_server" "$relay_server"
# Query our configured server's NAT listener. No separate reporting service.
timeout 75 python3 - "$id_server" "$device" <<'PY'
import socket, sys, time
host, port = sys.argv[1].rsplit(":", 1)
ident = sys.argv[2].encode()
def varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128); n >>= 7
    return bytes(out) + bytes([n])
def field(n, b):
    return varint(n * 8 + 2) + varint(len(b)) + b
def exact(s,n):
    b = b""
    while len(b)<n:
        x=s.recv(n-len(b))
        if not x: raise OSError("closed")
        b+=x
    return b
request=field(23,field(1,b"000000000")+field(2,ident))
width=1 if len(request)<64 else 2
packet=((len(request)<<2)|(width-1)).to_bytes(width,"little")+request
expected=field(24,field(1,b"\x80"))
for i in range(15):
    try:
        with socket.create_connection((host,int(port)-1),timeout=2) as s:
            s.sendall(packet)
            first=exact(s,1); w=(first[0]&3)+1
            n=int.from_bytes(first+exact(s,w-1),"little")>>2
            if 0<n<=1024 and exact(s,n)==expected:
                print("服务器已报告该设备在线。请在控制台刷新设备列表。")
                sys.exit(0)
    except OSError:
        pass
    time.sleep(2)
print("客户端安装和配置完成，但服务器尚未确认在线；请检查网络、服务及控制台状态。",file=sys.stderr)
sys.exit(2)
PY
printf '安装和注册验证完成。远程画面仍需可用的桌面会话，连接时使用设备自身授权方式。\n'
