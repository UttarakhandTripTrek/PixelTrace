const reviewFilterLabels = {
  trek: "Place", category: "Review status", grouping: "Grouping",
  light: "Light", time_of_day: "Time of day", season: "Season", tag: "Reviewer tag", seo_tag: "SEO tag",
};
const reviewLabels = {
  suggested: "Suggested", conflict: "Conflicting clues", unsure: "Possible copy", unknown: "Unknown",
  confirmed: "Confirmed group", possible: "Possible copy", single: "Single photo",
  approve: "Approved", correct: "Corrected", reject: "Rejected", skip: "Skipped",
};
const reviewQueries = {pending: {}, reviewed: {}, rejected: {}, search: {}};

function openRejected() {
  selectView("rejected");
  refresh();
}
let reviewPage;
let reviewRequest = 0;
let searchTimer;
const reviewSelection = new Map();

function nextReviewPhoto(id) {
  const photos = reviewPage?.groups || [];
  const index = photos.findIndex(group => group.id === id && !group.check_id);
  return index < 0 ? null : photos.slice(index + 1).find(group => !group.check_id);
}

function reviewLabel(key, value) {
  const published = reviewPage?.facet_labels?.[key]?.[value];
  if (published) return published;
  if (key === "trek") return value === "unknown" ? "Unknown place" : place(value);
  if (key === "tag" || key === "seo_tag") return value;
  const words = value.replaceAll("_", " ");
  return reviewLabels[value] || words[0].toUpperCase() + words.slice(1);
}

async function refresh(append = false, focus = "") {
  const view = viewed;
  const requestId = ++reviewRequest;
  const offset = append ? reviewPage.groups.length : 0;
  const filters = new URLSearchParams(reviewQueries[view]).toString();
  if (!append) reviewSelection.clear();
  try {
    const query = new URLSearchParams({view, offset, ...reviewQueries[view]});
    const [page, early] = await Promise.all([request(`/api/queue?${query}`),
      view === "rejected" ? request("/api/group/rejected") : Promise.resolve(null)]);
    if (viewed !== view || requestId !== reviewRequest || detail ||
        filters !== new URLSearchParams(reviewQueries[view]).toString()) return;
    state = {...state, places: page.places};
    page.earlyRejections = early?.copies || [];
    if (append) {
      const shown = new Set(reviewPage.groups.map(group => group.check_id || group.id));
      page.groups = [...reviewPage.groups, ...page.groups.filter(group => !shown.has(group.check_id || group.id))];
    }
    const active = workspace.contains(document.activeElement) ? document.activeElement : null;
    const control = active?.dataset.reviewControl || focus;
    const cursor = active?.dataset.reviewControl === "q" ? [active.selectionStart, active.selectionEnd] : null;
    reviewPage = page;
    renderQueue();
    if (control) {
      const field = workspace.querySelector(`[data-review-control="${control}"]`);
      field?.focus({preventScroll: true});
      if (cursor) field?.setSelectionRange(...cursor);
    }
  } catch (error) {
    if (requestId === reviewRequest) message.textContent = error.message;
  }
}

function updateReviewQuery(key, value) {
  const query = reviewQueries[viewed];
  if (value) query[key] = value;
  else delete query[key];
  refresh(false, key);
}

function photoSearchInput(page) {
  const view = viewed;
  const search = element("input");
  search.type = "search";
  search.placeholder = "Try winter, Har Ki Dun, or confirmed group";
  search.value = reviewQueries[view].q || "";
  search.dataset.reviewControl = "q";
  const suggestions = element("datalist");
  suggestions.id = "photo-search-suggestions";
  for (const label of [...new Set(Object.values(page.facet_labels || {}).flatMap(Object.values))].sort()) {
    const option = element("option");
    option.value = label;
    suggestions.append(option);
  }
  search.setAttribute("list", suggestions.id);
  search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    if (search.value) reviewQueries[view].q = search.value;
    else delete reviewQueries[view].q;
    searchTimer = setTimeout(() => {
      if (viewed === view && !detail) refresh(false, "q");
    }, 250);
  });
  const field = labeled("Search photos", search);
  field.classList.add("review-search");
  field.append(suggestions);
  return field;
}

