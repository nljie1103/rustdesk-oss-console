"""Explicit opt-in HTTPS reverse proxy, with no firewall or proxy edits."""
import re

def hostname(value):
    value=value.lower()
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",value):
        raise ValueError("请输入有效的 HTTPS 域名（不含协议、端口或路径）")
    return value

def nginx(domain,port):
    domain=hostname(domain)
    if not 1025<=port<=65535:
        raise ValueError("invalid backend port")
    return f"""# 放入 nginx http 上下文，例如独立 conf.d 文件。
# 先取得可信证书，修改证书路径，然后 nginx -t 后再 reload。
limit_req_zone $binary_remote_addr zone=rdoss_console:10m rate=5r/s;
server {{
    listen 443 ssl;
    server_name {domain};
    if ($host != {domain}) {{ return 421; }}
    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    add_header Strict-Transport-Security "max-age=86400" always;
    client_max_body_size 8k;
    location / {{
        limit_req zone=rdoss_console burst=20 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:{port};
        proxy_set_header Host {domain};
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For "";
        proxy_set_header Forwarded "";
        proxy_connect_timeout 3s;
        proxy_read_timeout 15s;
        proxy_request_buffering on;
        proxy_buffering on;
    }}
}}
"""
