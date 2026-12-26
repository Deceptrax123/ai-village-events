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
const copyProfile = document.querySelector("#copy-profile");

function modelPicker(providers, onChange) {
  const provider = document.querySelector("#provider");
  const model = document.querySelector("#model");
  const other = document.querySelector("#other-model");
  const input = document.querySelector("#model-id");
  const info = document.querySelector("#model-info");

  function chooseModel() {
    const id = provider.value;
    const option = providers[id];
    other.hidden = model.value !== "";
    const value = model.value || input.value.trim();
    const valid = /^(?!sk-|AIza)[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,149}$/.test(value)
      && (id !== "openrouter" || (value.includes("/") && !value.startsWith("openrouter/")));
    const original = id === "hermes" && value === option.models[0];
    let note = "Your guarded Hermes gateway must serve this model.";
    if (id === "ollama") note = "Choose a model installed in Ollama on your host.";
    if (option.key) note = "These are suggestions. The skill can list the models on your account using " + option.key + ".";
    info.textContent = valid ? note : "Enter a model ID from your provider. Leave API keys out of this field.";
    onChange({ valid, original, id, value, option });
  }

  function changeProvider() {
    input.value = "";
    model.replaceChildren();
    for (const name of providers[provider.value].models) model.add(new Option(name, name));
    if (provider.value !== "hermes") model.add(new Option("Another model…", ""));
    chooseModel();
  }

  for (const [id, item] of Object.entries(providers)) provider.add(new Option(item.name, id));
  provider.addEventListener("change", changeProvider);
  model.addEventListener("change", chooseModel);
  input.addEventListener("input", chooseModel);
  changeProvider();
  document.querySelector("#model-picker").hidden = false;
}