function reviewFilters(page) {
  const query = reviewQueries[viewed];
  const filters = element("div", "", "review-filters");
  for (const [key, label] of Object.entries(reviewFilterLabels)) {
    const options = (page.facets[key] || []).map(value => [value, reviewLabel(key, value)]);
    const select = selectOptions([["", "All"], ...options], query[key]);
    select.dataset.reviewControl = key;
    select.addEventListener("change", () => updateReviewQuery(key, select.value));
    filters.append(labeled(label, select));
  }
  const grouping = selectOptions([["", "None"], ["trek", "Place"], ["category", "Review status"]], query.group_by);
  grouping.dataset.reviewControl = "group_by";
  grouping.addEventListener("change", () => updateReviewQuery("group_by", grouping.value));
  filters.append(labeled("Group by", grouping));
  return filters;
}

function reviewCardTags(group) {
  const query = reviewQueries[viewed];
  const groups = [
    ["Photo details", ["trek", "season", "light", "time_of_day"]],
    ["Reviewer tags", ["tag"]],
    ["SEO tags", ["seo_tag"]],
  ].map(([heading, keys]) => ({
    heading,
    tags: keys.flatMap(key => (group.facets[key] || [])
      .filter(value => value !== "unknown" || key === "tag" || key === "seo_tag")
      .map(value => ({key, value}))),
  }));
  const tags = groups.flatMap(section => section.tags);
  if (!tags.length) return null;
  const previewOrder = ["trek", "tag", "season", "light", "time_of_day", "seo_tag"];
  const visible = new Set([
    ...tags.filter(({key, value}) => query[key] === value),
    ...previewOrder.flatMap(key => tags.filter(tag => tag.key === key)),
  ]);
  const preview = new Set([...visible].slice(0, 2));
  function chip({key, value}) {
    const label = reviewLabel(key, value);
    const item = button(label, () => {
      if (viewed === "search") updateReviewQuery("q", [query.q, label].filter(Boolean).join(" "));
      else updateReviewQuery(key, value);
    });
    item.title = `${reviewFilterLabels[key]}: ${label}`;
    return item;
  }
  const container = element("div", "", "review-tag-summary");
  const compact = element("div", "", "review-tags");
  compact.append(...[...preview].map(chip));
  container.append(compact);
  const remaining = tags.length - preview.size;
  if (remaining) {
    const details = element("details", "", "review-tag-details");
    const more = `+${remaining} more ${remaining === 1 ? "tag" : "tags"}`;
    const summary = element("summary", more);
    details.addEventListener("toggle", () => { summary.textContent = details.open ? "Show fewer tags" : more; });
    details.append(summary);
    for (const {heading, tags: sectionTags} of groups) {
      const others = sectionTags.filter(tag => !preview.has(tag));
      if (!others.length) continue;
      const row = element("div", "", "review-tags");
      row.append(...others.map(chip));
      details.append(element("p", heading, "review-tag-heading"), row);
    }
    container.append(details);
  }
  return container;
}

function reviewCard(group, onSelection) {
  const article = element("article", "", "card");
  const title = group.original_file.split("/").at(-1);
  const open = button("", event => group.check_id ? openCheck(group) : openGroup(group.id, event.currentTarget));
  open.append(photoThumbnail(group, group.original_file), element("span", title));
  article.append(open);
  const status = [reviewLabel("category", group.facets.category[0]),
    ...group.facets.grouping.filter(value => value !== "single").map(value => reviewLabel("grouping", value))];
  article.append(element("p", [...new Set(status)].join(" · "), "review-card-status muted"));
  if (group.decision?.action === "reject" && group.decision.basis) {
    article.append(element("p", group.decision.basis, "review-card-status muted"));
  }
  const tags = reviewCardTags(group);
  if (tags) article.append(tags);
  if (onSelection && group.category === "suggested" && !group.check_id) {
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.checked = reviewSelection.has(group.id);
    checkbox.setAttribute("aria-label", `Select ${title} for approval`);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) reviewSelection.set(group.id, group);
      else reviewSelection.delete(group.id);
      onSelection();
    });
    article.append(labeled("Select for approval", checkbox));
  }
  return article;
}

async function openCheck(preview) {
  try {
    const {group} = await request(`/api/group/details?id=${encodeURIComponent(preview.id)}`);
    renderDetail({...group, check_id: preview.check_id, suggestion: preview.suggestion});
  } catch (error) {
    message.textContent = error.message;
  }
}

