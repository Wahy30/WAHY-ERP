/* Wahy sign-up form: five short steps, then a free trial request. Plain script, no framework. */
(function () {
    "use strict";

    function start() {
        const root = document.getElementById("wahy-join");
        if (!root || root.dataset.ready) {
            return;
        }
        root.dataset.ready = "1";
        let cfg;
        try {
            cfg = JSON.parse(root.dataset.config || "{}");
        } catch (e) {
            cfg = {};
        }
        const csrf = root.dataset.csrf || "";
        const params = new URLSearchParams(window.location.search);
        const utmKeys = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "campaign_id",
            "adset_id", "ad_id", "fbclid", "gclid", "gbraid", "wbraid", "ttclid", "sccid"];
        const tz = (Intl.DateTimeFormat().resolvedOptions().timeZone) || "America/New_York";
        const zones = (cfg.zones || []).slice();
        if (tz && !zones.some((z) => z.id === tz)) {
            zones.unshift({id: tz, name: tz.replace(/_/g, " ")});
        }
        const consentAge = Number(cfg.consentAge) || 18;
        // Answers are kept in this tab, so a lost connection or a reload doesn't lose them.
        const storeKey = "wahy-join:" + (cfg.token || "public");
        const steps = ["About you", "Students", "Learning", "Trial time", "Review"];
        const saved = load();
        const prefill = cfg.prefill || {};
        const prefilled = (prefill.students || []).map((p) => Object.assign(blank(), {name: p.name || "",
            age: p.age ? String(p.age) : ""}));
        const state = Object.assign({
            step: 0, self: false, parent: prefill.parent_name || "", email: prefill.email || "", code: "+1", phone: "", tz: tz,
            students: prefilled.length ? prefilled : [blank()], heard: "", heardOther: "", consent: false,
            marketing: false, key: (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
                : String(Date.now()) + Math.random().toString(16).slice(2),
        }, saved || {}, {sending: false, done: false, error: "", slots: {}, slotsErr: {}});
        state.students = (state.students || []).map((s) => Object.assign(blank(), s, {
            prefs: Array.isArray(s.prefs) ? s.prefs : []}));
        if (!state.students.length) {
            state.students = [blank()];
        }
        // The chosen times aren't kept across a reload (they may be gone), so a family that was on the trial
        // or review step comes back to the trial step and picks again.
        const resumeTrial = state.step >= 3;
        if (resumeTrial) {
            state.step = 3;
            state.students.forEach((s) => {
                s.slot = null;
            });
        }

        function load() {
            try {
                const raw = window.sessionStorage.getItem(storeKey);
                return raw ? JSON.parse(raw) : null;
            } catch (e) {
                return null;
            }
        }
        function save() {
            try {
                const keep = {step: state.step, self: state.self, parent: state.parent, email: state.email,
                    code: state.code, phone: state.phone, tz: state.tz, heard: state.heard,
                    heardOther: state.heardOther, marketing: state.marketing, key: state.key,
                    students: state.students.map((s) => Object.assign({}, s, {slot: null}))};
                window.sessionStorage.setItem(storeKey, JSON.stringify(keep));
            } catch (e) {
                /* storage may be off; the answers stay in this page */
            }
        }
        function forget() {
            try {
                window.sessionStorage.removeItem(storeKey);
            } catch (e) {
                /* nothing to do */
            }
        }
        const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
        const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
        const HOURS = [];
        for (let m = 5 * 60; m <= 24 * 60; m += 30) {
            HOURS.push(`${String(Math.floor(m / 60)).padStart(2, "0")}:${m % 60 ? "30" : "00"}`);
        }
        function hourLabel(v) {
            const [h, m] = v.split(":").map(Number);
            if (h === 24) return "12:00 midnight";
            return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
        }
        function minutes(v) {
            const [h, m] = v.split(":").map(Number);
            return h * 60 + m;
        }
        function hourOptions(value, from) {
            return HOURS.filter((h) => from ? minutes(h) < 24 * 60 : minutes(h) > 5 * 60).map((h) =>
                `<option value="${h}"${h === value ? " selected" : ""}>${hourLabel(h)}</option>`).join("");
        }
        function prefsText(s) {
            if (s.flexible) return "Any time works";
            const days = [...new Set(s.prefs.map((p) => p.day))].sort();
            return days.map((d) => `${DAY_NAMES[Number(d)]} ${s.prefs.filter((p) => p.day === d).map((p) =>
                `${hourLabel(p.from)} to ${hourLabel(p.to)}`).join(", ")}`).join("; ");
        }
        function viewTimes(s, i) {
            const days = new Set(s.prefs.map((p) => p.day));
            const rows = DAYS.map((d, n) => String(n)).filter((d) => days.has(d)).map((d) => `
                <div class="wj-day-row"><strong>${DAY_NAMES[Number(d)]}</strong>${s.prefs.map((p, j) => p.day !== d ? "" : `
                    <div class="wj-range">
                        <select data-range="${i}|${j}|from" aria-label="${DAY_NAMES[Number(d)]} from">${hourOptions(p.from, true)}</select>
                        <span>to</span>
                        <select data-range="${i}|${j}|to" aria-label="${DAY_NAMES[Number(d)]} to">${hourOptions(p.to, false)}</select>
                        <button type="button" class="wj-x" data-delrange="${i}|${j}" aria-label="Remove this time">×</button>
                    </div>`).join("")}
                    <button type="button" class="wj-link" data-addrange="${i}|${d}">+ Add another time</button></div>`).join("");
            const copy = i > 0 && !state.self ? `<button type="button" class="wj-link" data-copy="${i}">Same times as ${esc(state.students[0].name || "student 1")}</button>` : "";
            return `<fieldset class="wj-times"><legend>When can ${esc(s.name || "this student")} have lessons? <span class="wj-soft">(${esc(zoneName(state.tz))} time)</span></legend>
                <label class="wj-check"><input type="checkbox" data-f="flexible"${s.flexible ? " checked" : ""}/> Any day and time works for us</label>
                ${s.flexible ? "" : `<div class="wj-days" role="group" aria-label="Days">${DAYS.map((d, n) =>
                    `<button type="button" class="wj-day${days.has(String(n)) ? " on" : ""}" data-day="${i}|${n}" aria-pressed="${days.has(String(n))}">${d}</button>`).join("")}</div>
                ${rows}${copy}`}</fieldset>`;
        }
        function zoneName(id) {
            const z = zones.find((x) => x.id === id);
            return z ? z.name : id;
        }
        function zoneSelect(idAttr) {
            return `<label>Your time zone<select id="${idAttr}">${options(zones, state.tz)}</select></label>`;
        }

        function blank() {
            return {name: "", age: "", subject: "", level: "", memorized: "", perWeek: "2", pref: "any",
                prefs: [], flexible: false, slot: null, callback: false};
        }
        function esc(v) {
            return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;",
                '"': "&quot;", "'": "&#39;"}[c]));
        }
        function options(list, value, empty) {
            return (empty ? `<option value="">${esc(empty)}</option>` : "") + list.map((o) =>
                `<option value="${esc(o.id)}"${String(o.id) === String(value) ? " selected" : ""}>${esc(o.name)}</option>`
            ).join("");
        }
        function anyMinor() {
            return !state.self && state.students.some((s) => Number(s.age) > 0 && Number(s.age) < consentAge);
        }
        function loading() {
            return state.students.some((s, i) => state.slots[i] === undefined && !state.slotsErr[i]);
        }
        function stepper() {
            return `<p class="wj-stepcount">Step ${state.step + 1} of ${steps.length}: ${esc(steps[state.step])}</p>
                <ol class="wj-steps" aria-label="Steps">${steps.map((s, i) =>
                `<li class="${i === state.step ? "now" : i < state.step ? "done" : ""}"${i === state.step ? ' aria-current="step"' : ""}><span>${esc(s)}</span></li>`).join("")}</ol>`;
        }

        function viewAbout() {
            const phone = cfg.maskedPhone
                ? `<p class="wj-note">Registering for the WhatsApp number ending ${esc(cfg.maskedPhone.slice(-4))}.</p>`
                : `<label>WhatsApp number<span class="wj-row"><select id="wj-code" aria-label="Country code">${
                    ["+1", "+44", "+61", "+64", "+971", "+966", "+974", "+965", "+20", "+49", "+33", "+31", "+46",
                        "+47", "+353", "+27", "+234", "+92", "+91", "+60", "+65", "+90"].map((c) =>
                        `<option${c === state.code ? " selected" : ""}>${c}</option>`).join("")
                }</select><input id="wj-phone" type="tel" inputmode="tel" autocomplete="tel-national" value="${esc(state.phone)}" placeholder="202 555 0123"/></span></label>`;
            return `
                ${cfg.expired ? `<p class="wj-note wj-warn">That link has expired or was already used. Please fill in the form below.</p>` : ""}
                <fieldset class="wj-choice"><legend>Who is registering?</legend>
                    <label><input type="radio" name="wj-who" value="parent"${state.self ? "" : " checked"}/> I'm a parent registering my children</label>
                    <label><input type="radio" name="wj-who" value="self"${state.self ? " checked" : ""}/> I'm an adult registering myself</label>
                </fieldset>
                <label>Your full name<input id="wj-parent" autocomplete="name" value="${esc(state.parent)}"/></label>
                <label>Email<input id="wj-email" type="email" autocomplete="email" value="${esc(state.email)}"/></label>
                ${phone}
                ${zoneSelect("wj-tz")}
                <p class="wj-note">Trial times are shown in this time zone. Change it if it isn't where the student lives.</p>`;
        }
        function viewStudents() {
            return state.students.map((s, i) => `
                <div class="wj-student" data-i="${i}">
                    <div class="wj-student-head"><h3>${state.self ? "You" : "Student " + (i + 1)}</h3>${
                        state.students.length > 1 ? `<button type="button" class="wj-link" data-remove="${i}">Remove</button>` : ""}</div>
                    <div class="wj-grid">
                        <label>${state.self ? "Your name as the student" : "Name"}<input data-f="name" value="${esc(s.name)}"/></label>
                        <label>Age<input data-f="age" type="number" inputmode="numeric" min="3" max="99" value="${esc(s.age)}"/></label>
                    </div>
                </div>`).join("") + (state.self || state.students.length >= 5 ? "" :
                `<button type="button" class="wj-add" id="wj-add">Add another child</button>`);
        }
        function viewLearning() {
            return state.students.map((s, i) => `
                <div class="wj-student" data-i="${i}">
                    <h3>${esc(s.name || "Student " + (i + 1))}</h3>
                    <div class="wj-grid">
                        <label>What to learn<select data-f="subject">${options(cfg.subjects || [], s.subject, "Choose")}</select></label>
                        <label>Reading level<select data-f="level">${options(cfg.levels || [], s.level, "Choose")}</select></label>
                        <label>Already memorised (optional)<input data-f="memorized" value="${esc(s.memorized)}" placeholder="e.g. Juz Amma"/></label>
                        <label>Classes a week<select data-f="perWeek">${[1, 2, 3, 4, 5].map((n) =>
                            `<option${String(n) === String(s.perWeek) ? " selected" : ""}>${n}</option>`).join("")}</select></label>
                        <label>Teacher<select data-f="pref">${options(cfg.prefs || [], s.pref)}</select></label>
                    </div>
                    ${viewTimes(s, i)}
                </div>`).join("");
        }
        // Plain strings here: the site's script minifier drops the space in " on" inside nested templates.
        function slotButton(s, t) {
            const on = Boolean(s.slot && s.slot.startsAt === t.startsAt && s.slot.teacherId === t.teacherId);
            return '<button type="button" class="' + (on ? "wj-slot on" : "wj-slot") + '" data-slot="'
                + esc(t.teacherId) + "|" + esc(t.startsAt) + '" aria-pressed="' + on + '">' + esc(t.label) + "</button>";
        }
        function viewTrial() {
            const head = `<div class="wj-zone">${zoneSelect("wj-tz-trial")}</div>`;
            return head + state.students.map((s, i) => {
                const list = state.slots[i];
                let body;
                if (state.slotsErr[i]) {
                    body = `<p class="wj-note wj-warn">We couldn't load the times. Please check your connection.</p>
                        <button type="button" class="wj-btn wj-ghost wj-retry" data-retry="${i}">Try again</button>`;
                } else if (list === undefined) {
                    body = `<p class="wj-note" aria-live="polite">Looking for free times…</p>`;
                } else if (!list.all.length) {
                    body = `<p class="wj-note">No free trial times right now. Tick below and we'll call you to find one.</p>`;
                } else {
                    const buttons = (items) => `<div class="wj-slots">${items.map((t) => slotButton(s, t)).join("")}</div>`;
                    body = (list.recommended.length ? `<h4>Recommended times</h4><p class="wj-note">These fit the times you chose.</p>${buttons(list.recommended)}` : "")
                        + (!list.recommended.length && !s.flexible ? `<p class="wj-note wj-warn">None of the free times fit the days and times you chose. Here are other free times, or ask us to call you.</p>` : "")
                        + (list.other.length ? `<h4>${list.recommended.length ? "Other available times" : "Available times"}</h4>${buttons(list.other)}` : "");
                }
                return `<div class="wj-student" data-i="${i}"><h3>Free 30-minute trial for ${esc(s.name)}</h3>${body}
                    <label class="wj-check"><input type="checkbox" data-f="callback"${s.callback ? " checked" : ""}/> None of these times work. Please call me to find one.</label></div>`;
            }).join("");
        }
        function viewReview() {
            const name = (list, id) => {
                const found = (list || []).find((x) => String(x.id) === String(id));
                return found ? found.name : "";
            };
            const phone = cfg.maskedPhone ? "Number ending " + cfg.maskedPhone.slice(-4) : state.code + " " + state.phone;
            const contact = `<dl class="wj-dl">
                <dt>Name</dt><dd>${esc(state.parent)}</dd>
                <dt>Email</dt><dd>${esc(state.email)}</dd>
                <dt>WhatsApp</dt><dd>${esc(phone)}</dd>
                <dt>Time zone</dt><dd>${esc(zoneName(state.tz))}</dd></dl>`;
            const rows = state.students.map((s) => {
                const when = s.callback || !s.slot ? "We'll call you to find a time" : s.slot.label;
                return `<li><strong>${esc(s.name)}</strong>, age ${esc(s.age)}
                    <dl class="wj-dl">
                        <dt>Learning</dt><dd>${esc(name(cfg.subjects, s.subject))}${s.level ? " · " + esc(name(cfg.levels, s.level)) : ""}</dd>
                        <dt>Classes a week</dt><dd>${esc(s.perWeek)}</dd>
                        <dt>Teacher</dt><dd>${esc(name(cfg.prefs, s.pref) || "No preference")}</dd>
                        <dt>Lesson times</dt><dd>${esc(prefsText(s))}</dd>
                        <dt>Trial</dt><dd>${esc(when)}</dd>
                    </dl></li>`;
            }).join("");
            return `
                <h3>Your details</h3>${contact}
                <h3>${state.self ? "Your lessons" : "Students"}</h3>
                <ul class="wj-summary">${rows}</ul>
                <label>How did you hear about us?<select id="wj-heard">${options(cfg.heard || [], state.heard, "Choose")}</select></label>
                ${state.heard === "other" ? `<label>Where?<input id="wj-heard-other" value="${esc(state.heardOther)}"/></label>` : ""}
                ${anyMinor() ? `<label class="wj-check wj-consent"><input type="checkbox" id="wj-consent"${state.consent ? " checked" : ""}/> ${esc(cfg.consent || "")}</label>` : ""}
                <label class="wj-check"><input type="checkbox" id="wj-marketing"${state.marketing ? " checked" : ""}/> Send me occasional news and offers from Wahy Academy (optional).</label>
                <p class="wj-note">Nothing is booked yet. Our team confirms the trial, then you get an email${cfg.whatsapp ? " and a WhatsApp message" : ""}.</p>`;
        }
        function viewDone() {
            const wa = cfg.whatsapp ? `<a class="wj-btn wj-wa" href="https://wa.me/${esc(cfg.whatsapp)}?text=${encodeURIComponent("Assalamu alaikum, I just registered on your website.")}" target="_blank" rel="noopener">Continue on WhatsApp</a>` : "";
            return `<div class="wj-done"><h2>Thank you, we received it</h2>
                <p>We'll confirm the trial with you soon. Nothing is booked until you get our confirmation by email.</p>${wa}</div>`;
        }

        function render() {
            if (state.done) {
                root.innerHTML = viewDone();
                return;
            }
            const views = [viewAbout, viewStudents, viewLearning, viewTrial, viewReview];
            root.innerHTML = `${stepper()}<form novalidate>
                <h2>${esc(steps[state.step])}</h2>
                <div class="wj-body">${views[state.step]()}</div>
                <input type="text" name="website_url" class="wj-hp" tabindex="-1" autocomplete="off" aria-hidden="true"/>
                ${state.error ? `<p class="wj-error" role="alert">${esc(state.error)}</p>` : ""}
                <div class="wj-nav">
                    ${state.step ? `<button type="button" class="wj-btn wj-ghost" id="wj-back">Back</button>` : "<span></span>"}
                    <button type="submit" class="wj-btn" ${state.sending || (state.step === 3 && loading()) ? "disabled" : ""}>${state.step === 4 ? (state.sending ? "Sending…" : "Send registration") : (state.step === 3 && loading() ? "Loading times…" : "Next")}</button>
                </div></form>`;
            bind();
            save();
        }

        function readInputs() {
            const q = (id) => root.querySelector(id);
            if (state.step === 0) {
                const who = root.querySelector("input[name=wj-who]:checked");
                state.self = !!who && who.value === "self";
                state.parent = (q("#wj-parent") || {}).value || "";
                state.email = (q("#wj-email") || {}).value || "";
                if (q("#wj-tz")) {
                    state.tz = q("#wj-tz").value;
                }
                if (q("#wj-code")) {
                    state.code = q("#wj-code").value;
                    state.phone = q("#wj-phone").value;
                }
                if (state.self) {
                    state.students = [Object.assign(state.students[0] || blank(), {name: state.students[0] && state.students[0].name || state.parent})];
                }
            }
            root.querySelectorAll("[data-range]").forEach((el) => {
                const [i, j, end] = el.dataset.range.split("|");
                const p = state.students[Number(i)].prefs[Number(j)];
                if (p) p[end] = el.value;
            });
            root.querySelectorAll(".wj-student").forEach((box) => {
                const s = state.students[Number(box.dataset.i)];
                box.querySelectorAll("[data-f]").forEach((el) => {
                    s[el.dataset.f] = el.type === "checkbox" ? el.checked : el.value;
                });
            });
            if (state.step === 4) {
                state.heard = (q("#wj-heard") || {}).value || "";
                state.heardOther = (q("#wj-heard-other") || {}).value || "";
                state.consent = !!(q("#wj-consent") && q("#wj-consent").checked);
                state.marketing = !!(q("#wj-marketing") && q("#wj-marketing").checked);
            }
        }

        function check() {
            if (state.step === 0) {
                if (state.parent.trim().length < 2) return "Please enter your full name.";
                if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(state.email.trim())) return "Please enter a valid email address.";
                if (!cfg.maskedPhone && state.phone.replace(/\D/g, "").length < 6) return "Please enter your WhatsApp number.";
            }
            if (state.step === 1) {
                for (const s of state.students) {
                    const age = Number(s.age);
                    if (s.name.trim().length < 2 || !(age >= 3 && age <= 99)) return "Please enter each student's name and age.";
                    if (state.self && age < 18) return "Only adults can register themselves. A parent registers children.";
                }
            }
            if (state.step === 2) {
                if (state.students.some((s) => !s.subject)) return "Please choose what each student wants to learn.";
                const noTimes = state.students.find((s) => !s.flexible && !s.prefs.length);
                if (noTimes) return `Please choose the days and times that suit ${noTimes.name}, or tick that any time works.`;
                const bad = state.students.find((s) => !s.flexible && s.prefs.some((p) => minutes(p.to) <= minutes(p.from)));
                if (bad) return `Please check the times for ${bad.name}: each time needs to end after it starts.`;
            }
            if (state.step === 3) {
                if (loading()) return "Still loading the free times. Please wait a moment.";
                const failed = state.students.find((s, i) => state.slotsErr[i] && !s.callback);
                if (failed) return `We couldn't load the times for ${failed.name}. Press Try again, or tick that you'd like a call.`;
                const unpicked = state.students.find((s) => !s.callback && !s.slot);
                if (unpicked) {
                    return `Please pick a trial time for ${unpicked.name}, or tick that you'd like us to call you.`;
                }
            }
            if (state.step === 4 && state.students.some((s) => !s.callback && !s.slot)) {
                state.step = 3;
                loadSlots();
                return "Please pick the trial times again.";
            }
            if (state.step === 4 && anyMinor() && !state.consent) {
                return "A parent or guardian must agree before we can register a student under 18.";
            }
            return "";
        }

        function post(url, body) {
            const data = new FormData();
            data.append("csrf_token", csrf);
            Object.keys(body).forEach((k) => data.append(k, body[k]));
            return fetch(url, {method: "POST", body: data, credentials: "same-origin"})
                .then((r) => r.json().catch(() => ({status: "error", message: "Something went wrong. Please try again."})))
                .catch(() => ({status: "network"}));
        }

        function loadOne(i) {
            const s = state.students[i];
            state.slots[i] = undefined;
            state.slotsErr[i] = false;
            post("/join/slots", {subject_id: s.subject, pref: s.pref, tz: state.tz,
                prefs: JSON.stringify(s.flexible ? [] : s.prefs), flexible: s.flexible ? "1" : ""}).then((res) => {
                if (!res || res.status === "network" || !Array.isArray(res.slots)) {
                    // A lost connection is not "no times": keep the answers and offer to try again.
                    state.slotsErr[i] = true;
                } else {
                    state.slots[i] = {recommended: res.recommended || [], other: res.other || [], all: res.slots};
                    if (s.slot && !res.slots.some((t) => t.startsAt === s.slot.startsAt && t.teacherId === s.slot.teacherId)) {
                        s.slot = null;
                    }
                }
                if (state.step === 3) render();
            });
        }
        function loadSlots() {
            state.students.forEach((s, i) => loadOne(i));
        }

        function send() {
            state.sending = true;
            state.error = "";
            render();
            const payload = {
                submission_key: state.key, token: cfg.token || "", parent_name: state.parent.trim(), email: state.email.trim(),
                phone: cfg.maskedPhone ? "" : state.code + state.phone.replace(/[^\d]/g, ""),
                timezone: state.tz, self_student: state.self, heard_from: state.heard, heard_other: state.heardOther,
                consent: state.consent, marketing: state.marketing, landing_page: window.location.pathname,
                students: state.students.map((s) => ({
                    name: s.name.trim(), age: Number(s.age), subject_id: s.subject, level: s.level,
                    memorized: s.memorized, per_week: Number(s.perWeek), teacher_pref: s.pref,
                    prefs: s.flexible ? [] : s.prefs, flexible: !!s.flexible, callback: !!s.callback,
                    slot: s.callback || !s.slot ? null : {teacherId: s.slot.teacherId, startsAt: s.slot.startsAt},
                })),
            };
            utmKeys.forEach((k) => {
                if (params.get(k)) payload[k] = params.get(k);
            });
            const hp = root.querySelector(".wj-hp");
            post("/join/submit", {payload: JSON.stringify(payload), website_url: hp ? hp.value : ""}).then((res) => {
                state.sending = false;
                if (res.status === "ok") {
                    state.done = true;
                    forget();
                } else if (res.status === "network") {
                    state.error = "We couldn't reach Wahy Academy. Your answers are kept. Please check your connection and press Send again.";
                } else if (res.status === "slot_taken") {
                    state.step = 3;
                    state.error = res.message || "One of the times was just taken. Please choose another.";
                    loadSlots();
                } else if (res.status === "expired") {
                    cfg.token = false;
                    cfg.maskedPhone = false;
                    cfg.expired = true;
                    state.step = 0;
                    state.error = res.message;
                } else {
                    state.error = res.message || "Please check the form.";
                }
                render();
            });
        }

        function bind() {
            const form = root.querySelector("form");
            form.addEventListener("submit", (ev) => {
                ev.preventDefault();
                readInputs();
                state.error = check();
                if (state.error) {
                    render();
                    return;
                }
                if (state.step === 4) {
                    send();
                    return;
                }
                state.step += 1;
                if (state.step === 3) loadSlots();
                render();
                root.scrollIntoView({behavior: "smooth", block: "start"});
            });
            const back = root.querySelector("#wj-back");
            if (back) back.addEventListener("click", () => {
                readInputs();
                state.error = "";
                state.step -= 1;
                render();
            });
            const add = root.querySelector("#wj-add");
            if (add) add.addEventListener("click", () => {
                readInputs();
                state.students.push(blank());
                render();
            });
            root.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                state.students.splice(Number(b.dataset.remove), 1);
                render();
            }));
            root.querySelectorAll("[data-slot]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                const i = Number(b.closest(".wj-student").dataset.i);
                const [teacherId, startsAt] = b.dataset.slot.split("|");
                const t = state.slots[i].all.find((x) => String(x.teacherId) === teacherId && x.startsAt === startsAt);
                state.students[i].slot = t;
                state.students[i].callback = false;
                render();
            }));
            root.querySelectorAll("[data-day]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                const [i, d] = b.dataset.day.split("|");
                const s = state.students[Number(i)];
                if (s.prefs.some((p) => p.day === d)) {
                    s.prefs = s.prefs.filter((p) => p.day !== d);
                } else {
                    s.prefs.push({day: d, from: "16:00", to: "19:00"});
                }
                render();
            }));
            root.querySelectorAll("[data-addrange]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                const [i, d] = b.dataset.addrange.split("|");
                state.students[Number(i)].prefs.push({day: d, from: "09:00", to: "12:00"});
                render();
            }));
            root.querySelectorAll("[data-delrange]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                const [i, j] = b.dataset.delrange.split("|").map(Number);
                state.students[i].prefs.splice(j, 1);
                render();
            }));
            root.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                const s = state.students[Number(b.dataset.copy)];
                s.prefs = state.students[0].prefs.map((p) => Object.assign({}, p));
                s.flexible = state.students[0].flexible;
                render();
            }));
            root.querySelectorAll("input[data-f=flexible]").forEach((el) => el.addEventListener("change", () => {
                readInputs();
                render();
            }));
            const tzTrial = root.querySelector("#wj-tz-trial");
            if (tzTrial) tzTrial.addEventListener("change", () => {
                readInputs();
                state.tz = tzTrial.value;
                state.students.forEach((s) => {
                    s.slot = null;
                });
                loadSlots();
                render();
            });
            root.querySelectorAll("[data-retry]").forEach((b) => b.addEventListener("click", () => {
                readInputs();
                loadOne(Number(b.dataset.retry));
                render();
            }));
            const heard = root.querySelector("#wj-heard");
            if (heard) heard.addEventListener("change", () => {
                readInputs();
                render();
            });
        }

        render();
        if (resumeTrial) {
            loadSlots();
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start);
    } else {
        start();
    }
})();
