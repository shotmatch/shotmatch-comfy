// Settings > ShotMatch: paste, check and remove the API key.
// The key goes to this ComfyUI only. It is never put in ComfyUI's settings, in a workflow,
// in browser storage or in the console, and the server never sends it back.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const KEY_PAGE = "https://shotmatch.io/account/api-keys";

function make(tag, props = {}, style = "") {
  const element = Object.assign(document.createElement(tag), props);
  element.style.cssText = style;
  return element;
}

async function call(path, body) {
  const options = body === undefined
    ? { cache: "no-store" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await api.fetchApi(`/shotmatch/key${path}`, options);
  } catch {
    throw new Error("ComfyUI does not answer. Is it still running?");
  }
  const answer = await response.json().catch(() => null);
  if (answer?.error) throw new Error(answer.error);
  if (!response.ok || !answer) throw new Error("ComfyUI did not accept the request. Restart ComfyUI and try again.");
  return answer;
}

function panel() {
  const button = "padding:6px 14px;border-radius:6px;cursor:pointer;font:inherit;" +
    "border:1px solid var(--border-color,#555);background:var(--comfy-input-bg,#222);color:var(--input-text,#ddd);";
  const root = make("div", {}, "width:min(420px,60vw);display:flex;flex-direction:column;gap:8px;text-align:left;" +
    "font-size:14px;line-height:1.4;color:var(--fg-color,#ddd);");
  const status = make("div", { textContent: "Reading…" });
  status.setAttribute("role", "status");
  const row = make("div", {}, "display:flex;gap:8px;");
  const field = make("input", {
    type: "password", placeholder: "Paste your key here", autocomplete: "new-password", spellcheck: false, maxLength: 2000,
  }, "flex:1;min-width:0;padding:6px 10px;border-radius:6px;font:inherit;border:1px solid var(--border-color,#555);" +
    "background:var(--comfy-input-bg,#222);color:var(--input-text,#ddd);");
  field.setAttribute("aria-label", "ShotMatch API key");
  const save = make("button", { type: "button", textContent: "Save" }, button);
  const check = make("button", { type: "button", textContent: "Check again" }, button);
  const remove = make("button", { type: "button", textContent: "Remove" }, button);
  const actions = make("div", {}, "display:flex;gap:8px;align-items:center;");
  const link = make("a", { href: KEY_PAGE, target: "_blank", rel: "noopener noreferrer", textContent: "Create a key" },
    "color:inherit;text-decoration:underline;");
  const note = make("div", {}, "font-size:12px;opacity:.75;overflow-wrap:anywhere;");
  row.append(field, save);
  actions.append(check, remove, link);
  root.append(status, row, actions, note);

  const say = (text, bad = false) => {
    status.textContent = text;
    status.style.color = bad ? "var(--error-text,#ff6b6b)" : "";
  };

  function show(state) {
    const environment = state.source === "environment";
    const ends = state.ends ? `, ends in …${state.ends}` : "";
    const account = state.account;
    row.style.display = environment ? "none" : "flex";
    check.style.display = state.source ? "" : "none";
    remove.style.display = state.saved || state.problem ? "" : "none";
    remove.textContent = "Remove";
    remove.dataset.sure = "";

    if (state.problem) say(state.problem, true);
    else if (!state.source) say("No key yet.");
    else {
      let text = environment ? `Key from the SHOTMATCH_API_KEY variable${ends}.` : `Key saved${ends}.`;
      if (account?.result === "ok") {
        text += " It works.";
        if (account.plan) text += ` Plan: ${account.plan}.`;
        if (account.credits !== null) text += ` ${account.credits} credits left.`;
      } else if (account?.result === "refused") text += " ShotMatch refuses it: create a new key.";
      else if (account?.result === "unknown") text += ` It could not be checked. ${account.reason}`;
      say(text, account?.result === "refused");
    }

    const notes = [];
    if (environment) {
      notes.push("The SHOTMATCH_API_KEY environment variable wins over the saved file. " +
        "To change the key here, remove the variable and restart ComfyUI.");
    }
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
    if (state.shared || !local) {
      notes.push("This ComfyUI can be used by other people or over a network. " +
        "The key is shared: everyone who can use this ComfyUI can spend your credits, but nobody can read the key here.");
    } else notes.push("Anyone who can use this ComfyUI can spend your credits.");
    if (!local && location.protocol === "http:" && !environment) {
      notes.push("This page is not encrypted (http): the key can be read on the network while you save it.");
    }
    notes.push("The key is kept in the file .shotmatch/api_key.txt of the home folder, never in workflows or pictures.");
    note.textContent = notes.join(" ");
  }

  async function run(text, path, body) {
    const buttons = [save, check, remove];
    buttons.forEach((b) => (b.disabled = true));
    say(text);
    try {
      show(await call(path, body));
      return true;
    } catch (error) {
      say(error.message, true);
      return false;
    } finally {
      buttons.forEach((b) => (b.disabled = false));
    }
  }

  save.onclick = async () => {
    if (!field.value.trim()) return say("Paste your key first.", true);
    if (await run("Checking your key, this uses no credits…", "", { key: field.value })) field.value = "";
  };
  check.onclick = () => run("Checking, this uses no credits…", "/check", {});
  remove.onclick = () => {
    if (!remove.dataset.sure) {
      remove.dataset.sure = "yes";
      remove.textContent = "Click again to remove";
      return;
    }
    run("Removing…", "/remove", {});
  };
  // Keep the key away from the canvas shortcuts and its paste handler.
  for (const name of ["paste", "copy", "cut", "keydown", "keyup", "keypress"]) {
    root.addEventListener(name, (event) => {
      if (event.key === "Escape") return;
      event.stopPropagation();
      if (name === "keydown" && event.key === "Enter" && event.target === field && !save.disabled) save.click();
    });
  }

  call("").then((state) => {
    show(state);
    if (state.source) run("Checking, this uses no credits…", "/check", {});
  }, (error) => say(error.message, true));
  return root;
}

app.registerExtension({
  name: "ShotMatch.Settings",
  settings: [{
    id: "ShotMatch.ApiKey",
    category: ["ShotMatch", "API key", "Key"],
    name: "API key",
    // A function draws its own panel. Its setter is never called, so ComfyUI has nothing to store.
    type: () => panel(),
    defaultValue: "",
  }],
});
