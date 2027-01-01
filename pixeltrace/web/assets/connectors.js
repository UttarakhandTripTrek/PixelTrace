// Connectors: where the names, texts and pages of the photos come from.
const connectorsTab = document.querySelector("#connectors-tab");
const connectors = {
  wordpress: {name: "WordPress", icon: "pipeline", endings: [".sql", ".sql.gz", ".xml"],
    text: "A database export (.sql or .sql.gz), or the file from Tools › Export › All content (.xml)."},
  csv: {name: "Table (CSV)", icon: "copies", endings: [".csv", ".tsv"],
    text: "For any website, or to write the details yourself. One line for each photo, saved from Excel or Google Sheets."},
  online: {name: "Website address"},
  json: {name: "PixelTrace file (JSON)", icon: "evidence", endings: [".json"],
    text: "For any other CMS. A developer can write a small script that makes this file. docs/site-file.md explains it."},
};
let connectorRequest = 0;

async function showConnectors() {
  selectView("connectors");
  message.replaceChildren();
  const requestId = ++connectorRequest;
  const page = element("div", "", "connectors");
  page.append(guideHeader("Connectors",
    "Tell PixelTrace what your website already knows about your photos: names, alt text, captions and the pages that use them. Choose a file, and the agents do the rest."));
  workspace.replaceChildren(page);
  try {
    const current = await request("/api/website");
    if (viewed !== "connectors" || requestId !== connectorRequest) return;
    const result = element("div", "", "connector-result");
    const cards = element("div", "", "connector-cards");
    cards.append(...Object.keys(connectors).filter(key => connectors[key].endings).map(key => connectorCard(key, current, result)));
    page.append(connectorNow(current, result), result, element("h2", "Read from the internet"), addressForm(result),
      element("h2", "Or choose a file"), cards,
      element("p", "Your files stay on this computer. Only photos and their pages are kept from your file. Users, orders and comments are left out.", "muted"));
    followAddress(result);
  } catch (error) {
    if (viewed === "connectors" && requestId === connectorRequest) message.textContent = error.message;
  }
}

function connectorNow(current, result) {
  const panel = element("section", "", "panel connector-now");
  const text = element("div", "", "connector-text");
  panel.append(icon(current.from ? "check" : "match"), text);
  if (!current.from) {
    text.append(element("strong", "No website data is connected"),
      element("p", "PixelTrace works without it, but then it only knows the file names and camera data.", "muted"));
    return panel;
  }
  const counts = pipelineState?.stages.scan?.report?.wordpress;
  if (current.address) panel.append(button("Read again", () => readAddress(current.address, result)));
  text.append(element("strong", `Connected: ${connectors[current.connector].name}`), element("p", current.name));
  if (counts) text.append(element("p", `${amount(counts.matched_files, "file")} in your photo folder found in it.`, "muted"));
  if (current.from === "config") {
    text.append(element("p", "Set in pixeltrace.yaml. A file that you choose here is used instead.", "muted"));
    return panel;
  }
  panel.append(button(current.also_configured ? "Go back to the file in pixeltrace.yaml" : "Disconnect", async event => {
    event.currentTarget.disabled = true;
    await changeWebsite("/api/website/forget", {});
  }));
  return panel;
}

async function changeWebsite(path, payload) {
  try {
    await jsonPost(path, payload);
    selectView("pipeline");
    renderPipeline();
    message.textContent = path.endsWith("use") ? "Connected. The agents read your photos again with the new details. Your approvals stay."
      : "Changed. The agents read your photos again. Your approvals stay.";
  } catch (error) {
    message.textContent = error.message;
  }
}

function connectorCard(key, current, result) {
  const {name, icon: glyph, endings, text} = connectors[key];
  const card = element("section", "", "panel connector-card");
  const heading = element("h3", name);
  heading.prepend(icon(glyph));
  const file = element("input");
  file.type = "file";
  file.accept = [...endings, ...(key === "wordpress" ? [".gz"] : [])].join(",");
  file.hidden = true;
  file.setAttribute("aria-label", `${name} file`);
  const choose = action("Choose file", "folder", () => file.click(), key === (current.connector || "wordpress"));
  const actions = element("div", "", "actions");
  actions.append(choose, file);
  card.append(heading, element("p", text, "muted"), actions);
  if (key === "csv") {
    const link = element("a", "Get a table with your photos", "guide-download");
    link.href = "/api/website/template";
    link.setAttribute("download", "");
    actions.append(link);
  }
  file.addEventListener("change", () => {
    const [chosen] = file.files;
    file.value = "";
    if (chosen) checkWebsite(chosen, key, result);
  });
  return card;
}

function resultPanel(result, ...nodes) {
  message.replaceChildren();
  const panel = element("section", "", "panel connector-check");
  panel.append(...nodes);
  result.replaceChildren(panel);
}

function addressForm(result) {
  const form = element("form", "", "panel connector-address");
  const input = element("input");
  input.type = "text";
  input.inputMode = "url";
  input.autocomplete = "url";
  input.required = true;
  input.placeholder = "https://your-website.com";
  const submit = element("button", "Read website", "primary");
  submit.type = "submit";
  form.append(labeled("Address of a WordPress site, or the link of a JSON, CSV or export file", input), submit,
    element("p", "PixelTrace reads only what the website shows to everyone, and changes nothing there.", "muted"));
  form.addEventListener("submit", event => {
    event.preventDefault();
    readAddress(input.value.trim(), result);
  });
  return form;
}

