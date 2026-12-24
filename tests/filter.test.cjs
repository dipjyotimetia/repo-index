const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");

const rows = JSON.parse(fs.readFileSync("docs/catalog.json")).projects;

function page(search = "") {
  const cards = rows.map((x) => ({
    dataset: { category: x.category, maturity: x.maturity, search: [x.repo, x.summary, ...x.technologies].join(" ").toLowerCase() },
    hidden: false,
  }));
  const controls = Object.fromEntries(
    ["search", "category", "maturity", "count", "empty"].map((k) => ["#" + k, { value: "", addEventListener(_, fn) { this.change = fn; } }]),
  );
  const address = { value: search };
  vm.runInNewContext(fs.readFileSync("docs/filter.js", "utf8"), {
    document: { querySelectorAll: () => cards, querySelector: (k) => controls[k] },
    URLSearchParams,
    location: { search, pathname: "/repo-index/" },
    history: { replaceState: (_, __, url) => { address.value = url; } },
  });
  return {
    controls, address,
    shown: () => cards.filter((x) => !x.hidden).length,
    set(k, v) { controls["#" + k].value = v; controls["#" + k].change(); },
  };
}

const count = (test) => rows.filter(test).length;
const p = page();
assert.equal(p.shown(), rows.length);
p.set("search", "typhon"); assert.equal(p.shown(), 1);
p.set("search", "nonsense"); assert.equal(p.controls["#empty"].hidden, false);

// Every word must match, in any order.
p.set("search", "go kafka"); const forward = p.shown();
p.set("search", " Kafka  go "); assert.equal(p.shown(), forward);
assert.ok(forward >= count((x) => x.technologies.includes("Go") && x.technologies.includes("Kafka")));
assert.equal(p.address.value, "?q=Kafka++go");

p.set("search", ""); p.set("category", "agents"); assert.equal(p.shown(), count((x) => x.category === "agents"));
p.set("maturity", "specification"); assert.equal(p.shown(), count((x) => x.category === "agents" && x.maturity === "specification"));
assert.equal(p.address.value, "?category=agents&status=specification");
p.set("maturity", ""); p.set("category", ""); assert.equal(p.shown(), rows.length);
assert.equal(p.address.value, "/repo-index/");

// A shared address restores the same view.
const shared = page("?q=mcp&category=agents");
assert.equal(shared.controls["#search"].value, "mcp");
assert.equal(shared.shown(), count((x) => x.category === "agents" && x.technologies.includes("MCP")));
console.log("Filter JavaScript behavior passed");
