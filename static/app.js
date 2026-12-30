"use strict";
const $ = (id) => document.getElementById(id);
const ACTIVE = ["queued", "downloading", "processing"];
const rows = new Map();
const MAX_URLS = 30;
// GitHub Pages에서 열면 내 컴퓨터에서 켜 둔 앱에 연결하고, 앱이 직접 연 화면이면 그대로 쓴다.
const REMOTE = !["127.0.0.1", "localhost"].includes(location.hostname);
const BASE = REMOTE ? "http://127.0.0.1:8765/api/" : "/api/";
const VERSION = 3;
const NETWORK = REMOTE ? loopback() : {};
const memory = {
  get(key) { try { return localStorage.getItem("ytdl-" + key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem("ytdl-" + key, value); } catch { /* 저장하지 못해도 쓸 수 있다. */ } },
};
let videos = [], timer = null, lookup = 0;
// 앱과의 연결. down은 꺼진 까닭("lost" 또는 "quit")이고, 연결되어 있으면 빈 문자열이다.
let linked = !REMOTE, down = "", misses = 0, turn = 0, launched = 0;

/** 이 옵션의 값을 모르는 브라우저는 오류를 내므로, 만들어 보고 될 때만 쓴다. */
function loopback() {
  const options = { mode: "cors", targetAddressSpace: "loopback" };
  try { new Request(BASE + "state", options); return options; } catch { return { mode: "cors" }; }
}

async function api(path, body, limit) {
  let response, data;
  try {
    response = await fetch(BASE + path, body === undefined ? { ...NETWORK, signal: limit ? AbortSignal.timeout(limit) : undefined } : {
      ...NETWORK, method: "POST", headers: { "Content-Type": "application/json", "X-App": "youtube-downloader" }, body: JSON.stringify(body),
    });
    data = await response.json();
  } catch {
    throw Object.assign(new Error(REMOTE ? "앱에 연결하지 못했습니다. 앱이 켜져 있는지, 브라우저에서 접근을 허용했는지 확인해 주세요. Safari에서는 127.0.0.1:8765를 직접 열어 주세요."
      : "앱이 꺼져 있습니다."), { offline: true });
  }
  if (!response.ok) throw new Error(data.error);
  return data;
}

function bytes(n) {
  if (!n) return "";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1000 && i < 3) { n /= 1000; i++; }
  return `${n >= 10 || i === 0 ? Math.round(n) : n.toFixed(1)}${units[i]}`;
}
function clock(seconds) {
  const s = Math.round(seconds), pad = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}` : `${Math.floor(s / 60)}:${pad(s % 60)}`;
}
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// 주소 칸은 한 줄이라, 줄바꿈으로 나뉜 주소를 붙여넣으면 빈칸으로 바꿔 넣는다.
$("url").addEventListener("paste", (event) => {
  const text = event.clipboardData.getData("text").trim();
  if (!/\s/.test(text)) return;
  event.preventDefault();
  $("url").setRangeText(text.split(/\s+/).join(" "), $("url").selectionStart, $("url").selectionEnd, "end");
});

$("find").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("find").querySelector("button"), now = ++lookup;
  const urls = [...new Set($("url").value.trim().split(/\s+/))], found = new Map(), failed = [];
  $("find-error").textContent = "";
  if (urls.length > MAX_URLS) {
    $("find-error").textContent = `한 번에 ${MAX_URLS}개까지 불러올 수 있습니다.`;
    return;
  }
  button.disabled = true;
  try {
    for (const [index, url] of urls.entries()) {
      button.textContent = urls.length > 1 ? `불러오는 중 ${index + 1}/${urls.length}` : "불러오는 중";
      try {
        const one = await api("info", { url });
        found.set(one.id, one);
      } catch (error) {
        if (error.offline) return await report("find-error", error);  // 전에 고른 영상은 그대로 둔다.
        failed.push(urls.length > 1 ? `${url}: ${error.message}` : error.message);
      }
    }
    if (now !== lookup) return;
    videos = [...found.values()];
    if (videos.length) showVideos(); else $("video").hidden = true;
    $("find-error").textContent = failed.join("\n");
  } finally {
    button.disabled = Boolean(down);
    button.textContent = "불러오기";
  }
});

/** 고른 화질이 없는 영상은 그보다 낮은 화질 중 가장 높은 것으로 받는다. */
function pick(video, key) {
  const pictures = video.options.filter((o) => o.key !== "audio");
  if (key === "audio") return video.options.find((o) => o.key === "audio") || pictures.at(-1);
  return pictures.find((o) => Number(o.key) <= Number(key)) || pictures.at(-1) || video.options[0];
}

function showVideos() {
  const many = videos.length > 1, first = videos[0];
  $("video-thumb").src = first.thumbnail;
  $("video-title").textContent = many ? `영상 ${videos.length}개` : first.title;
  $("video-meta").textContent = many ? videos.map((v) => v.title).join(", ")
    : [first.channel, first.duration ? clock(first.duration) : ""].filter(Boolean).join(", ");
  $("save-error").textContent = "";
  const options = new Map(videos.flatMap((v) => v.options).map((o) => [o.key, o.label]));
  const rank = (key) => key === "audio" ? 0 : Number(key);
  const keys = [...options.keys()].sort((x, y) => rank(y) - rank(x));
  const works = (key) => videos.every((v) => pick(v, key).compatible);
  const saved = memory.get("quality");
  const preferred = keys.includes(saved) ? saved : keys.find((key) => key !== "audio" && works(key)) || keys[0];
  $("options").replaceChildren(...keys.map((key) => {
    const label = el("label"), input = el("input"), sizes = videos.map((v) => pick(v, key).size);
    Object.assign(input, { type: "radio", name: "quality", value: key, checked: key === preferred });
    label.append(input, el("span", "", options.get(key)),
      el("span", "", sizes.every(Boolean) ? `약 ${bytes(sizes.reduce((x, y) => x + y))}` : ""));
    return label;
  }));
  const available = videos.filter((v) => v.subtitle).length;
  $("subtitle").disabled = !available;
  $("subtitle").checked = available > 0 && memory.get("subtitle") === "1";
  $("subtitle-label").textContent = !available ? "받을 수 있는 자막이 없습니다"
    : many ? `자막도 받기 (${videos.length}개 중 ${available}개에 있음)` : `자막도 받기 (${subtitleName(first.subtitle)})`;
  noteFormat();
  $("video").hidden = false;
  $("video-title").focus();
}
function subtitleName(code) {
  const auto = code.endsWith("-orig"), language = auto ? code.slice(0, -5) : code;
  let name = language;
  try { name = new Intl.DisplayNames("ko", { type: "language" }).of(language); } catch { /* 코드 그대로 보여 준다. */ }
  return auto ? `${name}, 자동 생성` : name;
}
function chosen() { return $("options").querySelector(":checked").value; }
function noteFormat() {
  const key = chosen(), notes = [];
  if (videos.some((v) => !v.options.some((o) => o.key === key))) notes.push("이 화질이 없는 영상은 그보다 낮은 화질로 받습니다.");
  if (videos.some((v) => !pick(v, key).compatible)) notes.push("QuickTime에서 열리지 않을 수 있습니다. 그럴 때는 VLC로 재생하세요.");
  $("format-note").textContent = notes.join(" ");
}
$("options").addEventListener("change", () => { memory.set("quality", chosen()); noteFormat(); });
$("subtitle").addEventListener("change", () => memory.set("subtitle", $("subtitle").checked ? "1" : "0"));

$("save").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("save").querySelector("button"), key = chosen(), subtitle = $("subtitle").checked, failed = [];
  $("save-error").textContent = "";
  button.disabled = true;
  try {
    for (const video of videos) {
      try {
        await startJob(video, pick(video, key).key, subtitle, button);
      } catch (error) {
        if (error.offline) throw error;
        failed.push(videos.length > 1 ? `${video.title}: ${error.message}` : error.message);
      }
    }
    $("save-error").textContent = failed.join(" ");
    await check();
    $("jobs").scrollIntoView({ block: "nearest" });
  } catch (error) {
    await report("save-error", error);
  } finally {
    button.textContent = "내려받기";
    button.disabled = Boolean(down);
  }
});
/** 다시 켠 앱에는 영상 정보가 없다. 그럴 때는 정보를 새로 읽힌 뒤 한 번 더 요청한다. */
async function startJob(video, key, subtitle, button) {
  const job = { id: video.id, key, subtitle };
  try { await api("jobs", job); } catch (error) {
    if (!error.message.startsWith("영상 정보를 다시 불러온 뒤")) throw error;
    button.textContent = "영상 정보를 다시 읽는 중";
    await api("info", { url: `https://youtu.be/${video.id}` });
    await api("jobs", job);
  }
}

