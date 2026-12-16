// NewzRing landing — answer demo, topic chips, interrupt demo, language toggle, CTA.
// Pure helpers are exported (and unit-tested under Node); every DOM access lives inside boot().

export function currentSentenceIndex(sentences, t) {
  let index = -1;
  for (let i = 0; i < sentences.length; i += 1) {
    if (sentences[i].t <= t) index = i;
    else break;
  }
  return index;
}

// Same rules as newtalk/auth/phone.py::normalize_in_phone. Returns 10 digits or null.
export function normalizeIndianPhone(raw) {
  let digits = String(raw ?? "").replace(/\D/g, "");
  if (digits.startsWith("0091")) digits = digits.slice(4);
  else if (digits.startsWith("91") && digits.length === 12) digits = digits.slice(2);
  else if (digits.startsWith("0") && digits.length === 11) digits = digits.slice(1);
  return /^[6-9]\d{9}$/.test(digits) ? digits : null;
}

export function buildSignupUrl(digits) {
  return `/app/#/login?phone=${digits}`;
}

const LANG_KEY = "nr-lang";
const HTML_LANG = { en: "en", hinglish: "hi-Latn" };

function boot() {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let copy = null;
  let samples = null;
  let lang = "en";
  let topic = "markets";

  const store = {
    get() { try { return localStorage.getItem(LANG_KEY); } catch { return null; } },
    set(v) { try { localStorage.setItem(LANG_KEY, v); } catch { /* storage blocked: ignore */ } },
  };
  const t = (key) => copy?.[lang]?.[key] ?? copy?.en?.[key] ?? "";

  // ---- one audio element for the whole page, so two clips can never overlap ----
  const player = new Audio();
  player.preload = "none";
  let releaseOwner = null;

  function takePlayer(onRelease) {
    if (releaseOwner) releaseOwner();
    player.pause();
    player.onended = player.ontimeupdate = player.onerror = null;
    releaseOwner = onRelease;
  }
  function stopPlayer() {
    if (releaseOwner) releaseOwner();
    releaseOwner = null;
    player.pause();
    player.onended = player.ontimeupdate = player.onerror = null;
  }
  async function playClip(src) {
    player.src = src;
    player.currentTime = 0;
    await player.play(); // rejects when autoplay is blocked: callers show a hint
  }

  function setText(node, key) {
    node.setAttribute("data-i18n", key);
    node.textContent = t(key);
  }

  // ---- hero: answer the call ----
  const call = $("#call");
  const answer = $("#answer");
  const answerLabel = $("#answer-label");
  const caption = $("#caption");
  const nudge = $("#nudge");
  const tagNodes = $$(".tags li");

  function setHeroState(state) {
    answer.dataset.state = state;
    const key = { idle: "hero.answer", playing: "hero.hangup", ended: "common.replay" }[state];
    setText(answerLabel, key);
    $("use", answer).setAttribute("href", state === "ended" ? "#i-replay" : "#i-call");
    call.classList.toggle("is-answered", state !== "idle");
    nudge.hidden = state !== "ended";
  }
  function showCaption(text) {
    const p = document.createElement("p");
    p.textContent = text;
    caption.replaceChildren(p);
  }
  function showHint(key) {
    const p = document.createElement("p");
    p.className = "call__hint";
    setText(p, key);
    caption.replaceChildren(p);
  }
  function resetHero() {
    tagNodes.forEach((n) => n.classList.remove("is-lit"));
    showHint("hero.hint");
    setHeroState("idle");
  }
  function lightTags(sentences, index) {
    const lit = new Set(sentences.slice(0, index + 1).flatMap((s) => s.tags));
    tagNodes.forEach((n) => n.classList.toggle("is-lit", lit.has(n.dataset.tag)));
  }

  async function playHero() {
    const clip = samples.hero[lang];
    takePlayer(resetHero);
    tagNodes.forEach((n) => n.classList.remove("is-lit"));
    showCaption("");
    setHeroState("playing");
    let shown = -2;
    player.ontimeupdate = () => {
      const i = currentSentenceIndex(clip.sentences, player.currentTime);
      if (i === shown || i < 0) return;
      shown = i;
      showCaption(clip.sentences[i].text);
      lightTags(clip.sentences, i);
    };
    player.onended = () => { releaseOwner = null; setHeroState("ended"); };
    player.onerror = () => { stopPlayer(); showHint("hero.retry"); };
    try {
      await playClip(clip.audio);
    } catch {
      stopPlayer();
      showHint("hero.retry");
    }
  }
  answer.addEventListener("click", () => {
    if (answer.dataset.state === "playing") stopPlayer();
    else playHero();
  });

  // ---- pick your world ----
  const chips = $("#chips");
  const worldLine = $("#world-line");
  const worldPlay = $("#world-play");

  function setWorldPlayState(state) {
    worldPlay.dataset.state = state;
    setText($("span", worldPlay), state === "playing" ? "world.stop" : "world.play");
    $("use", worldPlay).setAttribute("href", state === "playing" ? "#i-replay" : "#i-play");
  }
  function renderChips() {
    chips.replaceChildren(...Object.entries(samples.topics).map(([slug, entry]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      b.dataset.topic = slug;
      b.textContent = entry.label[lang];
      b.setAttribute("aria-pressed", String(slug === topic));
      const li = document.createElement("li");
      li.append(b);
      return li;
    }));
    worldLine.textContent = samples.topics[topic].line[lang];
  }
  chips.addEventListener("click", (e) => {
    const b = e.target.closest("button.chip");
    if (!b) return;
    stopPlayer();
    topic = b.dataset.topic;
    $$("button.chip", chips).forEach((c) => c.setAttribute("aria-pressed", String(c === b)));
    worldLine.textContent = samples.topics[topic].line[lang];
  });
  worldPlay.addEventListener("click", async () => {
    if (worldPlay.dataset.state === "playing") { stopPlayer(); return; }
    takePlayer(() => setWorldPlayState("idle"));
    setWorldPlayState("playing");
    player.onended = () => { releaseOwner = null; setWorldPlayState("idle"); };
    player.onerror = () => { stopPlayer(); worldLine.textContent = t("hero.retry"); };
    try {
      await playClip(samples.topics[topic].audio[lang]);
    } catch {
      stopPlayer();
      worldLine.textContent = t("hero.retry");
    }
  });

  // ---- interrupt me ----
  const chat = $("#chat");
  const chatReplay = $("#chat-replay");
  const bubbles = $$(".bubble", chat);
  let chatTimers = [];

  function revealChat() {
    chatTimers.forEach(clearTimeout);
    bubbles.forEach((b) => b.classList.remove("is-in"));
    chatReplay.hidden = true;
    chatTimers = bubbles.map((b, i) => setTimeout(() => {
      b.classList.add("is-in");
      if (i === bubbles.length - 1) chatReplay.hidden = false;
    }, 250 + i * 1300));
  }
  chatReplay.addEventListener("click", revealChat);
  if (!reducedMotion && "IntersectionObserver" in window) {
    chat.dataset.armed = "";
    const io = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      io.disconnect();
      revealChat();
    }, { threshold: 0.35 });
    io.observe(chat);
  } else {
    chatReplay.hidden = true; // everything is already visible
  }

  // ---- language toggle ----
  function applyLang(next) {
    if (!copy) return; // strings not loaded yet: keep the static English page
    const y = window.scrollY;
    lang = next;
    stopPlayer();
    document.documentElement.lang = HTML_LANG[lang];
    $$("[data-i18n]").forEach((n) => { n.textContent = t(n.getAttribute("data-i18n")); });
    $$(".lang button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
    if (samples) renderChips();
    setWorldPlayState("idle");
    resetHero();
    store.set(lang);
    window.scrollTo({ top: y, behavior: "instant" });
  }
  $$(".lang button").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.lang !== lang) applyLang(b.dataset.lang);
  }));

  // ---- phone CTA (hero + final) ----
  $$("form[data-cta]").forEach((form) => {
    const input = $("input[name=phone]", form);
    const error = $(".cta-form__error", form);
    form.noValidate = true;
    input.addEventListener("input", () => { error.textContent = ""; input.removeAttribute("aria-invalid"); });
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const digits = normalizeIndianPhone(input.value);
      if (!digits) {
        error.textContent = t("phone.error") || "Enter a 10-digit Indian mobile number";
        input.setAttribute("aria-invalid", "true");
        input.focus();
        return;
      }
      window.location.href = buildSignupUrl(digits); // the number only ever goes into the /app/ URL fragment
    });
  });

  // ---- load copy + samples, then enable the interactive bits ----
  Promise.all([
    fetch("/copy.json").then((r) => r.json()),
    fetch("/samples.json").then((r) => r.json()),
  ]).then(([c, s]) => {
    copy = c;
    samples = s;
    const saved = store.get();
    lang = saved === "hinglish" ? "hinglish" : "en";
    renderChips();
    $$("[data-needs-js]:not(#chat-replay)").forEach((n) => { n.hidden = false; });
    if (lang !== "en") applyLang(lang);
  }).catch(() => {
    // Static English page stays fully readable; only the demos stay hidden.
  });
}

if (typeof document !== "undefined") boot();
