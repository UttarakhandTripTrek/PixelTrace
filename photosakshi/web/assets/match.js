let matchState = {status: "idle"};
let updateMatchView;

function showMatch() {
  selectView("match");
  const intro = element("header", "", "page-intro");
  intro.append(element("h1", "Match photos"),
    element("p", "Compare incoming photos with the archive and inspect matching groups."));
  workspace.replaceChildren(intro);
  const panel = element("form", "", "panel intake-form");
  const input = element("input");
  input.type = "text";
  input.placeholder = "/path/to/photos or https://…";
  const file = element("input");
  file.type = "file";
  file.accept = "image/*,.heic,.heif,.tif,.tiff";
  file.addEventListener("change", () => { input.disabled = file.files.length > 0; });
  const estimate = element("input");
  estimate.type = "checkbox";
  const start = element("button", "Compare with archive", "primary");
  start.prepend(icon("match"));
  start.type = "submit";
  const choices = element("div", "", "intake-choices");
  choices.append(labeled("Folder path, image path or direct photo URL", input), labeled("Or choose an image", file));
  panel.append(choices, labeled("Estimate light, time of day and season with Qwen", estimate), start);
  const output = element("section");
  output.setAttribute("aria-label", "Matching progress and results");
  workspace.append(panel, output);

  let submitting = false;
  const updateButton = () => {
    start.disabled = submitting || matchState.status === "running";
    start.lastChild.textContent = start.disabled ? "Comparing photos…" : "Compare with archive";
  };
  updateMatchView = () => {
    if (viewed !== "match" || !panel.isConnected) return;
    updateButton();
    renderMatch(output, matchState);
  };
  panel.addEventListener("submit", async event => {
    event.preventDefault();
    const previous = matchState;
    submitting = true;
    updateButton();
    try {
      const chosen = file.files[0];
      if (chosen) {
        await request("/api/match", {method: "POST", body: chosen, headers: {
          "Content-Type": "application/octet-stream", "X-Photo-Name": encodeURIComponent(chosen.name),
          "X-Estimate-Conditions": estimate.checked ? "1" : "0",
        }});
      } else {
        await jsonPost("/api/match", {source: input.value.trim(), estimate: estimate.checked});
      }
      if (matchState === previous) applyMatchStatus({status: "running", steps: {}});
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submitting = false;
      updateButton();
    }
  });
  updateMatchView();
}

function applyMatchStatus(job) {
  matchState = job;
  updateMatchView?.();
}

function groupedMatches(results) {
  const grouped = new Map();
  for (const item of results) {
    const verified = item.matches.filter(hit => hit.relation !== "unsure");
    const targets = new Set(verified.map(hit => hit.group_id || hit.archive_file));
    const key = targets.size === 1 ? `archive:${[...targets][0]}` :
      `source:${item.source_sha256 || item.source}`;
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key).push(item);
  }
  return grouped.values();
}

function renderMatch(output, job) {
  output.replaceChildren();
  if (job.status === "idle") return;
  const progress = element("section", "", "panel library-panel");
  progress.append(element("h2", "Matching progress"));
  const stages = {source: "Scan source", archive: "Read archive", compare: "Compare photos"};
  if (job.steps?.conditions) stages.conditions = "Estimate photo conditions";
  for (const [key, title] of Object.entries(stages)) {
    const step = job.steps?.[key];
    const running = job.status === "running" && job.stage === key && step?.item ? 1 : 0;
    const waiting = step ? Math.max(0, step.total - step.done - running) : null;
    const row = element("div", "", "match-step");
    row.append(element("strong", title), element("span", countsText(step?.done, running, waiting), "muted"));
    if (step?.item) row.append(element("small", step.item, "muted"));
    progress.append(row);
  }
  if (job.error) progress.append(element("p", job.error, "pipeline-error"));
  output.append(progress);
  if (!job.result) return;
  const groups = [...groupedMatches(job.result.results)];
  const sourceCount = job.result.source_images;
  const archiveCount = job.result.archive_images;
  output.append(element("h2", "Match results"), element("p",
    sourceCount + (sourceCount === 1 ? " source image" : " source images") + " → " +
    groups.length + (groups.length === 1 ? " result group" : " result groups") + " · " +
    archiveCount + (archiveCount === 1 ? " archive image checked" : " archive images checked"), "muted"));
  const statuses = {matched: "Matched", needs_review: "Needs review", no_match_found: "No match found", error: "Could not read image"};
  for (const items of groups) {
    const first = items[0];
    const firstMatch = first.matches.find(hit => hit.relation !== "unsure");
    const article = element("article", "", "panel library-panel");
    const heading = element("div", "", "match-result-head");
    const name = firstMatch?.original_file || firstMatch?.archive_file || first.source;
    if (firstMatch?.group_id) heading.append(picture({id: firstMatch.group_id}, name, true));
    const summary = element("div");
    summary.append(element("h3", name.split("/").at(-1)),
      element("p", `${statuses[first.status]} · ${items.length} source ${items.length === 1 ? "image" : "images"}`, "muted"));
    heading.append(summary);
    article.append(heading);
    for (const item of items) {
      const comparison = matchComparison(item, job.result.reference_details || {});
      comparison.open = items === groups[0] && item === items[0];
      article.append(comparison);
    }
    output.append(article);
  }
}

