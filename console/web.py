"""Local development console. Do not expose this preview directly to the Internet."""
import argparse
import base64
import binascii
import csv
import io
import json
import getpass
import hmac
import os
import secrets
import stat
import time
from pathlib import Path
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import sqlite3
from urllib.parse import urlsplit, parse_qs, urlencode

from .data import devices, profile, PAGE_SIZE
from .protocol import online
from .enrollment import command
from .state import State
from .monitor import Monitor, MAX_DEVICES
from .proxy import hostname

CSS = """
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;margin:0;background:#f1f5f9;color:#172033}
main{max-width:1080px;margin:auto;padding:32px 20px}header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:26px;margin:0}h2{font-size:18px}p{color:#475569;line-height:1.6}.sub{font-size:12px;letter-spacing:2px;color:#486581}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:24px 0}
.tile,section{background:white;border:1px solid #dbe3ec;border-radius:12px;padding:18px}.tile b{display:block;font-size:28px;margin-top:8px}
.table{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap}th,td{text-align:left;padding:13px 10px;border-bottom:1px solid #e2e8f0}
th{font-size:13px;color:#526378}a{color:#2156a1}a.btn{display:inline-block;background:#234e8c;color:white;padding:10px 15px;border-radius:8px;text-decoration:none}
.online{color:#157344}.offline{color:#64748b}.unknown{color:#9a6100}.note{font-size:13px}.nav{display:flex;gap:18px;margin-top:16px}section+section{margin-top:18px}textarea,input{font:inherit;padding:8px;border:1px solid #b6c5d7;border-radius:6px;max-width:100%}textarea{width:100%;font:12px monospace}button{cursor:pointer;padding:7px 12px;border:1px solid #b6c5d7;border-radius:6px;background:white}details{max-width:300px;white-space:normal}form{display:grid;gap:6px}.filter{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:10px 0}.filter select{padding:8px;border:1px solid #b6c5d7;border-radius:6px;background:white}.warning{color:#9a6100}
"""


