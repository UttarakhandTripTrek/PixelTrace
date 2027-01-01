const svgNamespace = "http://www.w3.org/2000/svg";
const flowNodes = [
  {key: "add", you: true, name: "Add photos", job: "You choose the folder"},
  {key: "scan", name: "Inventory", job: "Reads files, dates, camera and GPS"},
  {key: "wordpress", stage: "scan", name: "Website match", job: "Finds each photo in your website data"},
  {key: "group", name: "Grouping", job: "Joins all copies and sizes of one photo"},
  {key: "evidence", name: "Evidence", job: "Collects what your website, the file and the camera know"},
  {key: "label", name: "Labelling", job: "Decides which place it is"},
  {key: "describe", name: "Description", job: "Looks at each photo"},
  {key: "seo", name: "SEO", job: "Writes alt text and captions"},
  {key: "sort", you: true, name: "Approve photos", job: "You approve or reject each photo"},
  {key: "confirm", you: true, name: "Confirm details", job: "You check place and text"},
  {key: "export", you: true, name: "Export", job: "Your report, with every size"},
  {key: "rejected", you: true, name: "Rejected", job: "List of files to delete later"},
];
const flowWires = [["add", "scan"], ["scan", "wordpress"], ["wordpress", "group"], ["group", "evidence"],
  ["group", "describe"], ["evidence", "label"], ["label", "seo"], ["describe", "seo"], ["evidence", "sort"],
  ["label", "confirm"], ["seo", "confirm"], ["sort", "confirm"], ["confirm", "export"]];
const agentIcons = {add: "folder", wordpress: "match", sort: "copies", confirm: "review", export: "arrow", rejected: "reject", ...stageIcons};
const agentNodes = flowNodes.filter(node => !node.you);
let home;
let agentData = {};
let agentsAsked = 0;
let agentsTimer;
let selectedAgent;
let replayTimer;

function agentModel(key, status) {
  return {group: status.dino && "DINOv2", label: status.model, describe: status.vision_model, seo: status.seo_model}[key];
}

/* One plain state for every agent. */
function agentState(key, status) {
  const node = flowNodes.find(item => item.key === key);
  const stage = status.stages[node.stage || key];
  if (!stage) return {state: "off", text: "Switched off"};
  const report = stage.report || {};
  if (stage.state === "failed") return {state: "failed", text: "Stopped", note: stage.error};
  if (stage.state === "running") {
    if (stage.waiting_for_input) return {state: "waiting", text: "Waiting for descriptions"};
    return {state: "running", text: "Working", done: stage.done, total: stage.total ?? undefined,
      item: stage.item, queue: stage.queue, tool: stage.tool};
  }
  if (stage.state !== "completed") return {state: "waiting", text: "Waiting"};
  if (report.unavailable) return {state: "failed", text: "Needs Ollama", note: report.unavailable};
  if (key === "label" && ["unavailable", "degraded"].includes(report.agent_status)) {
    return {state: "failed", text: "AI did not answer", note: report.agent_detail};
  }
  if (report.paused) return {state: "waiting", text: "Paused, continues soon"};
  if (key === "label" && report.agent_status === "disabled") return {state: "completed", text: "Done, without AI"};
  if (key === "wordpress" && !report.wordpress && !report.sources_csv) return {state: "off", text: "Nothing connected",
    note: "Open Connectors at the top to add what your website knows."};
  if (key === "wordpress" && report.wordpress?.matched_files === 0) return {state: "failed", text: "No photo matched",
    note: "Your website data names other files than your photo folder. Open Connectors to compare the paths, or choose another file."};
  if (key === "group" && report.dino_unavailable) return {state: "completed", text: "Done, without DINOv2", note: report.dino_unavailable};
  const model = agentModel(key, status);
  return {state: "completed", text: model ? `Done · ${model.split(":")[0]}` : "Done"};
}

