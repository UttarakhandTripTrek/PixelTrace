// The guided path: Add photos, Sort copies, Confirm details, Export.
const guideTabs = {add: addTab, sort: sortTab, confirm: confirmTab, export: exportTab};
const workingText = {scan: "Reading your photos", group: "Finding copies", evidence: "Collecting clues",
  label: "Suggesting places", describe: "Describing photos", seo: "Writing SEO drafts"};
// Totals disappear for a moment while a new run starts, so the last known ones stay on screen.
let guideTotals = {};
let guideRequest = 0;
let guideOpened = false;
let confirmBucket = "";
let confirmPageData;
let confirmTouched = false;
let sortBucket = "";
let sortOffset = 0;
let sortTouched = false;
const setAside = new Set(readSetAside());

function readSetAside() {
  try {
    return JSON.parse(localStorage.getItem("pixeltrace-set-aside")) || [];
  } catch {
    return [];
  }
}

function saveSetAside() {
  try {
    localStorage.setItem("pixeltrace-set-aside", JSON.stringify([...setAside]));
  } catch {
    // Photos stay set aside for the current page if storage is disabled.
  }
}

function amount(count, one, many = one + "s") {
  return `${Number(count).toLocaleString()} ${count === 1 ? one : many}`;
}

function fileTitle(path) {
  return path.split("/").at(-1);
}

function guideHeader(title, lead) {
  const intro = element("header", "", "page-intro guide-intro");
  intro.append(element("h1", title));
  if (lead) intro.append(element("p", lead));
  return intro;
}

function guideFooter(...controls) {
  const footer = element("div", "", "guide-footer");
  footer.append(...controls.filter(Boolean));
  return footer;
}

function guideDone(title, text, next) {
  const panel = element("section", "", "panel empty-gallery guide-done");
  panel.append(icon("check"), element("h2", title), element("p", text));
  if (next) panel.append(next);
  return panel;
}

function nextGuideStep() {
  if (guideTotals.to_sort) return "sort";
  if (guideTotals.to_confirm) return "confirm";
  return guideTotals.approved ? "export" : "add";
}

function showGuide(view) {
  if (viewed !== view) message.replaceChildren();
  selectView(view);
  ({add: showAdd, sort: showSort, confirm: showConfirm, export: showExport})[view]();
}

function goTo(view, label, primary = true) {
  const control = button(label, () => showGuide(view), primary);
  control.append(icon("arrow"));
  return control;
}

/* A small picture that opens in full size. Upright photos keep their borders, the others fill the frame. */
function shownPhoto(group, path, size = 640) {
  const file = group.members.find(item => item.path === path);
  const frame = element("div", "", `shown-photo${file && file.height > file.width ? " is-upright" : ""}`);
  const open = button("Enlarge", () => enlarge(group, path));
  open.className = "shown-photo-open";
  open.setAttribute("aria-label", `Enlarge ${fileTitle(path)}`);
  frame.append(picture(group, path, true, size), open);
  return frame;
}

