const $ = (id) => document.getElementById(id);
const sections = ["sign-in", "choose", "starting", "lab"];

let me;                // account
let hadLab = false;
let endedByMe = false;
let lost = false;
const LOST = "Can't reach LabSpace. Trying again…";
let socket = null;     // terminal connection
let endsAt = 0;
let minutes = 30;

function show(id) {
  for (const section of sections) $(section).hidden = section !== id;
}

function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

async function ask(path, method = "GET", body) {
  const answer = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  if (answer.status === 401) location.reload();
  if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).detail || "Something went wrong. Please try again.");
  return answer.status === 200 ? answer.json() : null;
}

// Terminal

const terminal = new Terminal({
  fontFamily: 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
  fontSize: 15,
  cursorBlink: true,
  theme: { background: "#0f1a16", foreground: "#e4ebe4", cursor: "#b8f34a", green: "#a5df3d", blue: "#7cb7ff" },
});
const fit = new FitAddon.FitAddon();
terminal.loadAddon(fit);

const isOpen = () => socket && socket.readyState === WebSocket.OPEN;
const sendSize = () => isOpen() && socket.send(JSON.stringify({ cols: terminal.cols, rows: terminal.rows }));
terminal.onData((keys) => isOpen() && socket.send(new TextEncoder().encode(keys)));
terminal.onBinary((keys) => isOpen() && socket.send(Uint8Array.from(keys, (c) => c.charCodeAt(0))));
terminal.onResize(sendSize);
new ResizeObserver(() => $("lab").hidden || fit.fit()).observe($("terminal"));

function openTerminal() {
  if (socket) return;
  if (!terminal.element) terminal.open($("terminal"));
  fit.fit();
  const mine = new WebSocket(`ws://${location.host}/api/lab/terminal`);
  mine.binaryType = "arraybuffer";
  mine.onopen = () => { terminal.reset(); sendSize(); terminal.focus(); $("connection").textContent = ""; };
  mine.onmessage = (message) => terminal.write(new Uint8Array(message.data));
  mine.onclose = () => {
    if (socket !== mine) return;
    socket = null;  // the next look() reconnects if the lab still exists
    $("connection").textContent = "Reconnecting…";
  };
  socket = mine;
}

function closeTerminal() {
  const old = socket;
  socket = null;
  if (old) old.close();
}

// What is my lab doing?

async function look() {
  let lab;
  try {
    lab = await ask("/api/lab");
  } catch {
    lost = true;
    if ($("lab").hidden) notice(LOST);
    else $("connection").textContent = LOST;
    return;
  }
  if (lost) {
    lost = false;
    if ($("notice").textContent === LOST) notice("");
    if (isOpen()) $("connection").textContent = "";
  }
  if (lab.student !== me.student) return location.reload();  // sync tab
  if (lab.state === "none") {
    closeTerminal();
    if (hadLab) notice(endedByMe ? "Your lab has been deleted." : "Your time is up. The lab and its files have been deleted.");
    hadLab = endedByMe = false;
    if (!starting) show("choose");
    return;
  }
  hadLab = true;
  endsAt = Date.now() + lab.seconds_left * 1000;
  minutes = me.labs.find((offer) => offer.title === lab.title)?.minutes ?? 30;
  $("lab-title").textContent = lab.title;
  if (lab.state === "ready") {
    show("lab");
    if (!document.hidden) openTerminal();
  } else {
    closeTerminal();
    show("starting");
  }
}

function tick() {
  if ($("lab").hidden) return;
  const left = Math.max(0, Math.round((endsAt - Date.now()) / 1000));
  $("time").textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`;
  $("time-bar").style.transform = `scaleX(${Math.min(1, left / (minutes * 60))})`;
  $("lab").classList.toggle("nearly-over", left < Math.min(120, minutes * 20));
}

let starting = false;

async function start(kind) {
  notice("");
  starting = true;
  show("starting");
  try {
    await ask("/api/lab", "POST", { kind });
  } catch (problem) {
    notice(problem.message);
  }
  starting = false;
  await look();
}

async function end() {
  if (!confirm("End this lab? Its files will be deleted.")) return;
  endedByMe = true;
  try {
    await ask("/api/lab", "DELETE");
  } catch (problem) {
    endedByMe = false;
    notice(problem.message);
  }
  await look();
}
for (const each of document.querySelectorAll(".end")) each.onclick = end;

$("sign-out").onclick = async () => {
  await ask("/logout", "POST");
  location.href = "/";
};

function button(parent, onclick, ...content) {
  const made = document.createElement("button");
  made.onclick = onclick;
  made.append(...content);
  parent.append(made);
}

function element(tag, text) {
  const made = document.createElement(tag);
  made.textContent = text;
  return made;
}

async function open() {
  me = await ask("/api/me");
  if (new URLSearchParams(location.search).has("problem")) {
    notice("GitHub sign-in didn't work. Please try again.");
    history.replaceState(null, "", "/");
  }
  if (!me.student) {
    $("github").hidden = !me.github;
    if (me.simulated) $("github").textContent = "Sign in with GitHub (simulated)";
    $("no-github").hidden = me.github;
    $("demo").hidden = !me.demo;
    for (let n = 1; n <= 9; n++) {
      button($("students"), async () => { await ask(`/login/demo/${n}`, "POST"); location.reload(); }, `Student ${n}`);
    }
    show("sign-in");
    return;
  }
  $("name").textContent = me.student;
  $("account").hidden = false;
  for (const lab of me.labs) {
    const time = lab.minutes === 1 ? "1 minute" : `${lab.minutes} minutes`;
    button($("labs"), () => start(lab.key), element("strong", lab.title), element("span", lab.about), element("em", time));
  }
  await look();
  setInterval(look, 2000);
  document.addEventListener("visibilitychange", look);
  setInterval(tick, 250);
}

open().catch(() => notice("LabSpace isn't answering. Reload the page to try again."));