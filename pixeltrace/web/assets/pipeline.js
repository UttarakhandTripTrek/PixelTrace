const stageIcons = {scan: "scan", group: "copies", evidence: "evidence", label: "place",
  describe: "vision", seo: "spark", review: "review"};
const statusText = {starting: "Starting", waiting: "Waiting for files to settle", processing: "Agents working",
  watching: "Watching for photos", resetting: "Backing up and resetting", retrying: "Retrying", error: "Needs attention"};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function action(text, glyph, handler, primary = false) {
  const control = button(text, handler, primary);
  control.prepend(icon(glyph));
  return control;
}

function updateRuntime(status) {
  const runtime = document.querySelector("#runtime-state");
  runtime.hidden = false;
  runtime.className = "runtime-state " + status.phase;
  runtime.textContent = statusText[status.phase] || status.phase;
  const panel = document.querySelector("#runtime-model");
  const models = new Map();
  for (const [name, role] of [[status.vision_model, "Vision"], [status.model, "Place labels"],
    [status.seo_model, "SEO"], [status.dino && "DINOv2", "Visual matching"]]) {
    if (name) models.set(name, [...(models.get(name) || []), role]);
  }
  panel.hidden = models.size === 0;
  const list = document.querySelector("#runtime-model-list");
  const entries = JSON.stringify([...models]);
  if (list.dataset.entries !== entries) {
    list.dataset.entries = entries;
    list.replaceChildren();
    for (const [name, roles] of models) {
      list.append(element("dt", roles.join(" · ")), element("dd", name));
    }
  }
  const queue = document.querySelector("#queue-count");
  queue.hidden = !status.to_confirm;
  queue.textContent = status.to_confirm ?? "";
}

function activityText(event) {
  const name = stageNames[event.stage];
  if (event.kind === "reset") return "Catalog backed up and cleared";
  if (event.kind === "ready") return "Review queue updated";
  if (event.kind === "queued") return "Queued " + event.added + " new · " + event.changed + " changed · " + event.removed + " removed";
  if (event.kind === "discovered") return "New photo detected";
  if (event.kind === "error" || event.kind === "failed") return event.error;
  if (event.kind === "started") return name + " started";
  if (event.kind === "restored") return name + " restored from checkpoint";
  if (event.kind === "completed") return name + " complete";
  return toolNames[event.tool] || "Processing photo";
}

function applyPipelineStatus(next) {
  const initial = !pipelineState;
  const changed = JSON.stringify(next) !== JSON.stringify(pipelineState);
  const runFinished = pipelineState && next.runs !== pipelineState.runs;
  const draftFinished = pipelineState?.stages?.seo?.state !== "completed" && next.stages.seo?.state === "completed";
  const groupFinished = pipelineState && next.stages.group.state === "completed" &&
    (pipelineState.stages.group.state !== "completed" || next.stages.group.completed_at !== pipelineState.stages.group.completed_at);
  const catalogChanged = pipelineState && (runFinished ||
    next.review_revision !== pipelineState.review_revision);
  pipelineState = next;
  updateRuntime(next);
  pipelineTab.parentElement.hidden = false;
  matchTab.hidden = connectorsTab.hidden = false;
  addTab.parentElement.hidden = sortTab.parentElement.hidden = false;
  updateGuide(next, {initial, runFinished, groupFinished});
  if (viewed === "pipeline" && !detail && changed) renderPipeline();
  updateAgentStrip(next);
  if (initial && askedPage) openPage(askedPage);
  if (catalogChanged && !detail && !saving) {
    if (["pending", "reviewed", "rejected", "search"].includes(viewed)) refresh();
    if (viewed === "approved") showLibrary(viewed, libraryOffset, true);
  }
  if ((groupFinished || runFinished) && viewed === "duplicates" && !detail) showLibrary(viewed, libraryOffset, true);
  if (draftFinished && detail && !saving) refreshInspectorDraft();
}
