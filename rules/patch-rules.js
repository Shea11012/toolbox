const Compatible_With_Bettbox = { ruleOptionsEnable: true };

const ruleOptionsEnable = {
	"Android 模式": false,
	"启用 Tailscale": true,
	"启用自定义规则": true,
};

// https://clashparty.org/docs/guide/override/javascript
const domainRuleProvider = (url, format = "yaml") => {
	return {
		type: "http",
		interval: 86400,
		url,
		behavior: "domain",
		format,
	};
};

const tailnetSuffix = "tailf108c1.ts.net";

function patchRuleProviders(config) {
	config["rule-providers"] = {
		...config["rule-providers"],
		"custom-proxy": domainRuleProvider(
			"http://myarch/assets/rules/custom-proxy.yaml",
		),
		"custom-direct": domainRuleProvider(
			"http://myarch/assets/rules/custom-direct.yaml",
		),
	};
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
	const outbound = {
		name: "Tailscale-DIRECT",
		type: "direct",
		"interface-name": "tailscale0",
	};
	config.proxies = [
		...(config.proxies || []).filter((proxy) => proxy.name !== outbound.name),
		outbound,
	];

	const dns = config.dns || {};
	const domain = "+." + tailnetSuffix;
	// 仅将本 Tailnet 的完整域名交给 Quad100，不接管公网 DNS 或短名称。
	dns["nameserver-policy"] = {
		...dns["nameserver-policy"],
		[domain]: [`udp://100.100.100.100:53#${outbound.name}`],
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
	if (ruleOptionsEnable["启用自定义规则"]) {
		patchRuleProviders(config);
		patchCustomRules(config);
	}
	// 手机改用官方 Tailscale App；仅电脑需要绑定 tailscale0。
	if (!ruleOptionsEnable["Android 模式"] && ruleOptionsEnable["启用 Tailscale"]) {
		patchTailscaleDNS(config);
	}
	return config;
}
