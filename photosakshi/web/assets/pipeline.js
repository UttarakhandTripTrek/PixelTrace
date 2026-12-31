const stageIcons = {scan: "scan", group: "copies", evidence: "evidence", label: "place",
  describe: "vision", seo: "spark", review: "review"};
const statusText = {starting: "Starting", waiting: "Waiting for files to settle", processing: "Agents working",
  watching: "Watching for photos", resetting: "Backing up and resetting", retrying: "Retrying", error: "Needs attention"};
const stageStatus = {running: "Running", waiting: "Waiting", completed: "Complete", ready: "Ready", failed: "Failed"};
const reportFields = {
  scan: [["files_selected", "Files selected"], ["scanned", "Files read"], ["reused", "Files reused"],
    ["unsupported_files", "Unsupported"]],
  group: [["files", "Files compared"], ["groups", "Photo groups"], ["held_groups", "Held for review"], ["unsure_pairs", "Possible copies"]],
  evidence: [["clues", "Clues collected"], ["usages", "Source usages"], ["reused_groups", "Groups reused"]],
  label: [["suggested", "Suggestions"], ["unknown", "Unknown"]],
  describe: [["generated", "New descriptions"], ["reused", "Descriptions reused"], ["conditions_generated", "New visual estimates"]],
  seo: [["generated", "New drafts"], ["reused", "Drafts reused"]],
};
let visibleEvents = new Set();
let previousActivityFilter;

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
  queue.hidden = !status.waiting_review;
  queue.textContent = status.waiting_review ?? "";
}

function pipelineHero(status) {
  const header = element("section", "", "pipeline-hero");
  const photo = element("img", "", "hero-photo");
  photo.src = "/har-ki-dun.webp";
  photo.alt = "";
  photo.width = 1024;
  photo.height = 576;
  const content = element("div", "", "hero-content");
  const pending = status.waiting_review;
  const running = Object.values(status.stages).filter(stage => stage.state === "running" && !stage.waiting_for_input).length;
  const summary = running ? running + (running === 1 ? " agent running" : " agents running")
    : pending == null ? statusText[status.phase] : pending + (pending === 1 ? " photo ready for review" : " photos ready for review");
  content.append(element("h1", "Photo pipeline"), element("p", summary, "hero-summary"));
  const source = element("div", "", "pipeline-path");
  source.title = status.media;
  source.append(icon("folder"), element("span", status.media.split(/[\\/]/).filter(Boolean).at(-1) || status.media));
  content.append(source);
  const controls = element("div", "", "actions");
  const runNow = action(running ? "Queue scan" : "Scan now", "scan", async () => {
    runNow.disabled = true;
    try {
      await request("/api/pipeline/run", {method: "POST"});
      message.textContent = "Scan requested.";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      runNow.disabled = false;
    }
  });
  runNow.id = "scan-now";
  runNow.disabled = status.phase === "resetting";
  const review = action("Open review queue", "arrow", openReview, true);
  review.id = "hero-review";
  controls.append(review, runNow);
  content.append(controls);
  header.append(photo, content, element("span", "Har Ki Dun · Uttarakhand", "photo-credit"));
  return header;
}

function pipelineStats(status) {
  const grouping = status.stages.group.report;
  const duplicates = grouping ? Math.max(0, grouping.files - grouping.groups) : undefined;
  const stats = element("section", "", "pipeline-stats");
  stats.setAttribute("aria-label", "Photo funnel");
  for (const [label, number, glyph] of [
    ["Photos detected", status.discovered, "scan"], ["Grouped copies", duplicates, "copies"],
    ["Photo groups", grouping?.groups, "folder"], ["Possible copies", status.possible_copies ?? grouping?.unsure_pairs, "match"],
    ["With suggestions", status.stages.label.report?.suggested, "spark"], ["Approved", status.approved, "check"],
  ]) {
    const metric = element("div", "", "metric");
    const heading = element("div", "", "metric-heading");
    heading.append(icon(glyph), element("span", label));
    metric.append(heading, rollingCount(`funnel-${glyph}`, number, "strong"));
    stats.append(metric);
  }
  return stats;
}

function stageMeasure(key, status) {
  const report = status.stages[key]?.report || {};
  const groups = status.ready_groups ?? status.stages.group.report?.ready_groups;
  const measures = {
    scan: [report.exif?.decoded_images, report.files_selected, "readable"],
    group: [report.files - (status.unresolved_files ?? report.unresolved_files), report.files, "grouping resolved"],
    evidence: [report.groups_with_clues, report.groups, "with evidence"],
    label: [report.suggested, groups, "with suggestions"],
    describe: [report.files - report.errors?.length, report.files, "with visual estimates"],
    seo: [report.generated + report.reused, report.files, "drafted"],
    review: [status.reviewed_ready, status.waiting_review == null ? undefined : groups, "reviewed"],
  };
  const [done, total, label] = measures[key];
  return Number.isFinite(done) && Number.isFinite(total) && total > 0
    ? Math.round(100 * done / total) + "% " + label : null;
}

