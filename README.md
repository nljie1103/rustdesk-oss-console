<div align="center">

# 🖥️ RustDesk OSS Console

**为自建 RustDesk 开源服务端提供独立的轻量设备控制台。**

不修改官方 hbbs / hbbr，不依赖 Pro 授权。

[![Version](https://img.shields.io/badge/Version-0.1.0-2473d1?style=for-the-badge)](VERSION)
[![Status](https://img.shields.io/badge/Status-开发预览-e6a23c?style=for-the-badge)](README.md)

</div>

---

## ✨ 当前功能

| 功能 | 实现 |
|---|---|
| 设备列表 | 只读查询 OSS SQLite peer 表，分页显示 ID、注册时间、最后记录 IP |
| 在线状态 | 查询 hbbs 的 OnlineRequest，按真实位图显示在线、离线或未知 |
| 客户端配置 | 输入实际 ID、中继地址及公钥后生成可下载的 RustDesk2.toml |
| 本地访问 | admin 密码认证、固定回环监听、拒绝非本地 Host、无第三方页面资源 |

在线不等于正在远控。P2P 画面和密码不经过控制台；数据库历史记录不等于在线。
本项目不是官方 Pro API 实现，也不修改或破解 Pro。

## 🚀 开发预览

需要 Linux、Python 3.11+、可读的 OSS peer 数据库，以及同机 Docker bridge 发布的 hbbs NAT 监听端口。无需安装 Python 第三方库。

在**非 root 账号**的可信终端运行：

~~~bash
python3 -m console.web --db /path/to/readable/db_v2.sqlite3 --hbbs-port 21116
~~~

输入本次进程的管理员密码（至少 12 字符），访问 http://127.0.0.1:8080 ，用户名 admin。
远程测试使用 SSH 隧道，例如在本机运行：

~~~bash
ssh -L 8080:127.0.0.1:8080 user@server
~~~

如需生成预配置文件，加上三个参数：

~~~bash
python3 -m console.web --db /path/to/readable/db_v2.sqlite3 \
  --id-server rd.example.com:21116 \
  --relay-server rd.example.com:21117 \
  --public-key '替换为自己的实际服务端公钥'
~~~

上述路径、地址和公钥都是占位符。下载的 TOML 是新客户端配置模板，不应覆盖已有客户端设置。自动安装与合并现有配置尚未实现。

### 🔒 安全及兼容性

- 这是开发预览，HTTP Basic 认证仅用于可信本地环境或 SSH 隧道；不要直接公开到公网或将其作为生产反向代理后端。
- 不以 root 运行网页，不读取服务端私钥，不写 RustDesk 数据库。HDM 的数据目录默认仅 root 可读，尚未集成低权限只读数据桥。测试可由管理员使用 SQLite 一致性备份创建单独的可读副本；副本需要刷新才能显示新注册设备。不要放宽原数据目录或私钥权限。
- 本地查询依赖 Docker bridge 映射的 NAT TCP 端口（ID 端口减一）。原生服务在回环地址可能使用不同的管理协议，当前未适配；查询失败显示未知。
- 在线总数是当前页的计数；尚未实现全量后台轮询、上下线历史、权限分组、会话审计和公网部署。
- 客户端远程访问密码由各设备独立管理。

## 🧪 测试

~~~bash
python3 -m unittest discover -s tests -v
~~~

可选真实 Docker 集成测试（独立临时数据库、回环 33115/TCP 和 33116/TCP/UDP，须提前准备官方镜像且端口空闲）：

~~~bash
docker pull rustdesk/rustdesk-server:latest
sudo python3 -m tests.integration_hbbs
~~~

已在隔离官方 hbbs 容器验证模拟设备注册、混合在线位图和重启后离线状态。未验证真实桌面客户端、生产环境安全或大规模设备。

## 🧱 后续方向

完成设备名称与备注、独立数据桥、后台在线刷新、自动安装和预配置 Linux 客户端、HTTPS 与安全审查，再由 HDM 以可选模块集成。HDM 本身不承担控制台应用开发。

协议依据：[RustDesk Server OSS](https://github.com/rustdesk/rustdesk-server) · [hbb_common](https://github.com/rustdesk/hbb_common)。独立实现只读查询，不包含上游二进制或 Pro 代码。