function matchComparison(item, references) {
  const comparison = element("details", "", "match-comparison");
  comparison.append(element("summary", item.source));
  if (item.error) {
    comparison.append(element("p", item.error, "pipeline-error"));
    return comparison;
  }
  const content = element("div");
  const reveal = index => {
    content.replaceChildren();
    const hit = item.matches[index];
    if (hit) {
      const relation = hit.relation === "unsure" ? "Needs review" :
        ({exact: "Exact copy", scaled: "Resize", crop: "Crop", duplicate: "Duplicate"})[hit.relation] || hit.relation;
      const explanation = element("div", "", "match-explanation");
      explanation.append(element("strong", relation), reasonList(groupingReasons(hit)));
      if (hit.group_id) explanation.append(button("Open archive group", () => openGroup(hit.group_id)));
      content.append(explanation);
    }
    const pair = element("div", "", "comparison-pair");
    pair.append(comparisonPhoto("Source photo", item.source, item.details, item.conditions));
    if (hit) pair.append(comparisonPhoto("Archive photo", hit.archive_file, references[hit.archive_file]));
    else pair.append(element("p", "No archive match was found.", "comparison-photo muted"));
    content.append(pair);
    if (item.conditions_error) content.append(element("p", item.conditions_error, "pipeline-error"));
  };
  if (item.matches.length > 1) {
    const picker = selectOptions(item.matches.map((hit, index) => [String(index), hit.archive_file]), "0");
    picker.addEventListener("change", () => reveal(Number(picker.value)));
    comparison.append(labeled("Archive candidate", picker));
  }
  comparison.append(content);
  reveal(0);
  return comparison;
}

function comparisonPhoto(title, path, details, conditions) {
  const panel = element("section", "", "comparison-photo");
  panel.append(element("h4", title), element("p", path, "photo-path muted"));
  if (details?.preview) {
    const image = element("img");
    image.src = details.preview;
    image.loading = "lazy";
    image.alt = path.split("/").at(-1);
    panel.append(image);
  }
  const {file, content, decision, tags} = details || {};
  if (file) {
    const size = new Intl.NumberFormat().format(file.size_bytes);
    panel.append(element("p", `${file.width} × ${file.height} · ${file.format} · ${size} bytes`, "muted"));
  }
  if (decision) panel.append(element("p", `Review · ${reviewLabel("category", decision.action)}`, "muted"));
  if (tags?.length) panel.append(element("p", `Reviewer tags · ${tags.join(", ")}`, "muted"));
  if (content?.description) panel.append(element("strong", "Scene description"), element("p", content.description));
  if (conditions || content?.conditions) panel.append(conditionDetails(conditions || content.conditions));
  if (content?.seo) {
    const seo = element("dl", "", "match-seo");
    for (const [field, label] of Object.entries({landmark: "Landmark", filename: "SEO filename", alt_text: "Alt text", caption: "Caption", tags: "SEO tags"})) {
      const value = content.seo[field];
      if (value?.length) seo.append(element("dt", label), element("dd", Array.isArray(value) ? value.join(", ") : value));
    }
    panel.append(seo);
  }
  if (file) {
    const technical = element("details");
    technical.append(element("summary", "File data, EXIF and provenance"),
      element("pre", JSON.stringify({file, ...(decision ? {decision} : {})}, null, 2)));
    panel.append(technical);
  }
  return panel;
}

matchTab.addEventListener("click", showMatch);