function stageCard(key, status) {
  const title = stageNames[key];
  const stage = status.stages[key] || {state: status.stages.label.state === "completed" ? "ready" : "waiting"};
  const stagePhase = stage.waiting_for_input && stage.state === "running" ? "waiting" : stage.state;
  const row = element("div", "", "stage-card " + stagePhase);
  const control = action(title, stageIcons[key], () => {
    selectedStage = selectedStage === key ? undefined : key;
    renderPipeline();
  });
  const avatar = element("span", "", "agent-avatar");
  avatar.append(control.firstChild);
  control.prepend(avatar);
  control.dataset.stage = key;
  control.setAttribute("aria-pressed", String(selectedStage === key));
  row.append(control, element("span", stageStatus[stagePhase] || stagePhase, "stage-state"));
  let counts = stage.counts;
  if (key === "review" && status.waiting_review != null) {
    counts = {done: status.reviewed_ready, running: 0, waiting: status.waiting_review};
  }
  const measurement = stageMeasure(key, status);
  if (counts || measurement) {
    const details = element("div", "", "stage-stats");
    if (counts) {
      const readout = element("span", "", "stage-counts");
      ["done", "running", "waiting"].forEach((name, index) => {
        if (index) readout.append(" · ");
        readout.append(rollingCount(`${key}-${name}`, counts[name]), ` ${name}`);
      });
      details.append(readout);
    }
    if (measurement) details.append(element("span", measurement, "stage-measure"));
    row.append(details);
  }
  if (stage.waiting_for_input && stage.state === "running") {
    row.append(element("p", "Waiting for the next ready description", "stage-item"));
  }
  const model = {group: status.dino && "DINOv2", label: status.model, describe: status.vision_model,
    seo: status.seo_model}[key];
  if (model) row.append(element("p", model, "stage-item"));
  if (key === "group" && status.held_groups) row.append(element("p",
    `${status.held_groups} ${status.held_groups === 1 ? "group waiting" : "groups waiting"} for a main photo`, "stage-item group-hold"));
  if (stagePhase === "running" && stage.total) {
    const progress = element("progress");
    progress.max = stage.total;
    progress.value = counts?.done ?? stage.done;
    progress.setAttribute("aria-label", title + " progress");
    row.append(progress);
  }
  if (stage.state === "running" && stage.item) row.append(element("p", stage.item, "stage-item"));
  if (stage.error) row.append(element("p", stage.error, "pipeline-error"));
  return row;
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

function activityPanel(status, scrollTop) {
  const panel = element("section", "", "panel pipeline-activity");
  const heading = element("div", "", "panel-heading");
  heading.append(element("h2", selectedStage ? stageNames[selectedStage] + " activity" : "Live activity"));
  if (selectedStage) heading.append(button("All activity", () => {
    selectedStage = undefined;
    renderPipeline();
    workspace.querySelector(".pipeline-activity h2")?.focus();
  }));
  else heading.append(element("span", "Live", "live-label"));
  heading.querySelector("h2").tabIndex = -1;
  panel.append(heading);
  if (selectedStage) {
    const dependencies = status.dependencies?.[selectedStage] || [];
    if (selectedStage === "seo") panel.append(element("p",
      "Drafts each photo when its description and place-label results are available.", "muted"));
    if (dependencies.length) panel.append(element("p", "Uses results from " +
      dependencies.map(stage => stageNames[stage]).join(" and "), "muted"));
    const measurement = stageMeasure(selectedStage, status);
    if (measurement) panel.append(element("p", measurement + " · Coverage for the current run", "muted"));
    const report = status.stages[selectedStage]?.report;
    if (report) {
      const metrics = element("dl", "", "activity-metrics");
      for (const [key, label] of reportFields[selectedStage] || []) {
        if (report[key] != null) {
          const metric = element("div");
          metric.append(element("dt", label), element("dd", String(report[key])));
          metrics.append(metric);
        }
      }
      panel.append(metrics);
      for (const issue of report.errors?.slice(0, 5) || []) {
        panel.append(element("p", issue.path + " · " + issue.error, "pipeline-error"));
      }
      if (selectedStage === "group") {
        const copies = Object.entries(report.relations || {}).filter(([name]) => name !== "original");
        if (copies.length) panel.append(element("p",
          copies.map(([name, count]) => name.replaceAll("_", " ") + " · " + count).join(", "), "muted"));
      }
      if (report.agent_status === "unavailable" || report.agent_status === "degraded") {
        panel.append(element("p", report.agent_detail || "Agent unavailable. Rules completed.", "pipeline-error"));
      }
    }
    if (selectedStage === "group") panel.append(action("Open grouping", "copies", () => showLibrary("duplicates")));
    if (["evidence", "review"].includes(selectedStage)) panel.append(action("Open review queue", "review", openReview));
  }

  const events = selectedStage && selectedStage !== "review"
    ? status.stage_events?.[selectedStage] || []
    : status.events.filter(event => !selectedStage || event.stage === selectedStage);
  const list = element("ul", "", "activity-list");
  const nextKeys = new Set();
  for (const event of events) {
    const key = [event.at, event.stage, event.kind, event.item, event.done, event.tool].join("|");
    nextKeys.add(key);
    const fresh = previousActivityFilter === selectedStage && visibleEvents.size && !visibleEvents.has(key);
    const row = element("li", "", (fresh ? "activity-new " : "") + event.kind);
    const mark = element("span", "", "event-icon");
    mark.append(icon(stageIcons[event.stage] || "activity"));
    const info = element("div");
    const title = element("strong", activityText(event));
    info.append(title);
    if (event.item) info.append(element("small", event.item));
    else if (event.kind === "completed" && event.report) {
      const summary = (reportFields[event.stage] || []).filter(([field]) => event.report[field] != null).slice(0, 2)
        .map(([field, label]) => event.report[field] + " " + label.toLowerCase());
      if (summary.length) info.append(element("small", summary.join(" · ")));
    }
    const time = element("time", new Date(event.at).toLocaleTimeString([], {
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    }));
    time.dateTime = event.at;
    row.append(mark, info, time);
    list.append(row);
  }
  if (!events.length) panel.append(element("p", "No activity recorded yet.", "muted"));
  else panel.append(list);
  if (previousActivityFilter === selectedStage && scrollTop) {
    requestAnimationFrame(() => { list.scrollTop = scrollTop; });
  }
  visibleEvents = nextKeys;
  previousActivityFilter = selectedStage;
  return panel;
}

function renderPipeline() {
  if (!pipelineState) return;
  const status = pipelineState;
  const previousReset = workspace.querySelector(".reset-catalog");
  const previousList = workspace.querySelector(".activity-list");
  const focus = workspace.contains(document.activeElement) ? document.activeElement : null;
  selectView("pipeline");
  const layout = element("div", "", "pipeline-layout");
  layout.append(workflowPanel(status), activityPanel(status, previousList?.scrollTop));
  const hero = pipelineHero(status);
  if (!workspace.querySelector(".pipeline-hero")) hero.classList.add("hero-enter");
  workspace.replaceChildren(hero, pipelineStats(status));
  if (status.recent_arrivals?.length) {
    const arrivals = element("aside", "", "recent-arrivals");
    arrivals.append(icon("scan"), element("strong", "Newly detected"), element("span", status.recent_arrivals[0]));
    if (status.phase === "watching") arrivals.append(button("Open photo", () => openArrival(status.recent_arrivals[0])));
    workspace.append(arrivals);
  }
  if (status.error) workspace.append(element("p", status.error, "pipeline-error"));
  workspace.append(layout);

  const footer = element("footer", "", "pipeline-footer");
  if (status.completed_at) {
    const time = new Date(status.completed_at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
    footer.append(element("span", "Last completed at " + time, "muted"));
    const exportLink = element("a", "Download approved CSV");
    exportLink.href = "/api/export?format=csv";
    footer.append(exportLink);
  }
  const reset = resetControls(status);
  if (previousReset) {
    reset.open = previousReset.open;
    if (!status.reset_pending && status.phase !== "resetting" && !previousReset.querySelector("button").disabled) {
      reset.querySelector("input").value = previousReset.querySelector("input").value;
    }
  }
  workspace.append(footer, reset);
  if (focus?.dataset.stage) workspace.querySelector('[data-stage="' + focus.dataset.stage + '"]')?.focus({preventScroll: true});
  else if (focus?.id) document.getElementById(focus.id)?.focus({preventScroll: true});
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
  pipelineTab.hidden = false;
  matchTab.hidden = false;
  addTab.hidden = false;
  if (initial && !detail && viewed === "pending") selectView("pipeline");
  if (viewed === "pipeline" && (changed || workspace.dataset.statusDirty === "true")) {
    const editing = workspace.querySelector(".reset-catalog input:focus");
    workspace.dataset.statusDirty = String(Boolean(editing));
    if (!editing) renderPipeline();
  }
  if (catalogChanged && !detail && !saving) {
    if (["pending", "reviewed", "rejected", "search"].includes(viewed)) refresh();
    if (viewed === "approved") showLibrary(viewed, libraryOffset, true);
  }
  if ((groupFinished || runFinished) && viewed === "duplicates" && !detail) showLibrary(viewed, libraryOffset, true);
  if (draftFinished && detail && !saving) refreshInspectorDraft();
}

workspace.addEventListener("focusout", event => {
  if (event.target.matches(".reset-catalog input") && workspace.dataset.statusDirty === "true") {
    requestAnimationFrame(() => {
      if (viewed === "pipeline" && !workspace.querySelector(".reset-catalog input:focus")) {
        workspace.dataset.statusDirty = "false";
        renderPipeline();
      }
    });
  }
});