function yourState(key, status) {
  const counts = {add: status.discovered, sort: status.to_sort, confirm: status.to_confirm, export: status.approved, rejected: status.rejected};
  const count = counts[key] ?? 0;
  const text = {add: amount(count, "file"), sort: count ? `${count.toLocaleString()} to approve` : "All approved",
    confirm: count ? `${count.toLocaleString()} to confirm` : "Nothing waiting", export: count ? `${count.toLocaleString()} ready` : "Nothing yet",
    rejected: count ? amount(count, "photo") : "None"}[key];
  return {state: ["sort", "confirm"].includes(key) && count ? "needs-you" : "idle", text, count};
}

function photoByPath(path, size = 320) {
  const image = element("img");
  image.src = `/api/photo?${new URLSearchParams({path, size})}`;
  image.alt = "";
  image.decoding = "async";
  return image;
}

function openStep(key) {
  if (key === "rejected") {
    sortBucket = "rejected";
    sortOffset = 0;
    showGuide("sort");
  } else showGuide(key);
}

function flowCard(node) {
  const card = element("button", "", `flow-node ${node.you ? "flow-you" : "flow-agent"}`);
  card.type = "button";
  card.dataset.node = node.key;
  const mark = element("span", "", "flow-mark");
  mark.append(icon(agentIcons[node.key]));
  const text = element("span", "", "flow-text");
  const state = element("span", "", "flow-state");
  text.append(element("strong", node.name), state);
  const queue = element("span", "", "flow-queue");
  const line = element("span", node.job, "flow-line");
  const bar = element("progress");
  bar.hidden = true;
  card.append(mark, text, queue, line, bar);
  card.addEventListener("click", () => {
    if (node.you) return openStep(node.key);
    selectedAgent = node.key;
    updateHome();
    home.panel.scrollIntoView({block: "nearest", behavior: motionAllowed() ? "smooth" : "auto"});
  });
  return {node, card, state, queue, line, bar, shown: "", next: null, timer: null};
}

/* Photos move left through the box: finished, working now, next in line. Fast agents skip some. */
const queueTiles = 5;
const queuePause = 700;

function showQueue(view, paths, now) {
  const tiles = [...new Set(paths.filter(Boolean))].slice(0, queueTiles);
  view.next = {tiles, now};
  if (view.timer) return;
  drawQueue(view);
  view.timer = setTimeout(() => {
    view.timer = null;
    if (home?.nodes.get(view.node.key) === view) drawQueue(view);
  }, queuePause);
}

function drawQueue(view) {
  const {tiles, now} = view.next;
  const shown = JSON.stringify([tiles, now]);
  if (view.shown === shown) return;
  view.shown = shown;
  const old = new Map([...view.queue.children].map(tile => [tile.dataset.path, tile]));
  const from = new Map([...old].map(([path, tile]) => [path, tile.offsetLeft]));
  view.queue.replaceChildren(...tiles.map(path => {
    const tile = old.get(path) || element("span", "", "flow-tile");
    if (!old.has(path)) {
      tile.dataset.path = path;
      tile.append(photoByPath(path, 160));
    }
    tile.classList.toggle("is-now", path === now);
    tile.classList.toggle("is-past", Boolean(now) && tiles.indexOf(path) < tiles.indexOf(now));
    return tile;
  }));
  if (!motionAllowed() || !now) return;
  for (const tile of view.queue.children) {
    const start = from.get(tile.dataset.path);
    const shift = start === undefined ? 40 : start - tile.offsetLeft;
    if (shift) tile.animate([{transform: `translateX(${shift}px)`, opacity: start === undefined ? 0 : 1},
      {transform: "none", opacity: 1}], {duration: 420, easing: "cubic-bezier(.2,.8,.2,1)"});
  }
}

function renderPipeline() {
  if (!pipelineState || pipelineState.restart !== false) return;
  selectView("pipeline");
  if (!home?.root.isConnected) mountHome();
  updateHome();
  loadAgents();
}

