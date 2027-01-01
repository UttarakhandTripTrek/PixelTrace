const workspace = document.querySelector("#workspace");
const message = document.querySelector("#message");
const pendingTab = document.querySelector("#pending-tab");
const reviewedTab = document.querySelector("#reviewed-tab");
const pipelineTab = document.querySelector("#pipeline-tab");
const fields = [
  ["trek", "Main place"], ["camera_location", "Camera location"], ["subject", "Subject"],
];
let state;
let viewed = "pending";
let detail = null;
let saving = false;
let pipelineState;
let selectedStage;

const stageNames = {scan: "Inventory", group: "Grouping", evidence: "Evidence", label: "Labelling",
  describe: "Description", seo: "SEO", review: "Your review"};
const toolNames = {get_evidence: "Read photo clues", get_post_context: "Read page context",
  lookup_place: "Look up a place", describe_scene: "Inspect the image",
  find_similar_verified: "Search verified references", submit: "Submit a suggestion"};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(text, click, primary = false) {
  const node = element("button", text, primary ? "primary" : "");
  node.type = "button";
  node.addEventListener("click", click);
  return node;
}
function picture(group, path, lazy = false, size = null) {
  const image = element("img");
  image.src = `/api/image/${group.id}?path=${encodeURIComponent(path)}${size ? `&size=${size}` : ""}`;
  image.alt = path.split("/").at(-1);
  if (lazy) {
    image.loading = "lazy";
    image.decoding = "async";
  }
  return image;
}
function place(id) {
  return state.places.find(entry => entry.id === id)?.name || "Unknown";
}
function chosenLabels(group) {
  return group.decision || group.suggestion || {};
}
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
function openReview() {
  selectView("pending");
  refresh();
}

async function openArrival(path) {
  try {
    const result = await request(`/api/group?path=${encodeURIComponent(path)}`);
    state = {...state, places: result.places};
    selectView("pending");
    renderDetail(result.group);
  } catch (error) {
    message.textContent = error.message;
  }
}

