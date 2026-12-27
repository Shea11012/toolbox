# 本地加密备份与云端归档

返回 [toolbox](../README.md)。

本目录将 `~/Documents/backup` 中的配置与敏感数据做成 restic 本地加密快照，再打包复制到百度云端。只手动运行，不配置 systemd timer。[容器数据备份与 OpenList 接收挂载](../image-tools/README.md)另见部署说明。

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
| [`cleanup.sh`](cleanup.sh) | 按保留策略预览或清理本地快照、本地导出和云端旧归档 |
| [`_common.sh`](_common.sh) | 默认路径、凭据检查、校验和与运行锁的公共函数 |

快照目标之外的 `resources/`（书籍、壁纸、录音）和 `notes/` 不纳入 restic。资源文件另用 `rclone copy` 按需上传，不用 `sync`，也不要在一条任务里与关键配置备份绑在一起。

## 设备与默认路径

按系统 hostname 识别：`myarch` → myarch，`home-laptop`（或 y7000p）→ y7000p。未知设备拒绝运行；可用 `BACKUP_DEVICE` 断言逻辑设备名，不能用它冒充另一台。下表为 **myarch 原路径**，不迁库，保留旧密码文件与归档名。y7000p 的仓库、云端路径末段改为 y7000p，状态根（含自定义 `BACKUP_STATE_DIR`）追加 `/y7000p`，锁、导出、历史和基线随之隔离。密码文件仍由各机独立保管，不分发。

| 项目 | 默认值 | 覆盖方式 |
| --- | --- | --- |
| 备份源目录 | `~/Documents/backup` | `BACKUP_SOURCE_ROOT` 或 `snapshot.sh --source DIR` |
| 本地 restic 仓库 | `~/.local/share/restic/myarch` | `BACKUP_REPOSITORY` 或 `--repo DIR` |
| 运行状态与导出目录 | `~/.local/state/restic-backup/` | `BACKUP_STATE_DIR` |
| restic 密码文件 | `~/.envs/restic-password.txt` | `BACKUP_PASSWORD_FILE` 或 `RESTIC_PASSWORD_FILE` |
| 云端目标目录 | `alist:/baidu/backup/restic/myarch` | `BACKUP_CLOUD_DIR` 或 `--remote REMOTE:PATH` |
| 本机 OpenList WebDAV | `http://127.0.0.1:5244/dav` | `RCLONE_CONFIG_ALIST_URL` |

仓库、状态均放在源外，互不嵌套。云端覆盖路径必须以本机设备段结尾，不含其他设备段。仅 myarch 默认使用回环 URL；笔记本访问 alist 必须显式设置 `RCLONE_CONFIG_ALIST_URL`，不改配置；2026-12-27 实测 y7000p 可用 `RCLONE_CONFIG_ALIST_URL=http://myarch:5244/dav`（需 myarch 在线且 OpenList 监听可达）完成上传和回读。共享 resources / notes 的 `upload.py --apply` 和回读只在 myarch 执行；笔记本可离线预览。快照追加、发布和清理前检查仓库全部快照的 hostname，混库、来源不明则停止。只读恢复仍可手选仓库或下载包。

## 首次准备

1. 确认已安装 Python 3.12+、restic、rclone、flock、realpath、tar、sha256sum、cmp。Arch 上示例：`sudo pacman -S --needed restic`。
2. 创建独立密码文件并限制权限。**下面的命令只创建新文件；已有文件时不要覆盖。** 密码文件还要单独保存在仓库和本机之外，丢失密码无法恢复快照。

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

- record.py 的显式 `--password-file` 优先；否则沿用非空 RESTIC_PASSWORD、RESTIC_PASSWORD_FILE 或 RESTIC_PASSWORD_COMMAND（只设一种），再选 BACKUP_PASSWORD_FILE。文件须为可读普通文件，权限 0600 或更严。
- 都未指定时，若本机存在 `$HOME/.config/fnox/restic-<逻辑设备>/fnox.toml`（myarch 或 y7000p），自动将本模块同目录 restic-fnox 的绝对路径交给 RESTIC_PASSWORD_COMMAND。该可执行文件随模块提供，正常取密仅供 restic 调用；脚本及配置目录建议 0700、配置文件 0600，限本人所有，勿将凭据放入项目、参数、日志或同步范围。成功仅向 stdout 返回密码，失败非零退出，不要手工打印测试。
- 配置存在而脚本缺失、不可执行或解密失败时停止，不自动换用旧文件。**只有没有本机配置时**自动使用原 ~/.envs/restic-password.txt；需要人工回退可在受信环境单次显式指定 RESTIC_PASSWORD_FILE，先清除冲突的其他 RESTIC_PASSWORD* 变量。切换只是取密方式变化，不生成或更改仓库密码，保留离线恢复材料。