function mountHome() {
  clearTimeout(replayTimer);
  replayTimer = null;
  const root = element("div", "", "home");
  const next = element("section", "", "home-next");
  const summary = element("section", "", "panel home-summary");
  summary.hidden = true;
  const flow = element("div", "", "flow");
  flow.setAttribute("role", "group");
  flow.setAttribute("aria-label", "Live workflow");
  const svg = document.createElementNS(svgNamespace, "svg");
  svg.setAttribute("class", "factory-wires");
  svg.setAttribute("aria-hidden", "true");
  flow.append(svg);
  const nodes = new Map(flowNodes.map(node => [node.key, flowCard(node)]));
  for (const {card} of nodes.values()) flow.append(card);
  const panel = element("section", "", "panel agent-panel");
  panel.setAttribute("aria-live", "off");
  const controls = element("div", "", "actions home-actions");
  const scan = action("Scan now", "scan", async () => {
    scan.disabled = true;
    try {
      await request("/api/pipeline/run", {method: "POST"});
      message.textContent = "Scan requested. Every agent runs again.";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      scan.disabled = false;
    }
  });
  const replay = action("Replay last run", "activity", toggleReplay);
  controls.append(scan, replay);
  const log = element("details", "", "panel library-panel home-log");
  log.append(element("summary", "Activity log"), element("ul", "", "activity-list"));
  home = {root, next, summary, flow, svg, nodes, panel, replay, log, reset: resetControls(pipelineState), lanes: null};
  root.append(next, summary, flow, controls, panel, log, home.reset);
  workspace.replaceChildren(root);
  home.observer = new ResizeObserver(() => drawWires());
  home.observer.observe(flow);
}

function updateHome() {
  const status = pipelineState;
  if (!home?.root.isConnected) return;
  const used = new Set();
  for (const view of home.nodes.values()) {
    const {key, you, job} = view.node;
    const now = you ? yourState(key, status) : agentState(key, status);
    const results = agentData[key];
    const own = (results?.items || []).map(item => item.path);
    if (now.item) {
      view.queue.classList.remove("is-soon");
      const last = view.now === now.item ? view.last : view.now;
      Object.assign(view, {now: now.item, last});
      showQueue(view, [last, now.item, ...(now.queue || [])], now.item);
    } else {
      // Each box shows other photos where it can, so that the boxes do not look the same.
      const fresh = own.filter(path => !used.has(path));
      const tiles = [...fresh, ...own.filter(path => used.has(path))].slice(0, queueTiles);
      for (const path of tiles) used.add(path);
      // An empty box shows, faded, the photos that are on their way to it.
      view.queue.classList.toggle("is-soon", !tiles.length);
      if (!tiles.length && key !== "rejected") tiles.push(...(agentData.sort?.items || [])
        .map(item => item.path).slice(0, queueTiles));
      view.now = view.last = undefined;
      showQueue(view, tiles);
    }
    view.card.className = `flow-node ${you ? "flow-you" : "flow-agent"} is-${now.state}`;
    view.state.textContent = now.text;
    if (you) {
      view.card.classList.toggle("is-next", key === nextGuideStep() && key !== "add");
      continue;
    }
    view.card.setAttribute("aria-pressed", String(shownAgent() === key));
    if (now.state === "running" && now.total) {
      view.state.textContent = `Working · ${now.done ?? 0} of ${now.total}`;
      view.bar.max = now.total;
      view.bar.value = now.done ?? 0;
    }
    view.bar.hidden = !(now.state === "running" && now.total);
    const facts = (results?.facts || []).slice(0, 2).map(([label, value]) => `${value.toLocaleString()} ${label[0].toLowerCase()}${label.slice(1)}`);
    view.line.textContent = now.note || (now.item ? `${toolNames[now.tool] || "Now"} · ${fileTitle(now.item)}` : facts.join(" · ") || job);
  }
  updateNext(status);
  updateSummary(status);
  updateAgentPanel(status);
  updateLog(status);
  if (!replayTimer) drawWires();
}

