"use strict";

// ── tiny helpers ────────────────────────────────────────────────────────────────────────────
const $ = (sel, root = document) => root.querySelector(sel);

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

async function api(method, path, body) {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) {
    const err = new Error(detailText(data) || res.statusText);
    err.status = res.status;
    err.data = data;
    err.fields = fieldErrors(data);
    err.retryAfter = parseInt(res.headers.get("Retry-After") || "0", 10) || 0;
    if (res.status === 401 && !path.startsWith("/auth/")) sessionLost();
    throw err;
  }
  return data;
}

function detailText(data) {
  if (!data || !data.detail) return "";
  if (typeof data.detail === "string") return data.detail;
  if (!Array.isArray(data.detail)) return data.detail.message || "";
  return data.detail.map((d) => d.msg.replace(/^Value error, /, "")).join(" ");
}
function fieldErrors(data) {
  const out = {};
  if (data && Array.isArray(data.detail)) {
    for (const d of data.detail) out[(d.loc || []).slice(1).join(".")] = d.msg.replace(/^Value error, /, "");
  }
  return out;
}

let toastTimer;
function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4500);
}

// ── interface language (EN / हिन्दी) ───────────────────────────────────────────────────────────
const TRIAL_DAYS = 5;
const WAITLIST_EMAIL = "waitlist@newzring.example"; // placeholder until the real waitlist address exists

