// Use the browser shipped with Windows or the hosted Linux runner, with an empty profile.
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

const profile = process.argv[2];
if (!profile) throw new Error("Missing temporary profile");
const chrome = process.platform === "win32"
  ? "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" : "google-chrome";
const child = spawn(chrome, [
  "--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile,
  "--no-first-run", "--disable-background-networking", "--disable-extensions",
  "--blink-settings=imagesEnabled=false", "--window-size=1800,1100", "about:blank"
], { windowsHide: true, stdio: "ignore" });

async function waitFor(probe) {
  for (let i = 0; i < 80; ++i) {
    const result = await probe();
    if (result) return result;
    await sleep(400);
  }
  throw new Error("Timed out: " + probe);
}

let ws;
let id = 0;
async function call(method, params) {
  const seq = ++id;
  const reply = new Promise((resolve, reject) => {
    function receive(event) {
      const msg = JSON.parse(event.data);
      if (msg.id !== seq) return;
      ws.removeEventListener("message", receive);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
    }
    ws.addEventListener("message", receive);
  });
  ws.send(JSON.stringify({id: seq, method, params}));
  return reply;
}
async function page(fn) {
  const res = await call("Runtime.evaluate", { expression: "(" + fn + ")()", returnByValue: true });
  if (res.exceptionDetails) throw new Error(res.exceptionDetails.exception?.description);
  return res.result.value;
}

function state() {
  return {
    selectors: [...document.querySelectorAll(".select-label")].map(e => e.innerText.split("\n")[0].trim()),
    mode: document.body?.innerText.match(/Change Tiering Mode.{0,20}\s+\S+/)?.[0],
    show: [...document.querySelectorAll(".regular-checkbox")].find(e => e.textContent.trim() === "Show all")?.querySelector("button")?.className,
    count: document.querySelectorAll(".tier app-item-label").length,
  };
}
function extract() {
  return [...document.querySelectorAll(".tier")].flatMap(t =>
    [...t.querySelectorAll("app-item-label")].map(el => [
      t.querySelector("h3").innerText.trim(),
      el.closest(".tier-item-type-base-type")?.firstElementChild.innerText.trim() || "",
      el.getAttribute("data-base-type"), el.innerText.trim(),
      el.closest(".tier-item-type")?.firstElementChild.innerText.trim(),
      [...el.querySelectorAll("[title]")].map(x => x.title).filter(Boolean).join(" · "),
    ]));
}
async function allItems(unique) {
  return waitFor(async () => {
    const { selectors, mode, show, count } = await page(state);
    if (!selectors.includes("League") || !selectors.includes("All") ||
        !mode?.endsWith("\nNormal") || (unique && (!show || show.includes("off")))) return;
    if (!count) return;
    await sleep(600);
    const rows = await page(extract);
    if (count === rows.length) return rows;
  });
}
try {
  const port = await waitFor(() => {
    try { return readFileSync(profile + "/DevToolsActivePort", "utf8").split("\n")[0]; }
    catch { return null; }
  });
  const tabs = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
  ws = new WebSocket(tabs.find(t => t.type === "page").webSocketDebuggerUrl);
  await new Promise((ok, fail) => { ws.onopen = ok; ws.onerror = fail; });
  await call("Page.navigate", {url: "https://poe2filter.com/tier-list/uniques"});
  await waitFor(async () => (await page(state)).show);
  await page(() => {
    const toggle = [...document.querySelectorAll(".regular-checkbox")].find(
      e => e.textContent.trim() === "Show all");
    toggle?.querySelector("button.off")?.click();
  });
  const uniques = await allItems(true);
  await page(() => [...document.querySelectorAll("li.menu-tab a")]
    .find(e => e.textContent.trim() === "Currency").click());
  await waitFor(async () => (await page(state)).selectors.includes("Common"));
  await page(() => [...document.querySelectorAll(".select-label")]
    .find(x => x.textContent.includes("Common")).click());
  await page(() => document.querySelector('.select-option[data-value="All"]').click());
  const currency = await allItems(false);
  console.log(JSON.stringify({uniques, currency}));
} catch (err) {
  if (ws?.readyState === WebSocket.OPEN) console.error(await page(state));
  throw err;
} finally {
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({id: ++id, method: "Browser.close"}));
    ws.close();
  } else child.kill();
}
