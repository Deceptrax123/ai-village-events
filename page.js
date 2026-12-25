const modes = document.querySelector(".modes");
const buttons = modes.querySelectorAll("button");
function selectMode(selected) {
  for (const button of buttons) {
    const active = button === selected;
    button.setAttribute("aria-pressed", String(active));
    document.getElementById(button.getAttribute("aria-controls")).hidden = !active;
  }
}
for (const button of buttons) {
  button.addEventListener("click", () => selectMode(button));
}
selectMode(buttons[0]);
modes.hidden = false;

function enableCopy(button, source) {
  const label = button.querySelector("span");
  const initial = label.textContent;
  let timer;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(source.textContent);
      label.textContent = "Copied";
    } catch {
      const range = document.createRange();
      const preview = source.closest("details");
      if (preview) preview.open = true;
      range.selectNodeContents(source);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      label.textContent = "Text selected";
    }
    clearTimeout(timer);
    timer = setTimeout(() => { label.textContent = initial; }, 2000);
  });
}

for (const button of document.querySelectorAll(".snippet button")) {
  enableCopy(button, button.previousElementSibling);
}

const promptPreview = document.querySelector("#prompt-preview p");
if (location.protocol !== "file:") {
  fetch(promptPreview.querySelector("a").href)
    .then(response => {
      if (!response.ok) throw new Error("Profile prompt unavailable");
      return response.text();
    })
    .then(text => {
      promptPreview.textContent = text.trim();
      enableCopy(document.querySelector("#copy-profile"), promptPreview);
    })
    .catch(() => { /* Keep the direct link for manual copying. */ });
}

const dialog = document.querySelector("dialog");
const pair = document.querySelector("#pair");
const transcript = document.querySelector(".transcript");
const exampleLink = document.querySelector("#example-link");

function setupExample(turns) {
  const rooms = new Map();
  for (const turn of turns) {
    if (turn.pass) continue;
    const names = [turn.from, ...turn.to].sort().join(" & ");
    if (!rooms.has(names)) {
      rooms.set(names, []);
      pair.add(new Option(names));
    }
    rooms.get(names).push(turn);
  }
  function showPair() {
    transcript.replaceChildren();
    for (const turn of rooms.get(pair.value)) {
      const li = document.createElement("li");
      const speaker = document.createElement("strong");
      speaker.textContent = turn.from;
      const message = document.createElement("p");
      message.textContent = turn.message;
      li.append(speaker, message);
      transcript.append(li);
    }
  }
  pair.addEventListener("change", showPair);
  showPair();
  exampleLink.setAttribute("aria-haspopup", "dialog");
  exampleLink.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    dialog.showModal();
  });
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  });
}
if (dialog.showModal && location.protocol !== "file:") {
  fetch("skills/village-networking/assets/example.json")
    .then(response => response.json())
    .then(setupExample)
    .catch(() => { /* The link still opens the example on GitHub. */ });
}

const nav = document.querySelectorAll('nav a[href^="#"]');
function updateNav() {
  const section = location.hash === "#residencies" ? "#residencies" : "#networking";
  for (const link of nav) {
    if (link.hash === section) {
      link.setAttribute("aria-current", "location");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}
window.addEventListener("hashchange", updateNav);
updateNav();
