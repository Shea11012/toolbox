const Compatible_With_Bettbox = { ruleOptionsEnable: true };

const ruleOptionsEnable = {
	"Android 模式": false,
	"启用 Tailscale": true,
	"启用自定义规则": true,
	"本机规则服务器": false,
};

// https://clashparty.org/docs/guide/override/javascript
const tailnetSuffix = "tailf108c1.ts.net";
const localOutbound = "Local-DIRECT";
const tailnetOutbound = "Tailscale-DIRECT";

function addDirectOutbound(config, name, iface) {
	config.proxies = [
		...(config.proxies || []).filter((proxy) => proxy.name !== name),
		{ name, type: "direct", "interface-name": iface },
	];
}

function patchRuleProviders(config, local, tailscale) {
	// 服务器访问自身用回环；远端下载才绑定 Tailscale 接口。
	const host = local ? "127.0.0.1" : `myarch.${tailnetSuffix}`;
	const proxy = local ? localOutbound : tailscale ? tailnetOutbound : null;
	const providers = config["rule-providers"] || {};
	for (const name of ["custom-direct", "custom-proxy"]) {
		providers[name] = {
			type: "http",
			interval: 86400,
			url: `http://${host}/assets/rules/${name}.yaml`,
			behavior: "domain",
			format: "yaml",
		};
		if (proxy) providers[name].proxy = proxy;
	}
	config["rule-providers"] = providers;
}

function patchCustomRules(config) {
	const custom = [
		"RULE-SET,custom-direct,DIRECT",
		"RULE-SET,custom-proxy,🚀 节点选择",
	];
	const rules = (config.rules || []).filter((rule) => !custom.includes(rule));
	const index = rules.indexOf("PROCESS-NAME,aria2c,DIRECT");
	rules.splice(Math.max(index, 0), 0, ...custom);
	config.rules = rules;
}

function patchTailscaleDNS(config) {
	const dns = config.dns || {};
	const domain = "+." + tailnetSuffix;
	// 仅将本 Tailnet 的完整域名交给 Quad100，不接管公网 DNS 或短名称。
	dns["nameserver-policy"] = {
		...dns["nameserver-policy"],
		[domain]: [`udp://100.100.100.100:53#${tailnetOutbound}`],
	};
	if (dns["enhanced-mode"] === "fake-ip") {
		const mode = dns["fake-ip-filter-mode"] || "blacklist";
		const filter = dns["fake-ip-filter"] || [];
		if (mode === "blacklist" && !filter.includes(domain)) {
			dns["fake-ip-filter"] = [...filter, domain];
		} else if (mode === "rule") {
			const rule = "DOMAIN-SUFFIX," + tailnetSuffix + ",real-ip";
			dns["fake-ip-filter"] = [rule, ...filter.filter((item) => item !== rule)];
		}
		// whitelist 只对命中项返回 Fake-IP，不追加域名、不改写已有白名单。
	}
	config.dns = dns;
}

function main(config) {
	const desktop = !ruleOptionsEnable["Android 模式"];
	const local = desktop && ruleOptionsEnable["本机规则服务器"];
	const tailscale = desktop && ruleOptionsEnable["启用 Tailscale"];
	if (ruleOptionsEnable["启用自定义规则"]) {
		if (local) addDirectOutbound(config, localOutbound, "lo");
		patchRuleProviders(config, local, tailscale);
		patchCustomRules(config);
	}
	if (tailscale) {
		addDirectOutbound(config, tailnetOutbound, "tailscale0");
		patchTailscaleDNS(config);
	}
	return config;
}
