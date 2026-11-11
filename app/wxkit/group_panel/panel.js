"use strict";
const el = id => document.getElementById(id);
const state = { group: null, groups: [], days: 1, view: 0, search: 0, generating: false, payload: null, skill: "", pending: null };
const dates = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const date = stamp => stamp ? dates.format(new Date(stamp * 1000)) : "暂无";
const key = group => JSON.stringify([group.account, group.room]);
function node(tag, content, css) {
  const item = document.createElement(tag);
  if (content != null) item.textContent = content;
  if (css) item.className = css;
  return item;
}
async function request(path, body) {
  const response = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败，请重试。");
  return data;
}
function banner(text) {
  el("activity").hidden = !text;
  el("activity").textContent = text || "";
}
function empty(title, text) {
  const box = node("div", null, "empty");
  box.append(node("span", "◎"), node("h2", title), node("p", text));
  el("results").replaceChildren(box);
}
function drawGroups() {
  const list = el("groups");
  const buttons = state.groups.map(group => {
    const button = node("button", null, "group");
    button.type = "button";
    button.setAttribute("aria-current", String(Boolean(state.group && key(group) === key(state.group))));
    const name = node("span", null, "group-name");
    const collisions = state.groups.filter(other => other.label === group.label).length > 1;
    const label = collisions ? " · 群号尾 " + group.room.split("@")[0].slice(-6) + (group.account ? " / " + group.account.slice(-4) : "") : "";
    name.append(node("strong", group.label), node("small", "最近归档 " + date(group.latest) + label));
    button.append(node("span", [...group.label][0] || "群", "group-icon"), name);
    button.addEventListener("click", () => {
      state.group = group;
      for (const item of list.children) item.setAttribute("aria-current", String(item === button));
      load();
    });
    return button;
  });
  list.replaceChildren(...buttons);
}
async function search() {
  const id = ++state.search;
  try {
    const data = await request("/api/groups?" + new URLSearchParams({ q: el("search").value }));
    if (id !== state.search) return;
    state.groups = data.groups;
    state.skill = data.skill;
    el("source").textContent = data.source;
    el("group-status").textContent = data.total ? `找到 ${data.total} 个群聊${data.total > 80 ? "，显示前 80 个" : ""}` : "没有找到匹配的群聊";
    drawGroups();
  } catch (error) {
    if (id === state.search) el("group-status").textContent = error.message;
  }
}
function selection() { return { account: state.group.account, room: state.group.room, days: state.days }; }
function control() {
  const button = el("generate");
  button.disabled = !state.group || !state.payload?.window.count || state.generating;
  button.textContent = state.generating ? "正在创建任务…" : state.payload?.briefing ? "创建更新任务" : "交给 Agent 总结";
}
function render(payload) {
  state.payload = payload;
  control();
  const win = payload.window;
  el("window-meta").textContent = date(win.start) + " — " + date(win.end) + " · " + win.count + " 条可总结";
  if (!win.count) {
    empty("这段时间暂无可总结消息", win.total ? "该范围只有媒体、系统消息、撤回消息或未转写语音。试试其他时间范围。" : "可以切换到更长的时间范围，或检查归档是否已同步。");
    return;
  }
  const entry = payload.briefing;
  if (!entry) {
    empty("准备生成这段群聊的摘要", "点击「交给 Agent 总结」，再将面板给出的指令发给你选用的 Agent。");
    return;
  }
  const overview = node("article", null, "overview");
  overview.append(node("p", "本期概览", "eyebrow"), node("p", entry.result.overview),
    node("small", `汇总 ${entry.window.count} 条 · 截至 ${date(entry.window.latest)} · 生成于 ${date(entry.generated)}`, "hint"));
  const cards = node("div", null, "cards");
  const group = state.group;
  for (const topic of entry.result.topics) {
    const card = node("article", null, "topic");
    card.append(node("h3", topic.title));
    for (const point of topic.points) {
      const item = node("div", null, "point");
      const detail = node("p");
      detail.append(node("span", point.kind, "tag"), document.createTextNode(point.text));
      const refs = node("div", null, "refs");
      point.refs.forEach((id, i) => {
        const button = node("button", `原消息 ${i + 1}`, "ref");
        button.type = "button";
        button.addEventListener("click", () => showContext(group, id));
        refs.append(button);
      });
      item.append(detail, refs);
      card.append(item);
    }
    cards.append(card);
  }
  el("results").replaceChildren(overview, cards);
  if (payload.stale) banner("归档内容或时间范围已变化。当前显示上次摘要，可创建更新任务。");
}
async function load() {
  const view = ++state.view;
  state.payload = null;
  state.pending = null;
  el("handoff").hidden = true;
  control();
  banner("");
  el("window-meta").textContent = "";
  if (!state.group) return;
  el("group-title").textContent = state.group.label;
  el("subtitle").textContent = "按话题整理讨论、决定、待办与待确认事项。";
  empty("正在检查归档", "读取所选时间范围及已有摘要。");
  try {
    const payload = await request("/api/briefing?" + new URLSearchParams(selection()));
    if (view === state.view) render(payload);
  } catch (error) {
    if (view === state.view) empty("读取摘要失败", error.message);
  }
}
let contextRequest = 0;
async function showContext(group, id) {
  const requestId = ++contextRequest;
  const dialog = el("context"), body = el("context-body");
  body.replaceChildren(node("p", "正在读取原消息…", "hint"));
  dialog.showModal();
  try {
    const messages = await request("/api/context?" + new URLSearchParams({ account: group.account, room: group.room, id }));
    if (requestId !== contextRequest || !dialog.open) return;
    body.replaceChildren(...messages.map(msg => {
      const row = node("div", null, "message" + (msg.anchor ? " anchor" : ""));
      row.append(node("span", `${msg.sender} · ${date(msg.ts)}${msg.anchor ? " · 引用消息" : ""}`, "hint"), node("p", msg.text));
      return row;
    }));
    body.querySelector(".anchor")?.scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (requestId === contextRequest && dialog.open) body.replaceChildren(node("p", error.message));
  }
}
async function checkResult(task, scope, view) {
  if (view !== state.view || task !== state.pending) return;
  try {
    const payload = await request("/api/briefing?" + new URLSearchParams(scope));
    if (view !== state.view || task !== state.pending) return;
    if (payload.briefing?.request === task) {
      state.pending = null;
      el("handoff").hidden = true;
      banner("");
      render(payload);
      return;
    }
  } catch {
    // A temporary archive read failure does not change the task.
  }
  setTimeout(() => checkResult(task, scope, view), 4000);
}
el("generate").addEventListener("click", async () => {
  const view = state.view;
  const scope = selection();
  state.generating = true;
  control();
  try {
    const task = await request("/api/requests", scope);
    if (view !== state.view) return;
    state.pending = task.request;
    el("instruction").value = `请按 ${state.skill} 的「群聊总结」流程处理任务 ${task.request}，读完 ${task.parts} 个分段后提交摘要，供面板显示。`;
    el("handoff").hidden = false;
    el("copy-status").textContent = "";
    banner("等待 Agent 提交摘要。提交后此面板会自动刷新。");
    checkResult(task.request, scope, view);
  } catch (error) {
    if (view === state.view) banner(error.message);
  } finally {
    state.generating = false;
    control();
  }
});
el("copy").addEventListener("click", async () => {
  const input = el("instruction");
  try {
    await navigator.clipboard.writeText(input.value);
    el("copy-status").textContent = "已复制";
  } catch {
    input.select();
    el("copy-status").textContent = "指令已选中，请按 Ctrl+C 复制";
  }
});
document.querySelectorAll("[data-days]").forEach(button => button.addEventListener("click", () => {
  state.days = Number(button.dataset.days);
  document.querySelectorAll("[data-days]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  load();
}));
let searchTimer;
el("search").addEventListener("input", () => { clearTimeout(searchTimer); state.search++; searchTimer = setTimeout(search, 160); });
search();