function enlarge(group, path) {
  const dialog = element("dialog", "", "photo-dialog");
  const close = button("Close", () => dialog.close(), true);
  const footer = element("div", "", "guide-footer");
  footer.append(close, element("span", fileTitle(path), "muted"));
  dialog.append(picture(group, path, false, 1600), footer);
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

/* Progress shared by the steps */

function workingStage(status) {
  return Object.entries(status?.stages || {}).find(([, stage]) => stage.state === "running" && !stage.waiting_for_input);
}

function copiesReady(status) {
  return !status || status.stages.group.state === "completed";
}

function fillProgress(panel) {
  const status = pipelineState;
  if (!panel || !status) return;
  panel.replaceChildren();
  const folder = status.media.split(/[\\/]/).filter(Boolean).at(-1) || status.media;
  const heading = element("div", "", "guide-progress-heading");
  const found = status.discovered == null ? folder : `${amount(status.discovered, "file")} in ${folder}`;
  const working = workingStage(status);
  heading.append(icon("folder"), element("strong", found));
  heading.title = status.media;
  panel.append(heading);
  if (status.error) {
    panel.append(element("p", status.error, "pipeline-error"));
    if (status.phase === "error") panel.append(button("Try again", async event => {
      event.currentTarget.disabled = true;
      try {
        await request("/api/pipeline/run", {method: "POST"});
      } catch (error) {
        message.textContent = error.message;
      }
    }));
    return;
  }
  if (!working) {
    panel.append(element("p", status.phase === "watching" ? "Everything is up to date. New photos are picked up automatically."
      : "Getting ready…", "muted"));
    return;
  }
  const [key, stage] = working;
  const total = stage.total ?? stage.counts?.done + stage.counts?.running + stage.counts?.waiting;
  const done = stage.done ?? 0;
  const line = element("p", `${workingText[key]}…`);
  if (total) line.append(` ${done.toLocaleString()} of ${total.toLocaleString()}`);
  panel.append(line);
  const bar = element("progress");
  if (total) {
    bar.max = total;
    bar.value = done;
  }
  bar.setAttribute("aria-label", workingText[key]);
  panel.append(bar);
}

function progressPanel() {
  const panel = element("section", "", "panel guide-progress");
  fillProgress(panel);
  return panel;
}

function showWaiting(title) {
  workspace.replaceChildren(guideHeader(title, "This page opens by itself when your photos are ready."), progressPanel());
}

/* Step 1 */

function addNext() {
  const holder = element("div", "", "guide-next");
  if (!copiesReady(pipelineState)) {
    const wait = button("Continue", () => {}, true);
    wait.disabled = true;
    holder.append(guideFooter(wait, element("span", "You can continue once copies are found.", "muted")));
    return holder;
  }
  const next = nextGuideStep();
  const labels = {sort: `Approve ${amount(guideTotals.to_sort, "photo")}`,
    confirm: `Confirm ${amount(guideTotals.to_confirm, "photo")}`, export: "Go to export"};
  if (labels[next]) holder.append(guideFooter(goTo(next, labels[next])));
  return holder;
}

function showAdd() {
  workspace.replaceChildren(guideHeader("Add photos",
    "Choose a folder or paste a link. Reading, finding copies and suggesting places then happen automatically."),
  progressPanel(), addPhotosForm(), addNext());
}

/* Step 2 */

const sortBuckets = {
  similar: ["Look the same", "Are these the same photo? Join them, or keep them as separate photos."],
  choose: ["Pick the better one", "Two versions of one photo differ. Use the one that looks better, or approve my pick."],
  copies: ["Grouped copies", "Each photo below stands for all its sizes. Look at the photo and its details, then approve or reject it."],
  single: ["Single photos", "These photos have no other copies. Look at the details, then approve or reject."],
  done: ["Approved", "You approved these photos. They are in step 3 or already confirmed."],
  rejected: ["Rejected", "These photos stay out of your report. Their files are on the delete list, and nothing is deleted yet."],
};
const detailRows = [["title", "Name"], ["alt_text", "Alt text"], ["caption", "Caption"], ["description", "Description"],
  ["taken", "Taken on"], ["camera", "Camera"],
  ["exposure", "Settings"], ["location", "GPS"], ["place", "GPS place"],
  ["uploaded_to", "Uploaded for page"], ["uploaded", "Uploaded on"]];
const copyKinds = {main: "My pick", bigger: "Bigger, may be enlarged", stretched: "Stretched by the website",
  exact: "Identical file", same: "Same size", crop: "Cropped", smaller: "Smaller"};

async function showSort(bucket = sortBucket, offset = sortOffset) {
  const requestId = ++guideRequest;
  const title = "Sort copies";
  if (!copiesReady(pipelineState)) return showWaiting(title);
  try {
    const page = await request(`/api/guide/sort?${new URLSearchParams({bucket, offset})}`);
    if (viewed !== "sort" || detail || requestId !== guideRequest) return;
    sortBucket = page.bucket;
    sortOffset = page.offset || 0;
    sortTouched = false;
    renderSort(page);
  } catch (error) {
    if (viewed === "sort" && !detail && requestId === guideRequest) {
      showWaiting(title);
      message.textContent = error.message;
    }
  }
}

function bucketChips(items, current, open, label) {
  const chips = element("div", "", "guide-buckets");
  chips.setAttribute("role", "group");
  chips.setAttribute("aria-label", label);
  for (const item of items) {
    const chip = button(item.name, () => open(item.id));
    chip.append(element("span", item.count.toLocaleString(), "guide-bucket-count"));
    chip.setAttribute("aria-pressed", String(item.id === current));
    chips.append(chip);
  }
  return chips;
}

function renderSort(page) {
  const waiting = ["similar", "choose", "copies", "single"].reduce((sum, name) => sum + page.counts[name], 0);
  const buckets = Object.entries(sortBuckets).filter(([name]) => page.counts[name])
    .map(([name, [label]]) => ({id: name, name: label, count: page.counts[name]}));
  const chips = bucketChips(buckets, page.bucket, name => showSort(name, 0), "Photos to sort");
  if (!page.bucket) {
    workspace.replaceChildren(guideHeader("Copies are sorted"), ...(page.counts.done ? [chips] : []),
      guideDone("Every main photo is approved", "Next, fill in what is still missing.", goTo("confirm", "Continue to confirm details")));
    return;
  }
  const [title, lead] = sortBuckets[page.bucket];
  const parts = [guideHeader(title, lead), sortSummary(page, waiting), chips];
  if (page.bucket === "similar") parts.push(...page.sets.map(similarCard));
  else {
    const cards = page.groups.map(group => pickCard(group, page.bucket));
    const list = element("div", "", "guide-picks");
    list.append(...cards.map(card => card.node));
    parts.push(list, sortActions(page, cards));
  }
  workspace.replaceChildren(...parts);
}

function sortSummary(page, waiting) {
  const panel = element("section", "", "panel guide-summary");
  const text = element("div", "", "guide-summary-text");
  // Built from the facts of the archive, so it never needs a model.
  text.append(element("strong", `Your ${amount(page.files, "file")} ${page.files === 1 ? "is" : "are"} really ${amount(page.photos, "photo")}.`));
  text.append(element("p", waiting ? `${amount(waiting, "photo")} still ${waiting === 1 ? "needs" : "need"} your approval. No file is deleted.`
    : "Everything is approved. No file is deleted.", "muted"));
  panel.append(icon("spark"), text);
  return panel;
}

function detailTable(group, labels = detailRows) {
  const table = element("dl", "", "guide-details");
  for (const [field, label] of labels) {
    const found = group.details[field];
    if (!found && !group.missing.includes(field)) continue;
    const value = element("dd", found ? found.value : "Missing", found ? "" : "guide-missing");
    if (found) {
      const other = found.file !== group.original_file && found.source !== "You" ? `, from ${fileTitle(found.file)}` : "";
      value.append(element("small", found.source + other));
    }
    table.append(element("dt", label), value);
  }
  if (!group.details.location && (group.details.camera || group.details.taken)) {
    table.append(element("dt", "GPS"), element("dd", "Not saved by the camera", "muted"));
  }
  if (group.pages.length) {
    const used = element("dd");
    used.append(group.pages[0].title);
    if (group.pages.length > 1) used.append(` and ${amount(group.pages.length - 1, "more page")}`);
    table.append(element("dt", "Used on"), used);
  }
  return table;
}

/* One main photo with its most important details, and two clear answers: approve or reject. */
function pickCard(group, bucket) {
  const settled = bucket === "done" || bucket === "rejected";
  const versus = Boolean(group.rival) && !settled;
  const node = element("article", "", `guide-pick${versus ? " is-versus" : ""}`);
  const side = element("div", "", "guide-pick-side");
  const size = element("p", "", "guide-pick-size muted");
  const result = {node, group, path: group.pick, controls: []};
  const answer = (label, kind, work) => {
    const control = button(label, work, kind === "primary");
    if (kind === "danger") control.classList.add("danger");
    result.controls.push(control);
    return control;
  };
  const approveWith = path => settleCard(result, "/api/guide/approve",
    {items: [{group_id: group.id, signature: group.signature, path}]}, "Approved.");
  const member = path => group.members.find(item => item.path === path);
  const sizeOf = path => `${member(path).width} × ${member(path).height}`;
  const frame = element("div", "", versus ? "guide-versus" : "guide-pick-photo");
  if (versus) {
    for (const [path, label] of [[group.pick, "My pick"], [group.rival, "The other one"]]) {
      const choice = element("div", "", "guide-version");
      choice.append(shownPhoto(group, path, 800), element("p", `${label} · ${sizeOf(path)}`, "muted"),
        answer("Use this photo", "primary", () => approveWith(path)));
      frame.append(choice);
    }
  }
  const heading = element("h2", group.details.title?.value || fileTitle(group.pick));
  heading.title = heading.textContent;
  side.append(heading, size);
  if (group.check) side.append(element("p", group.check, "guide-check-first"));
  const words = group.details.alt_text?.value || group.details.caption?.value || group.ai_description;
  if (words) side.append(element("p", words, "guide-pick-words"));
  const missing = {title: "name", alt_text: "alt text", caption: "caption"};
  if (group.missing.length) side.append(element("p", `No ${group.missing.map(field => missing[field]).join(", ")} yet`, "guide-missing"));
  const marks = [];
  const more = element("details", "", "guide-minor");
  more.append(element("summary", group.members.length > 1 ? `Details and ${amount(group.members.length - 1, "copy", "copies")}` : "Details"));
  more.addEventListener("toggle", () => {
    if (!more.open || more.childElementCount > 1) return;
    more.append(element("p", group.reason, "muted"), detailTable(group));
    if (group.ai_description && group.ai_description !== group.details.description?.value) {
      const scene = element("p", "", "guide-ai");
      scene.append(element("strong", "What the AI sees: "), group.ai_description);
      more.append(scene);
    }
    if (group.members.length === 1) return;
    const grid = element("div", "", "guide-choices");
    for (const item of group.members) {
      const pick = button("", () => { result.path = item.path; sortTouched = true; update(); });
      pick.className = "guide-choice";
      const text = element("span", "", "guide-choice-text");
      text.append(element("strong", `${item.width} × ${item.height}`), element("small", copyKinds[item.kind]));
      pick.title = item.path;
      pick.append(picture(group, item.path, true, 260), text);
      pick.disabled = settled;
      grid.append(pick);
      marks.push([item, pick]);
    }
    more.append(element("p", `${group.others}${settled ? "" : " Choose another main photo here."}`, "muted"), grid);
    update();
  });
  const controls = element("div", "", "guide-pick-actions");
  if (bucket === "done") {
    controls.append(answer("Open again", "", () => settleCard(result, "/api/guide/unapprove", {signatures: [group.signature]}, "Opened again.")));
  } else if (bucket === "rejected") {
    controls.append(answer("Bring back", "primary", () => settleCard(result, "/api/guide/unreject", {rejected: [group.id]}, "Brought back.")));
  } else {
    if (!versus) controls.append(answer("Approve", "primary", () => approveWith(result.path)));
    controls.append(answer("Reject", "danger", () => rejectCard(result)));
    if (group.members.length === 2 && !group.grouping_ready) controls.append(answer("Different photos", "", () =>
      settleCard(result, "/api/group/change", {group_id: group.id, signature: group.signature, action: "separate",
        path: group.members.find(item => item.path !== group.original_file).path}, "Kept as two separate photos.")));
  }
  side.append(controls, more);
  function update() {
    size.textContent = [sizeOf(result.path), group.members.length > 1 && amount(group.members.length, "file"),
      group.details.taken?.value.slice(0, 10), group.details.camera?.value].filter(Boolean).join(" · ");
    size.title = result.path;
    if (!versus && frame.dataset.path !== result.path) {
      frame.dataset.path = result.path;
      frame.replaceChildren(shownPhoto(group, result.path));
    }
    for (const [item, pick] of marks) pick.setAttribute("aria-pressed", String(item.path === result.path));
  }
  node.append(frame, side);
  update();
  return result;
}

function rejectCard(card) {
  return settleCard(card, "/api/guide/reject", {items: [{group_id: card.group.id, signature: card.group.signature}]},
    "Rejected. It stays out of your report and is on the delete list.");
}

/* Saves one answer and takes the photo off the page, so the next one moves up. */
async function settleCard(card, url, payload, text) {
  await run(card.controls, async () => {
    const result = await jsonPost(url, payload);
    message.replaceChildren(element("span", text), ...undoFor(url, result));
    sortTouched = true;
    card.node.remove();
    card.removed?.();
  });
}

function undoFor(url, result) {
  const back = {"/api/guide/approve": ["/api/guide/unapprove", {signatures: result.signatures}],
    "/api/guide/similar": result.joined?.length && ["/api/guide/reopen", result.joined[0]],
    "/api/guide/reject": ["/api/guide/unreject", {rejected: result.rejected}]}[url];
  if (!back) return [];
  return [button("Undo", async event => {
    await run([event.currentTarget], async () => {
      await jsonPost(...back);
      message.textContent = "Undone.";
      if (viewed === "sort") await showSort();
      if (viewed === "confirm") await showConfirm();
    });
  })];
}

function sortActions(page, cards) {
  const total = page.counts[page.bucket];
  const last = page.offset + cards.length;
  const settled = page.bucket === "done" || page.bucket === "rejected";
  const footer = guideFooter();
  footer.classList.add("guide-sticky");
  const left = new Set(cards);
  const move = [];
  if (page.offset) move.push(button("Previous", () => openSortPage(page.offset - page.size)));
  // Answered photos leave the list, so the next page starts earlier than it did.
  if (last < total) move.push(button("Next page", () => openSortPage(page.offset + left.size)));
  const controls = [...move];
  const approve = button("", () => sendSort(controls, "/api/guide/approve", {items: [...left].map(({group, path}) =>
    ({group_id: group.id, signature: group.signature, path}))}, `${amount(left.size, "photo")} approved.`), true);
  if (!settled) {
    controls.push(approve);
    footer.append(approve);
    if (total > cards.length) {
      const all = button(`Approve all ${total.toLocaleString()}`, () => {
        if (!window.confirm(`Approve my pick for all photos left in "${sortBuckets[page.bucket][0]}" without looking at each one? You can open any of them again.`)) return;
        sendSort(controls, "/api/guide/approve", {all: page.bucket}, "All approved.");
      });
      controls.push(all);
      footer.append(all);
    }
  }
  footer.append(...move, element("span", `${page.offset + 1}–${last} of ${total.toLocaleString()}`, "muted"));
  const update = () => { approve.textContent = `Approve ${left.size === 1 ? "this photo" : `all ${left.size} on this page`}`; };
  for (const card of cards) card.removed = () => {
    left.delete(card);
    if (left.size) update();
    else showSort();
  };
  update();
  return footer;
}

function openSortPage(offset) {
  showSort(sortBucket, Math.max(0, offset));
  scrollTo(0, 0);
}

async function sendSort(controls, url, payload, text) {
  await run(controls, async () => {
    const result = await jsonPost(url, payload);
    message.replaceChildren(element("span", text), ...undoFor(url, result));
    await showSort();
    scrollTo(0, 0);
  });
}

/* Takes back a join or a main photo. The files are sorted again, and unclear photos come back as a question. */
function reopenButton(group) {
  const control = button("Not the same photo? Sort again", () => run([control], async () => {
    await jsonPost("/api/guide/reopen", {group_id: group.id, signature: group.signature});
    message.textContent = "Your choice is removed. These files are sorted again and come back in Sort copies in a moment.";
  }));
  return control;
}

/* Photos that look the same. Nothing is selected in a larger set, because one click must not join different photos. */
function similarCard(found) {
  const card = element("article", "", "guide-sort");
  const pair = found.groups.length === 2;
  const chosen = new Set(pair ? found.groups.map(group => group.id) : []);
  let best = found.best;
  const main = element("p", "", "muted");
  const choices = element("div", "", "guide-similar");
  const marks = found.groups.map(group => {
    const item = element("div", "", "guide-same");
    const file = group.members.find(member => member.path === group.original_file);
    const mark = element("span", "", "guide-choice-mark");
    const photo = shownPhoto(group, file.path, 800);
    photo.append(mark);
    const text = element("div", "", "guide-choice-text");
    text.append(element("strong", group.details.title?.value || fileTitle(file.path)),
      element("small", `${fileTitle(file.path)} · ${file.width} × ${file.height} · ${amount(group.members.length, "file")}`));
    const pick = button("", () => {
      sortTouched = true;
      if (chosen.has(group.id)) chosen.delete(group.id);
      else chosen.add(group.id);
      if (!chosen.has(best)) best = [found.best, ...chosen].find(id => chosen.has(id));
      update();
    });
    pick.hidden = pair;
    const use = button("Make main photo", () => { sortTouched = true; best = group.id; chosen.add(best); update(); });
    const reject = button("Reject", () => sendSort([reject], "/api/guide/reject",
      {items: [{group_id: group.id, signature: group.signature}]}, "Rejected. It is on the delete list."));
    reject.classList.add("danger");
    const actions = element("div", "", "guide-pick-actions");
    actions.append(pick, use, reject);
    item.append(photo, text, actions);
    choices.append(item);
    return {group, item, pick, mark, use, file};
  });
  const shown = Object.fromEntries(found.groups.map(group => [group.id, group.signature]));
  const join = button("", () => sendSort([join, apart], "/api/guide/similar", {groups: shown, join: [...chosen], best},
    "Joined. Their details are combined under one main photo."), true);
  const apart = button(pair ? "No, different photos" : "No, all different photos", () => sendSort([join, apart], "/api/guide/similar", {groups: shown, join: []},
    "Kept as separate photos."));
  function update() {
    for (const {group, item, pick, mark, use, file} of marks) {
      const on = chosen.has(group.id);
      const isMain = group.id === best && chosen.size > 1;
      item.classList.toggle("is-chosen", on && !pair);
      pick.setAttribute("aria-pressed", String(on));
      pick.textContent = on ? "Same photo ✓" : "Same photo";
      mark.textContent = isMain ? (pair ? "Larger or better file" : "Main photo") : "";
      use.hidden = isMain || !on;
      if (isMain) main.textContent = `If you join them, ${fileTitle(file.path)} becomes the main photo and takes over the names, text and camera data of the others.`;
    }
    if (chosen.size < 2) main.textContent = "Select every photo that shows exactly the same picture.";
    join.disabled = chosen.size < 2;
    join.textContent = chosen.size < 2 ? "Select the same photos" : pair ? "Yes, the same photo"
      : chosen.size === found.groups.length ? `Join all ${chosen.size}` : `Join the ${chosen.size} selected, keep the rest apart`;
  }
  update();
  card.append(choices, main, guideFooter(join, apart));
  return card;
}

async function run(controls, work) {
  for (const control of controls) control.disabled = true;
  saving = true;
  try {
    await work();
  } catch (error) {
    message.textContent = error.message;
    for (const control of controls) control.disabled = false;
  } finally {
    saving = false;
  }
}

/* Step 3 */

async function showConfirm(bucket = confirmBucket) {
  const requestId = ++guideRequest;
  const title = "Confirm details";
  if (!copiesReady(pipelineState)) return showWaiting(title);
  try {
    const page = await request(`/api/guide/confirm?${new URLSearchParams({bucket, aside: [...setAside].join(",")})}`);
    if (viewed !== "confirm" || detail || requestId !== guideRequest) return;
    confirmPageData = page;
    confirmBucket = page.bucket || "";
    confirmTouched = false;
    state = {...state, places: page.places};
    renderConfirm();
  } catch (error) {
    if (viewed === "confirm" && !detail && requestId === guideRequest) {
      showWaiting(title);
      message.textContent = error.message;
    }
  }
}

const confirmLeads = {
  conflict: "The clues for these photos point to different places. Pick the right one, or choose no place.",
  none: "We found no place for these photos. Pick one, or confirm them without a place.",
  aside: "You left these photos out earlier. Select the ones that belong together, then pick their place.",
};

/* Says why the AI has written nothing, or how far it is. */
function aiNotice() {
  const stages = pipelineState?.stages || {};
  const problem = stages.describe?.report?.unavailable || stages.seo?.report?.unavailable;
  const working = ["describe", "seo"].map(name => [name, stages[name]]).find(([, stage]) => stage?.state === "running" && !stage.waiting_for_input);
  const notice = element("section", "", "panel guide-ai-notice");
  if (problem) {
    notice.append(icon("spark"), element("p", `${problem} You can type the text yourself, or start Ollama and try again.`),
      button("Try the AI again", async event => {
        event.currentTarget.disabled = true;
        try {
          await request("/api/pipeline/ai", {method: "POST"});
        } catch (error) {
          message.textContent = error.message;
        }
      }));
  } else if (working) {
    const [name, stage] = working;
    const total = stage.total ?? 0;
    notice.append(icon("spark"), element("p", `The local AI is ${name === "describe" ? "looking at your photos" : "writing missing text"}: ${(stage.done ?? 0).toLocaleString()} of ${total.toLocaleString()}. You can go on meanwhile.`));
  } else if (pipelineState && !stages.describe) {
    notice.append(icon("spark"), element("p", "The local AI is switched off in pixeltrace.yaml, so it drafts no missing text."));
  } else notice.hidden = true;
  return notice;
}

function textField(group, field, label, change) {
  const found = group.details[field];
  const input = element(field === "title" ? "input" : "textarea");
  if (field !== "title") input.rows = 2;
  input.maxLength = {title: 160, alt_text: 300, caption: 1000}[field];
  input.value = found?.value || "";
  input.placeholder = aiWriting(group) ? "The local AI is still working on this photo" : `No ${label.toLowerCase()} found`;
  const source = element("small", "", "guide-source");
  // What the AI would write, where another text is in use.
  const idea = group.drafts[field];
  const offer = element("button", "", "guide-offer");
  offer.type = "button";
  offer.append(icon("spark"), element("span", idea || ""), element("strong", "Use"));
  offer.setAttribute("aria-label", `Use the AI ${label.toLowerCase()}: ${idea}`);
  const set = value => { input.value = value; confirmTouched = true; update(); };
  offer.addEventListener("click", () => { set(idea); change(); });
  function update() {
    const empty = !input.value.trim();
    input.classList.toggle("guide-empty", empty);
    offer.hidden = !idea || input.value.trim() === idea;
    source.textContent = empty ? "Missing" : input.value === idea && !found?.draft ? "AI draft, please check" : input.value !== (found?.value || "") ? "Changed by you"
      : found.draft ? `${found.source}, please check` : `From ${found.source.replace(/^(File|Website|Photo)/, word => word.toLowerCase())}`;
  }
  input.addEventListener("input", () => { confirmTouched = true; update(); change(); });
  update();
  const row = element("div", "", "guide-field");
  row.append(labeled(label, input), source, offer);
  return {field, input, row, set, changed: () => input.value !== (found?.value || "") || Boolean(found?.draft)};
}

function aiWriting(group) {
  const stages = pipelineState?.stages || {};
  return !Object.keys(group.drafts).length && ["describe", "seo"].some(name => stages[name]?.state === "running");
}

/* Tags as chips: remove one with a click, add one with Enter or a comma. */
function tagField(group) {
  const tags = [...group.tags];
  const before = JSON.stringify(tags);
  const row = element("div", "", "guide-field");
  const box = element("div", "", "guide-tags");
  const input = element("input");
  input.maxLength = 40;
  input.placeholder = "Add a tag";
  input.setAttribute("aria-label", "Add a tag");
  const note = element("small", "", "guide-source");
  function add() {
    for (const tag of input.value.split(",").map(item => item.trim()).filter(Boolean)) {
      if (tags.length < 12 && !tags.some(item => item.toLowerCase() === tag.toLowerCase())) tags.push(tag);
    }
    input.value = "";
  }
  function draw() {
    const chips = tags.map(tag => {
      const chip = button(tag, () => { tags.splice(tags.indexOf(tag), 1); confirmTouched = true; draw(); input.focus(); });
      chip.className = "guide-tag";
      chip.append(element("span", "×"));
      chip.setAttribute("aria-label", `Remove the tag ${tag}`);
      return chip;
    });
    box.replaceChildren(...chips, input);
    note.textContent = tags.length >= 12 ? "12 tags are the limit" : tags.length ? "" : aiWriting(group) ? "The local AI is still working on this photo" : "No tags yet";
  }
  input.addEventListener("input", () => { confirmTouched = true; if (input.value.includes(",")) { add(); draw(); input.focus(); } });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      add();
      draw();
      input.focus();
    } else if (event.key === "Backspace" && !input.value && tags.length) {
      tags.pop();
      confirmTouched = true;
      draw();
      input.focus();
    }
  });
  draw();
  row.append(element("span", "Tags", "guide-label"), box, note);
  return {row, tags, read: () => { add(); return tags; }, changed: () => JSON.stringify(tags) !== before};
}

