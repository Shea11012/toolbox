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

function main(config) {
	config["rule-providers"] = {
		...config["rule-providers"],
		"custom-proxy": domainRuleProvider(
			"http://arch.local/assets/rules/custom-proxy.yaml",
		),
		"custom-direct": domainRuleProvider(
			"http://arch.local/assets/rules/custom-direct.yaml",
		),
	};

	const aria2cIndex = config.rules.indexOf("PROCESS-NAME,aria2c,DIRECT");
	config.rules.splice(
		Math.max(aria2cIndex, 0),
		0,
		"RULE-SET,custom-direct,DIRECT",
		"RULE-SET,custom-proxy,\u{1F680} 节点选择",
	);

	return config;
}
