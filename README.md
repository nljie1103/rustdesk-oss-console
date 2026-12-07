<div align="center">

# 🖥️ RustDesk OSS Console

**为自建 RustDesk 开源服务端提供独立设备控制台与 Linux 客户端一键安装。**

不修改官方 hbbs / hbbr，不依赖 Pro 授权。

[![Version](https://img.shields.io/badge/Version-0.4.0-2473d1?style=for-the-badge)](VERSION)

**开发预览 · 只读设备数据 · 自建服务端预配置**

</div>

---

## ✨ 当前功能

| 功能 | 实现 |
|---|---|
| 设备列表 | 分页显示 ID、注册时间、最后记录 IP |
| 在线状态 | 查询 hbbs 原生 OnlineRequest，在线、离线或未知 |
| 后台监控 | 无人访问也会查询全部注册设备，失败或过期显示未知 |
| 自动刷新 | 页面空闲且可见时每 15 秒刷新，编辑备注和筛选时不打断 |
| 搜索及数据导出 | 全局统计、按 ID/名称/备注/IP 搜索、状态筛选、CSV 下载、认证 JSON 查询 |
| 设备管理 | 独立保存名称、备注与最近观测状态变化 |
| Linux 部署 | 网页复制命令，安装官方客户端并自动配置 ID、中继与 Key，验证服务器在线响应 |
| 客户端配置 | 下载 RustDesk2.toml 模板与查看安装脚本 |
| 通用服务端发现 | 官方双容器 Docker / Compose，识别启动参数、端口与数据挂载，不依赖部署脚本或容器名称 |
| 全新服务端部署 | 可选创建官方 hbbs / hbbr，固定实际镜像 digest，仅发布必要端口，拒绝重复部署 |
| 本地运维 | 控制台启停、日志、独立备份、密码重置、同公钥重新接入及源码升级 |
| 只读数据桥 | 独立导出设备必要字段，不复制私钥、UUID 或设备公钥 |
| 本地访问 | admin 密码认证、固定回环监听、CSRF 校验、拒绝非本地 Host |

在线不等于正在远控。P2P 画面和密码不经过控制台；数据库历史记录不等于在线。项目不提供官方 Pro API，不修改或破解 Pro。

## 🚀 控制台部署

### 还没有 RustDesk 服务端？

可先明确部署官方免费 OSS（需要本机已安装并运行 Docker、root 权限、iproute2）。本项目不自动安装 Docker，不替换现有 RustDesk：

~~~bash
sudo python3 -m console.server --id-server rd.example.com
~~~

确认后创建官方 hbbs/hbbr，默认 TCP 21115、21116、21117 和 UDP 21116。可通过 --id-port、--relay-port、--relay-server、--bind、--data-dir 自定义。默认监听 IPv4 0.0.0.0，公网可达性由管理员配置防火墙、安全组和域名，不自动改防火墙。默认拉取官方镜像，再固定镜像 digest；可明确用 --use-local-image 使用本机已有官方镜像。发现已有原生服务进程、官方容器（包括停止状态）或目标数据目录时拒绝创建。失败尝试移除本次创建的容器并保留数据目录供检查。默认数据目录为 /var/lib/rustdesk-oss-server，不要公开私钥或删除原始数据。

完成后运行下方控制台安装命令。两个步骤独立，已有服务端直接跳过第一步。

### 自动识别已有官方 OSS 服务端

需要 Linux、Python 3.11+、systemd、iproute2，以及本机正常运行的官方 RustDesk OSS 服务端。自动发现使用本机标准 Docker socket，支持官方双容器镜像的 Docker / Compose、bind mount、命名卷、IPv4 bridge 端口重映射及 host 网络。**不依赖 HDM、任何固定容器名称或固定数据路径。**

在可信的项目源码目录执行：

~~~bash
sudo bash deploy/install-local.sh
~~~

安装前只想检测，可以运行：

~~~bash
sudo bash deploy/install-local.sh --discover
~~~

程序检查镜像引用和实际启动命令，分别识别 hbbs、hbbr；结合工作目录、持久挂载、端口映射及公钥配对，验证数据库与 NAT 在线协议和 TCP 监听。支持常见端口参数、PORT 环境变量及工作目录内简单 .env 文件。若发现多套配置，可交互选择，也可以显式指定容器名或完整 ID：

~~~bash
sudo bash deploy/install-local.sh --port 8080 \
  --hbbs my-id-container --hbbr my-relay-container \
  --id-server rd.example.com:21116 --relay-server rd.example.com:21117
~~~

容器名称、域名与端口仅为示例；实际使用时按自己的环境填写。外部 ID 地址需由管理员提供或确认，已有单一中继参数可作为中继地址建议。不能把容器内网地址或宿主机出站 IP 自动当成外网访问地址；本地探测也不等于公网可达。

首次安装输入独立 admin 密码。安装器保存自己的连接配置，建立非 root 网页服务、状态库及每 15 秒运行的只读设备导出定时器。不会安装、重启、删除或改动现有 hbbs/hbbr，不读取私钥。没有可验证的服务端时停止，不会擅自新建或接管容器。已有控制台安装时拒绝覆盖；同公钥服务端的地址、端口或数据路径变化可用下文的重新接入功能。不同公钥的服务器不自动混合设备历史。

### 通用手动接入

原生二进制、非标准镜像、特殊网络/挂载布局或通过自定义配置文件启动的实例，可明确指定数据库、公钥及本机 NAT 监听地址，无需 Docker：

~~~bash
sudo bash deploy/install-local.sh --port 8080 \
  --db /srv/rustdesk/db_v2.sqlite3 \
  --public-key-file /srv/rustdesk/id_ed25519.pub \
  --query-host 192.168.1.10 --nat-port 21115 \
  --id-server rd.example.com:21116 --relay-server rd.example.com:21117
~~~

查询地址必须是本机 IPv4，并且能够取得合法 OnlineResponse。原生/host 网络的 hbbs 通常需要本机非回环地址，因为回环 NAT 监听可能是文本管理协议。手动模式必须有可访问的数据库和公钥普通文件。命令中的路径、IP、域名仅为示例。原生二进制、rootless Docker、s6 单容器/自定义镜像、IPv6-only、远程 Docker daemon 未做自动发现适配；不满足协议验证时安装会停止。仅需查看候选列表的操作不会安装系统服务。

### 访问网页

网页只监听 127.0.0.1。远程访问在自己的电脑上通过 SSH 隧道：

~~~bash
ssh -L 8080:127.0.0.1:8080 user@server
~~~

浏览器访问 http://127.0.0.1:8080 ，用户名 admin。系统服务在测试机完成了安装、认证、新设备显示在线及重启测试，尚未完成生产安全审查，不要将本地 HTTP 服务直接暴露公网。

### 独立开发测试

可直接提供可读的设备数据库和本机 hbbs NAT 监听地址，以非 root 账号运行：

~~~bash
python3 -m console.web --db /path/to/readable/db_v2.sqlite3 \
  --hbbs-port 21116 \
  --id-server rd.example.com:21116 \
  --relay-server rd.example.com:21117 \
  --public-key '替换为自己的实际服务端公钥'
~~~

手动测试使用管理员导出的最小数据库副本，不要为网页放宽原始目录或私钥权限。

## 🛠️ 控制台运维

在可信项目源码目录运行，命令只操作本项目的控制台与设备数据桥，不启停 RustDesk hbbs/hbbr。

| 命令（前缀 sudo python3 -m console.ops） | 用途 |
|---|---|
| status | 查看控制台、导出服务与定时器状态 |
| logs | 查看最近系统服务日志 |
| start / stop / restart | 启动、临时停止、重启控制台和数据导出（不修改开机启用状态） |
| backup | 备份控制台配置、状态数据库与版本 |
| password | 交互式修改控制台管理员密码，失败尝试恢复 |
| reconnect | 重新运行通用发现，校验公钥一致后更新接入配置 |
| upgrade | 从可信的更高版本完整源码升级，升级前备份，失败尝试回滚 |

~~~bash
sudo python3 -m console.ops status
sudo python3 -m console.ops backup
sudo python3 -m console.ops reconnect --id-server rd.example.com --relay-server rd.example.com
sudo python3 -m console.ops upgrade
~~~

备份目录 /var/lib/rustdesk-oss-console/backups/，不包含管理员密码、RustDesk 私钥或 RustDesk 原始数据库。备份仍有设备信息，请妥善保管。升级支持从 v0.3.0 原地迁移；旧安装没有应用 VERSION 文件时按 v0.3.0 处理。升级会短暂停止控制台服务，保留接入配置和已有设备备注；已有官方 ID/中继服务不受影响。恢复备份、彻底卸载和更换不同公钥的服务端尚需管理员单独操作。

## 📊 后台监控与管理接口

后台线程独立于浏览器运行，每轮完成后间隔 15 秒、每批 100 个 ID 查询 hbbs，当前注册设备上限 20,000（设计保护上限，未完成该规模压力测试）。单轮查询有时间预算；未查询成功的设备显示未知而非离线。状态库一次事务提交整轮数据，最近完整扫描超过 60 秒或数据源异常时，不继续把旧状态当作实时在线。历史是观测变化，不是精确上下线时刻，最多保存最近 10,000 条变化。

网页支持全局设备数量、在线/离线/未知计数、按设备 ID、名称、备注或 IP 搜索和按状态筛选。支持 CSV 导出当前筛选结果，并防护常见电子表格公式注入。

经过本地管理员认证后也可查询独立只读 JSON 接口：

~~~text
GET /api/devices?page=1&status=online&q=关键词
GET /devices.csv?status=all
~~~

支持 status=all/online/offline/unknown，每页最多 100 条；返回全量 counts、筛选数量 filtered、rows、error、stale 和 completed。CSV 导出全部符合条件的设备。接口是本项目的管理接口，并非 RustDesk 客户端 Pro API。未认证请求被拒绝；仅通过本地或 SSH 隧道使用。

## 📦 Linux 客户端一键安装

在网页的「Linux 一键安装与自动上线」区域查看脚本、复制完整命令，然后在自己管理的新 Linux 主机终端粘贴执行。

~~~mermaid
flowchart LR
    A[复制命令] --> B[校验内嵌安装脚本]
    B --> C[下载并校验官方 DEB]
    C --> D[安装并启动 RustDesk]
    D --> E[写入与读回服务器配置]
    E --> F[获取设备 ID]
    F --> G[向 hbbs 验证在线]
~~~

- 支持范围：新装 Debian / Ubuntu、amd64 / arm64、正常运行的 systemd，官方 RustDesk 1.5.4 DEB（固定发布版本及 SHA256）。
- 命令自包含，无需新设备连接控制台网站，不传输控制台密码。仍须能访问系统 APT 源、GitHub 下载及自己的 RustDesk 端口。
- 已安装客户端或存在旧配置时拒绝自动覆盖。若配置失败，尝试停止并禁用本次新装客户端；不会自动删除软件包。若在线未确认，提示检查并返回非零退出码。
- 安装程序不会生成通用永久密码，不会绕过用户授权，不安装桌面环境。注册在线不保证能捕获画面，实际远控仍需可用桌面会话及设备自身访问授权。
- 原生包安装过程可能短暂启动默认配置的服务；最终自建配置经读回、重启验证后才宣称配置成功。
- 当前通过命令生成、校验及真实 hbbs 协议集成测试；完整官方客户端在全新 Linux 主机的安装到注册流程及 ARM64 实机尚待验收。

官方配置依据：[RustDesk 客户端文档](https://rustdesk.com/docs/zh-cn/client/) · [客户端部署](https://rustdesk.com/docs/zh-cn/self-host/client-deployment/)。

## 🔒 数据与边界

| 路径 | 内容 |
|---|---|
| /opt/rustdesk-oss-console | root 所有的应用代码 |
| /etc/rustdesk-oss-console/connection.json | root 专有的已验证独立接入配置（不含私钥） |
| /etc/rustdesk-oss-console/password | root 与控制台专用组可读的管理员密码文件 |
| /var/lib/rustdesk-oss-console/bridge/peers.sqlite3 | 最小字段只读副本，超过 60 秒未刷新时后台将设备状态置为未知 |
| /var/lib/rustdesk-oss-console/state/state.sqlite3 | 控制台自己的名称、备注、设备状态缓存与观测记录 |
| /var/lib/rustdesk-oss-console/backups/ | root 专有控制台配置与数据库备份，不含密码或服务端私钥 |

控制台历史记录的是后台轮询时的观察结果。无法仅凭 OSS 查询所有正在进行的 P2P 会话。

本地 HTTP Basic 仅用于可信本地环境或 SSH 隧道，尚未实现公网 HTTPS 安全部署、生产身份管理或官方 Pro API。原生 hbbs 回环监听可能采用不同管理协议。已验证 Docker bridge 与 host 网络的非回环查询；原生二进制尚未实机验证。

## 🧪 测试

~~~bash
python3 -m unittest discover -s tests -v
~~~

可选真实 Docker 集成测试（独立临时数据库、回环 33115/TCP 与 33116/TCP/UDP，须提前准备官方镜像且端口空闲）：

~~~bash
docker pull rustdesk/rustdesk-server:latest
sudo python3 -m tests.integration_hbbs
~~~

通用发现集成测试另需 Docker Compose 插件及临时测试端口空闲：

~~~bash
sudo python3 -m tests.integration_discovery
~~~

可选在没有任何现有控制台安装的专用测试机器上执行完整 systemd 安装和清理测试：

~~~bash
sudo env RD_TEST_SYSTEMD=1 python3 -m tests.integration_discovery
~~~

新装官方 OSS 的独立集成测试需没有任何已有 RustDesk 服务的测试机，且本机已有官方镜像：

~~~bash
sudo python3 -m tests.integration_server
~~~

已验证真实隔离 hbbs 的模拟设备注册、混合在线位图、安装脚本在线检查和重启后离线状态；通用检测覆盖任意容器名、挂载、Compose 和 host 网络。真实 systemd 测试验证无人访问时发现设备、控制台备份、重置密码、重新接入、启停和 v0.3.0 → v0.4.0 升级保留备注。新装 OSS 测试使用本地官方镜像验证实际端口、公钥及拒绝重复部署；尚未实测拉取镜像路径、回滚故障注入、生产公网访问及实际远控画面。

## 🧱 后续方向

完成真实官方客户端安装到上线验收、更多部署模式、备份恢复与卸载、HTTPS 公网安全入口、故障回滚与规模压力测试、生产安全审查。其他工具可独立调用本项目，无需绑定特定部署器。Windows/macOS 自动部署、账号同步和完整 Pro 兼容 API 不属于当前版本。

协议依据：[RustDesk Server OSS](https://github.com/rustdesk/rustdesk-server) · [hbb_common](https://github.com/rustdesk/hbb_common)。独立实现只读查询，不包含上游二进制或 Pro 代码。
