"use strict";

const $ = id => document.getElementById(id);
const home = $("home");
const detail = $("detail");
const search = $("search");
const catalogMessage = $("catalog-message");
const catalogAction = $("catalog-action");
const defaultTitle = document.title;
const pageURL = location.pathname + location.search;
const recommended = ["decrease-decline", "rebuild-restore", "transform-turn-into-convert"];
let catalog = [];
let groupIndex = new Map();
let level = "";
let isLoaded = false;
let playing = null;

// Assets use the release <base>. Navigation always uses the public document URL.
for (const link of document.querySelectorAll('a[href^="#"]')) {
  link.setAttribute("href", pageURL + link.getAttribute("href"));
}
document.querySelector(".brand").setAttribute("href", pageURL);
if ("scrollRestoration" in history) history.scrollRestoration = "manual";

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function en(tag, className, text) {
  const node = element(tag, className, text);
  node.lang = "en";
  return node;
}

function normalize(text) {
  return text.toLocaleLowerCase().replace(/ё/g, "е").replace(/[‘’]/g, "'").trim();
}

function pluralGroups(count) {
  const ending = count % 10;
  if (count % 100 < 11 || count % 100 > 14) {
    if (ending === 1) return "группа";
    if (ending >= 2 && ending <= 4) return "группы";
  }
  return "групп";
}

function levelBadge(name) {
  const badge = element("span", "level", name);
  badge.setAttribute("aria-label", "Уровень " + name);
  return badge;
}

function readingOrder(group) {
  if (group.id !== "transform-turn-into-convert") return group.words;
  return [...group.words].sort((a, b) => Number(b.en === "turn into") - Number(a.en === "turn into"));
}

function wordLabel(group, word) {
  return group.id === "rebuild-restore" && word.en === "rebuild" ? "rebuild (rebuilt)" : word.en;
}

function groupCard(group) {
  const link = element("a", "group-link");
  link.href = pageURL + "#group/" + encodeURIComponent(group.id);
  link.dataset.group = group.id;
  const top = element("span", "card-top");
  const arrow = element("span", "link-arrow");
  arrow.setAttribute("aria-hidden", "true");
  top.append(levelBadge(group.level), arrow);
  const words = en("span", "word-list");
  readingOrder(group).forEach((word, index) => {
    if (index) words.append(element("span", "join", " / "));
    words.append(document.createTextNode(wordLabel(group, word)));
  });
  link.append(top, words, element("span", "card-question", group.title));
  return link;
}

function renderLevels() {
  const levels = [...new Set(catalog.map(group => group.level))].sort();
  for (const value of ["", ...levels]) {
    const button = element("button", "", value || "Все");
    button.type = "button";
    button.dataset.level = value;
    button.setAttribute("aria-pressed", String(level === value));
    button.addEventListener("click", () => {
      level = value;
      renderList();
    });
    $("filters").append(button);
  }
}

function renderList() {
  const tokens = normalize(search.value).split(/\s+/).filter(Boolean);
  const matches = catalog.filter(group => (!level || level === group.level) &&
    tokens.every(token => group.searchText.includes(token)));
  const featured = recommended.map(id => matches.find(group => group.id === id)).filter(Boolean);
  const others = matches.filter(group => !recommended.includes(group.id));
  $("recommended-groups").replaceChildren(...featured.map(groupCard));
  $("other-groups").replaceChildren(...others.map(groupCard));
  $("recommended-section").hidden = !featured.length;
  $("other-section").hidden = !others.length;
  $("other-title").hidden = !featured.length;
  $("result-count").textContent = matches.length + " " + pluralGroups(matches.length);
  $("clear-search").hidden = !search.value;
  for (const button of $("filters").children) {
    button.setAttribute("aria-pressed", String(button.dataset.level === level));
  }
  catalogMessage.hidden = matches.length > 0;
  catalogAction.hidden = matches.length > 0;
  if (!matches.length) {
    catalogMessage.textContent = "По этому запросу групп пока нет.";
    catalogAction.textContent = "Сбросить поиск и фильтр";
  }
}

function stopAudio() {
  if (!playing) return;
  const { audio, button } = playing;
  playing = null;
  button.setAttribute("aria-pressed", "false");
  audio.pause();
}

function play(button) {
  const wasPlaying = playing?.button === button;
  stopAudio();
  $("audio-status").textContent = "";
  if (wasPlaying) return;
  const audio = new Audio(button.dataset.audio);
  const finish = failed => {
    if (playing?.audio !== audio) return;
    playing = null;
    button.setAttribute("aria-pressed", "false");
    if (failed) $("audio-status").textContent = "Не удалось воспроизвести запись. Проверьте офлайн-копию или попробуйте с интернетом.";
  };
  audio.addEventListener("ended", () => finish(false), { once: true });
  audio.addEventListener("error", () => finish(true), { once: true });
  playing = { audio, button };
  button.setAttribute("aria-pressed", "true");
  audio.play().catch(() => finish(true));
}

function audioButton(group, word, index, kind) {
  const button = element("button", "audio");
  button.type = "button";
  button.dataset.audio = "audio/" + encodeURIComponent(group.id) + "-" + index + "-" + kind + ".mp3";
  const label = (kind === "word" ? "Послушать слово: " + word.en : "Послушать пример: " + word.example) + ". Голос Ryan";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.setAttribute("aria-pressed", "false");
  button.addEventListener("click", () => play(button));
  return button;
}

