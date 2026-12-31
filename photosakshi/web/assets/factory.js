const factorySvgNamespace = "http://www.w3.org/2000/svg";
let factoryObserver;

function factorySvg(tag, attributes) {
  const node = document.createElementNS(factorySvgNamespace, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

function factoryStage(key, status) {
  const card = stageCard(key, status);
  card.dataset.node = key;
  return card;
}

function workflowPanel(status) {
  const panel = element("section", "", "panel pipeline-stages");
  const heading = element("div", "", "panel-heading");
  const active = Object.values(status.stages).filter(stage => stage.state === "running" && !stage.waiting_for_input).length;
  heading.append(element("h2", "Agent workflow"), element("span", active ? `${active} active` : "No agents running", "panel-count"));
  const guide = element("p", status.stages.seo
    ? "Choose a main photo in each copy group. Released photos go to archive and visual analysis before SEO and human review."
    : "Suggest places is the last automated step. Human review records the outcome.", "muted");
  panel.append(heading, guide);

  const flow = element("div", "", "factory-flow");
  flow.setAttribute("role", "group");
  flow.setAttribute("aria-label", "Live flow from Scan through archive and visual analysis to SEO and human review");
  if (!status.stages.describe) flow.classList.add("archive-only");
  const archive = element("h3", "Archive analysis", "factory-lane-label archive-label");
  const vision = element("h3", "Visual analysis", "factory-lane-label visual-label");
  const svg = factorySvg("svg", {class: "factory-wires", "aria-hidden": "true"});
  flow.append(svg, factoryStage("scan", status), factoryStage("group", status), archive);
  if (status.stages.describe) flow.append(vision);
  for (const key of ["evidence", "label", "describe", "seo", "review"]) {
    if (key === "review" || status.stages[key]) flow.append(factoryStage(key, status));
  }
  panel.append(flow, reviewOutcomes(status));
  const replay = lastRunReplay(status, flow, svg);
  if (replay) panel.append(replay);
  factoryObserver?.disconnect();
  factoryObserver = new ResizeObserver(() => drawFactoryWires(flow, svg, status));
  factoryObserver.observe(flow);
  return panel;
}

function lastRunReplay(status, flow, svg) {
  if (status.phase !== "watching") return null;
  const start = status.events.findIndex(event => event.stage === "scan" && event.kind === "started");
  if (start === -1) return null;
  const events = status.events.slice(0, start + 1).reverse().filter(event => status.stages[event.stage] &&
    ["started", "completed"].includes(event.kind));
  const panel = element("div", "", "run-replay");
  const caption = element("span", "Recorded stage order and timings", "muted");
  caption.setAttribute("role", "status");
  let timer;
  const show = (frame, index) => {
    if (!panel.isConnected) return;
    if (index === events.length) {
      flow.querySelectorAll(".replay-running").forEach(node => node.classList.remove("replay-running"));
      drawFactoryWires(flow, svg, status);
      replay.lastChild.textContent = "Replay last run";
      timer = null;
      caption.textContent = "Replay complete. Live view restored.";
      return;
    }
    const event = events[index];
    frame.stages[event.stage].state = event.kind === "started" ? "running" : "completed";
    for (const node of flow.querySelectorAll("[data-node]")) {
      node.classList.toggle("replay-running", frame.stages[node.dataset.node]?.state === "running");
    }
    const elapsed = (Date.parse(event.at) - Date.parse(events[0].at)) / 1000;
    caption.textContent = `${stageNames[event.stage]} ${event.kind} at +${elapsed}s in the recorded run`;
    drawFactoryWires(flow, svg, frame);
    timer = setTimeout(() => show(frame, index + 1), 650);
  };
  const replay = action("Replay last run", "activity", () => {
    if (timer) {
      clearTimeout(timer);
      show(null, events.length);
      return;
    }
    replay.lastChild.textContent = "Stop replay";
    const stages = Object.fromEntries(Object.keys(status.stages).map(key => [key, {state: "waiting"}]));
    show({...status, stages}, 0);
  });
  replay.id = "replay-last-run";
  panel.append(replay, caption);
  return panel;
}

function reviewOutcomes(status) {
  const outcomes = element("section", "", "factory-outcomes");
  outcomes.setAttribute("aria-label", "Human review outcomes");
  for (const [label, iconName, count, open] of [
    ["Held for grouping", "copies", status.held_groups, () => showLibrary("duplicates")],
    ["Review queue", "review", status.waiting_review, openReview],
    ["Approved", "check", status.approved, () => showLibrary("approved")],
    ["Rejected", "reject", status.rejected == null ? null : status.rejected + (status.grouping_rejected || 0), openRejected],
  ]) {
    const link = action(label, iconName, open);
    link.id = `pipeline-outcome-${iconName}`;
    link.append(rollingCount(`outcome-${iconName}`, count, "strong"));
    outcomes.append(link);
  }
  if (status.skipped) outcomes.append(element("span", `${status.skipped} skipped`, "muted"));
  return outcomes;
}

function drawFactoryWires(flow, svg, status) {
  const box = flow.getBoundingClientRect();
  if (!box.width) return;
  const positions = new Map([...flow.querySelectorAll("[data-node]")].map(card => {
    const rect = card.getBoundingClientRect();
    return [card.dataset.node, {left: rect.left - box.left, top: rect.top - box.top,
      right: rect.right - box.left, bottom: rect.bottom - box.top,
      x: (rect.left + rect.right) / 2 - box.left}];
  }));
  const marker = factorySvg("marker", {id: "factory-arrow", markerWidth: 7, markerHeight: 7,
    refX: 6, refY: 3.5, orient: "auto"});
  marker.append(factorySvg("path", {d: "M0 0 L7 3.5 L0 7 Z"}));
  const defs = factorySvg("defs", {});
  defs.append(marker);
  const paths = [defs];
  for (const [target, sources] of Object.entries(status.dependencies || {})) {
    for (const source of sources) {
      if (!positions.has(source) || !positions.has(target)) continue;
      const points = factoryRoute(source, target, positions.get(source), positions.get(target));
      const d = factoryPath(points);
      paths.push(factorySvg("path", {d, class: "factory-wire", "marker-end": "url(#factory-arrow)"}));
      const phase = status.stages[target];
      if (phase?.state === "running" && !phase.waiting_for_input && status.stages[source]?.state === "completed") {
        paths.push(factorySvg("path", {d, class: "factory-signal"}));
      }
    }
  }
  svg.replaceChildren(...paths);
  // Keep the motion phase steady when fresh stage counts replace the flow.
  for (const animation of svg.getAnimations({subtree: true})) animation.currentTime = performance.now() % 1600;
}

function factoryRoute(source, target, a, b) {
  if (source === "group" && (target === "evidence" || target === "describe")) {
    const start = a.x + (target === "describe" ? 14 : -14);
    const turn = a.bottom + (b.top - a.bottom) * (target === "describe" ? .44 : .2);
    return [[start, a.bottom], [start, turn], [b.x, turn], [b.x, b.top]];
  }
  if (source === "label" && target === "seo") {
    const turn = (a.right + b.left) / 2;
    return [[a.right, a.top + 26], [turn, a.top + 26], [turn, b.top + 28], [b.left, b.top + 28]];
  }
  if (Math.abs(a.top - b.top) < 1) return [[a.right, a.top + 26], [b.left, b.top + 26]];
  return [[a.x, a.bottom], [b.x, b.top]];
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