/* The one thing that waits for the person. */
function updateNext(status) {
  const step = nextGuideStep();
  const running = agentNodes.filter(node => agentState(node.key, status).state === "running").map(node => node.name);
  const texts = {
    sort: [`${amount(status.to_sort, "photo")} ${status.to_sort === 1 ? "needs" : "need"} your approval`, "Approve photos"],
    confirm: [`${amount(status.to_confirm, "photo")} ${status.to_confirm === 1 ? "is" : "are"} ready to confirm`, "Confirm details"],
    export: [`${amount(status.approved, "photo")} ready for your report`, "Go to export"],
    add: ["Add photos to start the workflow", "Add photos"],
  };
  const ready = copiesReady(status) && status.to_sort != null;
  const title = status.error ? "The agents stopped" : ready ? texts[step][0] : "The agents are reading your photos";
  const lead = status.error || (running.length > 1 ? `${running.length} agents work side by side: ${running.join(" and ")}.`
    : running.length ? `Working now: ${running[0]}.`
    : status.phase === "watching" ? "All agents are done. New photos start the workflow by themselves." : statusText[status.phase] || "");
  const content = `${title}|${lead}`;
  if (home.next.dataset.content === content) return;
  home.next.dataset.content = content;
  const text = element("div");
  text.append(element("h1", title), element("p", lead, status.error ? "pipeline-error" : "muted"));
  home.next.replaceChildren(text);
  if (ready) home.next.append(goTo(step, texts[step][1]));
}

/* Where every file of the folder went. */
function updateSummary(status) {
  const found = agentData.summary;
  if (!found?.photos) return;
  const files = Math.max(status.discovered || 0, found.files);
  const rest = files - found.photos - found.sizes - found.exact - found.crops - found.joined;
  const rows = [["photos", "Main photos", "One for each real photo"], ["sizes", "Other sizes", "Mostly made by your website"],
    ["exact", "Exact copies", "The same file again"], ["crops", "Cropped versions", "A part of the main photo"],
    ["joined", "Joined by you", "You said they are the same photo"], ["rest", "Not sorted", "Empty, damaged or new files"]]
    .map(([key, name, note]) => ({key, name, note, count: key === "rest" ? rest : found[key]})).filter(row => row.count > 0);
  const content = JSON.stringify([files, rows]);
  if (home.summary.dataset.content === content) return;
  home.summary.dataset.content = content;
  home.summary.hidden = false;
  const title = element("div", "", "home-summary-title");
  title.append(element("h2", `${amount(files, "file")} ${files === 1 ? "is" : "are"} really ${amount(found.photos, "photo")}`),
    element("p", "No file is deleted. Every file belongs to one of these:", "muted"));
  const list = element("dl", "", "home-summary-list");
  for (const row of rows) {
    const entry = element("div", "", `is-${row.key}`);
    entry.append(element("dt", row.name), element("dd", row.count.toLocaleString()), element("dd", row.note, "muted"));
    list.append(entry);
  }
  home.summary.replaceChildren(title, list);
}

function shownAgent() {
  if (selectedAgent) return selectedAgent;
  const working = agentNodes.filter(node => agentState(node.key, pipelineState).state === "running");
  return working.at(-1)?.key || (pipelineState.stages.seo ? "seo" : "label");
}