function statusText(job) {
  if (job.cancelling) return `${job.label}, 취소하는 중`;
  switch (job.status) {
    case "queued": return `${job.label}, 차례를 기다리는 중`;
    case "downloading": {
      const parts = [`${job.label}, ${Math.floor(job.percent)}%`];
      if (job.speed) parts.push(`초당 ${bytes(job.speed)}`);
      if (job.eta) parts.push(`${clock(job.eta)} 남음`);
      return parts.join(", ");
    }
    case "processing": return `${job.label}, 파일로 정리하는 중`;
    case "done": return [job.label, `${bytes(job.size)} 저장됨`, job.note].filter(Boolean).join(", ");
    case "cancelled": return "취소됨";
    default: return job.error;
  }
}

function makeRow(job) {
  const row = el("li", "job"), film = el("div", "film");
  for (const kind of ["grey", "color"]) {
    const img = el("img", `thumb ${kind}`);
    img.alt = "";
    img.src = job.thumbnail;
    film.append(img);
  }
  film.append(el("i"));
  const text = el("div"), actions = el("div", "actions"), status = el("p", "status");
  text.append(el("h3", "", job.title), status);
  row.append(film, text, actions);
  const entry = { row, film, status, actions, state: "" };
  rows.set(job.id, entry);
  return entry;
}