3. 初始化仓库并创建第一份快照：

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

先只生成归档并校验，不联网：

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

目标目录必须是新目录或空目录，脚本不会覆盖现有数据。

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

`--archive` 会先验证相邻 `.sha256`，再解包到临时仓库并恢复；需要和创建该快照时相同的 restic 密码。恢复结果放在独立位置，核对后用对应应用实际导入或打开关键文件验证。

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
./upload.py notes --verify 'notes/实际相对文件名.md'
```

- 源根使用 `BACKUP_SOURCE_ROOT` 或 `--source`。只遍历 `resources/books`（单本 PDF/EPUB/MOBI/AZW/AZW3/DJVU/TXT）、`resources/pictures`（常见图片与动态壁纸）、`resources/audios`（仅 `.age` 加密包） 和 `notes`，保留相对路径。根记录、快照目录、隐藏项、链接、常见密钥和冷归档不在上传清单。不要在这些目录混放凭据。
- 名含“课程”或名为 courses 的分类下一级目录，以及在打包目录有同路径 ZIP 或伴随文件的目录，均按课程处理。其他课程显式重复指定 `--course 相对书籍目录`。包目录可用 `--archives` 指定，与打包的 `--output` 一致；不整目录上传。每次先对源文件重算清单，核对 ZIP 成员及内容、内外清单、SHA256，再用三件套代替原目录。缺件、内容过期或有排除项时本次计划拒传，先核实再重新打包。
- 上传请求完成后等待 OpenList 转存，`--verify` 只接受当前清单中相对目标根的单文件，从远端 `copyto` 到全新临时目录，比对本地 SHA256；可分别抽查书、ZIP、清单和校验文件。抽查不等于全量核验。只有实际回读 SHA256 一致的条目才进入设备、源和目标隔离的 `verified-*.json`；重验前使该项旧证据失效，失败不补回。上传请求不建立基线。执行 `./record.py` 或下次监听扫描后更新待处理段。

## 备份记录

`~/Documents/backup/backup-record.md` 是给人查看的状态记录，由 `record.py` 生成。它位于备份根目录，不在 `apps/`、`extensions/`、`secrets/` 快照范围内，也不上传云端。`snapshot.sh` 和 `publish.sh` 成功后会自动刷新本地记录；需要同时更新云端归档和资源统计时手动运行：

```bash
./record.py --cloud
```

设备状态目录的 **pending.json** 保存本机源和仓库标识摘要、快照完整 ID、路径摘要、内容 SHA256、元数据缓存及待处理统计。它与上次监听扫描、双端确认基线分开，不要上传。首次或升级后手动运行 ./record.py 建立；后续 ./snapshot.sh 成功自动刷新。快照命令记录 restic 的实际返回 ID 和退出状态；与当前仓库头不符、已知失败快照、读取失败均不据此清零。非本机或不同源范围的快照不作本机内容基线。

- 首次以 restic --no-cache ls / dump 读取固定快照，流式散列，不解包落盘。相同 ID 复用；换快照时根据 restic diff 判定可复用内容，仅单独读取必要文件，旧快照已清理等无法复用时可全量重建。首次会读取快照和源内容，预留时间。快照后的源变化仍是待处理，绝不用当前源反推快照。
- 核心目录按路径比较普通文件内容和链接文本（不跟随）。同路径多次修改只计一次，恢复原文不计内容修改，新建再删除抵消，改名计删除和新增；内容相同但 mtime/ctime 变化单列。源端按设备、inode、模式、大小、纳秒 mtime/ctime 缓存内容摘要，未变不重复读取。忽略监听临时项和根记录。扫描非原子，持续写入时应暂停后复查。
- resources / notes 只对历史已回读的直接文件比较内容和本地缺失。没有证据显示未知，单项抽查只报部分；未核对含未验证、排除项及课程原目录（包验证不外推至原目录）。不按 mtime、请求或云端统计推断上传或验证，不保证远端仍存在。

记录以 0600 原子替换，只保留快照短 ID、时间、大小、变更数量、本地资源和 notes 总量及归档对数；不写文件名、凭据位置或原始错误。`--cloud` 另查本机设备的远端归档，myarch 还查 resources 和 notes；统计不等于已验证。`--output` 自定义目标放在源、状态与仓库外。沿用上表环境变量及 `XDG_DATA_HOME`、`XDG_STATE_HOME`，参数见 `./record.py --help`。

报告区分本机、快照 hostname、检查时间和变更来源（无证据为未知）。设备状态目录中的 `history-<设备>.jsonl` 以 0600 追加摘要，记录检查、快照、上传请求、回读恢复和监听，不含源文件名、密码、URL 或原始错误。只查已有记录请直接阅读，不运行刷新命令。请求完成仅代表两次复制命令成功；仅以同设备、目标、快照和对应归档的实际回读恢复成功作为验证证据，新请求重置验证。既往成功不担保当前可读，不按数量或时间推断。共享文件抽查不算 restic 验证。历史追加与滚动共用独立文件锁；首次监听留摘要，以后无变化不追加。追加后超过 1 MiB 时原子移除超过 30 天的 watch 行，其他操作证据不按大小或年龄清除，因此不是硬上限。

## 双端只读比较

先确认两机同版本、授权和 `hc machine ls` 注册名、用户、目录。只在手动执行时通过 hc 在另一台运行同目录脚本（可用 `--peer-dir 绝对目录`）；对端沿用其环境的备份根。无 SSH 自动回退。

```bash
python3 -B compare.py                    # 只读 JSON 摘要
python3 -B compare.py --save-baseline    # 明确确认后才写本机基线
```

按相对路径和内容 SHA256 比较普通单链接文件；只交换摘要，不复制或删除。范围为 apps、extensions、resources、notes；排除 books、根记录、链接、临时项、常见密钥路径及 Rime 独立目录（rime、fcitx5-rime）。不要在共享树混放改名的私钥。默认不读 secrets；经授权两条命令均可加 `--keepass`，仅额外比较固定加密库，使用独立基线。摘要也属私有状态。

首次仅列单端存在或两端不同，不推断删除。此后分别统计新增、修改、删除；双方均变时另计同变或冲突（含删改）。输出 `equal` 判断是否一致，正常比较有差异也返回 0。仅两端非空、一致且本地复扫不变才允许显式更新。离线、超时、设备不符或清单错误返回非零，不更新。比较不是原子快照，先暂停写入；分叉时人工保留两版再处理。

已手动执行 restic init 的本机空库直接运行 `./snapshot.sh`（不加 --init）。仅首快照预检接受成功列出的空列表，发布和清理仍要求已有本机快照。

## 本地前台监听（Linux）

```bash
python3 -B watch.py                          # 默认静默 120 秒后汇总，Ctrl-C 停止
python3 -B watch.py --debounce 1 --max-wait 5 --duration 15  # 秒；到期不强制刷新
python3 -B test_backup.py Backup.test_watch Backup.test_overflow -v  # 临时目录，约 2 秒
```

通过 libc inotify 递归监听 apps、extensions、secrets、resources（含 books）和 notes。启动与队列溢出重扫，目录变动重建监听；忽略根记录、常见临时写及链接目标。静默 120 秒或本批首个有效事件后 600 秒（--max-wait）即触发扫描，以先到为准；等待使用 select，不轮询。监听摘要仍只表示相对上次扫描的元数据变化；另读本地保存的基线和需核对的源文件，更新 pending.json 和待处理段。没有基线时显示未知，不启动 restic。向设备状态目录写 `watch-*.json`、`watch-report.json` 和历史，并在终端输出摘要；仅当根记录为本工具生成的本机报告时，在共享状态锁和目录锁下原子更新待处理段和末尾监听摘要，不创建报告或更新快照、云端证据。record.py 重建时合入同源最新摘要；非工具文件请先自行移开。短测：`python3 -B test_backup.py Backup.test_first_watch Backup.test_watch -v`。监听不读密码、不调用 hc/restic/rclone、不联网、不安装服务。未达防抖时间的变更在下次启动重扫；监视额度不足时报错退出。最长等待不含锁等待和扫描耗时。只在前台手动运行，不启动服务。

隔离验收：`python3 -B test_backup.py Backup.test_pending Backup.test_max_wait Backup.test_history Backup.test_fnox Backup.test_upload -v`，完整回归 `python3 -B test_backup.py -v`。使用临时 HOME、临时 restic、本地 rclone alias 和模拟配置，不需要真实 fnox 或远端。

### 设备本地的 fnox 初始化与恢复

两台 Arch Linux 均由 mise 固定管理 fnox（验证版本 1.55.0）。仅首次迁移且已授权时，在本机确保 age、restic 和 mise 可用、原密码文件由本人持有且权限 0600，并执行 `./restic-fnox --setup`。它不会更改仓库密码或覆盖已有配置；在本机生成或复用独立的 `~/.envs/fnox-age.key`，通过标准输入在本机加密，核对一致后才启用。配置与身份文件均为 0600。禁止全局注入、跨机复制私钥或直接运行取密命令。默认只允许系统 restic 子进程调用此入口（防误操作，不是同 UID 安全隔离）。

每台机器分别将原始仓库密码存入个人密码管理器，保留不依赖该仓库的恢复副本；或分开保管设备专属 age 身份和对应 fnox 密文，两者缺一不可。在独立位置完成恢复验证前保留原文件，不自动移除。日常在无显式密码覆盖时用 `./check.sh --read-data` 验证；紧急回退仅对单次命令显式指定原文件，勿把凭据写入配置仓库或日志。

## 保留策略

[`cleanup.sh`](cleanup.sh) 默认只预览，不删除任何内容：

```bash
./cleanup.sh --cloud              # 预览本地快照、本地导出和云端归档会怎样清理
./cleanup.sh --cloud --apply      # 确认预览后执行
```

默认 `--keep-last 10 --keep-monthly 6`，保留最近 10 份及 6 个月度快照；`--keep-exports 2 --keep-cloud 2` 各保留最新两对。只认本层 `<设备>-YYYYMMDDTHHMMSSZ-八位英数字.tar` 和同名 `.tar.sha256`。默认或 `--dry-run` 只列计划；不加 `--cloud` 不查、不清云端。

`--apply` 先列全所有选中位置，检查本地仓库，对每个保留对核对文件名与 SHA256、解包、`restic check --read-data`、实际 `restore --verify` 到临时目录并检查恢复范围。云端两件均重新下载。待删对也逐一下载（云端）、校验和解包查来源，带宽和耗时按全部归档估计。各端最新归档的最新快照必须等于本地最新快照。缺对、数量不足、列举失败、校验或恢复失败、复查清单变化均在 `forget --prune` 和删除前停止。预留足够私密临时空间（含明文恢复，必要时设置 `TMPDIR`）。删除并非跨端事务，执行中断后先重新盘点，不盲目重试。

快照、检查、本地恢复、发布（含上传）、清理共用设备状态目录中的 `operation.lock`；不要并行直接运行 restic、手工操作归档或修改远端。运行 `python3 -B test_backup.py -v` 可用临时 HOME、仓库和本地 rclone alias 做隔离回归。

## hc 单文件密码库分发

只分发已授权的**加密库文件**，不传解锁密码、密钥文件、整个目录或明文导出。每次单向、逐台确认：

1. 按 Workspace Hub 的 `docs/multi-device.md` 和 `docs/tools.md` 核实 `hc machine ls`、主机、用户和绝对目录。myarch 本机与 y7000p（home-laptop）家目录为 `/home/mxy`；xiaomi-15 先确认私网和 Termux 的实际 `$HOME`、应用可访问的库目录及权限，不套用电脑路径。实际库文件分别确认，关闭各端应用和同步。
2. 在可信终端设定源文件 `src`、目标注册名 `host`、目标目录 `dir` 和单个文件名 `name`。用 `sha256sum -- "$src"` 与 `hc exec --on "$host" --cwd "$dir" sha256sum -- "$name"` 比较；相同跳过，读取失败先查原因。不同则与上次共同哈希比较；未知、双改或目标独有修改时保留两版、以设备和时间命名冲突副本，人工合并确认，**不能按 mtime 覆盖**。
3. 仅经批准的安全 hc 通道操作。目标端在同目录用 `mktemp .incoming.XXXXXXXX` 创建私有临时文件，将返回的相对名设为 `tmp`。用 `hc exec --on "$host" --cwd "$dir" -i sh -c 'cat > "$1"' sh "$tmp" < "$src"` 传二进制，不把内容放进参数、日志或对话。检查退出码，以步骤 2 的方式核对临时文件与重新读取的源哈希。
4. 替换前再次核对目标未变（原先不存在则仍须不存在），留好可回滚副本；有任何差异立即停止。确认后同目录 `hc exec --on "$host" --cwd "$dir" mv -- "$tmp" "$name"` 原子替换，复核权限、最终 SHA256 并由用户实际解锁确认。只清理本次临时文件，保留冲突与回滚副本。