function renderConfirm() {
  const page = confirmPageData;
  if (!page.bucket) {
    const waiting = workingStage(pipelineState) && guideTotals.to_confirm;
    const unsorted = guideTotals.to_sort;
    workspace.replaceChildren(guideHeader("Confirm details"), waiting ? progressPanel()
      : unsorted ? guideDone("Approve photos first", `Only photos you approved in step 2 come here. ${amount(unsorted, "photo")} ${unsorted === 1 ? "is" : "are"} waiting there.`,
        goTo("sort", "Go to sort copies"))
      : guideDone("Nothing left to confirm", "Every approved photo has been confirmed.", goTo("export", "Continue to export")));
    return;
  }
  const special = confirmLeads[page.bucket];
  const current = page.buckets.find(item => item.id === page.bucket);
  const mainPlaces = page.places.filter(entry => entry.type === "trek");
  // Without a places list there is nothing to choose, so the page is only about the text.
  const intro = !mainPlaces.length ? guideHeader("Check the text of your photos",
    "Fill in what is missing. The text goes to every size of the photo.")
    : guideHeader(special ? current.name : `Are these all ${current.name}?`,
    `${special || "Untick any photo that doesn't belong."} Fill in what is missing. The text goes to every size of the photo.`);
  const chips = bucketChips(page.buckets, page.bucket, showConfirm, "Photos to confirm");
  // Photos set aside do not share a place, so none of them starts selected.
  const selected = new Set(page.bucket === "aside" ? [] : page.groups.map(group => group.id));
  const trek = selectOptions([...(page.bucket === "conflict" ? [["choose", "Choose…"]] : []), ["", "No place"], ...mainPlaces.map(entry => [entry.id, entry.name])], page.bucket === "conflict" ? "choose" : special ? "" : page.bucket);
  trek.addEventListener("change", () => { confirmTouched = true; update(); });
  const list = element("div", "", "guide-confirm");
  const cards = page.groups.map(group => {
    const card = element("article", "", "guide-photo");
    const toggle = button("", () => {
      confirmTouched = true;
      if (selected.has(group.id)) selected.delete(group.id);
      else selected.add(group.id);
      update();
    });
    toggle.className = "guide-toggle";
    toggle.setAttribute("aria-label", `Include ${fileTitle(group.original_file)}`);
    const mark = element("span", "", "guide-check");
    mark.append(icon("check"));
    toggle.append(picture(group, group.original_file, true, 640), mark);
    const main = group.members.find(item => item.path === group.original_file);
    toggle.classList.toggle("is-upright", main.height > main.width);
    const side = element("div", "", "guide-photo-side");
    const fields = element("div", "", "guide-fields");
    const texts = [["title", "Name"], ["alt_text", "Alt text"], ["caption", "Caption"]]
      .map(([field, label]) => textField(group, field, label, () => update()));
    const tags = tagField(group);
    const facts = [group.details.taken && `Taken ${group.details.taken.value}`, group.details.camera?.value, group.details.place?.value,
      group.sizes.length > 1 && `Used for all ${group.sizes.length} sizes and copies`].filter(Boolean);
    const more = button("More details", () => openGroup(group.id));
    more.className = "guide-more";
    const reject = button("Reject", () => settleCard({node: card, controls: [reject], group, removed: () => {
      selected.delete(group.id);
      cards.splice(cards.findIndex(item => item.group.id === group.id), 1);
      page.groups = page.groups.filter(item => item.id !== group.id);
      if (cards.length) update();
      else showConfirm();
    }}, "/api/guide/reject", {items: [{group_id: group.id, signature: group.signature}]}, "Rejected. It stays out of your report and is on the delete list."));
    reject.classList.add("danger");
    const actions = element("div", "", "guide-pick-actions");
    actions.append(reject, more);
    side.append(toggle, ...facts.map(fact => element("p", fact, "muted")), actions);
    fields.append(...texts.map(text => text.row), tags.row);
    card.append(side, fields);
    list.append(card);
    return {group, card, toggle, texts, tags};
  });
  const approve = button("", () => send("confirm"), true);
  const all = button("", () => {
    confirmTouched = true;
    if (selected.size) selected.clear();
    else for (const group of page.groups) selected.add(group.id);
    update();
  });
  // One click for the names, because a name from a file often says little.
  const names = button("Use all AI names", () => {
    for (const {group, texts} of cards) if (selected.has(group.id) && group.drafts.title) texts[0].set(group.drafts.title);
    update();
  });
  const note = element("span", "", "muted");
  function update() {
    names.hidden = !cards.some(({group, texts}) => selected.has(group.id) && group.drafts.title
      && texts[0].input.value.trim() !== group.drafts.title);
    let gaps = 0;
    for (const {group, card, toggle, texts} of cards) {
      const on = selected.has(group.id);
      toggle.setAttribute("aria-pressed", String(on));
      card.classList.toggle("guide-skipped", !on);
      gaps += on && texts.some(text => !text.input.value.trim());
    }
    const undecided = trek.value === "choose";
    const name = trek.value ? ` as ${place(trek.value)}` : mainPlaces.length ? " without a place" : "";
    approve.textContent = undecided ? "Choose a place first" : `Confirm ${amount(selected.size, "photo")}${name}`;
    approve.disabled = undecided || !selected.size;
    all.textContent = selected.size ? "Select none" : "Select all";
    const left = page.groups.length - selected.size;
    note.textContent = [gaps && `${amount(gaps, "selected photo")} still ${gaps === 1 ? "has" : "have"} missing text.`,
      left && page.bucket !== "aside" && `${amount(left, "photo")} will be set aside for later.`].filter(Boolean).join(" ");
  }
  async function send(kind) {
    const chosen = cards.filter(({group}) => selected.has(group.id));
    await run([approve, all], async () => {
      const {result} = await jsonPost("/api/guide/confirm", {action: kind, trek: trek.value || null,
        items: chosen.map(({group, texts, tags}) => ({group_id: group.id, version: group.version,
          ...(tags.read() && tags.changed() ? {tags: tags.tags} : {}),
          texts: Object.fromEntries(texts.filter(text => text.changed()).map(text => [text.field, text.input.value]))}))});
      const before = new Set(setAside);
      for (const group of page.groups) {
        if (selected.has(group.id)) setAside.delete(group.id);
        else if (kind === "confirm") setAside.add(group.id);
      }
      saveSetAside();
      message.replaceChildren(element("span", `${amount(chosen.length, "photo")} ${kind === "confirm" ? "confirmed" : "rejected"}.`),
        undoButton(result, before, page.bucket));
      await showConfirm(page.bucket);
      scrollTo(0, 0);
    });
  }
  update();
  const chooser = labeled("Place", trek);
  chooser.classList.add("guide-trek");
  const footer = guideFooter(mainPlaces.length && chooser, approve, all, names, note);
  footer.classList.add("guide-sticky");
  workspace.replaceChildren(intro, aiNotice(), chips, list, footer);
}

