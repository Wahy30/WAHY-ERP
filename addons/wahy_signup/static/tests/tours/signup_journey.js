/* A parent's whole journey through /join, run by the browser tests (test_browser.py) on desktop and mobile. */
import { registry } from "@web/core/registry";

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function fail(message) {
    throw new Error(message);
}

// Takes a picture (the Python test saves it) and checks that nothing is wider than the screen.
function shot(name) {
    return {
        content: "Picture: " + name,
        trigger: "#wahy-join",
        run: async () => {
            await pause(300);
            if (document.documentElement.scrollWidth > window.innerWidth + 1) {
                fail(`The page is wider than the screen on "${name}" (${document.documentElement.scrollWidth}px > ${window.innerWidth}px)`);
            }
            console.log("wahy-shot:" + name);
            await pause(1500);
        },
    };
}

function pick(key, search, label) {
    return [
        {content: `Open the ${key} list`, trigger: `.wj-pick[data-pick=${key}] .wj-pick-btn`, run: "click"},
        {content: `Search ${search}`, trigger: `.wj-pick[data-pick=${key}] .wj-pick-search`, run: `edit ${search}`},
        {content: `Choose ${label}`, trigger: `.wj-pick[data-pick=${key}] li[data-v]:contains("${label}")`, run: "click"},
        {content: `${label} is shown`, trigger: `.wj-pick[data-pick=${key}] .wj-pick-btn:contains("${label}")`},
    ];
}

// Every recommended time of a student has to fall on that student's own day and hours.
function recommendedFit(i, day, fromHour, toHour) {
    return {
        content: `Student ${i + 1}'s recommended times fit their own ${day}`,
        trigger: `.wj-student[data-i="${i}"] h4:contains("Recommended times")`,
        run: () => {
            const box = document.querySelector(`.wj-student[data-i="${i}"] .wj-slots`);
            const labels = [...box.querySelectorAll(".wj-slot")].map((b) => b.textContent.trim());
            if (!labels.length) fail(`No recommended times for student ${i + 1}`);
            for (const label of labels) {
                const m = label.match(/^(\w+) .*, (\d+):(\d+) (AM|PM)$/);
                if (!m) fail(`Unexpected time label "${label}"`);
                const hour = (Number(m[2]) % 12) + (m[4] === "PM" ? 12 : 0);
                if (m[1] !== day || hour < fromHour || hour >= toHour) {
                    fail(`Student ${i + 1} got "${label}", outside ${day} ${fromHour}:00-${toHour}:00`);
                }
            }
        },
    };
}

// Chooses an option by its exact text (the copy of staging has other subjects with similar names).
function chooseText(selector, text) {
    return () => {
        const select = document.querySelector(selector);
        const option = [...select.options].find((o) => o.textContent.trim() === text);
        if (!option) fail(`No option "${text}" in ${selector}`);
        select.value = option.value;
        select.dispatchEvent(new Event("change", {bubbles: true}));
        if (select.value !== option.value) fail(`Could not choose "${text}"`);
    };
}

const studentField = (i, f) => `.wj-student[data-i="${i}"] [data-f=${f}]`;
const next = {content: "Next", trigger: "#wahy-join button[type=submit]:enabled", run: "click"};

