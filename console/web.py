"""Local development console. Do not expose this preview directly to the Internet."""
import argparse
import base64
import binascii
import getpass
import hmac
import os
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import sqlite3
from urllib.parse import urlsplit, parse_qs

from .data import devices, profile, PAGE_SIZE
from .protocol import online

CSS = """
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;margin:0;background:#f1f5f9;color:#172033}
main{max-width:1080px;margin:auto;padding:32px 20px}header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:26px;margin:0}h2{font-size:18px}p{color:#475569;line-height:1.6}.sub{font-size:12px;letter-spacing:2px;color:#486581}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:24px 0}
.tile,section{background:white;border:1px solid #dbe3ec;border-radius:12px;padding:18px}.tile b{display:block;font-size:28px;margin-top:8px}
.table{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap}th,td{text-align:left;padding:13px 10px;border-bottom:1px solid #e2e8f0}
th{font-size:13px;color:#526378}a{color:#2156a1}a.btn{display:inline-block;background:#234e8c;color:white;padding:10px 15px;border-radius:8px;text-decoration:none}
.online{color:#157344}.offline{color:#64748b}.unknown{color:#9a6100}.note{font-size:13px}.nav{display:flex;gap:18px;margin-top:16px}
"""


def render(total, rows, page, has_profile):
    counts = {True: 0, False: 0, None: 0}
    for row in rows:
        counts[row["online"]] += 1
    body = []
    for row in rows:
        css, label = {True: ("online","在线"), False: ("offline","离线"), None: ("unknown","未知")}[row["online"]]
        body.append(f'<tr><td>{escape(row["id"])}</td><td class="{css}">● {label}</td>'
                    f'<td>{escape(row["ip"] or "—")}</td><td>{escape(row["created"])}</td></tr>')
    nav = (f'<a href="/?page={page-1}">上一页</a>' if page > 1 else "")
    if page * PAGE_SIZE < total and page < 10000:
        nav += f'<a href="/?page={page+1}">下一页</a>'
    download = '<a class="btn" href="/client.toml">下载客户端配置</a>' if has_profile else ""
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RustDesk OSS Console</title><style>{CSS}</style></head>
<body><main><header><div><div class="sub">九流 · RUSTDESK OSS CONSOLE</div><h1>设备管理</h1></div><a class="btn" href="/?page={page}">刷新状态</a>{download}</header>
<div class="stats"><div class="tile">注册设备总数<b>{total}</b></div><div class="tile">本页在线<b class="online">{counts[True]}</b></div><div class="tile">本页离线<b>{counts[False]}</b></div><div class="tile">本页状态未知<b class="unknown">{counts[None]}</b></div></div>
<section><h2>设备列表 · 第 {page} 页</h2><p class="note">在线表示 hbbs 当前仍收到设备注册信号，不表示正在远程控制。IP 为数据库保存的地址。查询失败显示未知。</p>
<div class="table"><table><thead><tr><th>设备 ID</th><th>在线状态</th><th>最后记录 IP</th><th>注册时间（UTC）</th></tr></thead><tbody>{''.join(body) or '<tr><td colspan="4">本页没有设备</td></tr>'}</tbody></table></div><div class="nav">{nav}</div></section>
<p class="note">开发预览 · 只读 OSS 数据库 · 不提供官方 Pro API · 不保存远控密码</p></main></body></html>"""


def handler(database, hbbs_port, password, client_toml=None):
    expected = ("admin:" + password).encode()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(6)

        def send(self, code, text, content_type="text/plain; charset=utf-8", extra=()):
            data = text.encode("utf-8")
            self.send_response(code)
            for k, v in (
                ("Content-Type", content_type), ("Content-Length", str(len(data))),
                ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer"),
                ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"),
                *extra
            ):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Basic ") or len(auth) > 4096:
                return False
            try:
                return hmac.compare_digest(base64.b64decode(auth[6:], validate=True), expected)
            except (ValueError, binascii.Error):
                return False

        def do_GET(self):
            port = self.server.server_port
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.send(403, "拒绝非本地 Host")
                return
            if not self.authorized():
                self.send(401, "需要管理员认证", extra=(("WWW-Authenticate", 'Basic realm="RustDesk OSS Console", charset="UTF-8"'),))
                return
            url = urlsplit(self.path)
            if url.path == "/client.toml" and client_toml is not None:
                self.send(200, client_toml, "application/toml; charset=utf-8",
                          (("Content-Disposition", 'attachment; filename="RustDesk2.toml"'),))
                return
            if url.path != "/":
                self.send(404, "未找到")
                return
            try:
                page = int(parse_qs(url.query).get("page", ["1"])[0])
                total, rows = devices(database, page)
            except ValueError:
                self.send(400, "无效页码")
                return
            except (OSError, sqlite3.Error):
                self.send(503, "无法读取设备数据库，请检查路径、权限及版本兼容性")
                return
            try:
                states = online([row["id"] for row in rows], port=hbbs_port)
            except (OSError, ValueError):
                states = [None] * len(rows)
            for row, state in zip(rows, states):
                row["online"] = state
            self.send(200, render(total, rows, page, client_toml is not None), "text/html; charset=utf-8")

        def log_message(self, fmt, *args):
            # Do not record authorization or URL input.
            pass
    return Handler


def main():
    parser = argparse.ArgumentParser(description="RustDesk OSS Console · local preview")
    parser.add_argument("--db", required=True)
    parser.add_argument("--hbbs-port", type=int, default=21116)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--id-server")
    parser.add_argument("--relay-server")
    parser.add_argument("--public-key")
    args = parser.parse_args()
    if not all(1025 <= p <= 65535 for p in (args.hbbs_port, args.port)):
        parser.error("invalid port")
    config = [args.id_server, args.relay_server, args.public_key]
    if any(config) and not all(config):
        parser.error("provide all three client profile fields")
    client_toml = profile(*config) if all(config) else None
    if os.geteuid() == 0:
        parser.error("do not run the web console as root; use a dedicated unprivileged user")
    if not os.isatty(0):
        parser.error("run from a trusted interactive terminal")
    password = getpass.getpass("设置本次运行的 admin 密码（至少 12 字符）：")
    if len(password) < 12:
        parser.error("password too short")
    with HTTPServer(("127.0.0.1", args.port), handler(args.db, args.hbbs_port, password, client_toml)) as server:
        print(f"本地控制台：http://127.0.0.1:{args.port}（用户名 admin）", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