function undoButton(items, asideBefore, bucket) {
  const undo = button("Undo", async () => {
    undo.disabled = true;
    try {
      await jsonPost("/api/guide/confirm", {action: "undo", items});
      setAside.clear();
      for (const id of asideBefore) setAside.add(id);
      saveSetAside();
      message.textContent = "Undone.";
      if (viewed === "confirm" && !detail) await showConfirm(bucket);
      else if (viewed === "export") showExport();
    } catch (error) {
      message.textContent = error.message;
    }
  });
  return undo;
}

/* Step 4 */

function exportLink(label, format, primary) {
  const link = element("a", label, `guide-download${primary ? " primary" : ""}`);
  link.href = `/api/export?format=${format}`;
  link.setAttribute("download", "");
  return link;
}

async function showExport() {
  const requestId = ++guideRequest;
  if (!copiesReady(pipelineState)) return showWaiting("Export");
  try {
    const {total} = await request("/api/approved?offset=0");
    if (viewed !== "export" || detail || requestId !== guideRequest) return;
    const page = [guideHeader("Export", total ? `${amount(total, "photo")} confirmed and ready to download. Each size gets the name, alt text and caption of its main photo.` : "")];
    if (total) {
      page.push(guideFooter(exportLink("Spreadsheet, one row per photo", "csv", true),
        exportLink("Spreadsheet, every size", "sizes"), exportLink("JSON", "json"),
        button("See approved photos", () => showLibrary("approved"))));
    } else {
      page.push(guideDone("No confirmed photos yet", "Confirm some photos first, then download them here.",
        goTo("confirm", "Go to confirm details")));
    }
    if (total && guideTotals.to_confirm) {
      const rest = element("section", "", "panel guide-optional");
      rest.append(element("h2", `${amount(guideTotals.to_confirm, "photo")} still to confirm`),
        element("p", "You can download now and come back to these later.", "muted"),
        goTo("confirm", "Continue confirming", false));
      page.push(rest);
    }
    if (guideTotals.rejected) {
      const rejected = element("section", "", "panel guide-optional");
      rejected.append(element("h2", `${amount(guideTotals.rejected, "rejected photo")} on the delete list`),
        element("p", "The list names every file and size, its web address, its ID on your website and the pages that still use it. PixelTrace deletes nothing.", "muted"),
        guideFooter(exportLink("Download delete list", "rejected"), button("See rejected photos", () => openStep("rejected"))));
      page.push(rejected);
    }
    workspace.replaceChildren(...page);
  } catch (error) {
    if (viewed === "export" && !detail && requestId === guideRequest) {
      showWaiting("Export");
      message.textContent = error.message;
    }
  }
}