function updateAgentPanel(status) {
  const key = shownAgent();
  const node = flowNodes.find(item => item.key === key);
  const now = agentState(key, status);
  const results = agentData[key];
  const content = JSON.stringify([key, now.text, now.note, results]);
  if (home.panel.dataset.content === content) return;
  home.panel.dataset.content = content;
  const heading = element("div", "", "panel-heading");
  const title = element("div");
  const model = agentModel(key, status);
  title.append(element("h2", node.name), element("p", `${node.job}${model ? ` · ${model}` : ""}`, "muted"));
  const help = element("a", "How it works", "agent-help");
  help.href = `/workflow#agent-${key}`;
  heading.append(title, help, element("span", now.text, `panel-count agent-state is-${now.state}`));
  const parts = [heading];
  if (now.note) parts.push(element("p", now.note, now.state === "off" ? "muted" : "pipeline-error"));
  if (now.text === "Needs Ollama" || now.text === "AI did not answer") parts.push(tryAi());
  if (key === "wordpress") parts.push(button("Open Connectors", showConnectors, now.state !== "completed"));
  else if (now.state === "off") parts.push(element("p", "The local AI is switched off in pixeltrace.yaml."));
  if (results) {
    const facts = element("dl", "", "activity-metrics");
    for (const [label, value] of results.facts) {
      const metric = element("div");
      metric.append(element("dt", label), element("dd", value.toLocaleString()));
      facts.append(metric);
    }
    parts.push(facts);
    if (key === "evidence") {
      home.panel.replaceChildren(...parts, evidencePanel());
      return;
    }
    if (key === "scan") parts.push(element("p", "GPS appears only when the camera or phone saved it in the file. Most cameras, and photos sent by WhatsApp, have none.", "muted"));
    const grid = element("div", "", "agent-results");
    for (const entry of results.items) {
      const card = button("", () => openGroup(entry.group_id));
      card.className = "agent-result";
      const text = element("span");
      text.append(element("strong", entry.title), element("small", entry.text));
      const image = photoByPath(entry.path);
      image.loading = "lazy";
      card.append(image, text);
      grid.append(card);
    }
    parts.push(results.items.length ? grid : element("p", "Nothing found yet.", "muted"));
  } else parts.push(element("p", "Results appear here as soon as the agent has some.", "muted"));
  home.panel.replaceChildren(...parts);
}

/* What the website knew about each photo, and what it was used for. */
function evidencePanel() {
  const root = element("div", "", "evidence");
  let site = 1;
  let asked = 0;
  async function load(offset) {
    const turn = ++asked;
    try {
      const page = await request(`/api/evidence?${new URLSearchParams({site, offset})}`);
      if (turn !== asked || !root.isConnected) return;
      if (!offset) root.replaceChildren(evidenceSummary(page), evidenceFilter(page, site, choice => { site = choice; load(0); }),
        element("div", "", "evidence-list"));
      root.querySelector(".evidence-more")?.remove();
      root.querySelector(".evidence-list").append(...page.items.map(evidenceCard));
      const next = page.offset + page.items.length;
      if (next < page.total) {
        const more = button(`Show more (${(page.total - next).toLocaleString()} left)`, () => { more.disabled = true; load(next); });
        more.classList.add("evidence-more");
        root.append(more);
      }
    } catch (error) {
      if (turn === asked) root.replaceChildren(element("p", error.message, "pipeline-error"));
    }
  }
  root.append(element("p", "Loading…", "muted"));
  load(0);
  return root;
}

function evidenceSummary(page) {
  const box = element("section", "", "evidence-summary");
  box.append(element("h3", page.photos ? `Your website knows ${page.photos.toLocaleString()} of your ${amount(page.all, "photo")}`
    : "No photo was found in your website data"));
  if (!page.photos) return box;
  const used = [[page.used.text, "got a name or text"], [page.used.place, "got a place clue"],
    [page.used.camera, "got camera data that the file had lost"]].filter(([count]) => count);
  box.append(element("p", used.length ? `From your website data, ${used.map(([count, text]) => `${count.toLocaleString()} ${text}`).join(", ")}.`
    : "Nothing from your website data could be used yet.", "muted"));
  const bars = element("dl", "", "evidence-bars");
  for (const [label, count] of page.fields) {
    const row = element("div");
    const bar = element("progress");
    bar.max = page.photos;
    bar.value = count;
    bar.setAttribute("aria-label", label);
    const value = element("dd");
    value.append(bar, element("span", `${count.toLocaleString()} of ${page.photos.toLocaleString()}`));
    row.append(element("dt", label), value);
    bars.append(row);
  }
  box.append(bars);
  return box;
}

function evidenceFilter(page, site, choose) {
  const chips = element("div", "", "guide-buckets");
  for (const [value, text] of [[1, `From your website ${page.photos.toLocaleString()}`], [0, `All photos ${page.all.toLocaleString()}`]]) {
    const chip = button(text, () => choose(value));
    chip.setAttribute("aria-pressed", String(value === site));
    chips.append(chip);
  }
  return chips;
}