const I18N = {
  en: {
    tagline: "your daily news call",
    signOut: "Sign out",
    back: "Back",
    next: "Next",
    // login
    phone: "Mobile number",
    sendCode: "Send code",
    sendFailed: "Something went wrong. Please try again.",
    loginTitle: "Get your daily news call",
    loginSub: "Enter your mobile number. We'll text you a 6-digit code.",
    loginFine: "Free for 5 days · no card · 5 min a day",
    // otp
    otpTitle: "Enter the code",
    otpSub: "We sent a 6-digit code to",
    otpLabel: "6-digit code",
    resend: "Resend code",
    resendIn: "Resend in",
    changeNumber: "Change number",
    otp_invalid: "That code isn't right",
    otp_expired: "Code expired — resend",
    otp_too_many_attempts: "Too many tries — resend",
    // onboarding
    stepOf: "Step {n} of 3",
    callName: "What should Jiya call you?",
    language: "Language",
    onb1Title: "About you",
    onb2Title: "What do you want to hear about?",
    onb3Title: "When should we call?",
    topicsHint: "Pick as many as you like. Jiya only talks about what you pick, plus one can't-miss story if something huge happens.",
    freeText: "Anything specific? (optional)",
    freeTextHint: "Anything specific? e.g. Nifty, RCB, semiconductors",
    callTime: "Daily call time",
    callTimeHint: "We only call between 7 am and 9 pm",
    timeRange: "Choose a time between 7:00 am and 9:00 pm.",
    tz: "Time zone",
    needName: "Please tell us your name.",
    needInterest: "Pick at least one topic or describe what you want.",
    consentText: "I agree that NewzRing may call this number every day at the time I chose to read me a news briefing (max 5 minutes). I can pause or stop any time in the app or by pressing 9 on a call.",
    needConsent: "Please tick the box to agree.",
    startTrial: "Start my free 5 days",
    // home
    trialActive: "Day {d} of 5 · {n} days left",
    trialActive1: "Day {d} of 5 · 1 day left",
    trialExpired: "Your free trial has ended — join the waitlist",
    joinWaitlist: "Join the waitlist",
    waitlistSubject: "NewzRing waitlist",
    nextCall: "Next call",
    today: "today",
    tomorrow: "tomorrow",
    nextCallPaused: "Calls are paused",
    nextCallNone: "No upcoming calls",
    interestsTitle: "Your interests",
    understood: "Jiya understood",
    save: "Save",
    saved: "Saved",
    pause: "Pause calls",
    resume: "Resume calls",
    tryTitle: "Try it now",
    tryHint: "Get a briefing right away. You can do this 3 times a day.",
    callNow: "Call me now",
    callRinging: "Your phone will ring in a few seconds — pick up!",
    pausedBanner: "Calls are paused.",
    recentTitle: "Recent calls",
    none: "Nothing yet.",
    privacyTitle: "Privacy",
    dangerTitle: "Delete my account",
    dangerHint: "Erases your profile, preferences, transcripts and history. This can't be undone.",
    delete: "Delete everything",
    confirmDelete: "Delete your account and all your data permanently?",
    daily: "Daily call",
    reminder: "Reminder",
    testCall: "Test call",
    st: { ready: "ready", rung: "rang", answered: "answered", completed: "completed", missed: "missed", failed: "failed", undeliverable: "not delivered", pending: "pending" },
  },
  hi: {
    tagline: "आपकी रोज़ की न्यूज़ कॉल",
    signOut: "साइन आउट",
    back: "पीछे",
    next: "आगे",
    phone: "मोबाइल नंबर",
    sendCode: "कोड भेजें",
    sendFailed: "कुछ गड़बड़ हो गई। कृपया फिर कोशिश करें।",
    loginTitle: "पाइए अपनी रोज़ की न्यूज़ कॉल",
    loginSub: "अपना मोबाइल नंबर डालिए। हम आपको 6 अंकों का कोड SMS करेंगे।",
    loginFine: "5 दिन मुफ़्त · कार्ड नहीं · रोज़ 5 मिनट",
    otpTitle: "कोड डालिए",
    otpSub: "हमने 6 अंकों का कोड भेजा है:",
    otpLabel: "6 अंकों का कोड",
    resend: "कोड दोबारा भेजें",
    resendIn: "दोबारा भेजें",
    changeNumber: "नंबर बदलें",
    otp_invalid: "यह कोड सही नहीं है",
    otp_expired: "कोड की समय-सीमा खत्म — दोबारा भेजें",
    otp_too_many_attempts: "बहुत ज़्यादा कोशिशें — दोबारा भेजें",
    stepOf: "चरण {n} / 3",
    callName: "Jiya आपको क्या कहकर बुलाए?",
    language: "भाषा",
    onb1Title: "आपके बारे में",
    onb2Title: "आप किस बारे में सुनना चाहते हैं?",
    onb3Title: "हम कब कॉल करें?",
    topicsHint: "जितने चाहें चुनिए। Jiya सिर्फ़ वही बताएगी जो आप चुनेंगे, और कोई बहुत बड़ी खबर हो तो वह भी।",
    freeText: "कुछ ख़ास? (वैकल्पिक)",
    freeTextHint: "कुछ ख़ास? जैसे Nifty, RCB, semiconductors",
    callTime: "रोज़ की कॉल का समय",
    callTimeHint: "हम सिर्फ़ सुबह 7 से रात 9 बजे के बीच कॉल करते हैं",
    timeRange: "सुबह 7:00 से रात 9:00 के बीच का समय चुनिए।",
    tz: "टाइम ज़ोन",
    needName: "कृपया अपना नाम बताइए।",
    needInterest: "कम से कम एक विषय चुनिए या बताइए कि आपको क्या चाहिए।",
    consentText: "मैं सहमत हूँ कि NewzRing मुझे इस नंबर पर रोज़, मेरे चुने हुए समय पर, न्यूज़ ब्रीफ़िंग सुनाने के लिए कॉल कर सकता है (अधिकतम 5 मिनट)। मैं ऐप में या कॉल पर 9 दबाकर कभी भी कॉल रोक या बंद कर सकता/सकती हूँ।",
    needConsent: "सहमत होने के लिए बॉक्स पर टिक कीजिए।",
    startTrial: "मेरे 5 मुफ़्त दिन शुरू करें",
    trialActive: "दिन {d} / 5 · {n} दिन बाकी",
    trialActive1: "दिन {d} / 5 · 1 दिन बाकी",
    trialExpired: "आपका मुफ़्त ट्रायल खत्म हो गया है — वेटलिस्ट में जुड़ें",
    joinWaitlist: "वेटलिस्ट में जुड़ें",
    waitlistSubject: "NewzRing वेटलिस्ट",
    nextCall: "अगली कॉल",
    today: "आज",
    tomorrow: "कल",
    nextCallPaused: "कॉल रुकी हुई हैं",
    nextCallNone: "कोई अगली कॉल नहीं",
    interestsTitle: "आपकी पसंद",
    understood: "Jiya ने ये समझा",
    save: "सेव करें",
    saved: "सेव हो गया",
    pause: "कॉल रोकें",
    resume: "कॉल फिर शुरू करें",
    tryTitle: "अभी आज़माएँ",
    tryHint: "तुरंत ब्रीफ़िंग पाइए। दिन में 3 बार कर सकते हैं।",
    callNow: "अभी कॉल करो",
    callRinging: "कुछ ही सेकंड में आपका फ़ोन बजेगा — उठाइए!",
    pausedBanner: "कॉल रुकी हुई हैं।",
    recentTitle: "हाल की कॉल",
    none: "अभी कुछ नहीं।",
    privacyTitle: "प्राइवेसी",
    dangerTitle: "मेरा अकाउंट हटाएँ",
    dangerHint: "आपकी प्रोफ़ाइल, पसंद, ट्रांसक्रिप्ट और इतिहास मिट जाएगा। वापस नहीं आएगा।",
    delete: "सब कुछ मिटाएँ",
    confirmDelete: "क्या आप अपना अकाउंट और सारा डेटा हमेशा के लिए मिटाना चाहते हैं?",
    daily: "रोज़ की कॉल",
    reminder: "रिमाइंडर",
    testCall: "टेस्ट कॉल",
    st: { ready: "तैयार", rung: "रिंग हुई", answered: "उठाई", completed: "पूरी", missed: "छूटी", failed: "असफल", undeliverable: "पहुँची नहीं", pending: "बाकी" },
  },
};
let uiLang = (navigator.language || "").startsWith("hi") ? "hi" : "en";
try { uiLang = localStorage.getItem("ui") || uiLang; } catch (_) { /* private mode */ }
const t = (key, vars) => {
  let s = I18N[uiLang][key] ?? I18N.en[key] ?? key;
  if (vars && typeof s === "string") for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, v);
  return s;
};

