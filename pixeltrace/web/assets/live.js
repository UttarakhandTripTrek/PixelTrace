const themeButton = document.querySelector("#theme-toggle");

function setTheme(mode) {
  const light = mode === "light";
  document.documentElement.dataset.theme = light ? "light" : "dark";
  document.querySelector('meta[name="theme-color"]').content = light ? "#f2f5f3" : "#101419";
  themeButton.replaceChildren(icon(light ? "moon" : "sun"), document.createTextNode(light ? "Dark mode" : "Light mode"));
}

try {
  setTheme(localStorage.getItem("pixeltrace-theme"));
} catch {
  setTheme("dark");
}
themeButton.addEventListener("click", () => {
  const mode = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  setTheme(mode);
  try {
    localStorage.setItem("pixeltrace-theme", mode);
  } catch {
    // The theme still works for the current page if storage is disabled.
  }
});

const liveFeed = new EventSource("/api/events");

liveFeed.onopen = () => {
  document.body.classList.remove("live-disconnected");
};

liveFeed.onerror = () => {
  document.body.classList.add("live-disconnected");
  const runtime = document.querySelector("#runtime-state");
  runtime.hidden = false;
  runtime.className = "runtime-state error";
  runtime.textContent = "Reconnecting";
};

liveFeed.onmessage = ({data}) => {
  const state = JSON.parse(data);
  if (state.pipeline) {
    if (!state.pipeline.enabled) {
      liveFeed.close();
      showGuide("confirm");
      return;
    }
    applyPipelineStatus(state.pipeline);
  }
  if (state.match) applyMatchStatus(state.match);
};