function evidenceCard(photo) {
  const card = element("article", "", "evidence-card");
  const open = button("", () => openGroup(photo.group_id));
  open.className = "evidence-photo";
  open.setAttribute("aria-label", `Open ${photo.title}`);
  const image = photoByPath(photo.path, 320);
  image.loading = "lazy";
  open.append(image);
  const body = element("div");
  body.append(element("h3", photo.title));
  const columns = element("div", "", "evidence-columns");
  for (const [title, rows, empty] of [["From your website", photo.site, "Your website has no record of this photo."],
    ["From the file and camera", photo.other, "Nothing useful in the file."]]) {
    const column = element("section");
    column.append(element("h4", title));
    const list = element("dl");
    for (const row of rows) {
      const value = element("dd", row.value || "Empty", row.value ? "" : "muted");
      if (row.use) value.append(element("small", row.use, row.used ? "is-used" : ""));
      list.append(element("dt", row.label), value);
    }
    column.append(rows.length ? list : element("p", empty, "muted"));
    columns.append(column);
  }
  if (photo.disagree.length) body.append(element("p", `The clues disagree: ${photo.disagree.join(" or ")}. You choose in Confirm details.`, "guide-check-first"));
  body.append(columns);
  card.append(open, body);
  return card;
}

function tryAi() {
  return button("Try the AI again", async event => {
    event.currentTarget.disabled = true;
    try {
      await request("/api/pipeline/ai", {method: "POST"});
    } catch (error) {
      message.textContent = error.message;
    }
  });
}