/* Live updates */

function updateSteps() {
  const ready = copiesReady(pipelineState);
  const working = workingStage(pipelineState);
  const line = (count, one, many = one) => count == null ? "" : count ? `${count.toLocaleString()} ${count === 1 ? one : many}` : "";
  const texts = {
    add: line(pipelineState?.discovered, "file", "files"),
    sort: !ready ? "" : line(guideTotals.to_sort, "to approve") || (guideTotals.to_sort === 0 ? "All approved" : ""),
    confirm: !ready ? "" : line(guideTotals.to_confirm, "to confirm") || (guideTotals.approved ? "All confirmed" : ""),
    export: line(guideTotals.approved, "ready"),
  };
  for (const [name, tab] of Object.entries(guideTabs)) {
    tab.querySelector(".step-count").textContent = texts[name];
    if (name === "add") pipelineTab.querySelector(".step-count").textContent = working
      ? `${amount(Object.values(pipelineState.stages).filter(stage => stage.state === "running" && !stage.waiting_for_input).length, "agent")} working` : "All agents done";
    const done = {add: ready && pipelineState?.discovered > 0, sort: ready && guideTotals.to_sort === 0,
      confirm: ready && guideTotals.to_sort === 0 && guideTotals.to_confirm === 0 && guideTotals.approved > 0, export: false}[name];
    tab.classList.toggle("step-done", Boolean(done));
  }
}

