# OpenList 本地接收与手动归档

返回[容器部署与备份工具](../README.md)。以下本机路径、存储及访问状态沿用 2026-11-16 至 17 的运行核实记录，本次仅整理文档；后续操作前重新核实。

## 接收与归档映射

OpenList 的 `/backup` 本地存储使用容器路径 `/backup`，Compose 将 `${HOME}/Documents/backup` 读写挂载到这里。存储驱动为 Local，实际配置字段为 `root_folder_path=/backup`，缓存时间为 0。

客户端使用已有 OpenList 账户，通过 `http://openlist.local:5244/dav/backup/` 写入；rclone 对应 `alist:backup`。账户需要该路径的读写权限。当前访客已禁用，匿名 WebDAV 和网页列表均拒绝访问；不要为备份开放访客权限。

## 项目文件与运行数据

| 用途 | 位置 |
| --- | --- |
| 手动归档上传脚本 | 本目录的 [`backup.sh`](backup.sh) |
| OpenList 部署配置 | [`../docker-compose.yaml`](../docker-compose.yaml) |
| 本机接收 → 容器 / OpenList Local | `/home/mxy/Documents/backup` → 容器 `/backup` → OpenList `/backup`，缓存 0 |
| 客户端入口 → 接收目录 | `http://openlist.local:5244/dav/backup/` / `alist:backup` → 上述接收目录 |
| 本地归档、校验文件及锁 | `/home/mxy/Documents/backup-archives` |
| 百度云端归档 | `alist:baidu/backup`，即 OpenList `/baidu/backup` |
| 部署前配置备份与验证摘要 | `~/.local/state/openlist-backup/` |
| OpenList 数据库及运行配置 | `image-tools/data/openlist/`，由 `image-tools/.gitignore` 排除 |

仓库只存放脚本、说明与部署配置。接收文件、归档、恢复副本及含凭据的配置备份留在上述运行目录，不复制进 Git。

已有的 [`../backup.sh`](../backup.sh) 用于容器服务数据目录的备份与恢复，包含停启服务操作及服务清单限制，详见[容器数据备份与恢复](../README.md#容器数据备份与恢复)；本目录脚本用于将 WebDAV 接收的文件归档后复制到百度盘。两者用途不同，互不调用。

## 手动运行

先暂停所有向接收目录写入的客户端，并等待其写入完成，再运行：

```bash
bash /home/mxy/workspace/mxy/toolbox/image-tools/openlist-backup/backup.sh
```

默认使用上表中的接收、本地归档与百度云端归档路径，脚本中的本机路径基于执行者的 `$HOME`。依赖 Bash、tar、sha256sum、rclone、flock、realpath、mktemp、mv 及可用的 `alist:` 远程配置。可按应用覆盖源目录，或指定其他本地归档目录与 rclone 目标：

```bash
bash /home/mxy/workspace/mxy/toolbox/image-tools/openlist-backup/backup.sh \
  --source "$HOME/Documents/backup/应用目录" \
  --archive-dir "$HOME/Documents/backup-archives" \
  --remote alist:baidu/backup
```

脚本用归档目录中的锁防止并行运行，先在同一文件系统的临时目录生成完整 `.tar.gz`，成功后原子改名，再生成相邻 `.sha256` 文件。文件名包含 UTC 时间和随机后缀；输出权限受 `umask 077` 限制。归档目录必须在源目录外。tar 返回失败或检测到读取期间文件变化时不会上传；但 tar 不能发现所有并发写入，暂停客户端仍是必需步骤。2026-11-16 至 17 核实时 home 位于 Btrfs，而 Timeshift 配置不包含 home；本脚本不创建快照。

## 上传重试

上传使用 `rclone copyto --immutable`，不运行 sync、不自动删除远端、不配置调度或清理。上传失败会保留完整本地归档与校验文件，可重试同一个归档：

```bash
bash /home/mxy/workspace/mxy/toolbox/image-tools/openlist-backup/backup.sh \
  --retry "$HOME/Documents/backup-archives/实际归档名.tar.gz"
```

通过 OpenList 转存百度时，请求成功可能早于后端任务完成。脚本输出“Copy requests completed”仅表示复制请求返回成功；下载恢复校验才确认该归档在远端实际可读。若尚未可读，检查 OpenList 上传任务状态，等待完成后再验证；不要删除本地归档。

## 下载与恢复验证

将下面的文件名替换为脚本实际输出，只恢复到新建的空目录：

```bash
archive='openlist-backup-实际时间和随机后缀.tar.gz'
restore_dir=$(mktemp -d "$HOME/Documents/openlist-restore.XXXXXXXX")
rclone copyto "alist:baidu/backup/$archive" "$restore_dir/$archive"
rclone copyto "alist:baidu/backup/$archive.sha256" "$restore_dir/$archive.sha256"
(cd "$restore_dir" && sha256sum --check --strict "$archive.sha256")
mkdir "$restore_dir/restored"
tar --extract --gzip --file="$restore_dir/$archive" --directory="$restore_dir/restored"
```

可用 `diff -r -- 源目录 "$restore_dir/restored"` 比较目录内容，并由原客户端实际导入或打开关键文件验证。恢复材料与本地接收目录分开，避免覆盖现有数据。

所有日期归档默认保留。请按可用容量自行制定版本保留规则，只有确认恢复成功并满足保留数量后再手动清理指定版本；本脚本不会执行清理。归档包含源目录的原始内容，本方案不增加加密层。

## 部署维护

部署维护时仅操作 OpenList 服务：

```bash
docker compose --project-directory /home/mxy/workspace/mxy/toolbox/image-tools \
  -f /home/mxy/workspace/mxy/toolbox/image-tools/docker-compose.yaml config --quiet
docker compose --project-directory /home/mxy/workspace/mxy/toolbox/image-tools \
  -f /home/mxy/workspace/mxy/toolbox/image-tools/docker-compose.yaml \
  up -d --no-deps --no-build --pull never openlist
```

Compose 的 `${HOME}` 按执行者环境解析，应由当前用户运行。维护前将 Compose、OpenList `config.json` 及 SQLite 一致备份放到仓库外运行目录；SQLite 使用 backup API，不能在运行时只复制 `data.db` 而忽略 WAL。

## 验证与未完成事项

历史运行记录（2026-11-16 至 17）：WebDAV 写入、百度上传、下载校验与解包一致性已验证，测试归档已清理。原证据目录为 `/home/mxy/.local/state/openlist-backup/setup-20261117T205502/`；此处只保留定位信息，本次文档整理未读取该目录、重跑备份或验证当前运行状态。

尚未配置自动调度、版本清理或真实客户端备份插件；接入实际客户端及其恢复验证仍待完成。后续操作先核实服务、存储与账户状态，归档时暂停客户端写入，上传后按[下载与恢复验证](#下载与恢复验证)确认远端可读。凭据、运行状态和归档继续保留在运行位置。