registry.category("web_tour.tours").add("wahy_signup_journey", {
    steps: () => [
        // Contact details: country, state, number and time zone come from the system.
        {content: "The United States is chosen by default", trigger: ".wj-pick[data-pick=country] .wj-pick-btn:contains('United States')"},
        {content: "The US states are loaded", trigger: ".wj-pick[data-pick=region] .wj-pick-btn"},
        shot("1_contact_empty"),
        next,
        {content: "A missing name is reported", trigger: ".wj-error:contains('full name')"},
        {content: "Type the name", trigger: "#wj-parent", run: "edit Tour Parent"},
        {content: "The error goes away while fixing it", trigger: "#wahy-join:not(:has(.wj-error))"},
        {content: "Type the email", trigger: "#wj-email", run: "edit tour.parent@example.com"},
        ...pick("region", "Texas", "Texas"),
        {content: "Texas suggests Central Time", trigger: ".wj-pick[data-pick=tz] .wj-pick-btn:contains('Central Time')"},
        {content: "Paste an Egyptian WhatsApp number with its code", trigger: "#wj-phone", run: "edit +20 100 123 4567"},
        {content: "Leave the number box", trigger: "#wj-email", run: "click"},
        {content: "The code box follows the pasted number", trigger: ".wj-pick[data-pick=dial] .wj-pick-btn:contains('+20')"},
        {
            content: "The number box keeps the number without its code",
            trigger: "#wj-phone",
            run: () => {
                const value = document.querySelector("#wj-phone").value;
                if (value !== "1001234567") fail(`The number box shows "${value}"`);
            },
        },
        {content: "Type too many digits for an Egyptian number", trigger: "#wj-phone", run: "edit 100123456789"},
        {content: "The extra digits are stopped and the reason shows", trigger: "#wj-phone-limit:not([hidden]):contains('10 digits')"},
        {
            content: "The number box holds the most digits Egypt allows",
            trigger: "#wj-phone",
            run: () => {
                const value = document.querySelector("#wj-phone").value;
                if (value !== "1001234567") fail(`The number box shows "${value}"`);
            },
        },
        ...pick("tz", "Denver", "Mountain Time"),
        {content: "The local time is shown", trigger: ".wj-clock strong"},
        shot("2_contact_filled"),
        next,
        // Students
        {content: "Students step", trigger: "h2:contains('Students')"},
        {content: "First child's name", trigger: studentField(0, "name"), run: "edit Omar Tour"},
        {content: "First child's age", trigger: studentField(0, "age"), run: "edit 9"},
        {content: "Add a second child", trigger: "#wj-add", run: "click"},
        {content: "Second child's name", trigger: studentField(1, "name"), run: "edit Huda Tour"},
        {content: "Second child's age", trigger: studentField(1, "age"), run: "edit 7"},
        shot("3_students"),
        next,
        // Learning and each child's own times
        {content: "Learning step", trigger: "h2:contains('Learning')"},
        {content: "First child's subject", trigger: studentField(0, "subject"), run: chooseText(studentField(0, "subject"), "Quran (tour)")},
        {content: "Second child's subject", trigger: studentField(1, "subject"), run: chooseText(studentField(1, "subject"), "Quran (tour)")},
        {content: "First child: Mondays", trigger: ".wj-student[data-i='0'] [data-day='0|0']", run: "click"},
        {content: "Monday's hours appear", trigger: ".wj-student[data-i='0'] [data-range='0|0|from']"},
        {content: "The first child's subject stays chosen", trigger: ".wj-student[data-i='0'] [data-f=subject]", run: () => {
            const select = document.querySelector(".wj-student[data-i='0'] [data-f=subject]");
            if (select.options[select.selectedIndex].textContent.trim() !== "Quran (tour)") fail("The subject was lost");
        }},
        {content: "Second child: Wednesdays", trigger: ".wj-student[data-i='1'] [data-day='1|2']", run: "click"},
        {content: "Wednesday from 9 AM", trigger: ".wj-student[data-i='1'] [data-range='1|0|from']", run: "select 09:00"},
        {content: "Wednesday to 12 PM", trigger: ".wj-student[data-i='1'] [data-range='1|0|to']", run: "select 12:00"},
        shot("4_learning"),
        next,
        // Trial times, matched to each child separately
        {content: "Trial step", trigger: "h2:contains('Trial time')"},
        recommendedFit(0, "Monday", 16, 19),
        recommendedFit(1, "Wednesday", 9, 12),
        {content: "Pick the first child's first time", trigger: ".wj-student[data-i='0'] .wj-slot:eq(0)", run: "click"},
        {content: "It is marked", trigger: ".wj-student[data-i='0'] .wj-slot.on"},
        {content: "Pick the second child's first time", trigger: ".wj-student[data-i='1'] .wj-slot:eq(0)", run: "click"},
        {content: "Ask for a call instead", trigger: studentField(1, "callback"), run: "check"},
        {content: "The picked time is cleared", trigger: ".wj-student[data-i='1']:not(:has(.wj-slot.on))"},
        {content: "Take the call request back", trigger: studentField(1, "callback"), run: "uncheck"},
        {content: "Pick the second child's time again", trigger: ".wj-student[data-i='1'] .wj-slot:eq(0)", run: "click"},
        {content: "It is marked", trigger: ".wj-student[data-i='1'] .wj-slot.on"},
        // Changing the zone after picking clears the picks and reloads the times.
        ...pick("tz-trial", "Chicago", "Central Time"),
        {content: "The parent is told to pick again", trigger: ".wj-warn:contains('pick the times again')"},
        {content: "No time stays picked", trigger: "#wahy-join:not(:has(.wj-slot.on))"},
        recommendedFit(0, "Monday", 16, 19),
        recommendedFit(1, "Wednesday", 9, 12),
        {content: "Pick the first child's time", trigger: ".wj-student[data-i='0'] .wj-slot:eq(0)", run: "click"},
        {content: "Pick the second child's time", trigger: ".wj-student[data-i='1'] .wj-slot:eq(0)", run: "click"},
        {content: "Both are marked", trigger: ".wj-student[data-i='1'] .wj-slot.on"},
        shot("5_trial"),
        next,
        // Review shows the new details, then send.
        {content: "Review step", trigger: "h2:contains('Review')"},
        {content: "Country and state", trigger: ".wj-dl:contains('United States, Texas')"},
        {content: "Full WhatsApp number", trigger: ".wj-dl:contains('+201001234567')"},
        {content: "Time zone", trigger: ".wj-dl:contains('Central Time')"},
        {content: "How they heard", trigger: "#wj-heard", run: chooseText("#wj-heard", "Facebook")},
        {content: "Parent's consent for children", trigger: "#wj-consent", run: "check"},
        shot("6_review"),
        {content: "Send", trigger: "#wahy-join button[type=submit]:contains('Send registration'):enabled", run: "click"},
        {content: "Thank you page", trigger: ".wj-done:contains('Thank you')"},
        shot("7_done"),
    ],
});