function updateLog(status) {
  const rows = status.events.slice(0, 14).map(event => {
    const row = element("li", "", event.kind);
    const mark = element("span", "", "event-icon");
    mark.append(icon(stageIcons[event.stage] || "activity"));
    const info = element("div");
    info.append(element("strong", activityText(event)));
    if (event.item) info.append(element("small", event.item));
    const time = element("time", new Date(event.at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"}));
    row.append(mark, info, time);
    return row;
  });
  home.log.querySelector("ul").replaceChildren(...rows);
}

/* Results are read at most every few seconds while the agents work. */
function loadAgents() {
  clearTimeout(agentsTimer);
  agentsTimer = setTimeout(async () => {
    agentsAsked = Date.now();
    try {
      agentData = await request("/api/agents");
      if (viewed === "pipeline" && !detail) updateHome();
    } catch {
      // The first scan has no results yet. The next status update asks again.
    }
  }, Math.max(0, agentsAsked + 3000 - Date.now()));
}

function toggleReplay() {
  if (replayTimer) return endReplay();
  const events = [...pipelineState.events];
  const start = events.findIndex(event => event.stage === "scan" && event.kind === "started");
  let recorded = (start < 0 ? events : events.slice(0, start + 1)).reverse().filter(event => ["started", "completed"].includes(event.kind));
  if (start < 0 || recorded.length < 4) {
    // A long AI run pushes the start out of the log, so the usual order is shown instead.
    recorded = ["scan", "group", "evidence", "describe", "label", "seo"].filter(stage => pipelineState.stages[stage])
      .flatMap(stage => [{stage, kind: "started"}, {stage, kind: "completed"}]);
  }
  home.replay.lastChild.textContent = "Stop replay";
  const states = {};
  const show = index => {
    if (!home.root.isConnected || index === recorded.length) return endReplay();
    const {stage, kind} = recorded[index];
    states[stage] = kind;
    if (stage === "scan") states.wordpress = kind;
    for (const {node, card} of home.nodes.values()) card.classList.toggle("replay-running", states[node.key] === "started");
    drawWires(states);
    replayTimer = setTimeout(() => show(index + 1), 650);
  };
  show(0);
}

function endReplay() {
  clearTimeout(replayTimer);
  replayTimer = null;
  home.replay.lastChild.textContent = "Replay last run";
  for (const {card} of home.nodes.values()) card.classList.remove("replay-running");
  drawWires();
}

function drawWires(replay) {
  const box = home.flow.getBoundingClientRect();
  if (!box.width || getComputedStyle(home.svg).display === "none") return;
  const at = new Map([...home.nodes].map(([key, {card}]) => {
    const rect = card.getBoundingClientRect();
    return [key, {left: rect.left - box.left, right: rect.right - box.left, top: rect.top - box.top,
      bottom: rect.bottom - box.top, x: (rect.left + rect.right) / 2 - box.left, y: (rect.top + rect.bottom) / 2 - box.top}];
  }));
  const draw = (tag, attributes) => {
    const node = document.createElementNS(svgNamespace, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  };
  const marker = draw("marker", {id: "factory-arrow", markerWidth: 7, markerHeight: 7, refX: 6, refY: 3.5, orient: "auto"});
  marker.append(draw("path", {d: "M0 0 L7 3.5 L0 7 Z"}));
  const defs = draw("defs", {});
  defs.append(marker);
  const paths = [defs];
  let drawn = "";
  for (const [source, target] of flowWires) {
    const d = factoryPath(wireRoute(source, target, at.get(source), at.get(target)));
    paths.push(draw("path", {d, class: "factory-wire", "marker-end": "url(#factory-arrow)"}));
    paths.push(draw("path", {d, class: "factory-flow"}));
    const node = home.nodes.get(target).node;
    const live = replay ? replay[target] === "started"
      : node.you ? yourState(target, pipelineState).state === "needs-you" : agentState(target, pipelineState).state === "running";
    if (live) paths.push(draw("path", {d, class: "factory-signal"}));
    drawn += `${d}${live}`;
  }
  // The same wires stay in place, so their motion never jumps.
  if (home.drawn === drawn) return;
  home.drawn = drawn;
  home.svg.replaceChildren(...paths);
  // Keep the motion phase steady when fresh counts replace the wires.
  for (const animation of home.svg.getAnimations({subtree: true})) animation.currentTime = performance.now() % animation.effect.getTiming().duration;
}

function wireRoute(source, target, a, b) {
  if (source === "group") {
    const turn = (a.bottom + b.top) / 2;
    return [[a.x, a.bottom], [a.x, turn], [b.x, turn], [b.x, b.top]];
  }
  if (source === "label" && target === "seo") {
    return [[a.x + 34, a.bottom], [a.x + 34, a.bottom + 24], [b.x - 34, a.bottom + 24], [b.x - 34, b.bottom]];
  }
  if (source === "seo" && target === "confirm") {
    return [[a.x + 34, a.bottom], [a.x + 34, a.bottom + 48], [b.x + 34, a.bottom + 48], [b.x + 34, b.top]];
  }
  if (Math.abs(a.top - b.top) < 4) return [[a.right, a.y], [b.left, b.y]];
  return [[a.x, a.bottom], [a.x, b.top]];
}

/* The agents stay in sight above every other page. */
function updateAgentStrip(status) {
  const strip = document.querySelector("#agent-strip");
  strip.hidden = viewed === "pipeline" || status.restart !== false;
  if (strip.hidden) return;
  strip.replaceChildren(...agentNodes.map(node => {
    const now = agentState(node.key, status);
    const chip = button(node.name, () => { selectedAgent = node.key; renderPipeline(); });
    chip.className = `is-${now.state}`;
    chip.title = now.text;
    if (now.state === "running" && now.total) chip.append(element("span", `${now.done ?? 0}/${now.total}`));
    return chip;
  }));
}

function factoryPath(points) {
  let path = `M${points[0].join(" ")}`;
  for (let index = 1; index < points.length - 1; index++) {
    const turn = points[index];
    const inward = point => {
      const distance = Math.hypot(point[0] - turn[0], point[1] - turn[1]);
      return turn.map((value, axis) => value + (distance ? (point[axis] - value) * Math.min(8 / distance, .5) : 0));
    };
    path += ` L${inward(points[index - 1]).join(" ")} Q${turn.join(" ")} ${inward(points[index + 1]).join(" ")}`;
  }
  return `${path} L${points.at(-1).join(" ")}`;
}
