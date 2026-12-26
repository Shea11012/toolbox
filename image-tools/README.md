# 容器部署与备份工具

返回[项目总览](../README.md)。Compose 与部署配置统一保存在本目录；凭据、运行状态、日志和备份留在运行位置。

## 部署与目录入口

| 入口 | 功能与注意事项 |
| --- | --- |
| [`docker-compose.yaml`](docker-compose.yaml) | Compose 部署入口，当前定义 Caddy 上传服务、Sub-Store、OpenList、PostgreSQL 与 VDF Web；服务和挂载以该文件为准。 |
| [`caddy/Dockerfile`](caddy/Dockerfile) | 构建包含 `caddyv2-upload` 模块的 Caddy 镜像。 |
| [`config/`](config/) | 服务配置与启动辅助文件；PostgreSQL 的 [`startup-wrapper.sh`](config/postgres/startup-wrapper.sh) 等待数据库就绪后执行挂载的 `startup.sql`，每次容器启动都会执行，SQL 应可重复运行。 |
| `data/` | 本机容器数据，已由 [`.gitignore`](.gitignore) 排除；不作为可分发配置。 |
| [`openlist-backup/`](openlist-backup/README.md) | WebDAV 文件接收、手动归档、上传重试与恢复验证；与容器数据备份分开使用。 |
| [`justfile`](justfile) | 旧的便捷命令：`load` 调用 `docker-compose up -d`，`test` 列出容器；`backup-openlist` 仍从 `./openlist/data/data.db` 复制，路径与当前 `data/openlist/` 不一致，使用前需处理此待办。 |

VDF Web 以宿主机用户 `1000:1000` 运行，配置和扫描数据库保存在 `data/vdf/`，全部媒体设备统一从 `/mnt/media` 映射到容器 `/media`，本机 `/home/mxy/Videos/heiheihei` 额外映射到 `/media/heiheihei`，由 Caddy 通过 `http://127.0.0.1:8081` 反向代理到容器 `8080`，Compose 不再直接暴露 VDF 端口。VDF Web 的页面与 API 使用根路径 `/`，因此采用独立端口反代，未挂载到 80 端口的子路径。认证通过 `VDF_WEB_AUTH=false` 关闭，且端口仅绑定 `127.0.0.1`；`/mnt/media` 需预先存在并挂载媒体设备。媒体卷可写，以支持在 Web 界面删除重复视频。去重设置保存在 `data/vdf/config/VDF/web-settings.json`：扫描目录 `/media`，仅处理视频，每个视频均匀采样 5 帧，启用 pHash（默认要求至少 60% 采样帧通过 96% 相似度阈值），包含离线记录并比对整个数据库。

从项目根目录定位 Compose：

```sh
docker compose --project-directory image-tools -f image-tools/docker-compose.yaml config --quiet
```

该命令仅用于后续操作前检查 Compose 配置，本次文档整理未运行。部署某个服务时显式指定服务名；OpenList 的维护示例见[文件归档说明](openlist-backup/README.md#部署维护)。`${HOME}` 按执行命令的用户环境解析。

OpenList 的容器名为 `openlist`，服务数据由 `data/openlist/` 映射到 `/opt/openlist/data`。本机接收目录到容器 `/backup`、WebDAV / rclone 客户端入口及本地和百度归档的对应关系，统一见 [OpenList 接收与归档映射](openlist-backup/README.md#接收与归档映射)。维护时保留 OpenList 已有的 `/baidu`、`/aliyun` 存储挂载；它们属于 OpenList 存储配置，与 Compose 的宿主目录映射分开核对。

## 容器数据备份与恢复

从项目根目录按脚本实际参数调用：

```sh
bash image-tools/backup.sh backup "$HOME/backup/image-tools"
bash image-tools/backup.sh restore "$HOME/backup/image-tools"
```

第二个参数为备份目录，省略时默认 `~/backup/image-tools`。脚本固定处理 `openlist`、`openviking`：备份相应 `data/` 子目录为带时间戳的压缩包；恢复时按修改时间为每个服务选取最新归档，将现有数据目录改名为 `.bak.时间戳` 后解包，并尝试修复所有权。

这两个动作都会调用 Compose 停服务，完成后再启动。当前 Compose 未定义 `openviking`，脚本还会忽略停启服务命令的失败；使用前需核对实际服务清单并确认停机成功，不能把脚本继续执行当作一致性保障。此入口尚未在本次整理中验证，也不等同于 [OpenList 文件归档脚本](openlist-backup/README.md#手动运行)。

文件归档脚本只打包接收目录，归档前需暂停客户端写入；上传失败时按其 [重试说明](openlist-backup/README.md#上传重试) 使用原归档。自动调度、版本清理及真实客户端备份插件的待办统一记录在[验证与未完成事项](openlist-backup/README.md#验证与未完成事项)。

## Caddy 部署说明

在本目录权限为 600 的 `.env` 中设置 `SUB_STORE_FRONTEND_BACKEND_PATH`，与 Sub-Store 保持一致。`CADDY_TAIL_IP` 默认是 myarch 的 Tailscale IPv4。确保 tailscale0 先就绪。80/8080 绑定回环和 Tailnet 地址，8081 仅回环。规则目录只读，上传目录为 `data/uploads`，POST /upload 上限 32 MiB。旧 /assets/clash/ 和 /assets/rules/sub-store/ 转至 /assets/rules/。旧域名必须能解析到新监听地址。