// The pages load at once after an update, but the Python part keeps running the old code until a restart.
function showRestart(status) {
  const old = document.querySelector(".guide-restart");
  if (status.restart === false) {
    old?.remove();
    return false;
  }
  if (!old) {
    const banner = element("section", "", "panel guide-restart");
    banner.append(element("h2", "Restart PixelTrace"), element("p",
      "PixelTrace was updated, but the old version is still running. Press Ctrl+C in its terminal window, start it again, then reload this page."));
    workspace.before(banner);
  }
  // The old version has no data for the new pages.
  if (!detail) workspace.replaceChildren();
  return true;
}

function updateGuide(status, {initial, runFinished, groupFinished}) {
  const before = {...guideTotals};
  for (const name of ["to_sort", "to_confirm", "approved", "rejected"]) {
    if (status[name] != null) guideTotals[name] = status[name];
  }
  updateSteps();
  if (showRestart(status)) return;
  if (initial && !guideOpened) {
    guideOpened = true;
    if (!detail && viewed === "pending") renderPipeline();
    return;
  }
  if (!guideViews.includes(viewed) || detail) return;
  fillProgress(workspace.querySelector(".guide-progress"));
  const notice = workspace.querySelector(".guide-ai-notice");
  if (notice && !saving) notice.replaceWith(aiNotice());
  if (viewed === "add") {
    const next = workspace.querySelector(".guide-next");
    const replacement = addNext();
    if (next && next.textContent !== replacement.textContent) next.replaceWith(replacement);
    return;
  }
  if (saving) return;
  const waitingPage = workspace.querySelector(".guide-progress");
  const refreshNow = groupFinished || runFinished || (waitingPage && copiesReady(status));
  if (viewed === "sort" && refreshNow && !sortTouched) showSort();
  if (viewed === "confirm" && !confirmTouched && (refreshNow || !workspace.querySelector(".guide-confirm") &&
      before.to_confirm !== guideTotals.to_confirm)) showConfirm();
  if (viewed === "export" && (refreshNow || before.approved !== guideTotals.approved)) showExport();
}

for (const [name, tab] of Object.entries(guideTabs)) tab.addEventListener("click", () => showGuide(name));
for (const tab of document.querySelectorAll("[data-guide]")) tab.addEventListener("click", () => showGuide(tab.dataset.guide));
