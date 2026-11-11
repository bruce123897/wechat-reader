const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

test("visible panel reads new archive messages and coalesces summary updates", async () => {
  class Element {
    constructor() { this.children = []; this.textContent = ""; this.value = ""; }
    addEventListener() {}
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    setAttribute() {}
  }
  const nodes = new Map();
  const document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, new Element());
      return nodes.get(id);
    },
    createElement() { return new Element(); },
    createTextNode(text) { return text; },
    querySelectorAll() { return []; },
    addEventListener() {},
  };
  let now = 1_800_000_000_000;
  class Clock extends Date {
    static now() { return now; }
  }
  let revision = 1;
  let saved = 1;
  let latest = 1_800_000_000;
  let reads = 0;
  let generations = 0;
  let tick;
  function snapshot() {
    const window = { fingerprint: String(revision), count: revision, total: revision,
                     latest, archived_latest: latest };
    return { window, stale: saved !== revision,
             briefing: { request: String(saved), generated: latest,
                         window: { latest, count: saved }, result: { overview: "合成摘要", topics: [] } } };
  }
  const context = vm.createContext({
    document, Date: Clock, Intl, URLSearchParams, setTimeout, clearTimeout,
    setInterval(fn, ms) { assert.equal(ms, 10_000); tick = fn; },
    async fetch(url) {
      let payload;
      if (url.startsWith("/api/groups")) payload = { groups: [], total: 0, agent: "合成 Agent" };
      else if (url.startsWith("/api/briefing")) { reads++; payload = snapshot(); }
      else if (url === "/api/generate") { generations++; saved = revision; payload = snapshot(); }
      else assert.fail(url);
      return { ok: true, async json() { return payload; } };
    },
  });
  const script = fs.readFileSync(path.join(__dirname, "../wxkit/group_panel/panel.js"), "utf8");
  vm.runInContext(script + '\nstate.group = {room:"synthetic@chatroom", account:"", label:"合成群"}; load();', context);
  const settle = () => new Promise(resolve => setImmediate(resolve));
  await settle();
  assert.equal(generations, 0);
  assert.match(document.getElementById("window-meta").textContent, /1 条可总结/);

  revision++;
  latest += 60;
  now += 10_000;
  await tick();
  await settle();
  assert.equal(generations, 1);
  assert.match(document.getElementById("window-meta").textContent, /2 条可总结/);

  revision++;
  latest += 60;
  now += 10_000;
  await tick();
  assert.equal(generations, 1);
  assert.match(document.getElementById("window-meta").textContent, /3 条可总结/);
  assert.match(document.getElementById("activity").textContent, /下一轮更新/);

  document.hidden = true;
  const priorReads = reads;
  now += 60_000;
  await tick();
  assert.equal(reads, priorReads);
  document.hidden = false;
  await tick();
  await settle();
  assert.equal(generations, 2);
});
