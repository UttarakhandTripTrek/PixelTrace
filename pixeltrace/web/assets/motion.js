function motionAllowed() {
  return !matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function enterCards(grid) {
  [...grid.children].slice(0, 4).forEach((card, index) => {
    card.classList.add("card-enter");
    card.style.setProperty("--enter-delay", `${index * 25}ms`);
  });
}

function photoThumbnail(group, path) {
  const frame = element("span", "", "photo-frame");
  const preview = picture(group, path, true, 48);
  preview.alt = "";
  preview.className = "photo-preview";
  const image = picture(group, path, true, 640);
  image.className = "photo-resolution";
  image.addEventListener("load", () => frame.classList.add("photo-loaded"), {once: true});
  image.addEventListener("error", () => frame.classList.add("photo-loaded"), {once: true});
  if (image.complete && image.naturalWidth) frame.classList.add("photo-loaded");
  frame.append(preview, image);
  const file = group.members?.find(member => member.path === path);
  const match = group.unsure_matches?.find(candidate => candidate.method === "visual_similarity");
  const pills = element("span", "", "photo-pills");
  if (file?.width && file.height) pills.append(element("span", `${file.width} × ${file.height}`));
  if (file?.has_gps) pills.append(element("span", "GPS"));
  if (Number.isFinite(match?.score)) pills.append(element("span", `DINOv2 ${Math.round(match.score * 100)}%`));
  if (pills.childElementCount) {
    pills.setAttribute("aria-hidden", "true");
    frame.append(pills);
  }
  return frame;
}

function transitionToPhoto(thumbnail, render) {
  if (!thumbnail?.complete || !thumbnail.naturalWidth || !motionAllowed()) {
    render(false);
    return;
  }
  const start = thumbnail.getBoundingClientRect();
  render(true);
  const photo = workspace.querySelector(".detail-image");
  if (!photo) return;
  const end = photo.getBoundingClientRect();
  if (!end.width || !end.height) return;
  const delta = `translate(${start.left - end.left}px, ${start.top - end.top}px) scale(${start.width / end.width}, ${start.height / end.height})`;
  photo.animate([{transform: delta, opacity: .84}, {transform: "none", opacity: 1}],
    {duration: 280, easing: "cubic-bezier(.22,1,.36,1)"});
}

async function acknowledgeDecision(action, group) {
  if (!motionAllowed() || !group || detail !== group || !["approve", "reject"].includes(action)) return;
  const frame = workspace.querySelector(".detail-image");
  await settleChoice(frame, action === "approve");
}

async function settleChoice(frame, keep) {
  if (!motionAllowed() || !frame) return;
  frame.classList.add(keep ? "decision-approved" : "decision-rejected");
  await frame.animate([
    {transform: "translateX(0)", opacity: 1, offset: 0},
    {transform: "translateX(0)", opacity: 1, offset: 0.42},
    {transform: `translateX(${keep ? 24 : -24}px)`, opacity: 0, offset: 1},
  ], {duration: 350, easing: "cubic-bezier(.16,1,.3,1)", fill: "forwards"}).finished.catch(() => {});
}

const shownCounts = new Map();

function rollingCount(key, value, tag = "span") {
  const readout = element(tag, "", "rolling-count");
  const digit = element("span", String(value ?? "—"));
  if (shownCounts.has(key) && shownCounts.get(key) !== value && Number.isFinite(value)) digit.className = "digit-enter";
  shownCounts.set(key, value);
  readout.append(digit);
  return readout;
}