// ── state ───────────────────────────────────────────────────────────────────────────────────
const state = { topics: [], languages: [], me: null, draft: null, calls: null, errs: {}, capture: null };
const auth = { phone: "", retryAt: 0 };
let tickTimer = null;

const TZ_ALIASES = { "Asia/Calcutta": "Asia/Kolkata", "Asia/Katmandu": "Asia/Kathmandu", "Asia/Saigon": "Asia/Ho_Chi_Minh" };
function detectTimezone(fallback) {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz ? (TZ_ALIASES[tz] || tz) : fallback;
  } catch (_) { return fallback; }
}

function draftFrom(me) {
  const p = me.profile;
  return {
    call_name: p ? p.call_name : "",
    interests: p ? [...p.interests] : [],
    free_text: p ? p.free_text : "",
    call_time: p ? p.call_time || "07:30" : "07:30",
    language: p ? p.language : me.defaults.language,
    timezone: p ? p.timezone : detectTimezone(me.defaults.timezone),
  };
}

// ── routing ─────────────────────────────────────────────────────────────────────────────────
const route = () => (location.hash.replace(/^#\/?/, "") || "").split("?")[0];
const routeParams = () => new URLSearchParams(location.hash.split("?")[1] || "");
function go(path) {
  if (location.hash === "#/" + path) navigate();
  else location.hash = "#/" + path;
}

function navigate() {
  const r = route();
  if (!state.me) {
    if (r === "login" || (r === "otp" && auth.phone)) return render();
    return go("login");
  }
  if (!state.me.onboarding_complete) {
    const m = /^onboarding\/([123])$/.exec(r);
    if (!m) return go("onboarding/1");
    const n = Number(m[1]);
    // a refresh mid-flow loses the in-memory draft: send the user back to the first incomplete step
    if (n > 1 && !state.draft.call_name.trim()) return go("onboarding/1");
    if (n > 2 && !state.draft.interests.length && !(state.draft.free_text || "").trim()) return go("onboarding/2");
    return render();
  }
  return r === "home" ? render() : go("home");
}

function sessionLost() {
  if (!state.me) return;
  state.me = null;
  go("login");
}

// ── shared bits ─────────────────────────────────────────────────────────────────────────────
function fieldError(name) {
  return h("p", { class: "error", role: "alert", "data-field": name }, state.errs[name] || "");
}

function formatPhone(raw) {
  const d = String(raw).replace(/\D/g, "").slice(-10);
  return d.length === 10 ? `${d.slice(0, 5)} ${d.slice(5)}` : d;
}

function languageField(draft) {
  const seg = h("div", { class: "seg", role: "group", "aria-label": t("language") },
    state.languages.map((l) => h("button", {
      type: "button", "aria-pressed": String(draft.language === l.code),
      onclick: () => { draft.language = l.code; syncPressed(seg, (b, i) => state.languages[i].code === draft.language); },
    }, l.label_native)));
  return seg;
}

function interestFields(draft) {
  const chips = h("div", { class: "chips", role: "group", "aria-label": t("onb2Title") },
    state.topics.map((tp) => h("button", {
      type: "button", class: "chip", "aria-pressed": String(draft.interests.includes(tp.slug)),
      onclick: (e) => {
        const on = draft.interests.includes(tp.slug);
        draft.interests = on ? draft.interests.filter((s) => s !== tp.slug) : [...draft.interests, tp.slug];
        e.currentTarget.setAttribute("aria-pressed", String(!on));
      },
    }, uiLang === "hi" ? tp.label_hi : tp.label)));
  const freeText = h("textarea", { id: "freeText", maxlength: "300", placeholder: t("freeTextHint"), "aria-label": t("freeText") });
  freeText.value = draft.free_text || "";
  const node = h("div", {},
    h("p", { class: "hint" }, t("topicsHint")), chips, fieldError("interests"),
    h("label", { class: "field" }, t("freeText"), freeText), fieldError("free_text"));
  return { node, read: () => { draft.free_text = freeText.value; } };
}

function syncPressed(container, isOn) {
  [...container.children].forEach((b, i) => b.setAttribute("aria-pressed", String(isOn(b, i))));
}

// ── views ───────────────────────────────────────────────────────────────────────────────────
function render() {
  clearTimeout(tickTimer);
  state.capture = null;
  document.documentElement.lang = uiLang === "hi" ? "hi" : "en";
  $("#tagline").textContent = state.me ? "" : ` · ${t("tagline")}`;
  $("#langToggle").textContent = uiLang === "hi" ? "EN" : "हिं";
  const out = $("#signOut");
  out.textContent = t("signOut");
  out.classList.toggle("hidden", !state.me);

  const r = route();
  let view;
  if (!state.me) view = r === "otp" ? otpScreen() : loginScreen();
  else if (!state.me.onboarding_complete) view = onboardingStep(Number(r.split("/")[1]) || 1);
  else view = homeScreen();
  $("#app").replaceChildren(view);
}

function loginScreen() {
  const prefill = (routeParams().get("phone") || "").replace(/\D/g, "").slice(-10);
  const input = h("input", {
    type: "tel", id: "phone", inputmode: "numeric", autocomplete: "tel-national",
    placeholder: "98765 43210", maxlength: "16", "aria-label": t("phone"),
  });
  input.value = auth.phoneDraft || (prefill ? formatPhone(prefill) : "");
  state.capture = () => { auth.phoneDraft = input.value; };
  const err = h("p", { class: "error", role: "alert" });
  const btn = h("button", { class: "primary block", type: "submit" }, t("sendCode"));
  const form = h("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      btn.disabled = true;
      try {
        const res = await api("POST", "/auth/otp/request", { phone: input.value });
        auth.phone = input.value;
        auth.retryAt = Date.now() + (res.retry_after || 30) * 1000;
        go("otp");
      } catch (e2) {
        err.textContent = e2.status ? e2.message || t("sendFailed") : t("sendFailed");
      } finally { btn.disabled = false; }
    },
  }, h("div", { class: "phone-row" }, h("span", { class: "prefix", "aria-hidden": "true" }, "+91"), input), err, btn);
  return h("section", { class: "card" },
    h("h1", {}, t("loginTitle")), h("p", { class: "hint" }, t("loginSub")), form,
    h("p", { class: "hint fine" }, t("loginFine")));
}

