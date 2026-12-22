"use strict";

const navigation = document.querySelector("nav");
const toggle = document.querySelector("#toggle");
const chinese = document.documentElement.lang === "zh-Hans";
const statusMessage = document.querySelector(".status");
const localeLink = document.querySelector(".locale");
const localePath = localeLink.getAttribute("href");
const params = new URLSearchParams(location.search);
const desktop = matchMedia("(min-width: 821px)");

function setMenu(open) {
  navigation.classList.toggle("open", open);
  toggle.setAttribute("aria-expanded", String(open));
  toggle.querySelector("use").setAttribute("href", open ? "#cross" : "#menu");
}

toggle.addEventListener("click", () => {
  const open = !navigation.classList.contains("open");
  setMenu(open);
  if (open) navigation.querySelector("a").focus({preventScroll: true});
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && navigation.classList.contains("open")) {
    setMenu(false);
    toggle.focus();
  }
});
document.addEventListener("click", event => {
  if (!toggle.contains(event.target)) setMenu(false);
});
document.addEventListener("focusin", event => {
  if (!navigation.contains(event.target) && !toggle.contains(event.target)) setMenu(false);
});
desktop.addEventListener("change", () => setMenu(false));

const preview = document.querySelector("#preview");
for (const link of document.querySelectorAll('a[href="#preview"]')) {
  link.addEventListener("click", () => { preview.open = true; });
}

function setLocaleLink() {
  if (location.hash === "#preview") preview.open = true;
  localeLink.href = localePath + location.search + location.hash;
}
window.addEventListener("hashchange", setLocaleLink);
setLocaleLink();

function activate(group) {
  const key = group.dataset.picker;
  const buttons = [...group.querySelectorAll("[data-id]")];
  const panels = document.querySelectorAll("[data-" + key + "]");
  const selected = params.get(key);
  const platform = navigator.userAgentData?.platform || navigator.platform || "";
  const system = /Win/i.test(platform) ? "windows" : /Linux/i.test(platform) ? "linux" : "macos";
  const fallback = key === "os" ? system : buttons[0].dataset.id;

  function show(value) {
    for (const btn of buttons) btn.setAttribute("aria-pressed", String(btn.dataset.id === value));
    for (const panel of panels) panel.hidden = panel.dataset[key] !== value;
  }
  for (const button of buttons) {
    button.addEventListener("click", () => {
      const value = button.dataset.id;
      show(value);
      params.set(key, value);
      const id = group.closest("section").id;
      history.replaceState(null, "", "?" + params.toString() + "#" + id);
      setLocaleLink();
    });
  }
  show(buttons.some(btn => btn.dataset.id === selected) ? selected : fallback);
}
document.querySelectorAll("[data-picker]").forEach(activate);
document.documentElement.classList.add("enhanced");

let timeout;
function notify(message) {
  clearTimeout(timeout);
  statusMessage.hidden = false;
  statusMessage.textContent = message;
  timeout = setTimeout(() => { statusMessage.hidden = true; }, 2400);
}

for (const button of document.querySelectorAll(".copy")) {
  button.addEventListener("click", async () => {
    const code = button.closest(".editor").querySelector("code");
    try {
      await navigator.clipboard.writeText(code.textContent);
      const use = button.querySelector("use");
      use.setAttribute("href", "#done");
      notify(chinese ? "已复制到剪贴板" : "Copied to clipboard");
      setTimeout(() => use.setAttribute("href", "#copy"), 1800);
    } catch {
      const selection = getSelection();
      selection.removeAllRanges();
      selection.selectAllChildren(code);
      notify(chinese ? "已选中代码，请手动复制" : "Code selected. Copy it manually.");
    }
  });
}
