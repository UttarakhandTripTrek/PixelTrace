const addTab = document.querySelector("#add-tab");
const sortTab = document.querySelector("#sort-tab");
const confirmTab = document.querySelector("#confirm-tab");
const exportTab = document.querySelector("#export-tab");
const guideViews = ["add", "sort", "confirm", "export"];
// Every page belongs to one step, except Search, which covers the whole archive.
const viewSteps = {add: "add", sort: "sort", duplicates: "sort", match: "sort",
  confirm: "confirm", pending: "confirm", rejected: "confirm", reviewed: "confirm", export: "export", approved: "export"};
const matchTab = document.querySelector("#match-tab");
const duplicatesTab = document.querySelector("#duplicates-tab");
const approvedTab = document.querySelector("#approved-tab");
const rejectedTab = document.querySelector("#rejected-tab");
const searchTab = document.querySelector("#search-tab");
let libraryOffset = 0;
let possibleOffset = 0;
let libraryRequest = 0;

/* Each page has an address, such as /#sort, and a part in "How it works" with the same name. */
const pageTabs = {live: pipelineTab, add: addTab, sort: sortTab, confirm: confirmTab, export: exportTab,
  connectors: document.querySelector("#connectors-tab"), search: searchTab};
const askedPage = location.hash.slice(1);

function openPage(name) {
  const agent = name.startsWith("agent-") && agentNodes.find(node => `agent-${node.key}` === name);
  if (agent) {
    selectedAgent = agent.key;
    renderPipeline();
    home.panel.scrollIntoView({block: "center"});
  } else if (Object.hasOwn(pageTabs, name)) pageTabs[name].click();
}
addEventListener("hashchange", () => openPage(location.hash.slice(1)));

function selectView(view) {
  const page = view === "pipeline" ? "live" : viewSteps[view] || view;
  history.replaceState(null, "", `#${page}`);
  document.querySelector("#workflow-link").href = `/workflow#${page}`;
  if (pipelineState) setTimeout(() => updateAgentStrip(pipelineState));
  if (viewed !== view && message.querySelector(".grouping-status")) message.replaceChildren();
  viewed = view;
  detail = null;
  for (const [name, tab] of Object.entries({
    pipeline: pipelineTab, pending: pendingTab, reviewed: reviewedTab, search: searchTab, connectors: connectorsTab,
    match: matchTab, duplicates: duplicatesTab, approved: approvedTab, rejected: rejectedTab,
  })) tab.setAttribute("aria-pressed", String(view === name));
  const step = viewSteps[view];
  for (const [name, tab] of Object.entries({add: addTab, sort: sortTab, confirm: confirmTab, export: exportTab})) {
    tab.setAttribute("aria-pressed", String(name === step));
  }
  for (const pages of document.querySelectorAll(".step-pages")) {
    pages.hidden = pages.dataset.step !== step;
    pages.querySelector("[data-guide]").setAttribute("aria-pressed", String(view === step));
  }
}

