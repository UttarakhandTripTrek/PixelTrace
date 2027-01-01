function groupingReasons(match) {
  const percent = `${((match.score ?? match.match_score) * 100).toFixed(1)}%`;
  return ({
    sha256: ["Identical file contents", "Matching SHA-256 fingerprint"],
    identical_pixels: ["Identical full-resolution pixels after applying image orientation"],
    wordpress_attachment_metadata: ["Size made by the website", "Your website data lists it as a size of this photo"],
    generated_size: ["Smaller size of the main photo", "The filename, dimensions and picture all match"],
    perceptual_hash_and_pixels: ["Similar perceptual fingerprints", "Consistent aspect ratio", `${percent} of resized pixels agreed`],
    local_features_and_aligned_pixels: ["Matching visual features across the photo", `${percent} of aligned pixels agreed`],
    reproduced_jpeg: ["Re-encoding the other file reproduced every decoded pixel"],
    reproduced_jpeg_crop: ["Cropping and re-encoding the other file reproduced every decoded pixel"],
    alignment_needs_review: ["Matching features aligned the photos", `${percent} of aligned pixels agreed`,
      "The alignment did not meet all automatic grouping checks"],
    different_pixels_need_review: ["Similar pixels with visible differences to review"],
    crop_needs_review: ["Possible crop with visible differences to review"],
    visual_similarity: ["Similar appearance", `${percent} visual similarity`],
    distinct_by_review: ["A reviewer saved a keep choice for these images"],
    limited_feature_overlap: [`${percent} of matched features agreed with the alignment`, "Matching features covered too little of the photo"],
    projection_outside_original: [`${percent} of matched features agreed with the alignment`, "Aligned boundaries extended outside the candidate"],
    wordpress_filename_needs_review: ["Filename looks like a size made by the website", "Pixel checks did not confirm the match"],
    multiple_confirmed_candidates: ["Visual checks matched multiple possible originals", "A reviewer needs to choose the original"],
    manual_review: ["Membership set by a reviewer"],
    reviewed_group: ["Grouped under the main photo selected by a reviewer"],
  })[match.match_method || match.method] || [];
}

function reasonList(reasons) {
  const list = element("ul", "", "grouping-reasons");
  for (const reason of reasons) list.append(element("li", reason));
  return list;
}

function groupingStatus(label, kind, description = "") {
  const status = element("span", "", `grouping-status ${kind}`);
  status.append(icon(kind === "confirmed" ? "copies" : "check"), element("strong", label));
  if (description) status.append(element("span", description, "grouping-status-detail"));
  return status;
}

function duplicateButton(title, group, source, target) {
  const control = action(title, "copies", async () => {
    control.disabled = true;
    if (await changeMembership(group, source, "duplicate", target)) control.lastChild.textContent = "Duplicate queued";
    else control.disabled = false;
  });
  return control;
}

function comparisonWipe(pair) {
  const tool = element("details", "", "wipe-tool");
  tool.append(element("summary", "Compare with wipe"));
  tool.addEventListener("toggle", () => {
    if (!tool.open) return;
    const frame = element("div", "", "wipe-frame");
    const slider = element("input");
    slider.type = "range";
    slider.value = "50";
    const update = () => frame.style.setProperty("--wipe", `${slider.value}%`);
    update();
    slider.addEventListener("input", update);
    frame.append(picture({id: pair.candidate_group}, pair.candidate, true, 640),
      picture({id: pair.source_group}, pair.path, true, 640), element("span", "", "wipe-divider"));
    const divider = frame.lastChild;
    divider.setAttribute("aria-hidden", "true");
    tool.append(frame, labeled("Left image coverage", slider));
  }, {once: true});
  return tool;
}

function possibleCopyCard(pair) {
  const card = element("article", "", "panel grouping-pair");
  const photos = element("div", "", "photo-pair");
  for (const [id, path] of [[pair.source_group, pair.path], [pair.candidate_group, pair.candidate]]) {
    const open = button("", () => openGroup(id));
    open.append(picture({id}, path, true), element("span", path.split("/").at(-1)));
    photos.append(open);
  }
  card.append(photos, comparisonWipe(pair), reasonList(groupingReasons(pair)));
  const status = element("p", "", "grouping-choice-feedback");
  status.setAttribute("role", "status");
  const actions = element("div", "", "actions");
  const choices = {
    left: "Keep left",
    right: "Keep right",
    both: "Keep both",
  };
  const controls = Object.entries(choices).map(([choice, title]) => {
    const item = button(title, async () => {
      const buttons = [...actions.querySelectorAll("button")];
      for (const control of buttons) control.disabled = true;
      try {
        const saved = await jsonPost("/api/group/choose", {
          path: pair.path, candidate: pair.candidate,
          source_sha256: pair.source_sha256, candidate_sha256: pair.candidate_sha256, choice,
        });
        pair.choice = saved.choice;
        if (saved.choice === "both") {
          message.replaceChildren(groupingStatus("Keep both saved", "separate",
            "Both photos remain in separate groups."));
          if (viewed === "duplicates" && !detail) {
            const focusedOnPair = card.contains(document.activeElement) || document.activeElement === document.body;
            await showLibrary("duplicates", libraryOffset, true);
            if (focusedOnPair && viewed === "duplicates") document.querySelector("#similar-photos-heading")?.focus({preventScroll: true});
          }
        } else {
          updateChoice();
        }
      } catch (error) {
        status.textContent = error.message;
      } finally {
        for (const control of buttons) control.disabled = false;
      }
    });
    item.value = choice;
    if (choice === "both") item.classList.add("keep-both-action");
    return item;
  });
  function updateChoice() {
    for (const control of controls) control.setAttribute("aria-pressed", String(control.value === pair.choice));
    status.replaceChildren();
    if (pair.choice) status.append(groupingStatus(`${choices[pair.choice]} saved`, "separate"));
  }
  updateChoice();
  actions.append(...controls);
  if (pipelineState?.enabled) {
    actions.append(duplicateButton("Confirm as duplicate",
      {id: pair.source_group, signature: pair.signature}, pair.path, pair.candidate));
  }
  card.append(actions, status);
  return card;
}