def render(total, rows, page, has_profile, enrollment=None, csrf="", history=(), view=None, query="", status="all"):
    counts = {True: 0, False: 0, None: 0}
    for row in rows:
        counts[row["online"]] += 1
    body = []
    for row in rows:
        css, label = {True: ("online","在线"), False: ("offline","离线"), None: ("unknown","未知")}[row["online"]]
        ident = escape(row["id"], quote=True)
        metadata = ""
        if csrf:
            metadata = (f'<details><summary>编辑</summary><form method="post" action="/metadata">'
                        f'<input type="hidden" name="csrf" value="{escape(csrf)}"><input type="hidden" name="id" value="{ident}">'
                        f'<input name="name" maxlength="100" placeholder="设备名称" value="{escape(row.get("name",""),quote=True)}">'
                        f'<input name="note" maxlength="500" placeholder="备注" value="{escape(row.get("note",""),quote=True)}">'
                        '<button type="submit">保存</button></form></details>')
        body.append(f'<tr><td>{ident}</td><td>{escape(row.get("name","") or "—")}{metadata}</td><td class="{css}">● {label}</td>'
                    f'<td>{escape(row["ip"] or "—")}</td><td>{escape(row["created"])}</td><td>{escape(row.get("checked","") or "—")}</td></tr>')
    def page_url(p):
        return "/?"+escape(urlencode({"page":p,"q":query,"status":status}),quote=True)
    filtered=view["filtered"] if view else total
    nav = (f'<a href="{page_url(page-1)}">上一页</a>' if page > 1 else "")
    if page * PAGE_SIZE < filtered and page < 10000:
        nav += f'<a href="{page_url(page+1)}">下一页</a>'
    prefix="本页"
    health=""
    filters=""
    if view is not None:
        prefix="全部"
        counts={True:view["counts"]["online"],False:view["counts"]["offline"],None:view["counts"]["unknown"]}
        label=escape(view["error"] or "后台监控正常")
        checked=escape(view["completed"] or "尚未完成")
        health=f'<p class="{"warning" if view["error"] else "online"}">{label} · 最近完整扫描：{checked}</p>'
        options="".join(f'<option value="{v}" {"selected" if v==status else ""}>{t}</option>' for v,t in (("all","全部状态"),("online","在线"),("offline","离线"),("unknown","未知")))
        csv_url="/devices.csv?"+escape(urlencode({"q":query,"status":status}),quote=True)
        filters=(f'<form class="filter" method="get" action="/"><input name="q" maxlength="200" value="{escape(query,quote=True)}" placeholder="搜索 ID、名称、备注、IP">'
                 f'<select name="status">{options}</select><button>搜索</button><a href="/">清除</a><a href="{csv_url}">导出筛选结果 CSV</a></form>'
                 f'<p class="note">符合条件：{filtered} 台</p>')

    download = '<a class="btn" href="/client.toml">下载客户端配置</a>' if has_profile else ""
    setup = ""
    if enrollment:
        setup = ('<section><h2>Linux 一键安装与自动上线</h2><p>复制以下完整命令到新 Ubuntu/Debian 主机终端运行。'
                 '会安装官方客户端、写入此服务器配置并验证在线状态。已有客户端不会被覆盖。'
                 '不设置通用远控密码。可先下载脚本审阅。</p>'
                 f'<textarea id="install-command" readonly rows="5">{escape(enrollment)}</textarea>'
                 '<button type="button" id="copy-command">复制安装命令</button> '
                 '<a href="/enroll.sh">查看安装脚本</a> <span id="copy-status"></span></section>')
    history_html = ""
    if csrf:
        entries = "".join(f'<tr><td>{escape(i)}</td><td>{"在线" if st else "离线"}</td><td>{escape(t)}</td></tr>' for i,st,t in history)
        history_html = f'<section><h2>最近状态观察记录</h2><p>仅记录已观测的状态变化，不代表精确上下线时刻。</p><div class="table"><table><thead><tr><th>ID</th><th>状态</th><th>观察时间 UTC</th></tr></thead><tbody>{entries}</tbody></table></div></section>'
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RustDesk OSS Console</title><script src="/app.js" defer></script><style>{CSS}</style></head>
<body><main><header><div><div class="sub">九流 · RUSTDESK OSS CONSOLE</div><h1>设备管理</h1></div><a class="btn" href="{page_url(page)}">刷新状态</a>{download}</header>
<div class="stats"><div class="tile">注册设备总数<b>{total}</b></div><div class="tile">{prefix}在线<b class="online">{counts[True]}</b></div><div class="tile">{prefix}离线<b>{counts[False]}</b></div><div class="tile">{prefix}状态未知<b class="unknown">{counts[None]}</b></div></div>
{health}<section><h2>设备列表 · 第 {page} 页</h2>{filters}<p class="note">在线表示 hbbs 当前仍收到设备注册信号，不表示正在远程控制。IP 为数据库保存的地址。查询失败显示未知。</p>
<div class="table"><table><thead><tr><th>设备 ID</th><th>名称 / 备注</th><th>在线状态</th><th>最后记录 IP</th><th>注册时间（UTC）</th><th>最近检查（UTC）</th></tr></thead><tbody>{''.join(body) or '<tr><td colspan="6">本页没有设备</td></tr>'}</tbody></table></div><div class="nav">{nav}</div></section>
{setup}{history_html}<p class="note">开发预览 · 只读 OSS 数据库 · 不提供官方 Pro API · 不保存远控密码</p></main></body></html>"""


def handler(database, hbbs_port, password, client_toml=None, state=None, snapshot_max_age=0, query_host="127.0.0.1", nat_port=None, monitored=False, proxy_host=None):
    proxy_host=hostname(proxy_host) if proxy_host else None
    csrf = secrets.token_urlsafe(32)
    enrollment = command(client_toml) if client_toml and state else None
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
                ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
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

        def guard(self):
            port = self.server.server_port
            hosts=self.headers.get_all("Host",[])
            schemes=self.headers.get_all("X-Forwarded-Proto",[])
            local=hosts in ([f"127.0.0.1:{port}"],[f"localhost:{port}"]) and not schemes
            proxied=bool(proxy_host and hosts==[proxy_host] and schemes==["https"])
            if self.client_address[0]!="127.0.0.1" or not (local or proxied):
                self.send(403,"拒绝未授权的 Host 或代理协议")
                return False
            # No trust in forwarded client IP or arbitrary origins.
            if self.command=="POST":
                origins=self.headers.get_all("Origin",[])
                expected_origin=("https://" if proxied else "http://")+hosts[0]
                if origins and origins!=[expected_origin]:
                    self.send(403,"拒绝跨站请求")
                    return False
            if not self.authorized():
                self.send(401, "需要管理员认证", extra=(("WWW-Authenticate", 'Basic realm="RustDesk OSS Console", charset="UTF-8"'),))
                return False
            return True

        def do_GET(self):
            if not self.guard():
                return
            url = urlsplit(self.path)
            if url.path == "/app.js":
                self.send(200, Path(__file__).with_name("static").joinpath("app.js").read_text(), "application/javascript; charset=utf-8")
                return
            if url.path == "/enroll.sh" and enrollment:
                self.send(200, Path(__file__).with_name("static").joinpath("enroll.sh").read_text())
                return
            if url.path == "/client.toml" and client_toml is not None:
                self.send(200, client_toml, "application/toml; charset=utf-8",
                          (("Content-Disposition", 'attachment; filename="RustDesk2.toml"'),))
                return
            if monitored and state and url.path in ("/","/api/devices","/devices.csv"):
                try:
                    params=parse_qs(url.query,max_num_fields=8)
                    page=int(params.get("page",["1"])[0])
                    query=params.get("q",[""])[0]
                    status=params.get("status",["all"])[0]
                    size=MAX_DEVICES if url.path=="/devices.csv" else PAGE_SIZE
                    view=state.view(1 if url.path=="/devices.csv" else page,query,status,page_size=size)
                    if url.path=="/api/devices":
                        self.send(200,json.dumps(view,ensure_ascii=False),"application/json; charset=utf-8")
                    elif url.path=="/devices.csv":
                        stream=io.StringIO()
                        writer=csv.writer(stream)
                        writer.writerow(["ID","名称","备注","在线状态","最后记录 IP","注册时间 UTC","最近确认 UTC"])
                        def cell(value):
                            text=str(value)
                            if text.lstrip().startswith(("=","+","-","@")) or text.startswith(("\t","\r","\n")):
                                return "'"+text
                            return text
                        for row in view["rows"]:
                            label={True:"在线",False:"离线",None:"未知"}[row["online"]]
                            writer.writerow([cell(row["id"]),cell(row["name"]),cell(row["note"]),label,cell(row["ip"]),cell(row["created"]),cell(row["checked"])])
                        self.send(200,"\ufeff"+stream.getvalue(),"text/csv; charset=utf-8",(("Content-Disposition",'attachment; filename="rustdesk-devices.csv"'),))
                    else:
                        self.send(200,render(view["counts"]["total"],view["rows"],page,client_toml is not None,enrollment,csrf,state.history(),view,query,status),"text/html; charset=utf-8")
                except ValueError:
                    self.send(400,"无效搜索或页码")
                except sqlite3.Error:
                    self.send(503,"监控数据库不可用")
                return
            if url.path != "/":
                self.send(404, "未找到")
                return
            try:
                page = int(parse_qs(url.query).get("page", ["1"])[0])
                if snapshot_max_age and time.time()-Path(database).stat().st_mtime > snapshot_max_age:
                    self.send(503,"设备数据桥快照已过期，请检查导出服务")
                    return
                total, rows = devices(database, page)
            except ValueError:
                self.send(400, "无效页码")
                return
            except (OSError, sqlite3.Error):
                self.send(503, "无法读取设备数据库，请检查路径、权限及版本兼容性")
                return
            try:
                states = online([row["id"] for row in rows], host=query_host, port=hbbs_port, nat_port=nat_port)
            except (OSError, ValueError):
                states = [None] * len(rows)
            for row, observed in zip(rows, states):
                row["online"] = observed
            try:
                if state:
                    state.decorate(rows)
                history = state.history() if state else ()
            except sqlite3.Error:
                self.send(503, "控制台状态库不可用")
                return
            self.send(200, render(total, rows, page, client_toml is not None, enrollment, csrf if state else "", history), "text/html; charset=utf-8")

        def do_POST(self):
            if not self.guard():
                return
            if self.path != "/metadata" or not state:
                self.send(404, "未找到")
                return
            try:
                length = int(self.headers.get("Content-Length","0"))
                if not 0 < length <= 8192 or self.headers.get("Content-Type") != "application/x-www-form-urlencoded":
                    raise ValueError("invalid form")
                form = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True, max_num_fields=4)
                if not hmac.compare_digest(form.get("csrf",[""])[0],csrf):
                    self.send(403, "请求验证失败")
                    return
                if monitored and not state.contains(form["id"][0]):
                    self.send(404,"未找到设备")
                    return
                state.annotate(form["id"][0],form["name"][0],form["note"][0])
            except (ValueError, KeyError, UnicodeError):
                self.send(400,"无效表单")
                return
            except sqlite3.Error:
                self.send(503,"控制台状态库不可用")
                return
            self.send(303,"已保存",extra=(("Location","/"),))


        def log_message(self, fmt, *args):
            # Do not record authorization or URL input.
            pass
    return Handler


def main():
    parser = argparse.ArgumentParser(description="RustDesk OSS Console · local preview")
    parser.add_argument("--db", required=True)
    parser.add_argument("--password-file")
    parser.add_argument("--proxy-host",type=hostname)
    parser.add_argument("--snapshot-max-age", type=int, default=0)
    parser.add_argument("--state", default=str(Path.home()/".local/state/rustdesk-oss-console/state.sqlite3"))
    parser.add_argument("--hbbs-port", type=int, default=21116)
    parser.add_argument("--query-host", default="127.0.0.1")
    parser.add_argument("--nat-port", type=int)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--id-server")
    parser.add_argument("--relay-server")
    parser.add_argument("--public-key")
    args = parser.parse_args()
    if not all(1025 <= p <= 65535 for p in (args.hbbs_port, args.port)) or args.snapshot_max_age < 0 or (args.nat_port is not None and not 1 <= args.nat_port <= 65535):
        parser.error("invalid port")
    config = [args.id_server, args.relay_server, args.public_key]
    if any(config) and not all(config):
        parser.error("provide all three client profile fields")
    client_toml = profile(*config) if all(config) else None
    if os.geteuid() == 0:
        parser.error("do not run the web console as root; use a dedicated unprivileged user")
    if args.password_file:
        path=Path(args.password_file)
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid not in (0,os.geteuid()) or st.st_mode & 0o027:
            parser.error("password file must be protected (0600 or 0640)")
        password=path.read_text().rstrip("\n")
    else:
        if not os.isatty(0):
            parser.error("run from a trusted interactive terminal or specify protected --password-file")
        password = getpass.getpass("设置本次运行的 admin 密码（至少 12 字符）：")
    if not 12 <= len(password) <= 256 or "\n" in password or "\r" in password:
        parser.error("password must contain 12–256 characters on one line")
    state = State(args.state)
    monitor=Monitor(args.db,state,args.query_host,args.hbbs_port,args.nat_port,args.snapshot_max_age)
    # Invalidate observations from a previous process until this one scans.
    state.monitor_error("等待首次后台检查")
    with HTTPServer(("127.0.0.1", args.port), handler(args.db, args.hbbs_port, password, client_toml, state, args.snapshot_max_age, args.query_host, args.nat_port, monitored=True, proxy_host=args.proxy_host)) as server:
        monitor.start()
        try:
            print(f"本地控制台：http://127.0.0.1:{args.port}（用户名 admin）", flush=True)
            server.serve_forever()
        finally:
            monitor.stop()


if __name__ == "__main__":
    main()