function otpScreen() {
  const code = h("input", {
    type: "text", id: "otp", class: "otp", inputmode: "numeric", autocomplete: "one-time-code",
    maxlength: "6", placeholder: "••••••", "aria-label": t("otpLabel"),
  });
  const err = h("p", { class: "error", role: "alert" });
  const resend = h("button", { class: "ghost", type: "button" }, "");
  let busy = false;
  const verify = async () => {
    if (busy || code.value.length !== 6) return;
    busy = true;
    err.textContent = "";
    try {
      const res = await api("POST", "/auth/otp/verify", { phone: auth.phone, code: code.value });
      auth.phone = ""; auth.phoneDraft = "";
      await loadMe();
      go(res.onboarding_complete ? "home" : "onboarding/1");
    } catch (e) {
      const d = e.data && e.data.detail;
      const known = d && d.code && I18N.en["otp_" + d.code] ? t("otp_" + d.code) : "";
      err.textContent = known || e.message || t("sendFailed");
      code.value = "";
      code.focus();
    } finally { busy = false; }
  };
  code.addEventListener("input", () => {
    code.value = code.value.replace(/\D/g, "");
    if (code.value.length === 6) verify();
  });
  const tick = () => {
    const left = Math.max(0, Math.ceil((auth.retryAt - Date.now()) / 1000));
    resend.disabled = left > 0;
    resend.textContent = left > 0 ? `${t("resendIn")} ${left}s` : t("resend");
    if (left > 0) tickTimer = setTimeout(tick, 500);
  };
  resend.addEventListener("click", async () => {
    err.textContent = "";
    resend.disabled = true;
    try {
      const res = await api("POST", "/auth/otp/request", { phone: auth.phone });
      auth.retryAt = Date.now() + (res.retry_after || 30) * 1000;
    } catch (e) {
      if (e.retryAfter) auth.retryAt = Date.now() + e.retryAfter * 1000;
      err.textContent = e.message || t("sendFailed");
    }
    tick();
  });
  tick();
  return h("section", { class: "card" },
    h("h1", {}, t("otpTitle")),
    h("p", { class: "hint" }, `${t("otpSub")} +91 ${formatPhone(auth.phone)}`),
    code, err,
    h("div", { class: "stack" }, resend, h("button", { class: "ghost", type: "button", onclick: () => go("login") }, t("changeNumber"))));
}

