# 个人应用备份与恢复

返回 [toolbox](../README.md) · [Hub 个人备份规范](/home/mxy/workspace-hub/docs/backup.md)（设备分工、权限与验收）。

默认按应用生成本机批次，资源与笔记另走白名单。创建、上传、回读与清理均手动运行；仅本地状态监听可选用 systemd 用户服务，无 timer。[容器数据备份与 OpenList 接收挂载](../image-tools/README.md)另见部署说明。

**只查状态**：只读已有 `backup-record.md` 的授权摘要，分别看各段时间和[三种证据](/home/mxy/workspace-hub/docs/backup.md#三种证据)。`record.py` 与 `watch.py` 默认离线，均会读源并写状态；`compare.py` 默认不写基线，但要跨机读文件。均不属于单纯查看报告。

## 应用原生备份

日常备份使用 `apps.py`，只选获准项目。在 `~/workspace/mxy/toolbox/backup` 运行；须使用本机账号和真实系统主机名，先暂停相关应用的写入。依赖 Linux、Python 3.12+、libzstd、glibc；发布另需 rclone。创建批次不会自动上传、导入、跨机覆盖或删除。

| 选择 | 本次来源 | 产物 |
| --- | --- | --- |
| `magpie` | 主动执行 `magpie backup`，保留默认的 Library、模型、供应商密钥和使用历史，不附加订阅登录或额外 Agent 设置。绝不从已有导出、自动 JSON 或 usage/ 挑选，失败不回退 | `magpie.magpie-backup` 与 `magpie.password.age` 成对保留 |
| `rime` | 本设备 `apps/rime/` | `rime.tar.zst`（未加密，可能含个人词库） |
| `scriptcat` | `extensions/ScriptCat/` | `scriptcat.tar.zst`（未加密，上传前核对变量与存储内容） |
| `keepass` | 仅 `secrets/keepassxc/Passwords.kdbx` | `Passwords.kdbx` 原文件，不解锁 |

**Magpie 长期备份**：每次随机生成独立口令，通过 stdin 交给原生 CLI，并用 age 同时加密给两台电脑。口令密文内绑定批次名与原生文件摘要；创建时做本机解密核对。不设长期口令，不调用 fnox。现有本机身份 `~/.envs/fnox-age.key`（0600）不得跨机复制；保留独立恢复材料。两台机器都丢失身份且没有可用的独立恢复材料时，归档无法解锁。

首次核实 hc 对端主机身份、账号及相同的 Toolbox 路径后，从 myarch 运行 `python3 -B magpie_pair.py pin-both --to y7000p --apply`，两端仅固定公钥清单 `~/.config/toolbox/magpie-recipients.json`（0600），已有不同值则停止。仅在本机固定用 `pin` 替代 `pin-both`。公钥清单不入仓库；换钥需另行核准并保留旧身份供旧批次恢复。此后本机创建归档不要求对端在线。先确认两端 age 和 Magpie CLI 兼容，升级后复验。

```bash
# 不带 --apply 只列选择，不取密、打包、联网或写记录。可只选其中一项。
python3 -B apps.py create magpie rime scriptcat keepass
# 本地生成；只在成功时用标准输出返回的确切目录，不按 mtime 找“最新”。
run=$(python3 -B apps.py create magpie --apply) || exit 1
# 另按授权分别创建 keepass 和 rime scriptcat，逐批记录各自返回的目录。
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

每次完成本地创建、请求上传和回读分别更新本机 `backup-record.md` 的独立摘要和设备历史。本机待处理以各应用的证据为准。应用包不自动轮换；保留本地批次与创建证据供回读。灾难恢复时可将完整批次下载到独立私有目录，保留批次名，在原设备身份下用 `apps.py verify/restore`；另从可信记录比对清单摘要，勿把同处下载的清单当作来源证明。

**应用批次保留**：`python3 -B app_retention.py` 离线预览本机；`--scope cloud` 只依据当前目标的历史回读，不实时列云端、不执行云端删除。Magpie、Rime、ScriptCat 各留最近 2 份；KeePass 留最近 10 份与最近 6 个有记录的 UTC 月份各最新版本的并集。混合批次按并集整批保留，建议 KeePass 单独成批。已发生云端操作的本地原件受保护，避免破坏回读依据。仅从未传输的合格本地批次可在两端独立恢复验证、明确逐批授权后按 `--help` 指定批次和预览 ID 清理。没有自动过期或批量清理。

## 文件与职责

| 文件 | 作用 |
| --- | --- |
| [`apps.py`](apps.py) | 默认创建、校验、隔离文件恢复与单独授权的 Magpie 导入 |
| [`app_cloud.py`](app_cloud.py) | 指定批次发布和回读 |
| [`magpie_pair.py`](magpie_pair.py) | 公钥固定和另行授权的点对点临时同步 |
| [`app_retention.py`](app_retention.py) | 应用批次保留预览及受限本地清理 |
| [`pack-books.py`](pack-books.py) | 将书籍目录打包为带清单和校验和的 ZIP；不删除源文件 |
| [`upload.py`](upload.py) | 按白名单预览或复制资源和笔记，支持远端回读抽查 |
| [`record.py`](record.py) | 在备份根目录生成 `backup-record.md`，默认离线核对应用批次、待备份变更和历史回读证据 |
| [`compare.py`](compare.py) | 双机比较；保存或迁移基线须显式选择 |
| [`backup-watch.service`](backup-watch.service) | 可选 Linux 用户服务，只运行离线状态监听 [`watch.py`](watch.py) |

`resources/`（书籍、壁纸、录音）和 `notes/` 不纳入应用批次。资源文件另用 `rclone copy` 按需上传，不用 `sync`，也不要在一条任务里与关键配置备份绑在一起。

## 设备与默认路径

运行时只接受系统 hostname `myarch`、`y7000p`。`BACKUP_DEVICE` 只能断言本机身份。备份源与状态目录须分开，不互相嵌套，不用符号链接。

| 项目 | 默认值 | 覆盖方式 |
| --- | --- | --- |
| 备份源目录 | `~/Documents/backup` | `BACKUP_SOURCE_ROOT`；record.py 和 upload.py 也可用 `--source` |
| 状态根 | `~/.local/state/personal-backup` | 优先 `BACKUP_STATE_DIR`，否则用 `$XDG_STATE_HOME/personal-backup`；record.py 的 `--state-dir` 优先级最高 |
| 本机 OpenList WebDAV | myarch 默认 `http://127.0.0.1:5244/dav` | `RCLONE_CONFIG_ALIST_URL`；record.py 可用 `--openlist-url` 指定历史证据的目标，不联网 |

myarch 直接使用状态根，y7000p **总是**在根下追加 `/y7000p`（包括自定义根）。应用批次、历史、运行锁、扫描缓存、回读证据和比较基线按设备隔离。目录 0700，私有文件 0600。应用操作用 `operation.lock`，待处理和历史分别用 `pending.lock`、`history.lock`，不手动替换锁文件。

笔记本访问 alist 必须显式设置 URL，不改配置；2026-12-27 实测 y7000p 可用 `RCLONE_CONFIG_ALIST_URL=http://myarch:5244/dav`（需 myarch 在线且 OpenList 监听可达）完成上传和回读。共享 resources / notes 的发布和回读只在 myarch 执行；笔记本可离线预览。

### 一次性迁移状态根（逐机手动）

旧 restic 流程及入口已退役。这里只改本机状态根的名字，不删除仓库、归档、历史、凭据或远端对象，不卸载软件。不要借此重建批次、刷新比较基线或执行清理。使用默认布局时，状态父目录为 `${XDG_STATE_HOME:-$HOME/.local/state}`；自定义根先核实实际配置，不能据默认值猜测。

1. 分别确认主机、账号和授权，停止用户监听服务、前台监听及所有状态读写，确认无并发操作。记录原服务状态和版本。不要在旧进程仍可写入时切换代码或目录。
2. 核实旧根 `restic-backup` 是本人持有的私有目录，不是链接；目标 `personal-backup` 必须完全不存在（包括悬空链接），且同一文件系统。核对设备子目录、权限、批次、历史、回读清单、两种比较基线和监听证据，保留迁移前的私有清单与摘要。缺失、冲突或权限异常立即停，不猜测、不合并。
3. 在同一父目录下将**整个旧根**原子改名为 `personal-backup`，禁止覆盖、复制后删除或建立兼容链接。笔记本连同内部 `y7000p/` 一起移动。先确认旧名消失、新目录身份和内容、属主及权限与迁移前一致。仅状态路径改变，源和目标标识、批次名与比较键不变，不需要 `--migrate-baselines-from`。旧根仍存在时，即使已有新根，状态入口也会拒绝运行。
4. 更新代码和已安装的用户单元（见[本地状态监听](#本地状态监听linux)），核对 `StateDirectory=personal-backup`，重新加载并恢复原先启用的监听。核实运行状态、锁和首次扫描，确认根报告仅显示原生批次、资源和笔记及监听摘要，旧名没有重建。按原授权复核前后证据和双端比较；检查失败先停写并保留现场，不以新基线掩盖差异。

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

- 源根使用 `BACKUP_SOURCE_ROOT` 或 `--source`。只遍历 `resources/books`（单本 PDF/EPUB/MOBI/AZW/AZW3/DJVU/TXT）、`resources/pictures`（常见图片与动态壁纸）、`resources/audios`（仅 `.age` 加密包） 和 `notes`，保留相对路径。根记录、应用目录、隐藏项、链接、常见密钥和冷归档不在上传清单。不要在这些目录混放凭据。
- 名含“课程”或名为 courses 的分类下一级目录，以及在打包目录有同路径 ZIP 或伴随文件的目录，均按课程处理。其他课程显式重复指定 `--course 相对书籍目录`。包目录可用 `--archives` 指定，与打包的 `--output` 一致；不整目录上传。每次先对源文件重算清单，核对 ZIP 成员及内容、内外清单、SHA256，再用三件套代替原目录。缺件、内容过期或有排除项时本次计划拒传，先核实再重新打包。
- 上传请求完成后等待 OpenList 转存，`--verify` 只接受当前清单中相对目标根的单文件，从远端 `copyto` 到全新临时目录，比对本地 SHA256；课程覆盖必须像上例逐一回读三件，再按[备份记录](#备份记录)核实源路径覆盖。抽查不等于全量核验。只有实际回读 SHA256 一致的条目才进入设备、源和目标隔离的 `verified-*.json`；重验前使该项旧证据失效，失败不补回。上传请求不建立基线。执行 `./record.py` 或下次监听扫描后更新待处理段。

## 备份记录

只问状态时读已有的 `~/Documents/backup/backup-record.md`，不运行刷新命令。获准刷新时运行 `python3 -B record.py`：离线读源、设备历史和本地批次，写入本地记录和待处理状态。监听和手动刷新不调用 Magpie、不读取 age 身份、不联网。报告中的检查、归档、回读和监听时间分别看，不以文件时间替代。

- **本机待处理**：Rime、ScriptCat、KeePass 分别对比本机同源最近一次创建批次的实际归档内容。新增、修改、删除均表示待处理；没有批次、最新批次不完整、清单损坏或源不可读须另查，不能以旧批次抵消。范围外的核心文件需单独确认，不自动扩大上传范围。
- **Magpie**：仅核对上次原生导出及其配套密文的完整性，不能据此宣称运行配置没有变化。要收录当前配置须重新主动导出。动态模型列表不是恢复验收条件，不自动联网刷新。
- **云端**：逐应用显示本机、同源、同目标、同批次的历史回读结果。没有对应记录不等于文件不存在；上传请求、云端对象数均不代表已验证。y7000p 未指定 OpenList 地址时不推断目标。回读失败或重新上传后须再核对。文件校验、口令解密、本人解锁和应用导入是不同结论。
- resources / notes 按当前源路径统计历史回读覆盖。无证据为未知；仍有未核对、历史文件本地缺失或包证据不全/过期为部分；否则为完整。完整是有可比基线，不是内容未变，另看内容修改数。排除上传但在扫描范围的文件也可能未核对。上传请求、时间戳和云端总数都不是证据。
- 课程包只认默认归档目录 `~/Documents/backup-archives/books` 下、与源课程相同相对路径的 ZIP、.zip.manifest.tsv、.zip.sha256。三件都须有同设备、源、目标的实际回读摘要；再比对本地三件、校验行、当前源重建的清单、包内清单、成员集合及逐成员大小和 SHA256。按源路径与直接回读去重，三件本身不计入源数。首次检查会读取源和 ZIP；后续仅在源摘要、对象证据及包元数据不变时复用验证结果。
- 源增删改、包损坏或证据不完整会撤销该包覆盖并提示；整目录缺失也不能当作完整。先核对原件，必要时重新打包，再手动预览、上传并逐件回读。自定义归档位置不推断覆盖。不保证云端当前仍可读。

报告以 0600 原子替换，根报告、设备历史和本地状态均不上传。监听摘要只比较两次扫描的元数据，双端同步另查共同基线。历史中的 watch 行超过滚动阈值后可按原规则缩减，应用创建和回读证据需保留。

首次刷新会识别同机旧版工具报告（包括 60b7c31 标注的历史段），保留最近应用操作和监听摘要，重算待处理，移除旧快照统计与旧云端盘点。含旧字段的 `pending.json` 和含旧历史信息的报告先按内容摘要另存到设备状态目录 `historical-*-pending.json`、`historical-*-backup-record.md`，不作当前基线。设备历史与原有回读清单继续保留。异机、格式异常或不安全的报告不覆盖；监听跳过该报告，手动刷新报错，先人工核对。

## 双端只读比较

先确认两机同版本、授权和 `hc machine ls` 注册名、用户、目录。只在手动执行时通过 hc 在另一台运行同目录脚本（可用 `--peer-dir 绝对目录`）；对端沿用其环境的备份根。无 SSH 自动回退。

```bash
python3 -B compare.py                    # 只读 JSON 摘要
python3 -B compare.py --save-baseline    # 明确确认后才写本机基线
```

按相对路径和内容 SHA256 比较普通单链接文件；只交换摘要，不复制或删除。范围为 apps、extensions、resources、notes；排除 books、根记录、链接、临时项、常见密钥路径及 Rime 独立目录（rime、fcitx5-rime）。不要在共享树混放改名的私钥。默认不读 secrets；经授权两条命令均可加 `--keepass`，仅额外比较固定加密库，使用独立基线。摘要也属私有状态。

基线由本机、对端设备、解析后的本机源路径和比较范围（默认或加 KeePass）确定。`--peer-dir` 只定位对端脚本，不再改变基线。仅从按脚本路径命名基线的旧版本升级时，才需先迁移再比较。单独改名状态根不执行以下迁移。切勿用 `--save-baseline` 代替迁移。旧格式不记录对端数据根，须人工确认仍比较原数据源。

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

通过 libc inotify 递归监听 apps、extensions、secrets、resources（含 books）和 notes。myarch 另监听已有的默认课程归档树和状态目录内 verified 清单的替换，不把这些对象计入源变化；启动后首次创建归档根时应手动刷新或等下一次源变动。启动与队列溢出重扫，目录变动重建监听；忽略根记录、常见临时写及链接目标。静默 120 秒或本批首个有效事件后 600 秒（--max-wait）即触发扫描，以先到为准；等待使用 select，不轮询。监听摘要仍只表示相对上次扫描的元数据变化；另读本地保存的基线和需核对的源文件，更新 pending.json 和待处理段。应用判定见[备份记录](#备份记录)。缺证据时显示未知或未覆盖，不回退到旧证据。向设备状态目录写 `watch-*.json`、`watch-report.json` 和历史，并在终端输出摘要；仅当根记录为本工具生成的本机报告时，在共享状态锁和目录锁下原子更新检查时间、待处理段和末尾监听摘要，不创建报告或更新云端证据。record.py 重建时合入同源最新摘要；非工具文件请先自行移开。短测：`python3 -B test_backup.py Backup.test_first_watch Backup.test_watch -v`。监听不调用取密入口、hc/rclone，不联网、不安装服务；扫描可读取 secrets 下的源文件计算摘要，须有相应授权。未达防抖时间的变更在下次启动重扫；监视额度不足时报错退出。最长等待不含锁等待和扫描耗时。默认前台手动运行。只需离线刷新一次可用 `python3 -B watch.py --duration 0.1`（会写本地状态与已存在的工具根报告）。

可选用户服务（仅默认目录布局，单实例，不与前台监听并行）：在模块目录运行 `systemd-analyze --user verify ./backup-watch.service` 做静态校验。确认用户服务支持文件系统隔离与 seccomp 后，由操作者自行安装启用：

```bash
install -Dm644 backup-watch.service ~/.config/systemd/user/backup-watch.service
systemctl --user daemon-reload
systemctl --user enable --now backup-watch.service
systemctl --user status backup-watch.service
```

不配置 timer，不启动备份，不调用取密程序；禁用网络系统调用。源根须允许创建临时文件和 rename，不能只给单个报告文件写权限。服务只更新已有且识别为本机的根报告；未创建时仍写设备状态。

隔离回归：在此目录执行 `python3 -B -m unittest discover -v`。使用临时 HOME、合成批次、临时 age 密钥、本地 rclone alias 和模拟 hc、Magpie，不需要真实凭据、远端或运行中的服务。

## hc 单文件密码库分发

只分发已授权的**加密库文件**，不传解锁密码、密钥文件、整个目录或明文导出。每次单向、逐台确认：

1. 按 Hub 的[分发范围](/home/mxy/workspace-hub/docs/backup.md#分发)、[多设备环境](/home/mxy/workspace-hub/docs/multi-device.md#个人备份与分发)和[远程操作](/home/mxy/workspace-hub/docs/tools.md#远程主机操作)核实 `hc machine ls`、主机、用户和绝对目录。myarch 本机与 y7000p 家目录为 `/home/mxy`；xiaomi-15 先确认私网和 Termux 的实际 `$HOME`、应用可访问的库目录及权限，不套用电脑路径。实际库文件分别确认，关闭各端应用和同步。
2. 在可信终端设定源文件 `src`、目标注册名 `host`、目标目录 `dir` 和单个文件名 `name`。用 `sha256sum -- "$src"` 与 `hc exec --on "$host" --cwd "$dir" sha256sum -- "$name"` 比较；相同跳过，读取失败先查原因。不同则与上次共同哈希比较；未知、双改或目标独有修改时保留两版、以设备和时间命名冲突副本，人工合并确认，**不能按 mtime 覆盖**。
3. 仅经批准的安全 hc 通道操作。目标端在同目录用 `mktemp .incoming.XXXXXXXX` 创建私有临时文件，将返回的相对名设为 `tmp`。用 `hc exec --on "$host" --cwd "$dir" -i sh -c 'cat > "$1"' sh "$tmp" < "$src"` 传二进制，不把内容放进参数、日志或对话。检查退出码，以步骤 2 的方式核对临时文件与重新读取的源哈希。
4. 替换前再次核对目标未变（原先不存在则仍须不存在），留好可回滚副本；有任何差异立即停止。确认后同目录 `hc exec --on "$host" --cwd "$dir" mv -- "$tmp" "$name"` 原子替换，复核权限、最终 SHA256 并由用户实际解锁确认。只清理本次临时文件，保留冲突与回滚副本。
