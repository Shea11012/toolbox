# 代理与 DNS 规则

返回[项目总览](../README.md)。本目录维护代理配置转换入口和规则源文件；HTTP 发布与客户端加载需要分别验证。

## 文件与使用入口

| 文件 | 功能与用法 |
| --- | --- |
| [`convert.js`](convert.js) | 主转换入口，由支持 JavaScript 转换的宿主调用 `main(config)`，输入须有非空 `proxies` 数组且每个节点有有效 `name`；只保留输入节点，重新生成完整配置、地区与业务分组、分流、DNS 和默认启用的 TUN。 |
| [`convert.test.cjs`](convert.test.cjs) | Node.js 本地测试，检查分组引用、转换参数、规则顺序及 DNS 等配置约束。 |
| [`custom-proxy.yaml`](custom-proxy.yaml) | `custom-proxy` domain provider，匹配域名走 `PROXY`。 |
| [`custom-direct.yaml`](custom-direct.yaml) | `custom-direct` domain provider，匹配域名走 `DIRECT`。 |
| [`custom-fake-ip-filter.yaml`](custom-fake-ip-filter.yaml) | 自定义 fake-IP 排除项，由同名 domain provider 加载并加入 DNS 的 `fake-ip-filter`。 |
| [`patch-rules.js`](patch-rules.js) | Bettbox 局部覆写；按设备选择规则下载出站，保留原有 TUN 设置。 |

`convert.js` 通过宿主的 `$arguments.loadbalance` 选择地区分组模式，默认 `false`，使用 `url-test`；传入布尔 `true` 或字符串 `"true"` / `"1"` 时改用 `load-balance`。它不是直接运行即产生配置文件的 Node.js 命令行程序；`node --check` 只做语法检查。完整转换会替换输入中的其他配置，使用前核对 TUN、监听端口与局域网访问设置。

## Bettbox 局部覆写

在 Bettbox 导入并绑定 [patch-rules.js](patch-rules.js)，按设备设置 `ruleOptionsEnable` 后应用。脚本通过 `main(config)` 补充配置，不改 TUN 或系统路由。两台电脑都运行原生 Tailscale，使用同一份脚本。

| 开关 | 默认 | myarch | y7000p |
| --- | --- | --- | --- |
| Android 模式 | 关 | 关 | 关 |
| 启用 Tailscale | 开 | 开 | 开 |
| 启用自定义规则 | 开 | 开 | 开 |
| 本机规则服务器 | 关 | 开 | 关 |

- **启用自定义规则**：从下表所列主机的 `/assets/rules/` 每 86400 秒拉取 `custom-direct.yaml` 和 `custom-proxy.yaml`，分别分流到 `DIRECT` 和订阅已有的 `🚀 节点选择`。下载出站不改变规则命中后的分流目标。
- **本机规则服务器**：仅在提供规则文件的 Linux 主机开启。访问自己的 Tailscale 地址时强制绑到 `tailscale0` 会超时，因此本机走回环。发布与监听见 [Caddy 部署说明](../image-tools/README.md#Caddy-部署说明)。
- **启用 Tailscale**：为本 Tailnet 完整域名指定 Quad100，经 `Tailscale-DIRECT` 查询；Fake-IP 黑名单和规则模式排除该域，白名单保持原样。关闭此开关不会停止系统 Tailscale，远端下载也不再指定专用出站。
- **Android 模式**：跳过 Linux 接口绑定及专用 DNS 补丁，忽略本机开关。官方 Tailscale 与 Bettbox 按需切换；若 Bettbox 无法访问私网，关闭自定义规则。手机端未验收。

| 按上表设置 | 下载主机 | 下载出站 / 接口 |
| --- | --- | --- |
| myarch | `127.0.0.1` | `Local-DIRECT` / `lo` |
| y7000p | `myarch.tailf108c1.ts.net` | `Tailscale-DIRECT` / `tailscale0` |

验收时保持 TUN 开启，在 Bettbox 分别更新两个规则集。若报 `dns resolve failed`，检查完整域名、Quad100 和专用 DNS 出站；若已显示 IP 但 TCP 超时，核对本机开关、下载出站和 Caddy 监听。重新导入后复核脚本绑定和开关；系统 curl 成功不能代替内核更新成功。

## 自定义 provider 与补充理由

独立的完整转换入口 `convert.js` 仍依赖短名 `myarch`，需由使用生成配置的客户端解析；不能假设 Mihomo 会补全系统搜索域。Bettbox 局部覆写只重设 `custom-direct`、`custom-proxy`，不处理第三个 `custom-fake-ip-filter`。转换脚本的三个自定义 provider 使用 `http://myarch/assets/rules/` 下对应的 YAML 文件，格式为 `payload` 域名列表，按 domain provider 加载。规则文件修改后还需发布到这些地址；仓库文件存在不代表 HTTP 服务已经更新，具体发布流程待核实。

fake-IP 排除项同时引用上游 `fake_ip_filter_domain` 和本地 `custom-fake-ip-filter`。保留本地的 `stun1.l.google.com`、`stun2.l.google.com`、`stun3.l.google.com`、`stun4.l.google.com` 与 `ntp.*.cn`：原核对发现上游 `+.stun.*.*.*` 不覆盖这些 `stun1` 至 `stun4` 域名，`ntp.*.com` 也不覆盖 `.cn`。这些补充项用于让相应 STUN / NTP 域名解析得到真实地址；后续精简前应重新核对上游覆盖范围。

## 本地检查与验证范围

在项目根目录执行：

```sh
node --check rules/convert.js
node --test rules/convert.test.cjs
```

历史记录（2026-11-16 至 17）：代理规则本地检查通过。此结论沿用原记录，本次文档整理未重跑程序检查；规则 HTTP 发布、Mihomo 实际加载均尚未验证，发布流程仍待核实。
