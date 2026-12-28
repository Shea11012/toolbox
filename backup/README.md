# 个人应用备份与恢复

返回 [toolbox](../README.md) · [Hub 个人备份规范](/home/mxy/workspace-hub/docs/backup.md)（设备分工、权限与验收）。

**日常路径**：在 `~/workspace/mxy/toolbox/backup` 按授权创建 → 本机验证 → 获准上传后停止。上传请求不代表转存完成；不默认回读、恢复或同步。只查状态就读已有报告。

[查台账与离线检查](#备份记录) · [应用备份](#应用原生备份) · [云端回读](#云端回读) · [文件恢复](#隔离文件恢复) · [Rime](#rime独立导出汇集原生合并) · [分叉](#两端一致性与分叉) · [保留](#应用批次保留)

[设备与迁移](#设备与默认路径) · [课程打包](#多文件课程打包) · [资源与笔记](#手动上传资源与笔记) · [双端比较](#双端只读比较) · [密码库分发](#hc-单文件密码库分发) · [容器与挂载](../image-tools/README.md)

## 备份记录

只问状态时读已有的 `~/Documents/backup/backup-record.md`，不运行刷新命令。获准更新时在本目录按任务二选一，均不联网、不调用 Magpie、不读取 age 身份：

仅重建台账或迁移旧报告：`python3 -B record.py --history-only`。

重新检查源和本地批次、更新 `pending.json`：`python3 -B record.py`。两者都会写报告。

**台账**：按应用列本机同源最近创建时间、归档设备和批次，分别看上传请求、历史回读与隔离文件恢复结果及时间。目标根不是上传证明；仅匹配同设备、同布局目标根、同端点、同批次、同清单的证据，缺证为未知。y7000p 须指定原 OpenList 地址（环境变量或 `--openlist-url`）才能匹配云端记录。重新上传或失败后不沿用上次通过；上传请求失败须先成功请求再回读。较旧批次的操作仍记入设备历史，不替换最新批次。台账更新时间不是检查或回读时间，不证明本地文件仍在、云端当前可恢复、应用导入成功或本人可解锁。

**仅历史模式**仍需原本机源根存在、可写报告，使用原状态根和源路径匹配历史；不遍历源、不打开批次、不读写 `pending.json`。不从旧报告或目录猜测批次。应用操作同样只更新台账，保留新版报告中上次手动检查的原时间和结果；没有则标未知。旧检查可能早于台账中的批次，不说明现在有无变化。

**手动离线检查**（需授权读取相应源，含加密库）：

- ScriptCat、KeePass 对比本机同源最近批次的实际归档内容，分别列新增、修改、删除。最近批次缺失、损坏或源不可读须另查，不回退到旧批次。范围外的核心文件单列，不自动扩大上传范围。
- Rime 只核验归档和历史，不检查源差异；新建仅打包本机 ID，双端比较仍跳过。Magpie 仅核验上次导出及其配套密文的文件完整性，不推定配置新鲜度；要收录当前配置须主动导出。
- resources / notes 按当前源路径统计历史回读覆盖。无证据为未知；仍有未核对、历史文件本地缺失或包证据不全/过期为部分；否则为完整。完整是有可比基线，不是内容未变，另看内容修改数。排除上传但在扫描范围的文件也可能未核对。上传请求、时间戳和云端总数都不是证据。
- 课程包只认默认归档目录 `~/Documents/backup-archives/books` 下、与源课程相同相对路径的 ZIP、.zip.manifest.tsv、.zip.sha256。三件都须有同设备、源、目标的实际回读摘要；再比对本地三件、校验行、当前源重建的清单、包内清单、成员集合及逐成员大小和 SHA256。按源路径与直接回读去重，三件本身不计入源数。首次检查会读取源和 ZIP；后续仅在源摘要、对象证据及包元数据不变时复用验证结果。
- 源增删改、包损坏或证据不完整会撤销该包覆盖并提示；整目录缺失也不能当作完整。先核对原件，必要时重新打包，再手动预览、上传并逐件回读。自定义归档位置不推断覆盖。不保证云端当前仍可读。

**旧报告保护**：两种模式均先校验已有报告。识别到同机旧格式（包括 60b7c31 历史段）时，先按内容摘要原样另存到设备状态目录 `historical-*-backup-record.md`，旧段不作为当前证据、不再输出。手动检查替换含旧字段的 `pending.json` 前同样保留 `historical-*-pending.json`。新版报告末尾摘要用于检查内容、设备和源是否匹配，不是签名。异机、格式异常、不安全文件或留存冲突均停止，不要强行覆盖。报告以 0600 原子替换；根报告、设备历史、原有回读清单和本地状态均留在本机，不上传、不清理。

## 应用原生备份

日常备份使用 `apps.py`，只选获准项目。须使用本机账号和真实系统主机名，先暂停相关应用的写入。依赖 Linux、Python 3.12+、libzstd、glibc；发布另需 rclone。创建批次不会自动上传、导入、跨机覆盖或删除。

| 选择 | 本次来源 | 产物 |
| --- | --- | --- |
| `magpie` | 主动执行 `magpie backup`，保留默认的 Library、模型、供应商密钥和使用历史，不附加订阅登录或额外 Agent 设置。绝不从已有导出、自动 JSON 或 usage/ 挑选，失败不回退 | `magpie.magpie-backup` 与 `magpie.password.age` 成对保留 |
| `rime` | 先按下文执行原生同步（会合并）并等词库稳定，仅取 `apps/rime/<本机 installation_id>/` | `rime.tar.zst`（未加密，可能含个人词库） |
| `scriptcat` | `extensions/ScriptCat/` | `scriptcat.tar.zst`（未加密，上传前核对变量与存储内容） |
| `keepass` | 仅 `secrets/keepassxc/Passwords.kdbx` | `Passwords.kdbx` 原文件，不解锁 |

### 创建与本机验证

离线预览只列选择，不取密、不打包、不写记录。Magpie 首次使用先[固定公钥](#magpie-密钥与导入)。

```bash
python3 -B apps.py create magpie rime scriptcat keepass
```

获准后以单项为例（按需替换 `magpie`）。只用成功返回的确切路径，不按修改时间挑包。

```bash
run=$(python3 -B apps.py create magpie --apply) || exit 1
python3 -B apps.py verify "$run"
```

**一应用一批次**。多选按参数顺序逐个创建，每个已发布目录输出一行完整路径，不能把多行当一个 `run`。遇错停止、非零退出，不回滚已发布的批次；若记录失败也会输出该路径，先核实历史，不直接上传。

每批次在本机状态目录 `apps/<设备>-<UTC 时间>-<随机后缀>/`，含 `manifest.json` 和所选文件。压缩包只收普通单链接文件，不保存空目录、mtime 或原权限；单树最多 2 万个文件、展开的 tar 限 128 MiB，单个原生文件限 1 GiB，在内存中验证。文件恢复到对应相对路径，文件 0600，目录 0700。备份时校验路径和内容、隔离恢复并复扫静态源，成功后发布本地批次。失败先检查批次和记录，勿把旧包当成本次产物。文件恢复不导入应用，摘要匹配不代表已成功解密或可用。

### 上传指定批次

**上传与回读分开授权**。`app_cloud.py` 只接受本机原始批次及对应创建记录，在 `alist:/baidu/backup/apps/` 下按清单版本定位，以下是路径规则，不是实时库存：

- v5（新批次）：`{magpie,keepass,scriptcat}/<版本>/`，两端共用应用根。清单 `device`、完整批次名和创建证据仍绑定来源设备。版本是本地批次名去除设备前缀后的 `YYYYMMDDTHHMMSSZ-16位随机十六进制`（UTC，保留后缀区分同秒批次）。每个版本目录含一份清单和该应用全部产物，Magpie 两件不拆。

- Rime v4：`rime/<设备>/<版本>/`，两端独立发布、回读。旧 v3 整树包不再上传；myarch 原路径 `rime/<版本>/` 仍可回读，y7000p 旧包仍仅本地。旧包可隔离恢复，不参与 v4 汇集。

- 旧 v3：`<设备>/{magpie,keepass,scriptcat}/<版本>/`，上传与回读仍走原路径。
- v1/v2：旧单应用、混合批次仍用 `<设备>/<完整批次名>/`，含旧 Rime 在内均不改道、不迁移。旧清单和历史保持原样。

y7000p 须显式提供 OpenList URL（`RCLONE_CONFIG_ALIST_URL`，见[设备与默认路径](#设备与默认路径)）。上传时先传所选产物、最后清单，使用 `copyto --immutable`。含未加密压缩包的批次还须确认明文风险并追加 `--allow-plaintext`。不联网的预览不验证远端可达性。

先离线核对本机文件与目标：`python3 -B app_cloud.py upload "$run"`。

另获上传授权后，按批次**只选一条**：

- 无明文包：`python3 -B app_cloud.py upload "$run" --apply`。
- 含 Rime 或 ScriptCat：确认允许明文外传后用 `python3 -B app_cloud.py upload "$run" --apply --allow-plaintext`。

**到此停止。** `upload_requested` 只表示上传请求完成。未回读时按台账原样报告，缺证为未知，不记通过。

本地创建成功、上传请求和回读（含传输失败）分别追加设备历史，更新本机 `backup-record.md` 的[按应用台账](#备份记录)，不触发全源检查。应用包不自动轮换；保留本地批次与创建证据供回读。共享目录不是已同步的证明，台账只反映本机，不能复用对端、旧路径或不同端点的证据。

### 云端回读

离线预览：`python3 -B app_cloud.py readback "$run"`。

仅在确认转存完成且另获回读授权后执行 `python3 -B app_cloud.py readback "$run" --apply`。逐件下载至临时目录，与本机清单逐字节核对、验证产物并隔离试恢复。`readback_verified` 不等于应用可解锁或已导入。

### 隔离文件恢复

本机原批次：用 `python3 -B apps.py restore "$run" "$dest"` 预览。目标父目录须存在，目标须不存在且在源、状态和批次之外。获准写入后才追加 `--apply`。

**跨端隔离文件恢复**：另行授权后下载整个版本到私有目录。从来源机独立保存的 `apps_created` 记录取得 `source_device`（记录中的 `device`）、`original_run`（原始完整 `run`）与 `trusted_digest`（`manifest_sha256`）。不能用下载件或同目录校验文件自证。v3/v4/v5 须把时间目录还原成含来源设备前缀的完整批次名，不能改清单。旧批次仍用原设备身份 `apps.py verify/restore`；Magpie 专用解密和导入见下文。v5 在任一端可执行：

```bash
# incoming 为下载区，dest 为源、状态及批次之外尚不存在的新目录
python3 -B apps.py restore "$incoming/$original_run" "$dest" \
  --source-device "$source_device" --manifest-sha256 "$trusted_digest"
# 预览核对无误、获准写入后，原命令追加 --apply
```

只恢复文件，不导入、不解密、不覆盖，不写本机创建或回读证据。不要更改本机身份来冒充来源。

### Magpie 密钥与导入

**Magpie 长期备份**：每次随机生成独立口令，通过 stdin 交给原生 CLI，并用 age 同时加密给两台电脑。口令密文内绑定批次名与原生文件摘要；创建时做本机解密核对。不设长期口令，不调用 fnox。现有本机身份 `~/.envs/fnox-age.key`（0600）不得跨机复制；保留独立恢复材料。两台机器都丢失身份且没有可用的独立恢复材料时，归档无法解锁。

首次另获跨机写入授权，核实 hc 对端主机身份、账号及相同的 Toolbox 路径后，从 myarch 运行 `python3 -B magpie_pair.py pin-both --to y7000p --apply`，两端仅固定公钥清单 `~/.config/toolbox/magpie-recipients.json`（0600），已有不同值则停止。仅在本机固定用 `pin` 替代 `pin-both`。公钥清单不入仓库；换钥需另行核准并保留旧身份供旧批次恢复。此后本机创建归档不要求对端在线。先确认两端 age 和 Magpie CLI 兼容，升级后复验。

**恢复 Magpie**：从完整批次目录（不是解包后的目录）运行 `python3 -B apps.py check-magpie "$run" --source-device "$source_device"`，在任一端验证批次和口令解密；来源按实际创建端填写。导入必须另获授权、确认接收端改动和回退点，使用 `python3 -B apps.py import-magpie "$run" --source-device "$source_device" --manifest-sha256 "$trusted_digest" --apply`。摘要取自源机独立保存的 `apps_created` 记录，不能从下载件自证。导入后核验 Library 与 Agent。v1 独立旧导出仅支持文件恢复，仍需原口令。

**临时同步，不代替归档**：在有目标 hc 注册的源端运行 `python3 -B magpie_pair.py sync --to y7000p` 默认只预览。核实两端状态、保存目标端可用回退点、另获明确覆盖授权后才追加 `--apply --confirm-replace y7000p`。两端脚本路径须一致。一次性口令和原生密文通过受信任的 hc 非终端标准输入发送，不经参数或日志；只在私有临时目录中落地密文，不保留口令。接收端会修改现有配置，运行 `magpie restore`、`magpie library sync`、`magpie ls`。超时或中断时先检查目标，不能推断未导入，也不要盲目重试。

### Rime：独立导出、汇集、原生合并

**打包前先同步。** 两机均已核实：`rime-sync` 是本机交互式 shell 别名，不是全局程序。由本人在正确用户的 Fcitx5 桌面会话显式触发，等价于：

```bash
qdbus6 org.fcitx.Fcitx5 /controller org.fcitx.Fcitx.Controller1.SetConfig "fcitx://config/addon/rime/sync" ""
```

原生同步会合并已有数据，不是纯导出。先核对同步树，等待实际词库更新并稳定，再暂停写入，按[创建与本机验证](#创建与本机验证)选 `rime`。工具不自动触发同步。

创建与常规拉取只读 `~/.local/share/fcitx5/rime/installation.yaml`，支持简单顶层标量（含单、双引号，不支持复杂 YAML）。`installation_id` 固定核对 myarch → `archlinux`、y7000p → `y7000p`；`sync_dir` 必须是本机源根下 `apps/rime` 的绝对路径（可带末尾斜线）。缺失、重复、链接、路径或身份不符均停止，不改配置、不按主机名猜 ID。

**接收端汇集**：先暂停 Rime 和其他写入者。y7000p 须显式指定 OpenList URL。以下两种任务任选其一，先离线预览，不列云端。

**信任边界**：云端清单和压缩包同处一地，摘要只能校验一致性，不能认证发布者或防回滚。仅在确认端点和写入者可信时才给 `--trust-cloud`；否则停止，另行取得源机独立证据，在来源端核验原批次。拉取不算本机上传回读，不更新台账。

- 常规拉取：`python3 -B rime_pull.py`。
- 两端独立恢复：`python3 -B rime_pull.py --restore "$HOME/Documents/rime-recovery"`。父目录须存在，目标须不存在且独立于源、状态和 Rime 配置目录。

仅在另获列举、下载和写入授权后，在选定命令末尾追加 `--apply --trust-cloud`。

按设备从新到旧尝试 v4，按 UTC 时间排序，同秒按后缀降序打破平局（不代表创建先后）。仅接受清单和单个归档；核对设备、ID、批次、大小、摘要与包内路径，隔离恢复后才发布。跳过校验不通过的版本并报告回退；传输报错、暂存失败或缺少任一所需来源则停止，不发布部分结果。单次目录列表限 1 MiB，清单 4 KiB，压缩包 256 MiB，展开限制同上。

**常规拉取**只管理对端 ID，不读取或改写本机 ID 的文件。首次要求目标目录与本机设备状态目录中的 `rime-pull.json` 均不存在。以后用同一命令拉取：只在端点、来源设备、双方 ID、目标路径、上次发布的目录身份和文件清单摘要均匹配时升级，且新批次 UTC 时间必须严格更晚。相同批次和内容重跑不写入；同秒不同批次、旧版、同版变更、目录被替换、增删改文件、额外空目录、链接或凭据异常均不覆盖。旧工具留下的无凭据目录即使内容相同也不接管；先独立恢复核实，确认无凭据后可人工将旧目录另存到同步树外再首次拉取。

常规拉取要求本机设备状态目录私有（0700），与同步目录在支持 Linux 原子交换的同一文件系统。沿用 `operation.lock` 串行操作，**不能阻止 Rime 或其他程序写入**。升级整目录交换，不逐文件合并；新版缺少的旧文件随旧目录一起保存在设备状态目录的 `rime-<旧版本>-<随机串>/<对端 ID>/`，旁边留存旧凭据。旧副本含明文，不自动清理。目录与凭据分别原子更新，不是单个事务：提交失败会尝试换回；中断或回滚失败时先保持停写，核对现用目录、凭据和留存目录（也可能含未提交的新副本），不要直接删除或重建凭据。

独立恢复不依赖本机已安装 Rime，生成同时含 `archlinux/` 和 `y7000p/` 的新目录，不写入现用同步树。确认汇集结果后由用户在相应同步目录上执行 **Rime 原生同步** 合并；工具不调用 Rime，也不证明词库已合并。

### 两端一致性与分叉

作为 chezmoi 的补充，这三类不适合 Git 的数据逻辑上各是一套。任一端都可能有独有改动，时间和设备名都不能决定覆盖方向。先停写、两端分别保留可恢复版本，隔离核对共同基线，合并后由本人验证，再单独授权分发和重新归档。

- **Magpie**：先在各端核对需共享的配置（如模型、供应商及选择），再决定方向。独立随机口令、密文摘要或文件大小不能说明配置一致；双改先人工协调，不能直接导入替换。
- **ScriptCat**：按相对路径、文件内容与上次共同基线做三方核对。无基线、双方修改或删改冲突保留两版，不覆盖。核实一致后再更新基线。
- **KeePass**：只由本人在私密终端交互解锁、审核。两端加密原库和回退点不动，另备两个独立私有副本，第一库是可写工作副本。先预演：

```bash
keepassxc-cli merge --dry-run "$working_copy" "$other_copy"
```

本人审核通过后才合并到第一库：

```bash
keepassxc-cli merge "$working_copy" "$other_copy"
```

本人重新打开工作副本，核对同条目冲突、历史、删除及附件；有疑问保留两版，不分发。不接管凭据、不传递口令或密钥、不无人值守合并。后续分发须另行授权，见下文。

### 应用批次保留

`python3 -B app_retention.py` 离线核验本机历史和本地批次；`--scope cloud` 只显示本机对应目标的历史回读，不实时列云端。两端均获准、确认端点指向同一存储后，可各自导出摘要（y7000p 须指定原 OpenList 地址）。在私有目录使用新文件名，分别将 `summary` 设为本端的输出文件：

```bash
( umask 077; set -C; python3 -B app_retention.py --scope cloud > "$summary" )
```

两份摘要已通过独立可信渠道获准汇集到本机后，只读这两份私有文件

```bash
python3 -B app_retention.py --joint myarch.json y7000p.json
```

联合预览只按两端有效回读记录计算窗口：Magpie、ScriptCat 各共最近 2 份；KeePass 共最近 10 份与最近 6 个有记录 UTC 月各最新一份的并集；Rime 仍每端 2 份。新旧版本一起计数，旧混合批次按并集整批保留；截止同秒全留。摘要校验不是签名，不证明记录完整或分叉已合并。缺摘要不推算全局，缺回读不占窗口也不删除。

**窗口之外不等于可删。** 共享应用（含旧混合批次）即使通过回读，也可能含来源独有改动，全部保护，不发删除预览 ID。没有云端删除、自动同步或自动清理。仅从未传输的合格纯 Rime 本地批次仍可在两端独立恢复验证、明确逐批授权后按 `--help` 指定批次和预览 ID 清理。

## 设备与默认路径

运行时只接受系统 hostname `myarch`、`y7000p`。`BACKUP_DEVICE` 只能断言本机身份。备份源与状态目录须分开，不互相嵌套，不用符号链接。

| 项目 | 默认值 | 覆盖方式 |
| --- | --- | --- |
| 备份源目录 | `~/Documents/backup` | `BACKUP_SOURCE_ROOT`；record.py 和 upload.py 也可用 `--source` |
| 状态根 | `~/.local/state/personal-backup` | 优先 `BACKUP_STATE_DIR`，否则用 `$XDG_STATE_HOME/personal-backup`；record.py 的 `--state-dir` 优先级最高 |
| 本机 OpenList WebDAV | myarch 默认 `http://127.0.0.1:5244/dav` | `RCLONE_CONFIG_ALIST_URL`；record.py 可用 `--openlist-url` 指定历史证据的目标，不联网 |

myarch 直接使用状态根，y7000p **总是**在根下追加 `/y7000p`（包括自定义根）。应用批次、历史、运行锁、手动检查缓存、回读证据和比较基线按设备隔离。目录 0700，私有文件 0600。应用操作用 `operation.lock`，待处理和历史分别用 `pending.lock`、`history.lock`，不手动替换锁文件。

y7000p 访问 alist 须显式设置端点，不改配置。例如确认 myarch 在线、地址可信可达后，在当前 shell 使用 `export RCLONE_CONFIG_ALIST_URL=http://myarch:5244/dav`。共享 resources / notes 的发布和回读仅在 myarch 执行，笔记本可离线预览。

### 一次性迁移状态根（逐机手动）

旧 restic 流程及入口已退役。这里只改本机状态根的名字，不删除仓库、归档、历史、凭据或远端对象，不卸载软件。不要借此重建批次、刷新比较基线或执行清理。使用默认布局时，状态父目录为 `${XDG_STATE_HOME:-$HOME/.local/state}`；自定义根先核实实际配置，不能据默认值猜测。

1. 分别确认主机、账号和授权，停止所有状态读写，确认无并发操作。不要在旧进程仍可写入时切换代码或目录。
2. 核实旧根 `restic-backup` 是本人持有的私有目录，不是链接；目标 `personal-backup` 必须完全不存在（包括悬空链接），且同一文件系统。核对设备子目录、权限、批次、历史、回读清单、两种比较基线和其他历史证据，保留迁移前的私有清单与摘要。缺失、冲突或权限异常立即停，不猜测、不合并。
3. 在同一父目录下将**整个旧根**原子改名为 `personal-backup`，禁止覆盖、复制后删除或建立兼容链接。笔记本连同内部 `y7000p/` 一起移动。先确认旧名消失、新目录身份和内容、属主及权限与迁移前一致。仅状态路径改变，源和目标标识、批次名与比较键不变，不需要 `--migrate-baselines-from`。旧根仍存在时，即使已有新根，状态入口也会拒绝运行。
4. 更新代码，按授权复核前后证据和双端比较。需要迁移旧报告时按[备份记录](#备份记录)单独操作。检查失败先停写并保留现场，不以新基线掩盖差异。

## 多文件课程打包

单本书籍继续保留原文件，多文件课程按主题打包。默认从 `~/Documents/backup/resources/books` 读取，输出到 `~/Documents/backup-archives/books`：

预览：`./pack-books.py --dry-run '计算机/课程与面试/业务开发算法'`。核对后获准打包再去掉 `--dry-run`。

每个目标生成同名 `.zip`、`.zip.manifest.tsv` 和 `.zip.sha256`。ZIP 内保留课程目录层级，并内嵌一份内容相同的 `MANIFEST.tsv`；清单记录每个文件的相对路径、字节数和 SHA-256。PDF、EPUB 等已压缩格式不重复压缩。默认拒绝覆盖已有归档，`--force` 才会原子替换。源文件保持不变，不上传也不删除任何内容。

## 手动上传资源与笔记

在本目录执行。目标固定为 `alist:/baidu/backup`，使用已有 rclone 配置与上面的 WebDAV URL。仅 `--apply` 执行 `rclone copy`；不 sync、不删除远端，但同名文件可能更新。先暂停源端写入，确认预览中每项均可**明文**上传；不靠文件名过滤识别正文秘密。

离线预览：`./upload.py`（两类，同 `--dry-run`）。获准后按范围选一：`./upload.py resources --apply`、`./upload.py notes --apply` 或 `./upload.py --apply`（两类）。

另获回读授权且转存完成后，按文件选择抽查：

```bash
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip'
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip.manifest.tsv'
./upload.py resources --verify 'resources/books/计算机/课程与面试/业务开发算法.zip.sha256'
./upload.py notes --verify 'notes/实际相对文件名.md'
```

- 源根使用 `BACKUP_SOURCE_ROOT` 或 `--source`。只遍历 `resources/books`（单本 PDF/EPUB/MOBI/AZW/AZW3/DJVU/TXT）、`resources/pictures`（常见图片与动态壁纸）、`resources/audios`（仅 `.age` 加密包） 和 `notes`，保留相对路径。根记录、应用目录、隐藏项、链接、常见密钥和冷归档不在上传清单。不要在这些目录混放凭据。
- 名含“课程”或名为 courses 的分类下一级目录，以及在打包目录有同路径 ZIP 或伴随文件的目录，均按课程处理。其他课程显式重复指定 `--course 相对书籍目录`。包目录可用 `--archives` 指定，与打包的 `--output` 一致；不整目录上传。每次先对源文件重算清单，核对 ZIP 成员及内容、内外清单、SHA256，再用三件套代替原目录。缺件、内容过期或有排除项时本次计划拒传，先核实再重新打包。
- 上传请求完成后等待 OpenList 转存，`--verify` 只接受当前清单中相对目标根的单文件，从远端 `copyto` 到全新临时目录，比对本地 SHA256；课程覆盖必须像上例逐一回读三件，再按[备份记录](#备份记录)核实源路径覆盖。抽查不等于全量核验。只有实际回读 SHA256 一致的条目才进入设备、源和目标隔离的 `verified-*.json`；重验前使该项旧证据失效，失败不补回。上传请求不建立基线。获准后执行 `python3 -B record.py` 更新手动检查结果。

## 双端只读比较

先确认两机同版本、授权和 `hc machine ls` 注册名、用户、目录。只在手动执行时通过 hc 在另一台运行同目录脚本（可用 `--peer-dir 绝对目录`）；对端沿用其环境的备份根。无 SSH 自动回退。

只读比较：`python3 -B compare.py`。这会跨机读取文件。另获保存授权后才用 `python3 -B compare.py --save-baseline` 写本机基线。

按相对路径和内容 SHA256 比较普通单链接文件；只交换摘要，不复制或删除。范围为 apps、extensions、resources、notes；排除 books、根记录、链接、临时项、常见密钥路径及 Rime 独立目录（rime、fcitx5-rime）。不要在共享树混放改名的私钥。默认不读 secrets；经授权两条命令均可加 `--keepass`，仅额外比较固定加密库，使用独立基线。摘要也属私有状态。

基线由本机、对端设备、解析后的本机源路径和比较范围（默认或加 KeePass）确定。`--peer-dir` 只定位对端脚本，不再改变基线。仅从按脚本路径命名基线的旧版本升级时，才需先迁移再比较。单独改名状态根不执行以下迁移。切勿用 `--save-baseline` 代替迁移。旧格式不记录对端数据根，须人工确认仍比较原数据源。

在 myarch 本机沿用原源与状态环境，暂停并发基线写入，在本模块目录执行：

```bash
python3 -B compare.py --migrate-baselines-from /home/mxy/.local/opt/personal-backup
# 同命令再执行应显示“新增 0”，逐字节复核两份
python3 -B compare.py --migrate-baselines-from /home/mxy/.local/opt/personal-backup
```

确认对端已更新到相同目录及版本，并已授权比较加密库后：

```bash
python3 -B compare.py
python3 -B compare.py --keepass
```

迁移只在本机按旧参数原文定位两份文件，不扫描当前内容、不连对端。两份都通过设备、范围、格式、摘要与时间检查后才逐份原子新建，原件保留；缺失、链接或冲突时报错，不覆盖。两份并非一个事务，中断后可原命令重试。普通比较不写状态，两次比较应均为 `first: false`；是否一致另看 `equal`。

首次仅列单端存在或两端不同，不推断删除。此后分别统计新增、修改、删除；双方均变时另计同变或冲突（含删改）。输出 `equal` 判断是否一致，正常比较有差异也返回 0。仅两端非空、一致且本地复扫不变才允许显式更新。离线、超时、设备不符或清单错误返回非零，不更新。比较不是原子快照，先暂停写入；分叉时人工保留两版再处理。

## hc 单文件密码库分发

只分发已授权的**加密库文件**，不传解锁密码、密钥文件、整个目录或明文导出。每次单向、逐台确认：

1. 按 Hub 的[分发范围](/home/mxy/workspace-hub/docs/backup.md#分发)、[多设备环境](/home/mxy/workspace-hub/docs/multi-device.md#个人备份与分发)和[远程操作](/home/mxy/workspace-hub/docs/tools.md#远程主机操作)核实 `hc machine ls`、主机、用户和绝对目录。myarch 本机与 y7000p 家目录为 `/home/mxy`；xiaomi-15 先确认私网和 Termux 的实际 `$HOME`、应用可访问的库目录及权限，不套用电脑路径。实际库文件分别确认，关闭各端应用和同步。
2. 在可信终端设定源文件 `src`、目标注册名 `host`、目标目录 `dir` 和单个文件名 `name`。用 `sha256sum -- "$src"` 与 `hc exec --on "$host" --cwd "$dir" sha256sum -- "$name"` 比较；相同跳过，读取失败先查原因。不同则与上次共同哈希比较；未知、双改或目标独有修改时保留两版、以设备和时间命名冲突副本，人工合并确认，**不能按 mtime 覆盖**。
3. 仅经批准的安全 hc 通道操作。目标端在同目录用 `mktemp .incoming.XXXXXXXX` 创建私有临时文件，将返回的相对名设为 `tmp`。用 `hc exec --on "$host" --cwd "$dir" -i sh -c 'cat > "$1"' sh "$tmp" < "$src"` 传二进制，不把内容放进参数、日志或对话。检查退出码，以步骤 2 的方式核对临时文件与重新读取的源哈希。
4. 替换前再次核对目标未变（原先不存在则仍须不存在），留好可回滚副本；有任何差异立即停止。确认后同目录 `hc exec --on "$host" --cwd "$dir" mv -- "$tmp" "$name"` 原子替换，复核权限、最终 SHA256 并由用户实际解锁确认。只清理本次临时文件，保留冲突与回滚副本。

## 文件与职责

| 文件 | 作用 |
| --- | --- |
| [`apps.py`](apps.py) | 默认创建、校验、隔离文件恢复与单独授权的 Magpie 导入 |
| [`_app_batch.py`](_app_batch.py) | 应用产物白名单、清单版本校验与云端路径规则 |
| [`app_cloud.py`](app_cloud.py) | 指定批次发布和回读 |
| [`rime_pull.py`](rime_pull.py) | 手动获取对端 Rime 快照或两端隔离恢复 |
| [`magpie_pair.py`](magpie_pair.py) | 公钥固定和另行授权的点对点临时同步 |
| [`app_retention.py`](app_retention.py) | 应用批次保留预览及受限本地清理 |
| [`pack-books.py`](pack-books.py) | 将书籍目录打包为带清单和校验和的 ZIP；不删除源文件 |
| [`upload.py`](upload.py) | 按白名单预览或复制资源和笔记，支持远端回读抽查 |
| [`record.py`](record.py) | 生成 `backup-record.md`；默认手动离线检查，`--history-only` 仅据历史更新台账 |
| [`compare.py`](compare.py) | 双机比较；保存或迁移基线须显式选择 |

`resources/`（书籍、壁纸、录音）和 `notes/` 不纳入应用批次。资源文件另用 `rclone copy` 按需上传，不用 `sync`，也不要在一条任务里与关键配置备份绑在一起。

## 离线测试

隔离回归：在此目录执行 `python3 -B -m unittest discover -v`。使用临时 HOME、合成批次、临时 age 密钥、本地 rclone alias 和模拟 hc、Magpie，不需要真实凭据、远端或运行中的服务。