function jsonPost(path, payload) {
  return request(path, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
}

function countsText(done, running, waiting) {
  return `${done ?? "—"} done · ${running ?? "—"} running · ${waiting ?? "—"} waiting`;
}

function addPhotosForm() {
  const form = element("form", "", "panel intake-form");
  const input = element("input");
  input.type = "text";
  input.required = true;
  input.placeholder = "/path/to/photos or https://example.com/photo.jpg";
  const folder = element("input");
  folder.type = "file";
  folder.setAttribute("webkitdirectory", "");
  folder.hidden = true;
  const browse = action("Browse folder", "folder", () => folder.click());
  const canBrowse = "webkitdirectory" in folder;
  browse.disabled = !canBrowse;
  const selection = element("span",
    canBrowse ? "No folder selected" : "Enter a folder path or URL below.", "muted");
  selection.setAttribute("role", "status");
  const choice = element("div", "", "folder-choice actions");
  choice.append(browse, selection, folder);
  const submit = element("button", "Add to archive", "primary");
  submit.type = "submit";
  const result = element("p", "", "muted");
  result.setAttribute("role", "status");
  form.append(choice, labeled("Or enter a direct image URL or folder path", input), submit, result);

  const selectedFiles = () => Array.from(folder.files).filter(file => !file.type || file.type.startsWith("image/"));
  folder.addEventListener("change", () => {
    const count = selectedFiles().length;
    if (folder.files.length) input.value = "";
    input.required = count === 0;
    const name = folder.files[0]?.webkitRelativePath?.split("/")[0];
    selection.textContent = name ? name + " · " + count + (count === 1 ? " photo" : " photos") : "No folder selected";
  });
  input.addEventListener("input", () => {
    folder.value = "";
    input.required = true;
    selection.textContent = "No folder selected";
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const files = selectedFiles();
    submit.disabled = browse.disabled = input.disabled = true;
    result.textContent = "Adding photos…";
    try {
      let added;
      if (files.length) {
        const formData = new FormData();
        for (const file of files) formData.append("photos", file, file.webkitRelativePath);
        added = await request("/api/archive/add", {method: "POST", body: formData});
      } else {
        added = await jsonPost("/api/archive/add", {source: input.value.trim()});
      }
      const count = added.added + (added.added === 1 ? " photo" : " photos");
      const skipped = added.skipped ? " Skipped " + added.skipped + " unsupported or unreadable." : "";
      result.textContent = count + " added to " + added.directory + ". Processing queued." + skipped;
      input.value = folder.value = "";
      input.required = true;
      selection.textContent = "No folder selected";
    } catch (error) {
      result.textContent = error.message;
    } finally {
      submit.disabled = input.disabled = false;
      browse.disabled = !canBrowse;
    }
  });
  return form;
}

async function showLibrary(view, offset = 0, background = false) {
  const requestId = ++libraryRequest;
  const intro = element("header", "", "page-intro");
  intro.append(element("h1", view === "approved" ? "Approved photos" : "All copy groups"));
  if (!background) {
    selectView(view);
    libraryOffset = offset;
    workspace.replaceChildren(intro);
  }
  try {
    const result = await request(`/api/${view}?offset=${offset}&possible_offset=${possibleOffset}`);
    if (viewed !== view || detail || requestId !== libraryRequest) return;
    if (view === "duplicates" && possibleOffset && possibleOffset >= result.possible_total) {
      possibleOffset = Math.floor(Math.max(0, result.possible_total - 1) / result.limit) * result.limit;
      return await showLibrary(view, offset, background);
    }
    state = {...state, places: result.places};
    const scroll = window.scrollY;
    if (background) workspace.replaceChildren(intro);
    if (view === "duplicates") {
      renderGrouping(result, offset);
      if (background) window.scrollTo(0, scroll);
      return;
    }
    intro.append(element("p", `${result.total} approved photos`, "muted"));
    if (!result.total) {
      const empty = element("section", "", "panel empty-gallery");
      empty.append(icon("check"), element("h2", "No approved photos yet"),
        element("p", "Approve a photo in the review queue to see it here."),
        action("Open review queue", "arrow", openReview, true));
      workspace.append(empty);
      return;
    }
    const grid = element("div", "", "grid");
    for (const group of result.groups) {
      const item = element("article", "", "card");
      const open = button("", event => openGroup(group.id, event.currentTarget));
      open.append(photoThumbnail(group, group.original_file), element("span", group.original_file.split("/").at(-1)));
      item.append(open, element("label", `${place(group.decision.trek)} · ${place(group.decision.subject)}`, "muted"));
      grid.append(item);
    }
    if (!background) enterCards(grid);
    workspace.append(grid);
    const paging = element("div", "", "toolbar");
    if (offset > 0) paging.append(button("Previous page", () => showLibrary(view, Math.max(0, offset - result.limit))));
    if (offset + result.limit < result.total) paging.append(button("Next page", () => showLibrary(view, offset + result.limit)));
    workspace.append(paging);
  } catch (error) {
    if (viewed === view && requestId === libraryRequest) message.textContent = error.message;
  }
}

async function openGroup(id, card) {
  const view = viewed;
  try {
    const data = await request(`/api/group/details?id=${encodeURIComponent(id)}`);
    if (viewed !== view || (card && !card.isConnected)) return;
    state = {...state, places: data.places};
    transitionToPhoto(data.group.grouping_ready ? card?.querySelector(".photo-resolution") : null,
      morph => renderDetail(data.group, morph));
    return true;
  } catch (error) {
    message.textContent = error.message;
  }
  return false;
}

function conditionDetails(data) {
  const section = element("section", "", "photo-conditions");
  const estimates = element("dl", "", "visual-estimates");
  for (const [key, label] of Object.entries({light: "Light", time_of_day: "Time of day", season: "Season"})) {
    const item = element("div");
    const value = (data[key] || "unknown").replaceAll("_", " ");
    const confidence = data.confidence?.[key];
    item.append(element("dt", label), element("dd", value[0].toUpperCase() + value.slice(1)));
    if (Number.isFinite(confidence)) item.append(element("small", confidence + "% model confidence"));
    estimates.append(item);
  }
  section.append(element("strong", "Visual estimates"), estimates, element("p", data.clues, "muted"));
  return section;
}

function renderPhotoContent(target, group, path, editing = false) {
  target.dataset.photoPath = path;
  target.replaceChildren();
  const data = group.content?.find(item => item.path === path);
  const legacy = path === group.original_file ? group.scene : null;
  const description = data?.description || legacy?.text;
  const model = data?.vision_model || legacy?.model;
  const panel = element("div", "", "panel library-panel");
  if (editing && data) {
    panel.append(photoDetailEditor(target, group, data));
    target.append(panel);
    panel.querySelector("textarea").focus();
    return;
  }
  panel.append(element("h2", "Scene description"),
    element("p", description || "Waiting for a saved description."));
  if (model) panel.append(element("small", model, "muted"));
  if (data?.conditions) panel.append(conditionDetails(data.conditions));
  if (data?.seo || pipelineState?.stages?.seo) panel.append(element("h2",
    data?.seo_model === "Edited by reviewer" ? "SEO details" : "SEO draft", "seo-heading"));
  if (data?.seo) {
    const labels = {landmark: "Landmark", filename: "SEO filename", alt_text: "Alt text", caption: "Caption"};
    const fields = element("dl");
    for (const [key, label] of Object.entries(labels)) {
      fields.append(element("dt", label), element("dd", data.seo[key] ?? "Unidentified"));
    }
    if (data.seo.tags?.length) {
      const tags = element("dd", "", "seo-chip-list");
      for (const tag of data.seo.tags) tags.append(element("span", tag, "seo-chip"));
      fields.append(element("dt", "SEO tags"), tags);
    }
    panel.append(fields, element("small", data.seo_model, "muted"));
    panel.append(button("Copy SEO JSON", async () => {
      try {
        await navigator.clipboard.writeText(JSON.stringify(data.seo, null, 2));
        message.textContent = "SEO JSON copied.";
      } catch (error) {
        message.textContent = error.message;
      }
    }));
  } else if (pipelineState?.stages?.seo) {
    panel.append(element("p", "Waiting for SEO metadata.", "muted"));
  }
  if (!group.check_id && data) {
    const edit = button("Edit photo details", () => renderPhotoContent(target, group, path, true));
    edit.dataset.editDetails = "";
    panel.append(edit);
  }
  target.append(panel);
}

async function refreshInspectorDraft() {
  const group = detail;
  const content = workspace.querySelector(".photo-content[data-photo-path]");
  if (!group || !content || content.querySelector("form")) return;
  const path = content.dataset.photoPath;
  try {
    const response = await request(`/api/group/details?id=${encodeURIComponent(group.id)}`);
    if (detail !== group || !content.isConnected || content.dataset.photoPath !== path || content.querySelector("form")) return;
    group.content = response.group.content;
    renderPhotoContent(content, group, path);
  } catch {
    // The inspector keeps its currently displayed details while the catalog updates.
  }
}

function photoDetailEditor(target, group, data) {
  const form = element("form", "", "inline-photo-editor");
  form.append(element("h2", "Scene and SEO details"));
  const fields = {};
  for (const [key, label, length, multiline] of [
    ["description", "Scene description", 4000, true], ["title", "Name", 100], ["landmark", "Landmark", 160],
    ["filename", "SEO filename", 160], ["alt_text", "Alt text", 124],
    ["caption", "Caption", 600, true], ["tags", "SEO tags (comma separated)", 327],
  ]) {
    const field = element(multiline ? "textarea" : "input");
    field.maxLength = length;
    field.value = key === "description" ? data.description || ""
      : key === "tags" ? (data.seo?.tags || []).join(", ") : data.seo?.[key] || "";
    fields[key] = field;
    form.append(labeled(label, field));
  }
  fields.filename.pattern = "[a-z0-9]+(?:-[a-z0-9]+)*\\.jpg";
  const save = element("button", "Save photo details", "primary");
  save.type = "submit";
  const finish = () => {
    renderPhotoContent(target, group, data.path);
    target.querySelector("[data-edit-details]")?.focus();
  };
  const cancel = button("Cancel", finish);
  const feedback = element("p", "", "muted");
  feedback.setAttribute("role", "status");
  const actions = element("div", "", "actions");
  actions.append(save, cancel);
  form.append(element("p", "SEO filename ends in .jpg. Alt text allows up to 124 characters.", "muted"), actions, feedback);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const {description, ...draft} = Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value.trim()]));
    const seo = Object.values(draft).some(Boolean) ? {...draft, title: draft.title || null, landmark: draft.landmark || null,
      tags: draft.tags.split(",").map(tag => tag.trim()).filter(Boolean)} : null;
    save.disabled = true;
    try {
      const {result} = await jsonPost("/api/photo/details", {group_id: group.id, signature: group.signature,
        path: data.path, edit_revision: data.edit_revision, description: description || null, seo});
      Object.assign(data, result);
      if (form.isConnected) finish();
      message.textContent = "Photo details saved.";
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });
  return form;
}