async function readAddress(address, result) {
  try {
    await jsonPost("/api/website/online", {address});
    followAddress(result);
  } catch (error) {
    resultPanel(result, element("h2", "This address does not work"), element("p", error.message, "pipeline-error"));
  }
}

/* Reading goes on when you leave the page, so its state comes from the app. */
async function followAddress(result) {
  const requestId = ++connectorRequest;
  const title = element("h2", "Opening the website…");
  const bar = element("progress");
  bar.setAttribute("aria-label", "Progress");
  const stop = guideFooter(button("Stop", () => jsonPost("/api/website/stop", {})));
  while (result.isConnected && requestId === connectorRequest) {
    const job = await request("/api/website/online");
    if (!result.isConnected || requestId !== connectorRequest) return;
    if (job.status === "done") return resultPanel(result, ...foundWebsite(job.found, result));
    if (job.status === "error") {
      return resultPanel(result, element("h2", "This address does not work"), element("p", job.error, "pipeline-error"),
        element("p", "Nothing was changed.", "muted"));
    }
    if (job.status !== "running") return result.replaceChildren();
    const count = job.total ? ` ${job.done.toLocaleString()} of ${job.total.toLocaleString()}` : job.done ? ` ${job.done.toLocaleString()}` : "";
    title.textContent = `${job.text}…${count}`;
    if (job.total) {
      bar.max = job.total;
      bar.value = job.done;
    } else bar.removeAttribute("value");
    if (!title.isConnected) resultPanel(result, title, bar, stop);
    await new Promise(resolve => setTimeout(resolve, 700));
  }
}

async function checkWebsite(file, key, result, prefix = "") {
  const requestId = ++connectorRequest;
  const buttons = workspace.querySelectorAll(".connector-card button");
  const show = (...nodes) => resultPanel(result, ...nodes);
  if (!connectors[key].endings.some(ending => file.name.toLowerCase().endsWith(ending))) {
    show(element("h2", "This is another kind of file"),
      element("p", `${connectors[key].name} needs a file that ends in ${connectors[key].endings.join(", ")}.`));
    return;
  }
  for (const control of buttons) control.disabled = true;
  show(element("h2", `Reading ${file.name}…`), element("p", "A big export can take a minute. Nothing changes yet.", "muted"));
  result.scrollIntoView({block: "nearest"});
  try {
    const found = await request("/api/website/check", {method: "POST", body: file, headers: {
      "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(file.name),
      "X-Table-Prefix": encodeURIComponent(prefix)}});
    if (requestId === connectorRequest) show(...foundWebsite(found, result));
  } catch (error) {
    if (requestId !== connectorRequest) return;
    const parts = [element("h2", "This file needs a fix"), element("p", error.message, "pipeline-error"),
      element("p", "Nothing was changed.", "muted")];
    if (error.message.includes("table prefix")) {
      const input = element("input");
      input.type = "text";
      input.value = error.message.split(": ").at(-1).split(", ")[0];
      parts.push(labeled("Table prefix", input), button("Read again", () => checkWebsite(file, key, result, input.value.trim()), true));
    }
    show(...parts);
  } finally {
    for (const control of buttons) control.disabled = false;
  }
}

function foundWebsite(found, result) {
  const {filled} = found;
  const parts = [element("h2", found.matched ? `It knows ${found.matched.toLocaleString()} of your ${amount(found.files, "file")}`
    : "None of your photos is in this file")];
  const has = [[filled.title, "a name"], [filled.alt_text, "alt text"], [filled.caption, "a caption"], [filled.used_on, "a page that uses them"]]
    .filter(([count]) => count).map(([count, text]) => `${count.toLocaleString()} with ${text}`);
  parts.push(element("p", `${found.name} holds ${amount(found.photos, "photo")} and ${amount(found.pages, "page")}${has.length ? `: ${has.join(", ")}` : ""}.`));
  if (found.examples.length) {
    const list = element("div", "", "connector-examples");
    for (const item of found.examples) {
      const row = element("div", "", "connector-example");
      const text = element("div", "", "connector-text");
      text.append(element("strong", item.title || "No name"),
        element("span", [item.alt_text || "No alt text", item.pages ? `used on ${amount(item.pages, "page")}` : ""].filter(Boolean).join(" · "), "muted"),
        element("small", item.path, "muted"));
      const image = photoByPath(item.path, 120);
      image.addEventListener("error", () => image.remove());
      row.append(image, text);
      list.append(row);
    }
    parts.push(list);
  }
  if (!found.matched) parts.push(element("p", "The paths have to be the same in both. Compare them:"),
    element("p", `Your photo folder: ${found.unmatched.join(", ") || "no files"}`, "muted"), element("p", `This file: ${found.listed.join(", ")}`, "muted"));
  const use = button(found.matched ? "Use this data" : "Use it anyway", async () => {
    use.disabled = true;
    await changeWebsite("/api/website/use", {id: found.id});
    use.disabled = false;
  }, Boolean(found.matched));
  parts.push(guideFooter(use, button("Cancel", () => {
    if (found.address) jsonPost("/api/website/stop", {});
    result.replaceChildren();
  })));
  return parts;
}

connectorsTab.addEventListener("click", showConnectors);