function wordCard(group, word, index) {
  const card = element("article", "word");
  card.dataset.word = word.id;
  const head = element("div", "lemma-row");
  head.append(en("h2", "", wordLabel(group, word)), audioButton(group, word, index, "word"));
  card.append(head, element("p", "meaning", word.ru), en("p", "usage", word.usage));
  const example = element("div", "example");
  const row = element("div", "example-row");
  row.append(en("p", "example-text", word.example), audioButton(group, word, index, "example"));
  example.append(row, element("p", "translation", word.translation));
  card.append(example);
  return card;
}

function renderGroup(group) {
  const title = element("h1", "", group?.title || "Группа не найдена");
  title.id = "group-title";
  title.tabIndex = -1;
  const intro = element("div", "group-intro");
  const content = $("group-content");
  if (!group) {
    intro.append(title, element("p", "decision", "Вернитесь в каталог, чтобы выбрать группу слов."));
    content.replaceChildren(intro);
    return;
  }
  intro.append(levelBadge(group.level), title, element("p", "decision", group.decision));
  const words = element("div", "words");
  words.append(...readingOrder(group).map(word => wordCard(group, word, group.words.indexOf(word))));
  content.replaceChildren(intro, words);
  if (group.caveat) {
    const nuance = element("aside", "nuance");
    nuance.append(element("h2", "", "Тонкость"), element("p", "", group.caveat));
    content.append(nuance);
  }
  content.append(element("p", "voice-note", "Британское произношение · Ryan"));
}

function showRoute(moveFocus) {
  if (!isLoaded) return;
  const isGroup = location.hash.startsWith("#group/");
  stopAudio();
  $("audio-status").textContent = "";
  home.hidden = isGroup;
  detail.hidden = !isGroup;
  if (isGroup) {
    let id;
    try { id = decodeURIComponent(location.hash.slice(7)); } catch { id = ""; }
    const group = groupIndex.get(id);
    renderGroup(group);
    document.title = (group?.title || "Группа не найдена") + " · English Contrast";
    window.scrollTo({ top: 0, behavior: "instant" });
    if (moveFocus) $("group-title").focus({ preventScroll: true });
    return;
  }
  document.title = defaultTitle;
  if (!moveFocus) return;
  const state = history.state;
  if (state?.view === "catalog") {
    if (search.value !== state.query || level !== state.level) {
      search.value = state.query || "";
      level = state.level || "";
      renderList();
    }
    const link = [...$("groups").querySelectorAll("a[data-group]")].find(item => item.dataset.group === state.group);
    (link || $("catalog")).focus({ preventScroll: true });
    window.scrollTo({ top: state.y, behavior: "instant" });
  } else {
    $("catalog").focus({ preventScroll: true });
    $("catalog").scrollIntoView({ behavior: "instant" });
  }
}

function plainClick(event) {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
}

$("groups").addEventListener("click", event => {
  const link = event.target.closest("a[data-group]");
  if (!link || !plainClick(event)) return;
  event.preventDefault();
  history.replaceState({ view: "catalog", y: scrollY, group: link.dataset.group, query: search.value, level }, "");
  history.pushState({ view: "group", fromCatalog: true }, "", link.href);
  showRoute(true);
});

$("back-to-catalog").addEventListener("click", event => {
  if (!plainClick(event)) return;
  event.preventDefault();
  if (history.state?.fromCatalog) history.back();
  else {
    history.replaceState(null, "", pageURL + "#catalog");
    showRoute(true);
  }
});

for (const link of document.querySelectorAll(".offline-link, .skip-link, .primary")) {
  link.addEventListener("click", event => {
    if (!plainClick(event)) return;
    const target = document.getElementById(link.hash.slice(1));
    if (!target) return;
    event.preventDefault();
    target.focus({ preventScroll: true });
    target.scrollIntoView();
  });
}

window.addEventListener("hashchange", () => showRoute(true));
window.addEventListener("pagehide", stopAudio);
search.addEventListener("input", () => { if (isLoaded) renderList(); });
$("clear-search").addEventListener("click", () => {
  search.value = "";
  renderList();
  search.focus();
});
catalogAction.addEventListener("click", () => {
  if (!isLoaded) { loadCatalog(); return; }
  level = "";
  search.value = "";
  renderList();
  search.focus();
});

async function loadCatalog() {
  catalogAction.hidden = true;
  catalogMessage.hidden = false;
  catalogMessage.textContent = "Загружаем группы слов…";
  try {
    const response = await fetch("./data/groups.json");
    if (!response.ok) throw new Error("Catalog unavailable");
    catalog = await response.json();
    for (const group of catalog) {
      group.searchText = normalize([group.title, group.decision, group.caveat,
        ...group.words.flatMap(w => [wordLabel(group, w), w.ru, w.usage, w.example, w.translation])].join(" "));
    }
    groupIndex = new Map(catalog.map(group => [group.id, group]));
    if (history.state?.view === "catalog") {
      search.value = history.state.query || "";
      level = history.state.level || "";
    }
    renderLevels();
    renderList();
    isLoaded = true;
    showRoute(false);
  } catch {
    catalogMessage.textContent = "Не удалось загрузить группы слов.";
    catalogAction.textContent = "Повторить загрузку";
    catalogAction.hidden = false;
  }
}

loadCatalog();
