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
        const key = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
            : String(Date.now()) + Math.random().toString(16).slice(2);
        const state = {
            step: 0, self: false, parent: "", email: "", code: "+1", phone: "", tz: tz,
            students: [blank()], heard: "", heardOther: "", consent: false, marketing: false,
            sending: false, done: false, error: "", slots: {},
        };
        const steps = ["About you", "Students", "Learning", "Trial time", "Review"];

        function blank() {
            return {name: "", age: "", subject: "", level: "", memorized: "", perWeek: "2", pref: "any",
                times: "", slot: null, callback: false};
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
        function anyMinorUnder13() {
            return state.students.some((s) => Number(s.age) > 0 && Number(s.age) < 13);
        }
        function stepper() {
            return `<ol class="wj-steps" aria-label="Steps">${steps.map((s, i) =>
                `<li class="${i === state.step ? "now" : i < state.step ? "done" : ""}">${esc(s)}</li>`).join("")}</ol>`;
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
                <p class="wj-note">Times are shown in your time zone: <strong>${esc(state.tz)}</strong>.</p>`;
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
                        <label class="wj-wide">Days and times that usually suit you<input data-f="times" value="${esc(s.times)}" placeholder="e.g. weekdays after 5 pm, Saturday morning"/></label>
                    </div>
                </div>`).join("");
        }
        function viewTrial() {
            return state.students.map((s, i) => {
                const list = state.slots[i];
                let body;
                if (list === undefined) {
                    body = `<p class="wj-note">Looking for free times…</p>`;
                } else if (!list.length) {
                    body = `<p class="wj-note">No free trial times match right now. We'll call you to find one.</p>`;
                } else {
                    body = `<div class="wj-slots">${list.map((t) => {
                        const on = s.slot && s.slot.startsAt === t.startsAt && s.slot.teacherId === t.teacherId;
                        return `<button type="button" class="wj-slot${on ? " on" : ""}" data-slot="${esc(t.teacherId)}|${esc(t.startsAt)}" aria-pressed="${on}">${esc(t.label)}</button>`;
                    }).join("")}</div>`;
                }
                return `<div class="wj-student" data-i="${i}"><h3>Free 30-minute trial for ${esc(s.name)}</h3>${body}
                    <label class="wj-check"><input type="checkbox" data-f="callback"${s.callback || (list && !list.length) ? " checked" : ""}/> None of these times work. Please call me to find one.</label></div>`;
            }).join("");
        }
        function viewReview() {
            const rows = state.students.map((s) => {
                const subject = (cfg.subjects || []).find((x) => String(x.id) === String(s.subject));
                const when = s.callback || !s.slot ? "We'll call you to find a time" : s.slot.label;
                return `<li><strong>${esc(s.name)}</strong>, ${esc(s.age)} · ${esc(subject ? subject.name : "")}<br/><span>${esc(when)}</span></li>`;
            }).join("");
            return `
                <ul class="wj-summary">${rows}</ul>
                <label>How did you hear about us?<select id="wj-heard">${options(cfg.heard || [], state.heard, "Choose")}</select></label>
                ${state.heard === "other" ? `<label>Where?<input id="wj-heard-other" value="${esc(state.heardOther)}"/></label>` : ""}
                ${anyMinorUnder13() ? `<label class="wj-check wj-consent"><input type="checkbox" id="wj-consent"${state.consent ? " checked" : ""}/> ${esc(cfg.consent || "")}</label>` : ""}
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
                    <button type="submit" class="wj-btn" ${state.sending ? "disabled" : ""}>${state.step === 4 ? (state.sending ? "Sending…" : "Send registration") : "Next"}</button>
                </div></form>`;
            bind();
        }

        function readInputs() {
            const q = (id) => root.querySelector(id);
            if (state.step === 0) {
                const who = root.querySelector("input[name=wj-who]:checked");
                state.self = !!who && who.value === "self";
                state.parent = (q("#wj-parent") || {}).value || "";
                state.email = (q("#wj-email") || {}).value || "";
                if (q("#wj-code")) {
                    state.code = q("#wj-code").value;
                    state.phone = q("#wj-phone").value;
                }
                if (state.self) {
                    state.students = [Object.assign(state.students[0] || blank(), {name: state.students[0] && state.students[0].name || state.parent})];
                }
            }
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
            }
            if (state.step === 3) {
                if (state.students.some((s) => !s.callback && !s.slot && (state.slots[state.students.indexOf(s)] || []).length)) {
                    return "Please pick a trial time for each student, or tick that none of the times work.";
                }
            }
            if (state.step === 4 && anyMinorUnder13() && !state.consent) {
                return "A parent or guardian must agree before we can register a child under 13.";
            }
            return "";
        }

        function post(url, body) {
            const data = new FormData();
            data.append("csrf_token", csrf);
            Object.keys(body).forEach((k) => data.append(k, body[k]));
            return fetch(url, {method: "POST", body: data, credentials: "same-origin"})
                .then((r) => r.json().catch(() => ({status: "error", message: "Something went wrong. Please try again."})));
        }

        function loadSlots() {
            state.students.forEach((s, i) => {
                state.slots[i] = undefined;
                post("/join/slots", {subject_id: s.subject, pref: s.pref, tz: state.tz}).then((res) => {
                    state.slots[i] = (res && res.slots) || [];
                    if (s.slot && !state.slots[i].some((t) => t.startsAt === s.slot.startsAt && t.teacherId === s.slot.teacherId)) {
                        s.slot = null;
                    }
                    if (state.step === 3) render();
                });
            });
        }

        function send() {
            state.sending = true;
            state.error = "";
            render();
            const payload = {
                submission_key: key, token: cfg.token || "", parent_name: state.parent.trim(), email: state.email.trim(),
                phone: cfg.maskedPhone ? "" : state.code + state.phone.replace(/[^\d]/g, ""),
                timezone: state.tz, self_student: state.self, heard_from: state.heard, heard_other: state.heardOther,
                consent: state.consent, marketing: state.marketing, landing_page: window.location.pathname,
                students: state.students.map((s) => ({
                    name: s.name.trim(), age: Number(s.age), subject_id: s.subject, level: s.level,
                    memorized: s.memorized, per_week: Number(s.perWeek), teacher_pref: s.pref,
                    preferred_times: s.times, callback: !!s.callback || !s.slot,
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
                const t = state.slots[i].find((x) => String(x.teacherId) === teacherId && x.startsAt === startsAt);
                state.students[i].slot = t;
                state.students[i].callback = false;
                render();
            }));
            const heard = root.querySelector("#wj-heard");
            if (heard) heard.addEventListener("change", () => {
                readInputs();
                render();
            });
        }

        render();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start);
    } else {
        start();
    }
})();