function action(label, job, run) {
  const button = el("button", "quiet", label);
  button.type = "button";
  button.setAttribute("aria-label", `${job.title} ${label}`);
  if (label === "지우기") button.title = "목록에서만 지웁니다. 받은 파일은 남습니다.";
  button.addEventListener("click", async () => {
    $("jobs-error").textContent = "";
    try { await run(); await check(); } catch (error) { await report("jobs-error", error); }
  });
  return button;
}

function render(state) {
  $("folder").textContent = state.folder;
  $("folder-choose").hidden = !state.canChoose;
  $("empty").hidden = state.jobs.length > 0;
  $("clear").hidden = !state.jobs.some((job) => !ACTIVE.includes(job.status));
  const ids = new Set(state.jobs.map((job) => job.id));
  for (const [id, entry] of rows) if (!ids.has(id)) { entry.row.remove(); rows.delete(id); }
  state.jobs.forEach((job, index) => {
    const entry = rows.get(job.id) || makeRow(job);
    if ($("job-list").children[index] !== entry.row) $("job-list").insertBefore(entry.row, $("job-list").children[index] || null);
    entry.film.style.setProperty("--done", `${job.percent}%`);
    entry.film.classList.toggle("full", job.status === "done");
    entry.film.classList.toggle("off", ["queued", "cancelled", "error"].includes(job.status));
    entry.status.textContent = statusText(job);
    entry.status.classList.toggle("error", job.status === "error");
    const now = job.cancelling ? "cancelling" : job.status;
    if (entry.state === now) return;
    if (entry.state && entry.state !== "down" && !ACTIVE.includes(job.status)) $("live").textContent = `${job.title}: ${statusText(job)}`;
    entry.state = now;
    const buttons = [];
    if (ACTIVE.includes(now)) buttons.push(action("취소", job, () => api(`jobs/${job.id}/cancel`, {})));
    if (job.status === "done") buttons.push(action("파일 보기", job, () => api(`jobs/${job.id}/reveal`, {})));
    if (["error", "cancelled"].includes(job.status)) buttons.push(action("다시 받기", job, async () => {
      await api("info", { url: `https://youtu.be/${job.video}` });  // 앱을 다시 켠 뒤에도 받을 수 있게 정보를 새로 읽는다.
      await api("jobs", { id: job.video, key: job.key, subtitle: job.subtitle });
      await api(`jobs/${job.id}/remove`, {});
    }));
    if (!ACTIVE.includes(job.status)) buttons.push(action("지우기", job, () => api(`jobs/${job.id}/remove`, {})));
    entry.actions.replaceChildren(...buttons);
  });
}