const STEP_FIELDS = { call_name: 1, language: 1, interests: 2, free_text: 2, call_time: 3, timezone: 3 };

function stepHeader(n, title) {
  return [
    h("div", { class: "steps", role: "img", "aria-label": t("stepOf", { n }) },
      [1, 2, 3].map((i) => h("span", { class: "dot" + (i <= n ? " on" : "") }))),
    h("p", { class: "step-label" }, t("stepOf", { n })),
    h("h1", {}, title),
  ];
}

function onboardingStep(n) {
  const draft = state.draft;
  const goStep = (k) => go("onboarding/" + k);

  if (n === 1) {
    const name = h("input", { type: "text", id: "callName", maxlength: "40", autocomplete: "given-name", "aria-label": t("callName") });
    name.value = draft.call_name;
    const lang = languageField(draft);
    state.capture = () => { draft.call_name = name.value; };
    const nextBtn = h("button", { class: "primary", type: "button", onclick: () => {
      draft.call_name = name.value.trim();
      state.errs = {};
      if (!draft.call_name) { state.errs.call_name = t("needName"); render(); return; }
      goStep(2);
    } }, t("next"));
    return h("section", { class: "card" }, ...stepHeader(1, t("onb1Title")),
      h("label", { class: "field" }, t("callName"), name), fieldError("call_name"),
      h("div", { class: "field" }, t("language"), lang), fieldError("language"),
      h("div", { class: "nav" }, nextBtn));
  }

  if (n === 2) {
    const fields = interestFields(draft);
    state.capture = fields.read;
    const nextBtn = h("button", { class: "primary", type: "button", onclick: () => {
      fields.read();
      state.errs = {};
      if (!draft.interests.length && !(draft.free_text || "").trim()) { state.errs.interests = t("needInterest"); render(); return; }
      goStep(3);
    } }, t("next"));
    return h("section", { class: "card" }, ...stepHeader(2, t("onb2Title")), fields.node,
      h("div", { class: "nav" }, h("button", { class: "ghost", type: "button", onclick: () => { fields.read(); goStep(1); } }, t("back")), nextBtn));
  }

  const time = h("input", { type: "time", id: "callTime", step: "300", min: "07:00", max: "21:00", "aria-label": t("callTime") });
  time.value = draft.call_time;
  const consent = h("input", { type: "checkbox", id: "consent" });
  consent.checked = !!state.consentTicked;
  state.capture = () => { draft.call_time = time.value || draft.call_time; state.consentTicked = consent.checked; };
  const formErr = h("p", { class: "error", role: "alert", "data-field": "form" }, state.errs.form || "");
  const startBtn = h("button", { class: "primary", type: "button" }, t("startTrial"));
  startBtn.addEventListener("click", async () => {
    state.capture();
    state.errs = {};
    const tv = draft.call_time || "";
    if (!tv || tv < "07:00" || tv >= "21:00") { state.errs.call_time = t("timeRange"); render(); return; }
    if (!consent.checked) { state.errs.consent = t("needConsent"); render(); return; }
    startBtn.disabled = true;
    try { await finishOnboarding(draft); }
    catch (e) {
      startBtn.disabled = false;
      const fields = e.fields || {};
      const steps = Object.keys(fields).map((f) => STEP_FIELDS[f]).filter(Boolean);
      if (steps.length) {
        state.errs = fields;
        const first = Math.min(...steps);
        if (first === 3) render(); else goStep(first);
      } else {
        state.errs = { form: e.message || t("sendFailed") };
        render();
      }
    }
  });
  return h("section", { class: "card" }, ...stepHeader(3, t("onb3Title")),
    h("label", { class: "field" }, t("callTime"), time),
    h("p", { class: "hint" }, `${t("callTimeHint")} · ${t("tz")}: ${draft.timezone}`),
    fieldError("call_time"), fieldError("timezone"),
    h("label", { class: "consent", for: "consent" }, consent, h("span", {}, t("consentText"))),
    h("p", { class: "error", role: "alert", "data-field": "consent" }, state.errs.consent || ""),
    formErr,
    h("div", { class: "nav" }, h("button", { class: "ghost", type: "button", onclick: () => { state.capture(); goStep(2); } }, t("back")), startBtn));
}