async function submit(payload, successMessage) {
  if (saving) return;
  const current = detail;
  const view = viewed;
  const next = view === "pending" && current && !payload.check_id && ["approve", "reject"].includes(payload.action)
    ? nextReviewPhoto(current.id) : null;
  saving = true;
  try {
    const data = await request("/api/decision", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    message.textContent = data.result.practice
      ? (data.result.approved_wrong_suggestion ? "This was a review check. The suggested place was incorrect."
        : "Review check completed.")
      : successMessage;
    if (!data.result.practice) await acknowledgeDecision(payload.action, current);
    if (viewed !== view || detail !== current) return;
    detail = null;
    if (next && await openGroup(next.id)) return;
    backFromDetail();
  } catch (error) {
    message.textContent = error.message;
  } finally {
    saving = false;
  }
}
function labeled(label, input) {
  const wrapper = element("label", "", "field");
  wrapper.append(element("span", label), input);
  return wrapper;
}
function selectOptions(options, current) {
  const select = element("select");
  for (const [id, title] of options) {
    const option = element("option", title);
    option.value = id;
    select.append(option);
  }
  select.value = current || "";
  return select;
}
function renderDetail(group, morph = false) {
  detail = group;
  workspace.replaceChildren();
  const navigation = element("div", "", "toolbar");
  navigation.append(button("Back to photos", backFromDetail),
    element("span", group.original_file, "photo-path muted"));
  workspace.append(navigation);
  if (!group.grouping_ready && group.members.length > 1 && !group.check_id) {
    workspace.append(mainPhotoPicker(group));
    navigation.querySelector("button").focus();
    return;
  }
  const layout = element("div", "", morph ? "detail" : "detail inspector-enter");
  const gallery = element("div");
  const large = picture(group, group.original_file);
  large.className = "detail-image";
  if (morph) large.classList.add("morph-target");
  gallery.append(large);
  if (group.members.length > 1 && viewed === "duplicates") {
    const copies = element("div", "", "copies");
    for (const member of group.members) {
      const pick = button("", () => {
        large.src = picture(group, member.path).src;
        large.alt = member.path;
        updateContent(member.path);
      });
      pick.append(picture(group, member.path, true),
        element("span", `${member.path.split("/").at(-1)} · ${member.relation === "original" ? "Main" : "Rejected copy"}`));
      copies.append(pick);
    }
    gallery.append(copies);
  }
  if (group.approved_data) {
    const metadata = element("details", "", "panel library-panel");
    metadata.append(element("summary", "Photo metadata and provenance"),
      element("pre", JSON.stringify(group.approved_data, null, 2)));
    gallery.append(metadata);
  }
  const panel = element("div", "", "panel");
  panel.append(element("h2", group.decision ? "Review decision" : "Suggested places"));
  if (!group.check_id) panel.append(reviewTagEditor(group));
  const content = element("section", "", "photo-content");
  gallery.append(content);
  const updateContent = path => renderPhotoContent(content, group, path);
  updateContent(group.original_file);
  const labels = chosenLabels(group);
  const formFields = Object.fromEntries(fields.map(([id, title]) => {
    const options = [["", "Unknown"], ...state.places
      .filter(entry => (entry.type === "trek") === (id === "trek"))
      .map(entry => [entry.id, entry.name])];
    const select = selectOptions(options, labels[id]);
    panel.append(labeled(title, select));
    return [id, select];
  }));
  const basis = element("textarea");
  basis.placeholder = "Required when correcting a label";
  basis.maxLength = 1000;
  basis.value = group.decision?.basis || "";
  panel.append(labeled("Review basis", basis));
  const release = element("details");
  release.append(element("summary", "Public release settings"));
  const rights = selectOptions([["unknown", "Unknown"], ["owned", "Owned"], ["licensed", "Licensed"]],
    group.decision?.rights || "unknown");
  const people = selectOptions([["unknown", "Unknown"], ["none", "No recognizable people"],
    ["consented", "Consent obtained"], ["uncleared", "Consent missing"]], group.decision?.people || "unknown");
  const publicRelease = element("input");
  publicRelease.type = "checkbox";
  publicRelease.checked = Boolean(group.decision?.public_release);
  release.append(labeled("Rights", rights), labeled("People in photo", people),
    labeled("Clear for public release", publicRelease));
  panel.append(release);
  const verified = ["approve", "correct"].includes(group.decision?.action);
  const change = action => {
    const corrected = Object.fromEntries(fields.map(([field]) => [field, formFields[field].value || null]));
    const edited = fields.some(([field]) => corrected[field] !== (labels[field] || null));
    if (action === "approve" && edited) {
      message.textContent = verified ? "Use Update review details to save your edited places."
        : "Use Correct to save your edited places.";
      return;
    }
    submit({group_id: group.id, check_id: group.check_id, version: group.version, action,
      ...corrected, basis: basis.value, rights: rights.value, people: people.value,
      public_release: publicRelease.checked}, action === "undo" ? "Decision undone." : "Review saved.");
  };
  const actions = element("div", "", "actions");
  const shortcuts = [
    ["a", "Approve", "approve", Boolean(group.suggestion && fields.some(([field]) => group.suggestion[field]))],
    ["c", verified ? "Update review details" : "Correct", "correct", true],
    ["r", "Reject", "reject", true], ["s", "Skip", "skip", true], ["u", "Undo", "undo", group.can_undo],
  ];
  for (const [key, title, decision, enabled] of shortcuts) {
    const item = button(title, () => change(decision), key === "a");
    item.title = `Keyboard shortcut ${key.toUpperCase()}`;
    item.dataset.shortcut = key;
    item.disabled = !enabled;
    actions.append(item);
  }
  panel.append(actions);
  const clues = element("details");
  clues.open = Boolean(group.check_id);
  clues.append(element("summary", `Evidence (${group.clues.length})`));
  const list = element("ul", "", "clues");
  for (const clue of group.clues) {
    const item = element("li");
    const isSourceUrl = clue.source === "source_url" && /^https?:\/\//i.test(clue.raw_text);
    const text = element(isSourceUrl ? "a" : "div", clue.raw_text);
    if (isSourceUrl) {
      text.href = clue.raw_text;
      text.target = "_blank";
      text.rel = "noopener noreferrer";
    }
    item.append(element("strong", `${clue.source.replaceAll("_", " ")} · ${["context", "weak", "medium", "strong"][clue.strength]}`),
      text, element("small", clue.path, "muted"));
    list.append(item);
  }
  for (const match of group.unsure_matches) {
    const pair = element("div", "", "photo-pair");
    pair.append(picture({id: match.source_group}, match.path, true),
      picture({id: match.candidate_group}, match.candidate, true));
    const entry = element("li");
    entry.append(element("strong", "Possible copy · needs review"), pair, reasonList(groupingReasons(match)));
    if (pipelineState?.enabled && !group.check_id) {
      const source = match.source_group === group.id ? match.path : match.candidate;
      const target = match.source_group === group.id ? match.candidate : match.path;
      entry.append(duplicateButton("Mark as duplicate", group, source, target));
    }
    list.append(entry);
  }
  clues.append(list);
  panel.append(clues);
  layout.append(gallery, panel);
  workspace.append(layout);
  navigation.querySelector("button").focus();
}
pipelineTab.addEventListener("click", () => { selectedAgent = undefined; message.replaceChildren(); renderPipeline(); scrollTo(0, 0); });
pendingTab.addEventListener("click", openReview);
reviewedTab.addEventListener("click", () => { selectView("reviewed"); refresh(); });
document.addEventListener("keydown", event => {
  if (!detail || event.altKey || event.ctrlKey || event.metaKey ||
      ["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
  const key = event.key.toLowerCase();
  const target = [...workspace.querySelectorAll("button[data-shortcut]")]
    .find(item => item.dataset.shortcut === key && !item.disabled);
  if (target) {
    event.preventDefault();
    target.click();
  }
});
