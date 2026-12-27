# toolbox

个人工具箱，存放运维脚本、服务部署和代理规则。个人应用配置由 dotfiles / chezmoi 管理。下表是项目入口；目录与脚本的功能、用法和注意事项在对应目录维护。

| 目录 | 用途与入口 |
| --- | --- |
| [`scripts/`](scripts/README.md) | rclone 挂载、Mouseless 安装及 Windows / WSL Shell 工具。 |
| [`userscripts/`](userscripts/README.md) | 浏览器用户脚本的安装、使用、维护约定与本地检查。 |
| [`image-tools/`](image-tools/README.md) | Docker Compose 服务部署、容器数据备份与 OpenList 接收挂载。 |
| [`backup/`](backup/README.md) | 个人配置与敏感数据的本地 restic 加密快照、云端归档、恢复与资源和笔记手动上传。 |
| [`rules/`](rules/README.md) | 代理配置转换、DNS 覆写与自定义分流规则。 |
| [`packages/`](packages/) | Arch Linux 软件包清单，入口为 [`pkglist-all.txt`](packages/pkglist-all.txt)。 |
| [`pacman-hooks/`](pacman-hooks/README.md) | Pacman 孤儿包、配置文件变更提示及 hook 安装同步脚本。 |
| [`powershell/`](powershell/) | PowerShell 提示符、工具初始化与别名，入口为 [`Microsoft.PowerShell_profile.ps1`](powershell/Microsoft.PowerShell_profile.ps1)。 |
| [`templates/`](templates/) | 可复用文本模板，现有 [`upload-resp-template.txt`](templates/upload-resp-template.txt) 用于 Caddy 上传响应。 |
| [`cheats/`](cheats/) | ffmpeg、Linux 与 restic 命令速查。 |