function backFromDetail() {
  if (viewed === "pipeline") {
    detail = null;
    renderPipeline();
  } else if (guideViews.includes(viewed)) showGuide(viewed);
  else if (viewed === "match") showMatch();
  else if (viewed === "duplicates" || viewed === "approved") showLibrary(viewed, libraryOffset);
  else {
    detail = null;
    refresh();
  }
}

async function changeMembership(group, path, action, targetPath) {
  if (saving) return false;
  saving = true;
  try {
    await jsonPost("/api/group/change", {
      group_id: group.id, signature: group.signature, path, action, target_path: targetPath,
    });
    message.replaceChildren(groupingStatus("Duplicate confirmed", "confirmed", "Regrouping queued."));
    return true;
  } catch (error) {
    message.textContent = error.message;
    return false;
  } finally {
    saving = false;
  }
}

function resetControls(status) {
  const details = element("details", "", "panel library-panel reset-catalog");
  const form = element("form", "", "intake-form");
  const input = element("input");
  input.type = "text";
  input.autocomplete = "off";
  input.required = true;
  const reset = element("button", status.reset_pending ? "Reset queued" : "Back up, reset and rescan");
  reset.type = "submit";
  reset.disabled = status.reset_pending || status.phase === "resetting";
  form.append(element("p", "The catalog, approvals, and grouping choices will be cleared after a backup is saved. Source photos stay in place."),
    labeled("Type RESET to confirm", input), reset);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    reset.disabled = true;
    try {
      await jsonPost("/api/pipeline/reset", {confirm: input.value});
      message.textContent = "Backup and rescan queued.";
    } catch (error) {
      message.textContent = error.message;
      reset.disabled = false;
    }
  });
  details.append(element("summary", "Reset catalog"), form);
  if (status.reset_backup) details.append(element("p", `Latest backup · ${status.reset_backup}`, "muted"));
  return details;
}

duplicatesTab.addEventListener("click", () => {
  possibleOffset = 0;
  showLibrary("duplicates");
});
approvedTab.addEventListener("click", () => showLibrary("approved"));
rejectedTab.addEventListener("click", openRejected);
searchTab.addEventListener("click", () => {
  selectView("search");
  refresh(false, "q");
});