/** 앱의 상태를 읽고 다음 확인을 예약한다. 연결이 끊기고 이어지는 일은 모두 여기서 정한다. */
async function check() {
  clearTimeout(timer);
  const mine = ++turn;
  let state;
  try {
    state = await api("state", undefined, 8000);
    if (state.app !== "youtube-downloader") throw new Error();
  } catch {
    if (mine !== turn) return;
    misses++;
    // 한 번 놓친 것으로는 꺼졌다고 보지 않는다.
    if (linked && !down && misses < 2) return later(800);
    if (linked && !down) goDown("lost");
    if (launched && Date.now() - launched > 30_000) askToOpen();
    return later(launched ? 1000 : 2000);
  }
  if (mine === turn) goOnline(state);
}
function later(delay) {
  clearTimeout(timer);
  if (!document.hidden || delay < 2000) timer = setTimeout(check, delay);  // 가려진 화면은 다시 보일 때 확인한다.
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && (linked || misses)) check(); });

function goOnline(state) {
  misses = 0;
  if (state.version !== VERSION) {
    if (!REMOTE) return location.reload();  // 앱이 새 버전으로 바뀌었다.
    linked = false;
    showApp(false);
    $("connect-error").textContent = "설치된 앱과 이 화면의 버전이 다릅니다. 앱을 끄고 새 버전을 받아 주세요.";
    return;
  }
  const back = down, first = !linked;
  linked = true;
  down = "";
  launched = 0;
  memory.set("connected", "1");
  if (back || first) {
    showApp(true);
    $("down").hidden = true;
    launchStatus("");
    setButtons();
  }
  render(state);
  if (first) $("url").focus();
  if (back) {
    $("notice").textContent = "다시 연결했습니다";
    setTimeout(() => { $("notice").textContent = ""; }, 5000);
  }
  later(state.jobs.some((job) => ACTIVE.includes(job.status)) ? 700 : 5000);
}

function goDown(reason) {
  down = reason;
  $("down-title").textContent = reason === "quit" ? "앱을 껐습니다" : "앱이 꺼져 있습니다";
  $("down").hidden = false;
  $("notice").textContent = "";
  for (const id of ["find-error", "save-error", "jobs-error"]) $(id).textContent = "";
  launchStatus(reason === "quit" ? "이 창을 닫아도 됩니다. 다시 쓰려면 앱을 켜세요." : "앱이 켜지면 자동으로 다시 연결합니다.");
  $("live").textContent = $("down-title").textContent;
  for (const entry of rows.values()) {
    if (ACTIVE.includes(entry.state) || entry.state === "cancelling") {
      entry.status.textContent = "앱이 꺼져 중단됨";
      entry.film.classList.add("off");
    }
    entry.state = "down";  // 다시 연결되면 버튼을 새로 만든다.
  }
  setButtons();
}
/** 앱이 있어야 되는 버튼은 꺼진 동안 누를 수 없다. */
function setButtons() {
  $("quit").hidden = Boolean(down);
  for (const button of document.querySelectorAll("#find button, #save button, #jobs button")) button.disabled = Boolean(down);
}
/** 요청이 실패한 까닭을 보여 준다. 앱이 꺼진 것이면 위쪽 안내 하나로 모은다. */
async function report(id, error) {
  if (!error.offline) { $(id).textContent = error.message; return; }
  await check();
  if (!down && misses) {
    await new Promise((done) => setTimeout(done, 800));
    await check();
  }
  if (!down) $(id).textContent = "앱과 연결이 잠깐 끊겼습니다. 다시 눌러 주세요.";
}

/** 앱이 등록해 둔 전용 주소를 열어 앱을 켠다. 주소에는 아무 정보도 담지 않는다. */
function launch() {
  launched = Date.now();
  launchStatus("앱을 켜는 중입니다. 브라우저가 앱을 열지 물으면 허용해 주세요.");
  location.href = "youtube-downloader://open";
  later(1000);
}
function askToOpen() {
  launched = 0;
  const link = $("get").cloneNode(true);
  link.removeAttribute("id");
  link.className = "";
  launchStatus("앱 파일을 직접 더블클릭해 주세요. 켜지면 자동으로 연결됩니다. 앱이 없거나 1.2.0보다 오래된 앱이면 새로 받으세요. ", link);
}
function launchStatus(text, link) {
  for (const place of document.querySelectorAll(".launch-status")) place.replaceChildren(text, ...(link ? [link.cloneNode(true)] : []));
}
for (const button of document.querySelectorAll(".launch")) button.addEventListener("click", launch);
$("retry").addEventListener("click", async () => {
  $("retry").disabled = true;
  await check();
  $("retry").disabled = false;
  if (down && !launched) launchStatus("아직 앱이 꺼져 있습니다. 앱이 켜지면 자동으로 다시 연결합니다.");
});