async function finishOnboarding(draft) {
  await api("PUT", "/me", {
    call_name: draft.call_name, interests: draft.interests, free_text: draft.free_text || null,
    call_time: draft.call_time, language: draft.language, timezone: draft.timezone,
  });
  state.me = await api("POST", "/me/consent", { granted: true });
  state.draft = draftFrom(state.me);
  state.errs = {}; state.consentTicked = false;
  await refreshCalls();
  go("home");
}

function trialBanner(trial) {
  if (trial.status === "active") {
    const left = trial.days_left;
    const day = Math.min(TRIAL_DAYS, Math.max(1, TRIAL_DAYS - left + 1));
    return h("div", { class: "banner" }, t(left === 1 ? "trialActive1" : "trialActive", { d: day, n: left }));
  }
  if (trial.status === "expired") {
    const href = `mailto:${WAITLIST_EMAIL}?subject=${encodeURIComponent(t("waitlistSubject"))}`;
    return h("div", { class: "banner expired" }, h("span", {}, t("trialExpired")),
      h("a", { class: "btn primary", href }, t("joinWaitlist")));
  }
  return null;
}

function nextCallLine(me) {
  const p = me.profile;
  if (!p || !p.call_time || !me.entitled) return t("nextCallNone");
  if (me.paused) return t("nextCallPaused");
  let day = "tomorrow";
  try {
    const now = new Intl.DateTimeFormat("en-GB", { timeZone: p.timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date());
    if (now < p.call_time) day = "today";
  } catch (_) { /* unknown tz: fall back to tomorrow */ }
  const lang = state.languages.find((l) => l.code === p.language);
  return `${t("nextCall")}: ${t(day)} ${p.call_time} (${lang ? lang.label_native : p.language})`;
}

function homeScreen() {
  const me = state.me;
  const draft = state.draft;
  const frag = document.createDocumentFragment();

  const banner = trialBanner(me.trial);
  if (banner) frag.append(banner);
  if (me.paused && me.entitled) {
    frag.append(h("section", { class: "card banner" },
      h("span", {}, t("pausedBanner") + " "),
      h("button", { class: "ghost", type: "button", onclick: async () => {
        try { state.me = await api("POST", "/me/pause", { paused: false }); render(); } catch (err) { toast(err.message, true); }
      } }, t("resume"))));
  }

  frag.append(h("section", { class: "card" },
    h("h2", {}, nextCallLine(me)),
    h("div", { class: "row wrap" },
      h("button", { class: "ghost", type: "button", onclick: async () => {
        try { state.me = await api("POST", "/me/pause", { paused: !me.paused }); render(); } catch (err) { toast(err.message, true); }
      } }, me.paused ? t("resume") : t("pause")))));

  // — interests —
  const fields = interestFields(draft);
  state.capture = fields.read;
  const formError = h("p", { class: "error", role: "alert" });
  const saveBtn = h("button", { class: "primary", type: "button" }, t("save"));
  saveBtn.addEventListener("click", async () => {
    fields.read();
    formError.textContent = "";
    state.errs = {};
    saveBtn.disabled = true;
    try {
      state.me = await api("PUT", "/me", {
        call_name: draft.call_name, interests: draft.interests, free_text: draft.free_text || null,
        call_time: draft.call_time, language: draft.language, timezone: draft.timezone,
      });
      state.draft = draftFrom(state.me);
      toast(t("saved"));
      render();
      refreshUnderstood();
    } catch (err) {
      const msgs = Object.values(err.fields || {});
      formError.textContent = msgs.length ? msgs.join(" ") : err.message;
    } finally { saveBtn.disabled = false; }
  });
  const understood = me.profile && me.profile.understood;
  const understoodBox = understood
    ? h("div", { class: "understood" }, `${t("understood")}: `,
        [...(understood.categories || []), ...(understood.keywords || [])].join(", ") || "-")
    : (me.profile && me.profile.free_text ? h("div", { class: "understood", id: "understoodPending" }, "…") : null);
  frag.append(h("section", { class: "card" }, h("h2", {}, t("interestsTitle")), fields.node, understoodBox, formError,
    h("div", { class: "nav" }, saveBtn)));

  // — try now —
  const callBtn = h("button", { class: "primary", type: "button" }, t("callNow"));
  callBtn.addEventListener("click", async () => {
    callBtn.disabled = true;
    try {
      const r = await api("POST", "/me/call");
      if (r.call_path && new URLSearchParams(location.search).get("devcall") === "1") {
        location.href = r.call_path;  // dev-only browser call
        return;
      }
      toast(t("callRinging"));
      setTimeout(() => { callBtn.disabled = false; }, 60000);
    } catch (err) { toast(err.message, true); callBtn.disabled = false; }
  });
  if (me.entitled) {
    frag.append(h("section", { class: "card" }, h("h2", {}, t("tryTitle")), h("p", { class: "hint" }, t("tryHint")), callBtn));
  }

  frag.append(callsCard());

  // — privacy —
  frag.append(h("details", { class: "card privacy" },
    h("summary", {}, t("privacyTitle")),
    h("h2", {}, t("dangerTitle")), h("p", { class: "hint" }, t("dangerHint")),
    h("button", { class: "danger", type: "button", onclick: async () => {
      if (!confirm(t("confirmDelete"))) return;
      try { await api("DELETE", "/me", { confirm: true }); state.me = null; go("login"); } catch (err) { toast(err.message, true); }
    } }, t("delete"))));

  return frag;
}

function slotLabel(slot) {
  if (slot === "scheduled") return t("daily");
  if (slot === "reminder") return t("reminder");
  return t("testCall");
}

function callsCard() {
  const card = h("section", { class: "card" }, h("h2", {}, t("recentTitle")));
  const calls = state.calls;
  if (!calls || (!calls.attempts.length && !calls.transcripts.length)) {
    card.append(h("p", { class: "hint" }, t("none")));
    return card;
  }
  for (const a of calls.attempts) {
    const cls = { completed: "ok", answered: "ok", rung: "warn", ready: "warn", pending: "warn" }[a.status] || "bad";
    card.append(h("div", { class: "attempt" },
      h("span", {}, `${a.date} · ${slotLabel(a.slot)}`),
      h("span", { class: "status " + cls }, t("st")[a.status] || a.status)));
  }
  for (const tr of calls.transcripts) {
    card.append(h("details", { class: "transcript" },
      h("summary", {}, `${tr.date || ""} · ${tr.story_count ?? 0}`),
      h("div", { class: "script" }, tr.script),
      tr.qa.map((qa) => h("div", { class: "qa" }, h("b", {}, "Q: "), qa.q, h("br"), h("b", {}, "Jiya: "), qa.a))));
  }
  return card;
}

// ── data loading ──────────────────────────────────────────────────────────────────────────────
async function refreshCalls() { try { state.calls = await api("GET", "/me/calls"); } catch (_) { state.calls = null; } }

async function loadMe() {
  state.me = await api("GET", "/me");
  state.draft = draftFrom(state.me);
  if (state.me.onboarding_complete) await refreshCalls();
}

async function refreshUnderstood() {
  // the interest normalizer runs in the background; poll briefly for its result
  if (!state.me || !state.me.profile || !state.me.profile.free_text) return;
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    try {
      const me = await api("GET", "/me");
      if (me.profile && me.profile.understood) { state.me = me; if (route() === "home") render(); return; }
    } catch (_) { return; }
  }
}

// ── boot ────────────────────────────────────────────────────────────────────────────────────
$("#langToggle").addEventListener("click", () => {
  if (state.capture) state.capture();
  uiLang = uiLang === "hi" ? "en" : "hi";
  try { localStorage.setItem("ui", uiLang); } catch (_) { /* ignore */ }
  render();
});
$("#signOut").addEventListener("click", async () => {
  try { await api("DELETE", "/session"); } catch (_) { /* ignore */ }
  state.me = null; state.calls = null;
  go("login");
});
window.addEventListener("hashchange", navigate);

(async function boot() {
  try {
    const topics = await api("GET", "/topics");
    state.topics = topics.topics; state.languages = topics.languages;
  } catch (err) { toast(err.message, true); }
  try { await loadMe(); } catch (_) { state.me = null; }
  navigate();
})();
