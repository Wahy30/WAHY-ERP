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
        // The device's own zone is only a suggestion: it is used when the system knows it and it fits the place.
        let device = "";
        try {
            device = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
        } catch (e) {
            device = "";
        }
        const zones = cfg.zones || [];
        const countries = cfg.countries || [];
        const consentAge = Number(cfg.consentAge) || 18;
        const maxStudents = Number(cfg.maxStudents) || 5;
        const perWeekOptions = (cfg.perWeek || []).map(String);
        const defaultPerWeek = perWeekOptions.includes("2") ? "2" : perWeekOptions[0];
        const startCountry = String(cfg.defaultCountry || (countries[0] && countries[0].id) || "");
        // Answers are kept in this tab, so a lost connection or a reload doesn't lose them.
        const storeKey = "wahy-join:" + (cfg.token || "public");
        const steps = ["About you", "Students", "Learning", "Trial time", "Review"];
        const saved = load();
        const prefill = cfg.prefill || {};
        const prefilled = (prefill.students || []).map((p) => Object.assign(blank(), {name: p.name || "",
            age: p.age ? String(p.age) : ""}));
        const state = Object.assign({
            step: 0, self: false, parent: prefill.parent_name || "", email: prefill.email || "",
            country: startCountry, region: "", dial: startCountry, dialManual: false, phone: "", e164: "",
            tz: "", tzManual: false,
            students: prefilled.length ? prefilled : [blank()], heard: "", heardOther: "", consent: false,
            marketing: false, key: (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
                : String(Date.now()) + Math.random().toString(16).slice(2),
        }, saved || {}, {sending: false, done: false, error: "", notice: "", slots: {}, slotsErr: {}, checking: false,
            geo: null, geoErr: false});
        if (!countries.some((c) => String(c.id) === String(state.country))) state.country = startCountry;
        if (!countries.some((c) => String(c.id) === String(state.dial))) state.dial = state.country;
        if (state.tz && !zones.some((z) => z.id === state.tz)) state.tz = "";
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
                    country: state.country, region: state.region, dial: state.dial, dialManual: state.dialManual,
                    phone: state.phone, tz: state.tz, tzManual: state.tzManual, heard: state.heard,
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
            if (h === 24) return "12:00 AM";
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
            const z = zones.find((x) => x.id === id) || ((state.geo && state.geo.zones) || []).find((x) => x.id === id);
            return z ? z.name : (id || "");
        }
        function country(id) {
            return countries.find((c) => String(c.id) === String(id)) || null;
        }
        function flag(c) {
            return c && c.flag ? `<img class="wj-flag" src="${esc(c.flag)}" alt="" loading="lazy" width="20" height="14"/>` : "";
        }
        function localTime(zone) {
            if (!zone) return "";
            try {
                return new Intl.DateTimeFormat("en-US", {timeZone: zone, weekday: "short", hour: "numeric",
                    minute: "2-digit"}).format(new Date());
            } catch (e) {
                return "";
            }
        }
        // A searchable list: a button that shows the choice, and a search box over the system's own list.
        function picker(key, label, items, value, emptyText) {
            const chosen = items.find((x) => String(x.id) === String(value));
            return `<div class="wj-pick" data-pick="${key}"><span class="wj-pick-label" id="wj-${key}-label">${esc(label)}</span>
                <button type="button" class="wj-pick-btn" id="wj-${key}" aria-haspopup="listbox" aria-expanded="false"
                    aria-labelledby="wj-${key}-label wj-${key}">${chosen ? (chosen.flagHtml || "") + "<span>" + esc(chosen.name) + "</span>"
                    : '<span class="wj-soft">' + esc(emptyText || "Choose") + "</span>"}</button>
                <div class="wj-pick-pop" hidden><input type="search" class="wj-pick-search" placeholder="Search"
                    aria-label="Search ${esc(label)}" autocomplete="off"/><ul class="wj-pick-list" role="listbox"
                    aria-labelledby="wj-${key}-label"></ul></div></div>`;
        }
        const pickItems = {
            country: () => countries.map((c) => ({id: c.id, name: c.name, flagHtml: flag(c),
                find: c.name + " " + c.code + " +" + c.dial})),
            dial: () => countries.filter((c) => c.dial).map((c) => ({id: c.id, name: "+" + c.dial, sub: c.name,
                flagHtml: flag(c), find: c.name + " " + c.code + " +" + c.dial})),
            region: () => ((state.geo && state.geo.states) || []).map((st) => ({id: st.id, name: st.name,
                find: st.name + " " + (st.code || "")})),
            tz: () => {
                const near = (state.geo && state.geo.zones) || [];
                const seen = new Set(near.map((z) => z.id));
                return near.map((z) => ({id: z.id, name: z.name, sub: z.area || "", find: z.id + " " + z.name}))
                    .concat(zones.filter((z) => !seen.has(z.id)).map((z) => ({id: z.id, name: z.name,
                        find: z.id + " " + z.name, far: true})));
            },
        };
        pickItems["tz-trial"] = pickItems.tz;
        function tzBlock(key) {
            const now = localTime(state.tz);
            return picker(key, "Your time zone", pickItems.tz(), state.tz, "Choose your time zone")
                + `<p class="wj-note wj-clock" aria-live="off">${now ? "Your local time now: <strong>" + esc(now) + "</strong>" : ""}</p>`;
        }

        function blank() {
            return {name: "", age: "", subject: "", level: "", memorized: "", perWeek: defaultPerWeek, pref: "any",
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
            const c = country(state.country);
            const geo = state.geo;
            const regionLabel = (geo && geo.stateLabel) || (c && c.stateLabel) || "State / Province";
            const regions = geo ? geo.states : [];
            const region = !geo ? `<p class="wj-note" aria-live="polite">Loading…</p>`
                : regions.length ? picker("region", regionLabel + (geo.stateRequired ? "" : " (optional)"), pickItems.region(),
                    state.region, "Choose") : "";
            const phone = cfg.maskedPhone
                ? `<p class="wj-note">Registering for the WhatsApp number ending ${esc(cfg.maskedPhone.slice(-4))}.</p>`
                : `<div class="wj-phone"><span class="wj-pick-label">WhatsApp number</span><div class="wj-row">
                    ${picker("dial", "Country code", pickItems.dial(), state.dial, "Code")}
                    <input id="wj-phone" type="tel" inputmode="tel" autocomplete="tel" value="${esc(state.phone)}"
                        aria-label="WhatsApp number" placeholder="Number"/></div>
                    <p class="wj-note wj-warn" id="wj-phone-limit" role="status" hidden></p>
                    <p class="wj-note">You can paste the full number with its country code.</p></div>`;
            return `
                ${cfg.expired ? `<p class="wj-note wj-warn">That link has expired or was already used. Please fill in the form below.</p>` : ""}
                <fieldset class="wj-choice"><legend>Who is registering?</legend>
                    <label><input type="radio" name="wj-who" value="parent"${state.self ? "" : " checked"}/> I'm a parent registering my children</label>
                    <label><input type="radio" name="wj-who" value="self"${state.self ? " checked" : ""}/> I'm an adult registering myself</label>
                </fieldset>
                <label>Full name<input id="wj-parent" autocomplete="name" value="${esc(state.parent)}"/></label>
                <label>Email<input id="wj-email" type="email" autocomplete="email" value="${esc(state.email)}"/></label>
                ${picker("country", "Country you live in", pickItems.country(), state.country, "Choose your country")}
                ${region}
                ${phone}
                ${tzBlock("tz")}
                ${state.notice ? `<p class="wj-note wj-warn" role="status">${esc(state.notice)}</p>` : ""}
                <p class="wj-note">Trial times are shown in this time zone.</p>`;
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
                </div>`).join("") + (state.self || state.students.length >= maxStudents ? "" :
                `<button type="button" class="wj-add" id="wj-add">Add another child</button>`);
        }
        // Level and the memorised question follow the subject, as set on each subject and level in Odoo.
        function subjectOf(s) {
            return (cfg.subjects || []).find((x) => String(x.id) === String(s.subject)) || {};
        }
        function levelsFor(s) {
            return (cfg.levels || []).filter((l) => !(l.subjects || []).length ||
                l.subjects.map(String).includes(String(s.subject)));
        }
        function fitToSubject(s) {
            if (s.level && !levelsFor(s).some((l) => String(l.id) === String(s.level))) s.level = "";
            if (!subjectOf(s).memorized) s.memorized = "";
        }
        function viewLearning() {
            return state.students.map((s, i) => `
                <div class="wj-student" data-i="${i}">
                    <h3>${esc(s.name || "Student " + (i + 1))}</h3>
                    <div class="wj-grid">
                        <label>What to learn<select data-f="subject">${options(cfg.subjects || [], s.subject, "Choose")}</select></label>
                        ${s.subject && levelsFor(s).length ? `<label>Level<select data-f="level">${options(levelsFor(s), s.level, "Choose")}</select></label>` : ""}
                        ${subjectOf(s).memorized ? `<label>${esc(subjectOf(s).memorized)}<input data-f="memorized" value="${esc(s.memorized)}" placeholder="${esc(subjectOf(s).memorizedHint || "")}"/></label>` : ""}
                        <label>Classes a week<select data-f="perWeek">${perWeekOptions.map((n) =>
                            `<option${n === String(s.perWeek) ? " selected" : ""}>${n}</option>`).join("")}</select></label>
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
            const head = `<div class="wj-zone">${tzBlock("tz-trial")}${state.notice ? `<p class="wj-note wj-warn" role="status">${esc(state.notice)}</p>` : ""}</div>`;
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
            const dial = country(state.dial);
            const phone = cfg.maskedPhone ? "Number ending " + cfg.maskedPhone.slice(-4)
                : state.e164 || ((dial ? "+" + dial.dial + " " : "") + state.phone);
            const c = country(state.country);
            const region = ((state.geo && state.geo.states) || []).find((x) => String(x.id) === String(state.region));
            const now = localTime(state.tz);
            const contact = `<dl class="wj-dl">
                <dt>Name</dt><dd>${esc(state.parent)}</dd>
                <dt>Email</dt><dd>${esc(state.email)}</dd>
                <dt>Country</dt><dd>${esc(c ? c.name : "")}${region ? ", " + esc(region.name) : ""}</dd>
                <dt>WhatsApp</dt><dd>${esc(phone)}</dd>
                <dt>Time zone</dt><dd>${esc(zoneName(state.tz))}${now ? " · now " + esc(now) : ""}</dd></dl>`;
            const rows = state.students.map((s) => {
                const when = s.callback || !s.slot ? "We'll call you to find a time" : s.slot.label;
                return `<li><strong>${esc(s.name)}</strong>, age ${esc(s.age)}
                    <dl class="wj-dl">
                        <dt>Learning</dt><dd>${esc(name(cfg.subjects, s.subject))}${s.level ? " · " + esc(name(cfg.levels, s.level)) : ""}</dd>
                        ${s.memorized ? `<dt>${esc(subjectOf(s).memorized || "Memorised")}</dt><dd>${esc(s.memorized)}</dd>` : ""}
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
                ${(cfg.heard || []).some((h) => String(h.id) === String(state.heard) && h.detail) ? `<label>Where?<input id="wj-heard-other" value="${esc(state.heardOther)}"/></label>` : ""}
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
                    <button type="submit" class="wj-btn" ${state.sending || state.checking || (state.step === 0 && !state.geo) || (state.step === 3 && loading()) ? "disabled" : ""}>${state.step === 4 ? (state.sending ? "Sending…" : "Send registration") : state.checking ? "Checking…" : (state.step === 3 && loading() ? "Loading times…" : "Next")}</button>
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
                if (q("#wj-phone")) {
                    const typed = q("#wj-phone").value;
                    if (typed !== state.phone) state.e164 = "";
                    state.phone = typed;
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
                if (!country(state.country)) return "Please choose the country you live in.";
                if (!state.geo) return "Still loading. Please wait a moment.";
                if (state.geo.stateRequired && !state.region) return `Please choose your ${(state.geo.stateLabel || "state").toLowerCase()}.`;
                if (!cfg.maskedPhone && state.phone.replace(/\D/g, "").length < 6) return "Please enter your WhatsApp number.";
                if (!state.tz) return "Please choose your time zone.";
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
                if (res && res.status === "timezone") {
                    state.tz = "";
                    state.step = 0;
                    state.error = res.message || "Please choose your time zone again.";
                    render();
                    return;
                }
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
                phone: cfg.maskedPhone ? "" : (state.e164 || state.phone), phone_country_id: state.dial || "",
                country_id: state.country || "", state_id: state.region || "",
                timezone: state.tz, self_student: state.self, heard_source_id: state.heard, heard_other: state.heardOther,
                consent: state.consent, marketing: state.marketing, landing_page: window.location.pathname,
                students: state.students.map((s) => ({
                    name: s.name.trim(), age: Number(s.age), subject_id: s.subject,
                    level: levelsFor(s).some((l) => String(l.id) === String(s.level)) ? s.level : "",
                    memorized: subjectOf(s).memorized ? s.memorized : "", per_week: Number(s.perWeek), teacher_pref: s.pref,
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

        function hideError() {
            if (!state.error) return;
            state.error = "";
            const box = root.querySelector(".wj-error");
            if (box) box.remove();
        }
        function loadGeo(keepRegion) {
            const asked = String(state.country) + "|" + String(state.region);
            state.geoErr = false;
            if (!keepRegion) state.geo = null;
            post("/join/geo", {country_id: state.country, state_id: state.region, device: device}).then((res) => {
                if (asked !== String(state.country) + "|" + String(state.region)) return;
                if (!res || res.status !== "ok") {
                    state.geoErr = true;
                    state.geo = {states: [], zones: [], stateLabel: "State / Province", stateRequired: false,
                        scope: "all", pick: false, why: false};
                } else {
                    state.geo = res;
                }
                if (state.region && !state.geo.states.some((x) => String(x.id) === String(state.region))) {
                    state.region = "";
                }
                suggestZone();
                if (state.step === 0 || state.step === 4) {
                    readInputs();
                    render();
                }
            });
        }
        // The suggested zone fills the box only while the parent hasn't chosen one; their own choice is kept,
        // with a note when it doesn't fit the place they chose.
        function suggestZone() {
            const geo = state.geo;
            if (!geo) return;
            const fits = geo.scope === "all" || geo.zones.some((z) => z.id === state.tz);
            if (state.tzManual && state.tz) {
                state.notice = fits ? "" : `Your time zone, ${zoneName(state.tz)}, isn't one used in the place you chose. Please check it.`;
                return;
            }
            if (geo.pick) {
                setZone(geo.pick, false);
                state.notice = geo.why === "state_many"
                    ? "This area uses more than one time zone. We chose " + zoneName(geo.pick) + "; change it if it isn't yours."
                    : "";
            } else if (!fits) {
                setZone("", false);
                state.notice = geo.zones.length > 1 ? "Please choose your time zone from the list." : "";
            }
        }
        function setZone(id, manual) {
            const changed = id !== state.tz;
            state.tz = id;
            if (manual) state.tzManual = true;
            if (!changed) return;
            // Times shown and picked belong to the old zone, so they are looked up again.
            const hadPick = state.students.some((s) => s.slot);
            state.students.forEach((s) => {
                s.slot = null;
            });
            state.slots = {};
            state.slotsErr = {};
            if (hadPick) state.notice = "You changed the time zone, so the trial times were updated. Please pick the times again.";
            if (state.step === 3) loadSlots();
        }
        // Stops the WhatsApp number at the most digits a mobile number has in the chosen country (from the
        // server's phonenumbers data). A number typed with + or 00 brings its own country code, so it is only held
        // to the world limit of 15 digits. A leading trunk prefix such as 0 (or 1 in the US) is allowed on top.
        function phoneLimit(raw) {
            const digits = raw.replace(/\D/g, "");
            if (/^\s*(\+|00)/.test(raw)) return {limit: 15 + (/^\s*00/.test(raw) ? 2 : 0), digits, name: ""};
            const c = country(state.dial);
            if (!c || !c.phoneMax) return {limit: 0, digits, name: ""};
            const trunk = c.trunk && digits.startsWith(c.trunk) ? c.trunk.length : 0;
            return {limit: c.phoneMax + trunk, digits, name: c.name, max: c.phoneMax};
        }
        function limitPhone(box, trim) {
            const note = root.querySelector("#wj-phone-limit");
            const {limit, digits, name, max} = phoneLimit(box.value);
            const over = limit && digits.length > limit;
            if (over && trim) {
                // Drop the extra digits from the end, keeping spaces or dashes the parent typed.
                let keep = limit;
                let out = "";
                for (const ch of box.value) {
                    if (/\d/.test(ch)) {
                        if (keep === 0) continue;
                        keep -= 1;
                    }
                    out += ch;
                }
                box.value = out;
            }
            if (note) {
                if (over) {
                    note.textContent = name
                        ? `WhatsApp numbers in ${name} have ${max} digits. Please check the number and the country code.`
                        : "That's more digits than a phone number can have.";
                    note.hidden = false;
                } else if (!limit || phoneLimit(box.value).digits.length < limit) {
                    note.hidden = true;
                }
            }
        }
        function checkPhone(fromPaste) {
            const raw = state.phone.trim();
            const intl = /^(\+|00)/.test(raw);
            return post("/join/phone", {phone: raw, phone_country_id: intl ? "" : state.dial}).then((res) => {
                if (res && res.status === "ok") {
                    state.e164 = res.e164;
                    const c = country(res.countryId);
                    if (intl && c) {
                        // Keep the number as typed, minus the code now shown in the code box.
                        state.dial = String(c.id);
                        state.dialManual = true;
                        state.phone = res.e164.slice(String(c.dial).length + 1);
                    }
                    return "";
                }
                if (fromPaste) return "";
                if (res && res.status === "network") return "We couldn't reach Wahy Academy. Your answers are kept. Please check your connection and try again.";
                return (res && res.message) || "This WhatsApp number doesn't look right.";
            });
        }
        function choose(key, value) {
            readInputs();
            if (key === "country") {
                if (String(value) === String(state.country)) return;
                state.country = String(value);
                state.region = "";
                if (!state.dialManual) {
                    state.dial = String(value);
                    state.e164 = "";
                }
                loadGeo(false);
            } else if (key === "region") {
                state.region = String(value);
                loadGeo(true);
            } else if (key === "dial") {
                state.dial = String(value);
                state.dialManual = true;
                state.e164 = "";
            } else {
                state.notice = "";
                setZone(String(value), true);
            }
            hideError();
            render();
        }
        function bindPicker(box) {
            const key = box.dataset.pick;
            const btn = box.querySelector(".wj-pick-btn");
            const pop = box.querySelector(".wj-pick-pop");
            const search = box.querySelector(".wj-pick-search");
            const list = box.querySelector(".wj-pick-list");
            const items = pickItems[key]();
            function fill() {
                const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
                const found = items.filter((x) => words.every((w) => (x.find || x.name).toLowerCase().includes(w))).slice(0, 120);
                let farShown = false;
                list.innerHTML = found.length ? found.map((x, n) => {
                    const sep = x.far && !farShown && n > 0 ? (farShown = true, '<li class="wj-pick-sep" role="presentation">All time zones</li>') : "";
                    return sep + `<li role="option" tabindex="-1" data-v="${esc(x.id)}">${x.flagHtml || ""}<span>${esc(x.name)}${x.sub ? ' <span class="wj-soft">' + esc(x.sub) + "</span>" : ""}</span></li>`;
                }).join("") : '<li class="wj-pick-none">No matches</li>';
                list.querySelectorAll("[data-v]").forEach((li) => li.addEventListener("click", () => {
                    close();
                    choose(key, li.dataset.v);
                }));
            }
            function open() {
                root.querySelectorAll(".wj-pick-pop").forEach((p) => {
                    p.hidden = true;
                });
                pop.hidden = false;
                btn.setAttribute("aria-expanded", "true");
                search.value = "";
                fill();
                search.focus();
            }
            function close() {
                pop.hidden = true;
                btn.setAttribute("aria-expanded", "false");
            }
            btn.addEventListener("click", () => (pop.hidden ? open() : close()));
            search.addEventListener("input", fill);
            search.addEventListener("keydown", (ev) => {
                const opts = [...list.querySelectorAll("[data-v]")];
                if (ev.key === "Escape") {
                    close();
                    btn.focus();
                } else if (ev.key === "Enter") {
                    ev.preventDefault();
                    if (opts[0]) opts[0].click();
                } else if (ev.key === "ArrowDown" && opts[0]) {
                    ev.preventDefault();
                    opts[0].focus();
                }
            });
            list.addEventListener("keydown", (ev) => {
                const opts = [...list.querySelectorAll("[data-v]")];
                const at = opts.indexOf(document.activeElement);
                if (ev.key === "ArrowDown" && at < opts.length - 1) {
                    ev.preventDefault();
                    opts[at + 1].focus();
                } else if (ev.key === "ArrowUp") {
                    ev.preventDefault();
                    (at > 0 ? opts[at - 1] : search).focus();
                } else if (ev.key === "Enter" && at >= 0) {
                    ev.preventDefault();
                    opts[at].click();
                } else if (ev.key === "Escape") {
                    close();
                    btn.focus();
                }
            });
            box.addEventListener("focusout", (ev) => {
                if (!box.contains(ev.relatedTarget)) close();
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
                if (state.step === 0 && !cfg.maskedPhone) {
                    // The number's format is checked on the server (phonenumbers) before moving on.
                    state.checking = true;
                    render();
                    checkPhone().then((msg) => {
                        state.checking = false;
                        if (msg) {
                            state.error = msg;
                            render();
                            return;
                        }
                        next();
                    });
                    return;
                }
                next();
            });
            function next() {
                state.step += 1;
                state.notice = "";
                if (state.step === 3) loadSlots();
                render();
                root.scrollIntoView({behavior: "smooth", block: "start"});
            }
            // An error goes away as soon as the parent changes what it was about.
            form.addEventListener("input", hideError);
            form.addEventListener("change", hideError);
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
            root.querySelectorAll('[data-f="subject"]').forEach((el) => el.addEventListener("change", () => {
                readInputs();
                state.students.forEach(fitToSubject);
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
            root.querySelectorAll("input[data-f=callback]").forEach((el) => el.addEventListener("change", () => {
                readInputs();
                const st = state.students[Number(el.closest(".wj-student").dataset.i)];
                if (st.callback) st.slot = null;
                render();
            }));
            root.querySelectorAll("[data-pick]").forEach(bindPicker);
            const phoneBox = root.querySelector("#wj-phone");
            if (phoneBox) {
                phoneBox.addEventListener("input", () => limitPhone(phoneBox, true));
                limitPhone(phoneBox, false);
            }
            if (phoneBox) phoneBox.addEventListener("blur", () => {
                const raw = phoneBox.value.trim();
                // A pasted international number brings its own country code.
                if (/^(\+|00)/.test(raw)) {
                    readInputs();
                    checkPhone(true).then(() => render());
                }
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
        loadGeo(true);
        if (resumeTrial) {
            loadSlots();
        }
        // The local time under the zone box moves on by itself.
        window.setInterval(() => {
            const clock = root.querySelector(".wj-clock strong");
            const now = localTime(state.tz);
            if (clock && now) clock.textContent = now;
        }, 30000);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start);
    } else {
        start();
    }
})();