function renderGrouping(result, offset) {
  const confirmed = element("section");
  confirmed.append(element("h2", `Photos with copies (${result.total})`));
  const grid = element("div", "", "grouping-pairs confirmed-groups");
  for (const group of result.groups) {
    grid.append(mainPhotoPicker(group));
  }
  confirmed.append(result.total ? grid : element("p", "No confirmed copies.", "muted"));
  const possible = element("section");
  const similarHeading = element("h2", `Similar photos (${result.possible_total})`);
  similarHeading.id = "similar-photos-heading";
  similarHeading.tabIndex = -1;
  possible.append(similarHeading);
  if (!result.possible_total) possible.append(element("p", "No similar pairs to review.", "muted"));
  const pairs = element("div", "", "grouping-pairs");
  for (const pair of result.possible_pairs) pairs.append(possibleCopyCard(pair));
  possible.append(pairs);
  function paging(section, start, total, go) {
    const controls = element("div", "", "toolbar");
    if (start > 0) controls.append(button("Previous page", () => go(Math.max(0, start - result.limit))));
    if (start + result.limit < total) controls.append(button("Next page", () => go(start + result.limit)));
    if (controls.childElementCount) section.append(controls);
  }
  paging(confirmed, offset, result.total, next => showLibrary("duplicates", next));
  paging(possible, possibleOffset, result.possible_total, next => {
    possibleOffset = next;
    showLibrary("duplicates", offset);
  });
  workspace.append(confirmed, possible);
}

function mainPhotoPicker(group) {
  const panel = element("article", "", "panel grouping-pair primary-picker");
  panel.append(element("h3", group.grouping_ready ? "Main photo selected" : "Choose the main photo"));
  if (group.members.some(member => member.relation !== "original" && member.match_method === "manual_review")) {
    panel.append(groupingStatus("Duplicate confirmed", "confirmed"));
  }
  const choices = element("div", "", "photo-pair");
  const automatic = group.members.every(member => ["original", "exact", "scaled"].includes(member.relation));
  const pending = element("p", group.grouping_ready
    ? (automatic ? "Picked automatically because the other files are identical or smaller. You can choose a different one."
      : "The other copies were rejected before approval.")
    : "Processing pauses here until you choose the main photo.", "muted");
  pending.setAttribute("role", "status");
  let main = group.grouping_ready ? group.original_file : null;
  const count = group.members.length - 1;
  const confirm = button(`Keep main and reject ${count} ${count === 1 ? "copy" : "copies"}`, async () => {
    const selected = main;
    confirm.disabled = true;
    saving = true;
    try {
      await jsonPost("/api/group/change", {group_id: group.id, signature: group.signature,
        path: selected, action: "select_main"});
      message.textContent = "Main photo saved. Other copies moved to Rejected before approval.";
      await settleChoice(controls.find(([path]) => path === selected)?.[1].parentElement, true);
      if (viewed === "duplicates" && !detail) await showLibrary("duplicates", libraryOffset);
    } catch (error) {
      pending.textContent = error.message;
    } finally {
      saving = false;
      update();
    }
  }, true);
  const controls = group.members.map(member => {
    const photo = element("div", "", "primary-choice");
    const name = member.path.split("/").at(-1);
    const pick = button("Use as main", () => { main = member.path; update(); });
    pick.setAttribute("aria-label", `Use as main: ${name}`);
    photo.append(picture(group, member.path, true), element("strong", name));
    const reasons = groupingReasons(member);
    if (member.relation !== "original" && reasons.length) photo.append(reasonList(reasons.slice(0, 2)));
    photo.append(pick);
    choices.append(photo);
    return [member.path, pick];
  });
  function update() {
    for (const [path, pick] of controls) {
      pick.setAttribute("aria-pressed", String(path === main));
      pick.textContent = path === main ? "Main photo" : "Use as main";
    }
    confirm.disabled = !main || (group.grouping_ready && main === group.original_file);
  }
  update();
  const actions = element("div", "", "actions");
  actions.append(confirm);
  if (group.grouping_ready && !detail) actions.append(button("Open main photo", () => openGroup(group.id)));
  if (pipelineState?.enabled && group.members.some(member => member.relation !== "original"
      && ["manual_review", "reviewed_group"].includes(member.match_method))) actions.append(reopenButton(group));
  panel.append(choices);
  if (group.members.length === 2) {
    const [left, right] = group.members;
    panel.append(comparisonWipe({source_group: group.id, candidate_group: group.id,
      path: left.path, candidate: right.path}));
  }
  panel.append(pending, actions);
  return panel;
}

