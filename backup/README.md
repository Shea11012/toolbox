# 本地加密备份与云端归档

返回 [toolbox](../README.md) · [Hub 个人备份规范](/home/mxy/workspace-hub/docs/backup.md)（设备分工、权限与验收）。

本目录将 `~/Documents/backup` 中的配置与敏感数据做成 restic 本地加密快照，再打包复制到百度云端。快照、上传、回读与清理均手动运行；仅本地状态监听可选用 systemd 用户服务，无 timer。[容器数据备份与 OpenList 接收挂载](../image-tools/README.md)另见部署说明。

**只查状态**：只读已有 `backup-record.md` 的授权摘要，分别看各段时间和[三种证据](/home/mxy/workspace-hub/docs/backup.md#三种证据)。`record.py` 会开仓、读源并写状态，`watch.py` 离线但也会读源和写状态；`compare.py` 默认不写基线，但要跨机读文件。均不属于单纯查看报告。

## 应用原生备份试运行（与 restic 并行）

仅手动选择应用，**不修改 restic 的快照范围、保留策略和监听基线**。在 `~/workspace/mxy/toolbox/backup` 运行；须使用本机账号和真实系统主机名，先暂停相关应用的写入。依赖 Linux、Python 3.12+、libzstd、glibc；发布另需 rclone。没有自动上传、应用导入、跨机覆盖或自动删除。

| 选择 | 本次来源 | 产物 |
| --- | --- | --- |
| `magpie` | 主动执行 `magpie backup`，保留默认的 Library、模型、供应商密钥和使用历史，不附加订阅登录或额外 Agent 设置。绝不从已有导出、自动 JSON 或 usage/ 挑选，失败不回退 | `magpie.magpie-backup` 与 `magpie.password.age` 成对保留 |
| `rime` | 本设备 `apps/rime/` | `rime.tar.zst`（未加密，可能含个人词库） |
| `scriptcat` | `extensions/ScriptCat/` | `scriptcat.tar.zst`（未加密，上传前核对变量与存储内容） |
| `keepass` | 仅 `secrets/keepassxc/Passwords.kdbx` | `Passwords.kdbx` 原文件，不解锁 |

**Magpie 长期备份**：每次随机生成独立口令，通过 stdin 交给原生 CLI，并用 age 同时加密给两台电脑。口令密文内绑定批次名与原生文件摘要；创建时做本机解密核对。不设长期口令，不调用 fnox，不变更 restic。现有本机身份 `~/.envs/fnox-age.key`（0600）不得跨机复制；保留独立恢复材料。两台机器都丢失身份且没有可用的独立恢复材料时，归档无法解锁。

首次核实 hc 对端主机身份、账号及相同的 Toolbox 路径后，从 myarch 运行 `python3 -B magpie_pair.py pin-both --to y7000p --apply`，两端仅固定公钥清单 `~/.config/toolbox/magpie-recipients.json`（0600），已有不同值则停止。仅在本机固定用 `pin` 替代 `pin-both`。公钥清单不入仓库；换钥需另行核准并保留旧身份供旧批次恢复。此后本机创建归档不要求对端在线。先确认两端 age 和 Magpie CLI 兼容，升级后复验。

```bash
# 不带 --apply 只列选择，不取密、打包、联网或写记录。可只选其中一项。
python3 -B apps.py create magpie rime scriptcat keepass
# 本地生成；只在成功时用标准输出返回的确切目录，不按 mtime 找“最新”。
run=$(python3 -B apps.py create magpie rime scriptcat keepass --apply) || exit 1
python3 -B apps.py verify "$run"
# 仅文件恢复；目标须不存在，父目录须存在，放在源和状态目录外。
python3 -B apps.py restore "$run" "$HOME/Documents/app-recovery" --apply
```

每批次在本机状态目录 `apps/<设备>-<UTC 时间>-<随机后缀>/`，含 `manifest.json` 和所选文件。压缩包只收普通单链接文件，不保存空目录、mtime 或原权限；单树最多 2 万个文件、展开的 tar 限 128 MiB，单个原生文件限 1 GiB，在内存中验证。文件恢复到对应相对路径，文件 0600，目录 0700。备份时校验路径和内容、隔离恢复并复扫静态源，成功后发布本地批次。失败先检查批次和记录，勿把旧包当成本次产物。文件恢复不导入应用，摘要匹配不代表已成功解密或可用。

**恢复 Magpie**：从完整批次目录（不是解包后的目录）运行 `python3 -B apps.py check-magpie "$run" --source-device myarch`，在任一端验证批次和口令解密；来源按实际创建端填写。导入必须另获授权、确认接收端改动和回退点，使用 `python3 -B apps.py import-magpie "$run" --source-device myarch --manifest-sha256 "$trusted_digest" --apply`。摘要取自源机独立保存的 `apps_created` 记录，不能从下载件自证。导入后核验 Library 与 Agent。v1 独立旧导出仅支持文件恢复，仍需原口令。

**临时同步，不代替归档**：在有目标 hc 注册的源端运行 `python3 -B magpie_pair.py sync --to y7000p` 默认只预览。核实两端状态、保存目标端可用回退点、另获明确覆盖授权后才追加 `--apply --confirm-replace y7000p`。两端脚本路径须一致。一次性口令和原生密文通过受信任的 hc 非终端标准输入发送，不经参数或日志；只在私有临时目录中落地密文，不保留口令。接收端会修改现有配置，运行 `magpie restore`、`magpie library sync`、`magpie ls`。超时或中断时先检查目标，不能推断未导入，也不要盲目重试。

**上传与回读分开授权**。`app_cloud.py` 只接受本机原始批次及对应创建记录，固定目标 `alist:/baidu/backup/apps/<设备>/<批次>/`。y7000p 须显式提供 OpenList URL（见下文）。上传时先传所选产物、最后清单，使用 `copyto --immutable`。含未加密压缩包的批次还须确认明文风险并追加 `--allow-plaintext`。不联网的预览不验证远端可达性。

```bash
python3 -B app_cloud.py upload "$run"                  # 仅预览
python3 -B app_cloud.py upload "$run" --apply          # 仅适用于无明文批次
# 获准且确认转存完成后，逐项回读，对照本地清单并执行隔离文件恢复
python3 -B app_cloud.py readback "$run" --apply
```

每次完成本地创建、请求上传和回读分别更新本机 `backup-record.md` 的独立摘要和设备历史。既有 restic 待处理数字仍相对原快照，不因新批次成功而清零。应用包尚无自动轮换；保留本地批次与创建证据供回读。灾难恢复时可将完整批次下载到独立私有目录，保留批次名，在原设备身份下用 `apps.py verify/restore`；另从可信记录比对清单摘要，勿把同处下载的清单当作来源证明。

**应用批次保留**：`python3 -B app_retention.py` 离线预览本机；`--scope cloud` 只依据当前目标的历史回读，不实时列云端、不执行云端删除。Magpie、Rime、ScriptCat 各留最近 2 份；KeePass 留最近 10 份与最近 6 个有记录的 UTC 月份各最新版本的并集。混合批次按并集整批保留，建议 KeePass 单独成批。已发生云端操作的本地原件受保护，避免破坏回读依据。仅从未传输的合格本地批次可在两端独立恢复验证、明确逐批授权后按 `--help` 指定批次和预览 ID 清理。没有自动过期或批量清理。

## 文件与职责

| 文件 | 作用 |
| --- | --- |
| [`snapshot.sh`](snapshot.sh) | 创建或初始化本地 restic 仓库，快照 `apps/`、`extensions/`、`secrets/` |
| [`publish.sh`](publish.sh) | 从静默仓库生成 `.tar` 与 `.sha256`，通过 rclone 上传；支持已生成归档重试和 `--dry-run` |
| [`restore.sh`](restore.sh) | 从本地仓库或已下载的归档恢复到新的空目录 |
| [`check.sh`](check.sh) | 检查仓库结构与数据块完整性 |
| [`pack-books.py`](pack-books.py) | 将书籍目录打包为带清单和校验和的 ZIP；不删除源文件 |
| [`upload.py`](upload.py) | 按白名单预览或复制资源和笔记，支持远端回读抽查 |
| [`record.py`](record.py) | 在备份根目录生成 `backup-record.md`，汇总最新快照、未备份变更和云端状态 |
| [`compare.py`](compare.py) | 双机比较；保存或迁移基线须显式选择 |
| [`restic-fnox`](restic-fnox) | 本机 restic 专用取密入口，不直接调用取密 |
| [`cleanup.sh`](cleanup.sh) | 按保留策略预览或清理本地快照、本地导出和云端旧归档 |
| [`backup-watch.service`](backup-watch.service) | 可选 Linux 用户服务，只运行离线状态监听 [`watch.py`](watch.py) |
| [`_common.sh`](_common.sh) | 默认路径、凭据检查、校验和与运行锁的公共函数 |

快照目标之外的 `resources/`（书籍、壁纸、录音）和 `notes/` 不纳入 restic。资源文件另用 `rclone copy` 按需上传，不用 `sync`，也不要在一条任务里与关键配置备份绑在一起。

## 设备与默认路径

运行时只接受系统 hostname `myarch`、`y7000p`。旧名 `home-laptop` 仅在读取历史快照及归档证据时归属 y7000p，不再允许作为运行身份。y7000p 在仓库归属预检后按相同源路径选择父快照（`--group-by paths`），不重写旧快照或重新初始化。可用 `BACKUP_DEVICE` 断言逻辑设备名，不能用它冒充另一台。下表为 **myarch 原路径**，不迁库、不改归档名。y7000p 的仓库、云端路径末段改为 y7000p，状态根（含自定义 `BACKUP_STATE_DIR`）追加 `/y7000p`，锁、导出、历史和基线随之隔离。两端原明文密码文件均已删除，解锁材料按设备独立保管，不分发。

| 项目 | 默认值 | 覆盖方式 |
| --- | --- | --- |
| 备份源目录 | `~/Documents/backup` | `BACKUP_SOURCE_ROOT` 或 `snapshot.sh --source DIR` |
| 本地 restic 仓库 | `~/.local/share/restic/myarch` | `BACKUP_REPOSITORY` 或 `--repo DIR` |
| 运行状态与导出目录 | `~/.local/state/restic-backup/` | `BACKUP_STATE_DIR` |
| restic 认证 | 本机 `restic-fnox`（下文说明） | `BACKUP_PASSWORD_FILE` 或 `RESTIC_PASSWORD_FILE` |
| 云端目标目录 | `alist:/baidu/backup/restic/myarch` | `BACKUP_CLOUD_DIR` 或 `--remote REMOTE:PATH` |
| 本机 OpenList WebDAV | `http://127.0.0.1:5244/dav` | `RCLONE_CONFIG_ALIST_URL` |

仓库、状态均放在源外，互不嵌套。云端覆盖路径必须以本机设备段结尾，不含其他设备段。仅 myarch 默认使用回环 URL；笔记本访问 alist 必须显式设置 `RCLONE_CONFIG_ALIST_URL`，不改配置；2026-12-27 实测 y7000p 可用 `RCLONE_CONFIG_ALIST_URL=http://myarch:5244/dav`（需 myarch 在线且 OpenList 监听可达）完成上传和回读。共享 resources / notes 的 `upload.py --apply` 和回读只在 myarch 执行；笔记本可离线预览。快照追加、发布和清理前检查仓库全部快照的 hostname，混库、来源不明则停止。恢复可手选仓库或下载包，需另核实来源和对应凭据，结果写入独立目录。

## 首次准备

1. 确认已安装 Python 3.12+、restic、rclone、flock、realpath、tar、sha256sum、cmp。Arch 上示例：`sudo pacman -S --needed restic`。
2. **仅全新仓库**创建独立密码文件并限制权限；现有设备跳过，切勿给旧仓库生成新密码。**下面的命令只创建新文件；已有文件时不要覆盖。** 密码文件还要单独保存在仓库和本机之外，丢失密码无法恢复快照。

```bash
python3 - <<'PY'
from pathlib import Path
import os, secrets
os.umask(0o077)
p = Path.home() / '.envs/restic-password.txt'
p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
with p.open('x') as f:  # 独占创建；已有文件或链接时直接失败
    f.write(secrets.token_urlsafe(48) + '\n')
PY
```

**restic 认证顺序**（Shell 入口、record.py 和保留检查共用）：

- record.py 的显式 `--password-file` 优先；否则沿用非空 RESTIC_PASSWORD、RESTIC_PASSWORD_FILE 或 RESTIC_PASSWORD_COMMAND（只设一种），再选 BACKUP_PASSWORD_FILE。显式密码文件须为可读普通文件，组和其他用户无权限，建议 0600。
- 都未指定时，若本机存在 `$HOME/.config/fnox/restic-<逻辑设备>/fnox.toml`（myarch 或 y7000p），自动将本模块同目录 restic-fnox 的绝对路径交给 RESTIC_PASSWORD_COMMAND。该可执行文件随模块提供，正常取密仅供 restic 调用；脚本建议 0700；设备配置目录须本人所有、组和其他用户无权限（建议 0700），配置与身份均须本人所有、单硬链接、非空普通文件、权限恰为 0600，勿将凭据放入项目、参数、日志或同步范围。成功仅向 stdout 返回密码，失败非零退出，不要手工打印测试。
- 配置存在而脚本缺失、不可执行或解密失败时停止，不自动换用旧文件。仅无本机配置时兼容旧路径 `~/.envs/restic-password.txt`，两端均已无此文件；紧急恢复须自行提供安全副本，在受信环境单次显式指定 RESTIC_PASSWORD_FILE，先清除冲突的其他 RESTIC_PASSWORD* 变量。切换只是取密方式变化，不生成或更改仓库密码，保留离线恢复材料。

3. 仅新仓库初始化并创建第一份快照。已手动 `restic init` 的本机空库直接运行 `./snapshot.sh`（不加 `--init`）；只有首快照预检允许空列表，发布和清理要求已有本机快照。全新仓库示例：

```bash
cd ~/workspace/mxy/toolbox/backup
./snapshot.sh --init
./check.sh
```

`--init` 只用于全新仓库，仓库已存在时会报错。之后每次手动创建增量快照：

```bash
./snapshot.sh
./snapshot.sh --tag before-upgrade
```

快照只包含 `apps/`、`extensions/`、`secrets/`，不包含资源目录。脚本不会自动 `forget`、`prune` 或删除任何版本。

## 上传到百度云端

先生成归档并校验，不联网，但会访问仓库、写锁和本地导出。后续无参数发布会另建新包，复用这份用 `--archive`：

```bash
./publish.sh --dry-run
```

myarch 的预览结果在 `~/.local/state/restic-backup/exports/`，归档包含 restic 加密仓库、排除临时的 `locks/`，旁边有 `.sha256`。确认需要上传时再手动执行：

```bash
./publish.sh
```

上传使用 `rclone copyto --immutable`，目标文件名带 UTC 时间和随机后缀；不删除远端任何文件或旧版本。若上传请求失败，本地归档和校验文件会保留，按脚本输出的 `--archive` 命令重试：

```bash
./publish.sh --archive "$HOME/.local/state/restic-backup/exports/实际文件.tar"
```

通过 OpenList 转存百度时，请求成功可能早于后台完成。**必须下载回来并通过校验和恢复测试后，才确认远端副本可用；不要立即删除本地归档或旧版本。**

重试也要有密码和临时解包空间：同时核对设备前缀、校验文件和包内快照来源。转存结束后，单独回读（只给归档名，不给路径；同样支持 `--remote`）：

```bash
./publish.sh --verify "$archive_name"
```

下载归档对并核对 SHA256、检查包内仓库全部数据、实际恢复最新快照到私有临时目录并校验范围。预留含明文恢复的临时空间。不是上传命令，不会删除远端数据。

## 恢复

选择源、仓库和状态目录之外的私有新目录或空目录。`--dry-run` 也可能建目录、解包和取密。`restore.sh` 不自动执行 `restore --verify`，恢复后另行核验；应用导入另授权。

从本地仓库恢复最新完整快照：

```bash
./restore.sh --target "$HOME/Documents/restic-restore"
```

只恢复部分目录：

```bash
./restore.sh --target "$HOME/Documents/restic-restore" \
  --include apps --include secrets
```

恢复指定快照（用 `restic snapshots` 查看 ID）：

```bash
./restore.sh --target "$HOME/Documents/restic-restore-new" --snapshot 快照ID
```

从云端归档恢复，先下载 `.tar` 和同名 `.tar.sha256` 到新目录，再执行：

```bash
verify_dir=$(mktemp -d "$HOME/Documents/restic-from-cloud.XXXXXXXX")
base='myarch-实际时间-实际后缀.tar'
RCLONE_CONFIG_ALIST_URL=http://127.0.0.1:5244/dav \
  rclone copyto --immutable "alist:/baidu/backup/restic/myarch/$base" "$verify_dir/$base"
RCLONE_CONFIG_ALIST_URL=http://127.0.0.1:5244/dav \
  rclone copyto --immutable "alist:/baidu/backup/restic/myarch/$base.sha256" "$verify_dir/$base.sha256"
./restore.sh --archive "$verify_dir/$base" --target "$verify_dir/restored"
```

`--archive` 会先验证相邻 `.sha256`，再解包到临时仓库并恢复；需要和创建该快照时相同的 restic 密码。恢复结果放在独立位置，按授权核对关键文件。

## 完整性检查

```bash
./check.sh                 # 仓库结构、索引和快照一致性
./check.sh --subset 10%    # 抽查部分数据块
./check.sh --read-data     # 读取全部数据块，耗时更长
```

检查失败时保留仓库和归档，不要运行 `prune`、`unlock` 或覆盖旧快照；先排查原因并保留可用副本。

## 多文件课程打包

单本书籍继续保留原文件，多文件课程按主题打包。默认从 `~/Documents/backup/resources/books` 读取，输出到 `~/Documents/backup-archives/books`：

```bash
cd ~/workspace/mxy/toolbox/backup
./pack-books.py --dry-run '计算机/课程与面试/业务开发算法'
./pack-books.py '计算机/课程与面试/业务开发算法'
```

每个目标生成同名 `.zip`、`.zip.manifest.tsv` 和 `.zip.sha256`。ZIP 内保留课程目录层级，并内嵌一份内容相同的 `MANIFEST.tsv`；清单记录每个文件的相对路径、字节数和 SHA-256。PDF、EPUB 等已压缩格式不重复压缩。默认拒绝覆盖已有归档，`--force` 才会原子替换。源文件保持不变，不上传也不删除任何内容。

## 手动上传资源与笔记

在本目录执行。目标固定为 `alist:/baidu/backup`，使用已有 rclone 配置与上面的 WebDAV URL。仅 `--apply` 执行 `rclone copy`；不 sync、不删除远端，但同名文件可能更新。先暂停源端写入，确认预览中每项均可**明文**上传；不靠文件名过滤识别正文秘密。

```bash
./upload.py                          # 离线预览两类；同 --dry-run
./upload.py resources --apply        # 只上传资源
./upload.py notes --apply            # 只上传笔记
./upload.py --apply                  # 或一次上传两类
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip'
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip.manifest.tsv'
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip.sha256'
./upload.py notes --verify 'notes/实际相对文件名.md'
```

- 源根使用 `BACKUP_SOURCE_ROOT` 或 `--source`。只遍历 `resources/books`（单本 PDF/EPUB/MOBI/AZW/AZW3/DJVU/TXT）、`resources/pictures`（常见图片与动态壁纸）、`resources/audios`（仅 `.age` 加密包） 和 `notes`，保留相对路径。根记录、快照目录、隐藏项、链接、常见密钥和冷归档不在上传清单。不要在这些目录混放凭据。
- 名含“课程”或名为 courses 的分类下一级目录，以及在打包目录有同路径 ZIP 或伴随文件的目录，均按课程处理。其他课程显式重复指定 `--course 相对书籍目录`。包目录可用 `--archives` 指定，与打包的 `--output` 一致；不整目录上传。每次先对源文件重算清单，核对 ZIP 成员及内容、内外清单、SHA256，再用三件套代替原目录。缺件、内容过期或有排除项时本次计划拒传，先核实再重新打包。
- 上传请求完成后等待 OpenList 转存，`--verify` 只接受当前清单中相对目标根的单文件，从远端 `copyto` 到全新临时目录，比对本地 SHA256；课程覆盖必须像上例逐一回读三件，再按[备份记录](#备份记录)核实源路径覆盖。抽查不等于全量核验。只有实际回读 SHA256 一致的条目才进入设备、源和目标隔离的 `verified-*.json`；重验前使该项旧证据失效，失败不补回。上传请求不建立基线。执行 `./record.py` 或下次监听扫描后更新待处理段。

## 备份记录

`~/Documents/backup/backup-record.md` 是给人查看的状态记录，由 `record.py` 生成。它位于备份根目录，不在 `apps/`、`extensions/`、`secrets/` 快照范围内，也不上传云端。`snapshot.sh` 快照成功或 `publish.sh` 上传成功后会尝试刷新本地记录（不含 `upload.py`）；遇到刷新警告应另核对报告时间。需要同时更新云端归档和资源统计时手动运行：

```bash
./record.py --cloud
```

设备状态目录的 **pending.json** 保存本机源和仓库标识摘要、快照完整 ID、路径摘要、内容 SHA256、元数据缓存及待处理统计。它与上次监听扫描、双端确认基线分开，不要上传。首次或升级后手动运行 ./record.py 建立；后续 ./snapshot.sh 成功自动刷新。快照命令记录 restic 的实际返回 ID 和退出状态；与当前仓库头不符、已知失败快照、读取失败均不据此清零。非本机或不同源范围的快照不作本机内容基线。

- 首次以 restic --no-cache ls / dump 读取固定快照，流式散列，不解包落盘。相同 ID 复用；换快照时根据 restic diff 判定可复用内容，仅单独读取必要文件，旧快照已清理等无法复用时可全量重建。首次会读取快照和源内容，预留时间。快照后的源变化仍是待处理，绝不用当前源反推快照。
- 核心目录按路径比较普通文件内容和链接文本（不跟随）。同路径多次修改只计一次，恢复原文不计内容修改，新建再删除抵消，改名计删除和新增；内容相同但 mtime/ctime 变化单列。源端按设备、inode、模式、大小、纳秒 mtime/ctime 缓存内容摘要，未变不重复读取。忽略监听临时项和根记录。扫描非原子，持续写入时应暂停后复查。
- resources / notes 按当前源路径统计历史回读覆盖。无证据为未知；仍有未核对、历史文件本地缺失或包证据不全/过期为部分；否则为完整。完整是有可比基线，不是内容未变，另看内容修改数。排除上传但在扫描范围的文件也可能未核对。上传请求、时间戳和云端总数都不是证据。
- 课程包只认默认归档目录 `~/Documents/backup-archives/books` 下、与源课程相同相对路径的 ZIP、.zip.manifest.tsv、.zip.sha256。三件都须有同设备、源、目标的实际回读摘要；再比对本地三件、校验行、当前源重建的清单、包内清单、成员集合及逐成员大小和 SHA256。按源路径与直接回读去重，三件本身不计入源数。首次检查会读取源和 ZIP；后续仅在源摘要、对象证据及包元数据不变时复用验证结果。
- 源增删改、包损坏或证据不完整会撤销该包覆盖并提示；整目录缺失也不能当作完整。先核对原件，必要时重新打包，再手动预览、上传并逐件回读。自定义归档位置不推断覆盖。不保证云端当前仍可读。

记录以 0600 原子替换，只保留快照短 ID、时间、大小、变更数量、本地资源和 notes 总量及归档对数；不写文件名、凭据位置或原始错误。`--cloud` 另查本机设备的远端归档，myarch 还查 resources 和 notes；统计不等于已验证。`--output` 自定义目标放在源、状态与仓库外。沿用上表环境变量及 `XDG_DATA_HOME`、`XDG_STATE_HOME`，参数见 `./record.py --help`。

报告区分本机、快照 hostname、检查时间和变更来源（无证据为未知）。设备状态目录中的 `history-<设备>.jsonl` 以 0600 追加摘要，记录检查、快照、上传请求、回读恢复和监听，不含源文件名、密码、URL 或原始错误。只查已有记录请直接阅读，不运行刷新命令。请求完成仅代表两次复制命令成功；仅以同设备、目标、快照和对应归档的实际回读恢复成功作为验证证据，新请求重置验证。既往成功不担保当前可读，不按数量或时间推断。共享文件抽查不算 restic 验证。历史追加与滚动共用独立文件锁；首次监听留摘要，以后无变化不追加。追加后超过 1 MiB 时原子移除超过 30 天的 watch 行，其他操作证据不按大小或年龄清除，因此不是硬上限。

## 双端只读比较

先确认两机同版本、授权和 `hc machine ls` 注册名、用户、目录。只在手动执行时通过 hc 在另一台运行同目录脚本（可用 `--peer-dir 绝对目录`）；对端沿用其环境的备份根。无 SSH 自动回退。

```bash
python3 -B compare.py                    # 只读 JSON 摘要
python3 -B compare.py --save-baseline    # 明确确认后才写本机基线
```

按相对路径和内容 SHA256 比较普通单链接文件；只交换摘要，不复制或删除。范围为 apps、extensions、resources、notes；排除 books、根记录、链接、临时项、常见密钥路径及 Rime 独立目录（rime、fcitx5-rime）。不要在共享树混放改名的私钥。默认不读 secrets；经授权两条命令均可加 `--keepass`，仅额外比较固定加密库，使用独立基线。摘要也属私有状态。

基线由本机、对端设备、解析后的本机源路径和比较范围（默认或加 KeePass）确定。`--peer-dir` 只定位对端脚本，不再改变基线。升级时先迁移再比较，切勿用 `--save-baseline` 代替迁移。旧格式不记录对端数据根，须人工确认仍比较原数据源。

在 myarch 本机沿用原源与状态环境，暂停并发基线写入，在本模块目录执行：

```bash
python3 -B compare.py --migrate-baselines-from /home/mxy/.local/opt/personal-backup
# 同命令再执行应显示“新增 0”，逐字节复核两份
python3 -B compare.py --migrate-baselines-from /home/mxy/.local/opt/personal-backup
# 确认对端已更新到相同目录及版本，并已授权比较加密库后：
python3 -B compare.py
python3 -B compare.py --keepass
```

迁移只在本机按旧参数原文定位两份文件，不扫描当前内容、不连对端。两份都通过设备、范围、格式、摘要与时间检查后才逐份原子新建，原件保留；缺失、链接或冲突时报错，不覆盖。两份并非一个事务，中断后可原命令重试。普通比较不写状态，两次比较应均为 `first: false`；是否一致另看 `equal`。

首次仅列单端存在或两端不同，不推断删除。此后分别统计新增、修改、删除；双方均变时另计同变或冲突（含删改）。输出 `equal` 判断是否一致，正常比较有差异也返回 0。仅两端非空、一致且本地复扫不变才允许显式更新。离线、超时、设备不符或清单错误返回非零，不更新。比较不是原子快照，先暂停写入；分叉时人工保留两版再处理。

## 本地状态监听（Linux）

```bash
python3 -B watch.py                          # 默认静默 120 秒后汇总，Ctrl-C 停止
python3 -B watch.py --debounce 1 --max-wait 5 --duration 15  # 秒；到期不强制刷新
python3 -B test_backup.py Backup.test_watch Backup.test_overflow -v  # 临时目录，约 2 秒
```

通过 libc inotify 递归监听 apps、extensions、secrets、resources（含 books）和 notes。myarch 另监听已有的默认课程归档树和状态目录内 verified 清单的替换，不把这些对象计入源变化；启动后首次创建归档根时应手动刷新或等下一次源变动。启动与队列溢出重扫，目录变动重建监听；忽略根记录、常见临时写及链接目标。静默 120 秒或本批首个有效事件后 600 秒（--max-wait）即触发扫描，以先到为准；等待使用 select，不轮询。监听摘要仍只表示相对上次扫描的元数据变化；另读本地保存的基线和需核对的源文件，更新 pending.json 和待处理段。没有基线时显示未知，不启动 restic。向设备状态目录写 `watch-*.json`、`watch-report.json` 和历史，并在终端输出摘要；仅当根记录为本工具生成的本机报告时，在共享状态锁和目录锁下原子更新待处理段和末尾监听摘要，不创建报告或更新快照、云端证据。record.py 重建时合入同源最新摘要；非工具文件请先自行移开。短测：`python3 -B test_backup.py Backup.test_first_watch Backup.test_watch -v`。监听不调用取密入口、hc/restic/rclone，不联网、不安装服务；扫描可读取 secrets 下的源文件计算摘要，须有相应授权。未达防抖时间的变更在下次启动重扫；监视额度不足时报错退出。最长等待不含锁等待和扫描耗时。默认前台手动运行。只需离线刷新一次可用 `python3 -B watch.py --duration 0.1`（会写本地状态与已存在的工具根报告）。

可选用户服务（仅默认目录布局，单实例，不与前台监听并行）：在模块目录运行 `systemd-analyze --user verify ./backup-watch.service` 做静态校验。确认用户服务支持文件系统隔离与 seccomp 后，由操作者自行安装启用：

```bash
install -Dm644 backup-watch.service ~/.config/systemd/user/backup-watch.service
systemctl --user daemon-reload
systemctl --user enable --now backup-watch.service
systemctl --user status backup-watch.service
```

不配置 timer，不启动备份，不调用取密程序；禁用网络系统调用。源根须允许创建临时文件和 rename，不能只给单个报告文件写权限。服务只更新已有且识别为本机的根报告；未创建时仍写设备状态。

隔离验收：`python3 -B test_backup.py Backup.test_pending Backup.test_max_wait Backup.test_history Backup.test_fnox Backup.test_upload -v`，完整回归 `python3 -B test_backup.py -v`。使用临时 HOME、临时 restic、本地 rclone alias 和模拟配置，不需要真实 fnox 或远端。

### 设备本地的 fnox 初始化与恢复

两台 Arch Linux 均由 mise 按 `fnox@latest` 管理，不固定版本。当前两端已完成迁移、删除原明文密码，不要再次初始化。仅首次迁移且已授权时，在本机确保 age、restic 和 mise 可用、原密码文件由本人持有且权限 0600，并执行 `./restic-fnox --setup`。它不会更改仓库密码或覆盖已有配置；在本机生成或复用独立的 `~/.envs/fnox-age.key`，通过标准输入在本机加密，核对一致后才启用。配置与身份文件均为 0600。禁止全局注入、跨机复制私钥或直接运行取密命令。默认只允许系统 restic 子进程调用此入口（防误操作，不是同 UID 安全隔离）。

新迁移在独立验证前保留原文件，脚本不自动移除。日常无显式覆盖时 `./check.sh --read-data` 只验证本机解锁和数据块。`restic-fnox` 固定读取当前用户的设备身份，不能用这次成功证明 KeePass 可恢复。

**独立演练（本人逐机操作）**：按[恢复依赖](/home/mxy/workspace-hub/docs/backup.md#独立恢复与清理)先确认主库能独立解锁。本人在密码管理器的图形界面选择本机对应条目的身份附件，不打开预览。优先在本机私有内存目录（0700，非同步目录）另存为新文件，绝不覆盖现用身份；用本地静默二进制比较（如 `cmp -s`，退出 0 相同、1 不同、其他为错误），只记结论。缺件、不符或无安全交互条件即停。

独立验证原密码时，在无凭据变量、无密码命令的私密本地终端直接用系统 restic，显式指定该机仓库，仅在隐藏提示输入由主库独立取得的原密码。用 `restic --no-cache --repo 本机仓库 restore 快照ID --include 已知非敏感文件路径 --target 私有空目录 --verify`，确认该文件确实恢复并核对内容。仅验证所选范围；不证明附件已独立解密 fnox。若要验证附件链，须在不能访问现用身份的隔离环境中，仅用附件和匹配的设备密文完成同样的恢复。不要把密码、附件或输出发给 Agent。

## 保留策略

[`cleanup.sh`](cleanup.sh) 默认只预览，不删除；仍会取密、加锁并在指定 `--cloud` 时访问远端。执行 `--apply` 前须满足[独立恢复与清理](/home/mxy/workspace-hub/docs/backup.md#独立恢复与清理)并取得明确删除授权，脚本不会检查 KeePass 恢复条件：

```bash
./cleanup.sh --cloud              # 预览本地快照、本地导出和云端归档会怎样清理
./cleanup.sh --cloud --apply      # 仅在上述条件满足且复核预览后执行
```

默认 `--keep-last 10 --keep-monthly 6`，由 restic forget 按默认 `host,paths` 分组取最近 10 份和 6 个月度保留集的并集，非固定 16 份。历史主机名可能另成组，别与快照选父的 `--group-by paths` 混淆；`--keep-exports 2 --keep-cloud 2` 各保留最新两对。只认本层 `<设备>-YYYYMMDDTHHMMSSZ-八位英数字.tar` 和同名 `.tar.sha256`。默认或 `--dry-run` 只列计划；不加 `--cloud` 不查、不清云端。

`--apply` 先列全所有选中位置，检查本地仓库，对每个保留对核对文件名与 SHA256、解包、`restic check --read-data`、实际 `restore --verify` 到临时目录并检查恢复范围。云端两件均重新下载。待删对也逐一下载（云端）、校验和解包查来源，带宽和耗时按全部归档估计。各端最新归档的最新快照必须等于本地最新快照。缺对、数量不足、列举失败、校验或恢复失败、复查清单变化均在 `forget --prune` 和删除前停止。预留足够私密临时空间（含明文恢复，必要时设置 `TMPDIR`）。删除并非跨端事务，执行中断后先重新盘点，不盲目重试。

快照、检查、本地恢复、发布（含上传）、清理共用设备状态目录中的 `operation.lock`；不要并行直接运行 restic、手工操作归档或修改远端。运行 `python3 -B test_backup.py -v` 可用临时 HOME、仓库和本地 rclone alias 做隔离回归。

## hc 单文件密码库分发

只分发已授权的**加密库文件**，不传解锁密码、密钥文件、整个目录或明文导出。每次单向、逐台确认：

1. 按 Hub 的[分发范围](/home/mxy/workspace-hub/docs/backup.md#分发)、[多设备环境](/home/mxy/workspace-hub/docs/multi-device.md#个人备份与分发)和[远程操作](/home/mxy/workspace-hub/docs/tools.md#远程主机操作)核实 `hc machine ls`、主机、用户和绝对目录。myarch 本机与 y7000p 家目录为 `/home/mxy`；xiaomi-15 先确认私网和 Termux 的实际 `$HOME`、应用可访问的库目录及权限，不套用电脑路径。实际库文件分别确认，关闭各端应用和同步。
2. 在可信终端设定源文件 `src`、目标注册名 `host`、目标目录 `dir` 和单个文件名 `name`。用 `sha256sum -- "$src"` 与 `hc exec --on "$host" --cwd "$dir" sha256sum -- "$name"` 比较；相同跳过，读取失败先查原因。不同则与上次共同哈希比较；未知、双改或目标独有修改时保留两版、以设备和时间命名冲突副本，人工合并确认，**不能按 mtime 覆盖**。
3. 仅经批准的安全 hc 通道操作。目标端在同目录用 `mktemp .incoming.XXXXXXXX` 创建私有临时文件，将返回的相对名设为 `tmp`。用 `hc exec --on "$host" --cwd "$dir" -i sh -c 'cat > "$1"' sh "$tmp" < "$src"` 传二进制，不把内容放进参数、日志或对话。检查退出码，以步骤 2 的方式核对临时文件与重新读取的源哈希。
4. 替换前再次核对目标未变（原先不存在则仍须不存在），留好可回滚副本；有任何差异立即停止。确认后同目录 `hc exec --on "$host" --cwd "$dir" mv -- "$tmp" "$name"` 原子替换，复核权限、最终 SHA256 并由用户实际解锁确认。只清理本次临时文件，保留冲突与回滚副本。