function approvalToolbar() {
  const approve = button("", () => {
    const selected = [...reviewSelection.values()];
    if (!window.confirm(`Approve ${selected.length} selected suggestions?`)) return;
    submit({batch: selected.map(group => ({group_id: group.id, version: group.version}))},
      `Approved ${selected.length} photos.`);
  }, true);
  const note = element("small", "", "muted");
  const toolbar = element("div", "", "toolbar");
  toolbar.append(approve, note);
  function update() {
    const selected = [...reviewSelection.values()];
    const trek = selected[0]?.suggestion?.trek;
    const page = selected[0]?.usage?.page_url;
    const compatible = selected.length <= 1 || selected.every(group => trek
      ? group.suggestion?.trek === trek
      : page && !group.suggestion?.trek && group.usage?.page_url === page);
    approve.textContent = `Approve ${selected.length} selected`;
    approve.disabled = !compatible || selected.length === 0 || selected.length > 20;
    note.textContent = !compatible ? "Select photos with the same suggested place or source page."
      : selected.length > 20 ? "Select up to 20 photos." : "";
    toolbar.hidden = !selected.length;
  }
  update();
  return {toolbar, update};
}

function renderQueue() {
  const page = reviewPage;
  const pending = viewed === "pending";
  const {toolbar, update} = approvalToolbar();
  const summary = element("p", `Showing ${page.groups.length} of ${page.total} matching photo groups`, "muted");
  summary.setAttribute("role", "status");
  const title = {pending: "Review photos", reviewed: "Reviewed photos", rejected: "Rejected photos", search: "Search photos"};
  workspace.replaceChildren(element("h1", title[viewed]));
  if (viewed === "rejected") workspace.append(earlyRejectedGallery(page.earlyRejections), element("h2", "Rejected in photo review"));
  workspace.append(photoSearchInput(page));
  if (viewed !== "search") workspace.append(reviewFilters(page));
  workspace.append(summary, toolbar);
  if (Object.keys(reviewQueries[viewed]).length) workspace.append(button("Clear filters", () => {
    reviewQueries[viewed] = {};
    refresh();
  }));
  if (!page.groups.length) {
    const empty = viewed === "rejected" ? "No photos have been rejected in photo review." : "No photos to show.";
    workspace.append(element("p", page.unfiltered ? "No photos match these filters." : empty, "muted"));
    return;
  }
  const groupBy = reviewQueries[viewed].group_by;
  const grids = [];
  let previous;
  let grid;
  for (const group of page.groups) {
    const bucket = groupBy ? group.facets[groupBy][0] : "";
    if (bucket !== previous) {
      if (groupBy) workspace.append(element("h2", reviewLabel(groupBy, bucket), "review-section"));
      grid = element("div", "", "grid review-grid");
      workspace.append(grid);
      grids.push(grid);
      previous = bucket;
    }
    grid.append(reviewCard(group, pending ? update : null));
  }
  if (grids.length) enterCards(grids[0]);
  if (page.groups.length < page.total) {
    const more = button("Load more", async () => {
      more.disabled = true;
      await refresh(true, "more");
      more.disabled = false;
    });
    more.dataset.reviewControl = "more";
    workspace.append(more);
  }
}

function earlyRejectedGallery(copies) {
  const section = element("section", "", "early-rejections");
  section.append(element("h2", "Rejected before approval"));
  if (!copies.length) section.append(element("p", "No copies have been rejected in Grouping.", "muted"));
  const grid = element("div", "", "grid review-grid");
  for (const copy of copies) {
    const card = element("article", "", "card");
    card.append(picture({id: copy.group_id}, copy.path, true), element("strong", copy.path.split("/").at(-1)),
      element("p", `Rejected in favour of ${copy.main_path.split("/").at(-1)}`, "muted"));
    if (copy.main_group) card.append(button("Open main photo", () => openGroup(copy.main_group)));
    grid.append(card);
  }
  section.append(grid);
  return section;
}

function reviewTagEditor(group) {
  const form = element("form", "", "review-tag-editor");
  const input = element("input");
  input.type = "text";
  input.value = (group.tags || []).join(", ");
  input.placeholder = "e.g. Homepage, Needs owner review";
  const save = element("button", "Save tags");
  save.type = "submit";
  form.append(labeled("Reviewer tags (comma separated)", input), save);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    save.disabled = true;
    try {
      const {result} = await jsonPost("/api/review/tags", {
        group_id: group.id, signature: group.signature, tags: input.value.split(",").map(tag => tag.trim()).filter(Boolean),
      });
      input.value = result.join(", ");
      message.textContent = "Tags saved.";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });
  return form;
}