for (const [id, path] of [["folder-open", "folder/open"], ["folder-choose", "folder/choose"], ["clear", "jobs/clear"]]) {
  $(id).addEventListener("click", async () => {
    $("jobs-error").textContent = "";
    try { render(await api(path, {})); } catch (error) { await report("jobs-error", error); }
  });
}

function showApp(shown) {
  $("setup").hidden = shown;
  $("app").hidden = !shown;
}
/** 첫 화면에서 연결한다. 브라우저가 권한을 물을 수 있으므로 시간 제한을 두지 않는다. */
async function connect() {
  $("connect-error").textContent = "";
  $("connect").disabled = true;
  try {
    goOnline(await api("state"));
  } catch (error) {
    $("connect-error").textContent = error.message;
    $("connect-launch").hidden = false;
    $("connect-launch").scrollIntoView({ block: "nearest" });
    misses++;
    later(2000);
  } finally {
    $("connect").disabled = false;
  }
}
$("connect").addEventListener("click", connect);
$("quit").addEventListener("click", async () => {
  const busy = [...rows.values()].some((entry) => ACTIVE.includes(entry.state));
  if (busy && !confirm("받는 중인 영상이 있습니다. 취소하고 앱을 끌까요?")) return;
  $("jobs-error").textContent = "";
  try {
    await api("quit", {});
    turn++;  // 끄기 전에 보낸 확인의 답은 버린다.
    goDown("quit");
    $("down-title").focus();
    later(2000);
  } catch (error) { await report("jobs-error", error); }
});

/** 접속한 컴퓨터에 맞는 파일을 먼저 보여 준다. 휴대폰에서는 받을 수 없다고 알린다. */
async function showDownloads() {
  const agent = navigator.userAgent;
  const tablet = /Macintosh/.test(agent) && navigator.maxTouchPoints > 1;  // iPad는 Mac이라고 답한다.
  if (tablet || /Android|iPhone|iPad|iPod/.test(agent)) {
    $("computer").hidden = true;
    $("phone").hidden = false;
    $("lead").textContent = "Mac이나 Windows 컴퓨터에서 쓰는 앱입니다. 컴퓨터에서 이 주소를 열어 주세요.";
    return;
  }
  const [arm, intel, windows] = document.querySelectorAll("[data-os] .steps a");
  let first = arm;
  if (/Windows/.test(agent)) {
    first = windows;
    document.querySelector("[name=os][value=windows]").checked = true;
    showSteps();
  } else {
    try {
      if ((await navigator.userAgentData.getHighEntropyValues(["architecture"])).architecture === "x86") first = intel;
    } catch { /* 칩을 알려 주지 않는 브라우저에서는 Apple Silicon을 먼저 보여 준다. */ }
  }
  $("get").textContent = first.textContent;
  $("get").href = first.href;
  $("others").replaceChildren(...[arm, intel, windows].filter((link) => link !== first).map((link) => link.cloneNode(true)));
}
function showSteps() {
  const os = document.querySelector("[name=os]:checked").value;
  for (const part of document.querySelectorAll("[data-os]")) part.hidden = part.dataset.os !== os;
}
document.querySelector(".switch").addEventListener("change", showSteps);

$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(location.href.split("#")[0]);
    $("copy").textContent = "주소를 복사했습니다";
  } catch { $("copy").textContent = location.host + location.pathname; }
});

/** 첫 화면의 컬러바. 처음에 한 번 채워지고, 그 뒤로는 끌어서 움직인다. */
function showBars() {
  const scrub = $("scrub");
  const paint = (percent) => {
    document.querySelector(".hero").style.setProperty("--done", `${percent}%`);
  };
  let playing = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  scrub.addEventListener("input", () => { playing = false; paint(Number(scrub.value)); });
  if (!playing) return;
  const end = Number(scrub.value), begin = performance.now();
  const step = (now) => {
    if (!playing) return;
    const t = Math.min(1, Math.max(0, now - begin) / 2200);
    paint(end * t);
    if (t < 1) requestAnimationFrame(step); else playing = false;
  };
  requestAnimationFrame(step);
}

showDownloads();
if (REMOTE) {
  showBars();
  // 처음 온 사람에게 권한 창이 갑자기 뜨지 않도록, 한 번 연결한 뒤에만 자동으로 연결한다.
  if (memory.get("connected")) connect();
} else {
  showApp(true);
  $("url").focus();
  check();
}
