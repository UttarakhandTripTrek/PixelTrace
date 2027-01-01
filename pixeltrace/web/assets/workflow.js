// Light or dark, shared with the app. It runs before the page is drawn, so nothing flashes.
function showTheme(mode) {
  const dark = mode === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]').content = dark ? "#10151c" : "#f4f7f5";
  const button = document.querySelector("#theme-toggle");
  if (button) button.textContent = dark ? "Light mode" : "Dark mode";
  for (const video of document.querySelectorAll("video")) video.pause();
}

function savedTheme() {
  try {
    return localStorage.getItem("pixeltrace-theme");
  } catch {
    return null;
  }
}

showTheme(savedTheme());
document.addEventListener("DOMContentLoaded", () => {
  showTheme(savedTheme());
  const button = document.querySelector("#theme-toggle");
  button.hidden = false;
  button.addEventListener("click", () => {
    const mode = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    showTheme(mode);
    try {
      localStorage.setItem("pixeltrace-theme", mode);
    } catch {
      // The theme still works for this page if storage is disabled.
    }
  });
});
// The app in another tab changed the theme.
addEventListener("storage", event => { if (event.key === "pixeltrace-theme") showTheme(event.newValue); });
