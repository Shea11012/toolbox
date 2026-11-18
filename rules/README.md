# 代理与 DNS 规则

返回[项目总览](../README.md)。本目录维护代理配置转换入口和规则源文件；HTTP 发布与客户端加载需要分别验证。

## 文件与使用入口

| 文件 | 功能与用法 |
| --- | --- |
| [`convert.js`](convert.js) | 主转换入口，由支持 JavaScript 转换的宿主调用 `main(config)`，输入须有非空 `proxies` 数组且每个节点有有效 `name`；只保留输入节点，重新生成完整配置、地区与业务分组、分流、DNS 和默认启用的 TUN。 |
| [`convert.test.cjs`](convert.test.cjs) | Node.js 本地测试，检查分组引用、转换参数、规则顺序及 DNS 等配置约束。 |
| [`custom_proxy.yaml`](custom_proxy.yaml) | `custom-proxy` domain provider，匹配域名走 `PROXY`。 |
| [`custom-direct.yaml`](custom-direct.yaml) | `custom-direct` domain provider，匹配域名走 `DIRECT`。 |
| [`custom-fake-ip-filter.yaml`](custom-fake-ip-filter.yaml) | 自定义 fake-IP 排除项，由同名 domain provider 加载并加入 DNS 的 `fake-ip-filter`。 |
| [`override-dns.js`](override-dns.js) | 独立的局部覆写入口 `main(config)`，给已有 DNS 与规则数组补充指定域名的直连解析、fake-IP 排除和直连规则；使用前确认输入已有相应对象及数组。 |

`convert.js` 通过宿主的 `$arguments.loadbalance` 选择地区分组模式，默认 `false`，使用 `url-test`；传入布尔 `true` 或字符串 `"true"` / `"1"` 时改用 `load-balance`。它不是直接运行即产生配置文件的 Node.js 命令行程序；`node --check` 只做语法检查。完整转换会替换输入中的其他配置，使用前核对 TUN、监听端口与局域网访问设置。

## 自定义 provider 与补充理由

转换脚本的三个自定义 provider 使用 `http://arch.local/assets/rules/` 下对应的 YAML 文件，格式为 `payload` 域名列表，按 domain provider 加载。规则文件修改后还需发布到这些地址；仓库文件存在不代表 HTTP 服务已经更新，具体发布流程待核实。

fake-IP 排除项同时引用上游 `fake_ip_filter_domain` 和本地 `custom-fake-ip-filter`。保留本地的 `stun1.l.google.com`、`stun2.l.google.com`、`stun3.l.google.com`、`stun4.l.google.com` 与 `ntp.*.cn`：原核对发现上游 `+.stun.*.*.*` 不覆盖这些 `stun1` 至 `stun4` 域名，`ntp.*.com` 也不覆盖 `.cn`。这些补充项用于让相应 STUN / NTP 域名解析得到真实地址；后续精简前应重新核对上游覆盖范围。

## 本地检查与验证范围

在项目根目录执行：

```sh
node --check rules/convert.js
node --test rules/convert.test.cjs
```

历史记录（2026-11-16 至 17）：代理规则本地检查通过。此结论沿用原记录，本次文档整理未重跑程序检查；规则 HTTP 发布、Mihomo 实际加载均尚未验证，发布流程仍待核实。