function eventEditor({ templates, profileIntro }, originalPrompt) {
  const form = document.querySelector("#event-form");
  const format = form.elements.namedItem("format");
  const fields = document.querySelector("#event-fields");
  const file = document.querySelector("#event-file");
  const error = document.querySelector("#file-error");
  const saved = document.querySelector("#saved");
  const host = document.querySelector("#skill .snippet code");
  const originalHost = host.textContent;
  const setup = document.querySelector("#setup-steps .snippet code");
  const routeLabel = document.querySelector("#current-model");
  const summary = document.querySelector("#route-summary");
  const pythonHint = document.querySelector("#provider-python");
  let route = { valid: true, original: true };
  const inputs = [...fields.querySelectorAll("input, textarea")];
  const profileBody = originalPrompt.slice(originalPrompt.indexOf("\n\n") + 2);
  const drafts = new Map(Object.entries(templates));

  function fieldError(input, value) {
    if (typeof value !== "string" || value.length > input.maxLength ||
        /[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]/u.test(value) ||
        (input.name === "name" && /[\n\t]/.test(value))) {
      return "Check the " + input.name + " field.";
    }
    return input.required && !value.trim() ? "Fill in the " + input.name + " field." : "";
  }

  function details() {
    return Object.fromEntries(inputs.map(input => [input.name, input.value.trim()]));
  }

  function refresh() {
    const custom = format.value !== "original";
    const data = details();
    for (const input of inputs) input.setCustomValidity(fieldError(input, input.value));
    const valid = route.valid && (!custom || inputs.every(input => input.validity.valid));
    const incomplete = route.valid ? "Fill in your event name, brief and question first." : "Choose a valid model ID first.";
    saved.textContent = "";
    for (const label of document.querySelectorAll(".for-event")) {
      label.hidden = !custom;
      label.querySelector("strong").textContent = data.name || "your event";
    }
    for (const element of document.querySelectorAll(".custom-only")) {
      element.hidden = !custom;
    }
    copyProfile.hidden = !valid;
    host.nextElementSibling.hidden = !valid;
    host.textContent = custom
      ? "Use village-networking/SKILL.md and village-networking/event.json to prepare a fresh event. Confirm the brief, profile folder, run name and allowances with me. Check the host dependencies and leave the event idle for review."
      : originalHost;
    promptPreview.textContent = custom
      ? [profileIntro, JSON.stringify(data, null, 2), profileBody].join("\n\n")
      : originalPrompt;
    const chosen = route.valid && !route.original;
    document.querySelector("#setup-steps").hidden = !valid || (!custom && !chosen);
    document.querySelector("#setup-brief").hidden = !custom;
    const flags = chosen ? " --provider " + route.id + " --model " + route.value : "";
    setup.textContent = "python3 -B scripts/village.py setup" + (custom ? " --event event.json" : "") + " --run group-1" + flags;
    routeLabel.hidden = !chosen && route.valid;
    routeLabel.querySelector("a").textContent = chosen ? route.option.name + " · " + route.value + " · Change model" : "Choose a model";
    pythonHint.hidden = !chosen || route.id === "hermes";
    summary.textContent = "The original setup uses GPT-6.1 Sol through Hermes.";
    if (chosen) {
      const paid = !!route.option.key;
      host.textContent += " Use" + flags + " for all residents. Check availability first.";
      if (paid) host.textContent += " Ask me for input and output rates per million tokens. Read credentials only from the host environment.";
      promptPreview.textContent = "The organizer plans to use " + route.option.name + " (" + route.value + ") for the resident agents.\n\n" + promptPreview.textContent;
      pythonHint.textContent = (paid ? "Set " + route.option.key + " on your host. Setup asks for the input and output rates in USD per million tokens. " : "")
        + "To list model IDs, run python3 -B scripts/village.py models --provider " + route.id + ".";
      if (route.id !== "hermes") summary.textContent = "The resident agents will use " + route.option.name + ".";
      else summary.textContent = "Use the guarded Hermes gateway for " + route.value + ".";
    }
    if (!valid) host.textContent = promptPreview.textContent = incomplete;
  }

  function select() {
    const data = drafts.get(format.value);
    fields.hidden = fields.disabled = !data;
    document.querySelector("#original-info").hidden = !!data;
    error.hidden = true;
    for (const input of inputs) input.value = data ? data[input.name] : "";
    refresh();
  }

  document.querySelector("#format").addEventListener("change", select);
  fields.addEventListener("input", () => {
    drafts.set(format.value, details());
    refresh();
  });
  fields.querySelector('a[href="#profile"]').addEventListener("click", event => {
    if (!form.reportValidity()) event.preventDefault();
  });

  form.addEventListener("submit", event => {
    event.preventDefault();
    if (fields.disabled) return;
    const json = JSON.stringify(details(), null, 2) + "\n";
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([json], { type: "application/json" }));
    link.download = "event.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    saved.textContent = "Put event.json beside SKILL.md in the unzipped skill. Copy the profile prompt below to send to participants.";
  });

  document.querySelector("#load-event").addEventListener("click", () => file.click());
  file.addEventListener("change", async () => {
    const selected = file.files[0];
    if (!selected) return;
    file.value = "";
    try {
      if (selected.size > 65536) throw new Error();
      const data = JSON.parse(await selected.text());
      if (!data || Object.keys(data).length !== inputs.length ||
          inputs.some(input => fieldError(input, data[input.name]))) throw new Error();
      drafts.set("custom", data);
      format.value = "custom";
      select();
      inputs[0].focus();
    } catch {
      error.textContent = "Choose an event.json with a name, setting, brief and question. Your current draft is unchanged.";
      error.hidden = false;
    }
  });

  select();
  form.hidden = false;
  document.querySelector("#load-event").hidden = false;
  document.querySelector("#event-fallback").hidden = true;
  fetch("skills/village-networking/assets/providers.json?v=5")
    .then(response => response.ok ? response.json() : null)
    .then(options => {
      if (options) modelPicker(options, selected => { route = selected; refresh(); });
    })
    .catch(() => { /* The original setup remains available. */ });
}

if (location.protocol !== "file:") {
  fetch(promptPreview.querySelector("a").href + "?v=5")
    .then(response => {
      if (!response.ok) throw new Error("Profile prompt unavailable");
      return response.text();
    })
    .then(async text => {
      promptPreview.textContent = text.trim();
      enableCopy(copyProfile, promptPreview);
      const response = await fetch("skills/village-networking/assets/events.json?v=5");
      if (response.ok) eventEditor(await response.json(), text.trim());
    })
    .catch(() => { /* The static links still work without the editor. */ });
}

const dialog = document.querySelector("dialog");
const exampleLink = document.querySelector("#example-link");
if (dialog.showModal) {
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
