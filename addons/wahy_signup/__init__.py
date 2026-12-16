from . import models
from . import controllers

# Odoo's own marketing sources first offered under "How did you hear about us?" (Facebook, Instagram, Google,
# YouTube). Set once, at install or on the update that adds the switch, so later changes in Odoo are kept.
FORM_SOURCES = ("utm.utm_source_facebook", "utm.utm_source_instagram", "utm.utm_source_google",
                "utm.utm_source_youtube")


def seed_form_sources(env):
    for order, xmlid in enumerate(FORM_SOURCES, start=1):
        source = env.ref(xmlid, raise_if_not_found=False)
        if source and not source.wahy_signup_visible:
            source.write({"wahy_signup_visible": True, "wahy_signup_sequence": order * 10})


# Starting levels and the memorised question for each subject the academy already teaches, matched by the
# subject's English name. Set once (install, or the update that adds them); later changes in Odoo are kept, and a
# subject that isn't found is skipped.
READING_SUBJECTS = ("Quran Recitation", "Tajweed", "Quran Circle")
SUBJECT_LEVELS = {
    "Quran Memorization": [("mem_new", "New to memorisation"), ("mem_short", "Knows a few short surahs"),
                           ("mem_amma", "Has memorised Juz Amma"), ("mem_some", "Has memorised a few juz'"),
                           ("mem_half", "Has memorised half the Quran or more")],
    "Arabic": [("ar_new", "Complete beginner"), ("ar_letters", "Knows the alphabet"),
               ("ar_words", "Reads simple words"), ("ar_sentences", "Reads and writes sentences"),
               ("ar_speaks", "Speaks and understands well")],
    "Islamic Studies": [("is_new", "Beginner"), ("is_basics", "Knows the basics"),
                        ("is_mid", "Intermediate"), ("is_adv", "Advanced")],
}
MEMORIZED = {
    "Quran Memorization": ("Already memorised (optional)", "e.g. Juz Amma and Juz Tabarak"),
    "Quran Recitation": ("Already memorised (optional)", "e.g. Juz Amma"),
    "Tajweed": ("Already memorised (optional)", "e.g. Juz Amma"),
    "Quran Circle": ("Already memorised (optional)", "e.g. Juz Amma"),
}


def seed_subject_levels(env):
    Level = env["wahy.reading.level"].with_context(active_test=False, lang="en_US")
    Subject = env["wahy.subject"].with_context(active_test=False, lang="en_US")
    if Level.search_count([("subject_ids", "!=", False)]):
        return
    by_name = {s.name: s for s in Subject.search([("name", "in", list(READING_SUBJECTS) + list(SUBJECT_LEVELS)
                                                                  + list(MEMORIZED))])}
    reading = Subject.browse([by_name[n].id for n in READING_SUBJECTS if n in by_name])
    if reading:
        Level.search([("code", "in", ("new", "letters", "reads_help", "reads", "fluent"))]).write(
            {"subject_ids": [(6, 0, reading.ids)]})
    for name, rows in SUBJECT_LEVELS.items():
        subject = by_name.get(name)
        if not subject:
            continue
        for order, (code, label) in enumerate(rows, start=1):
            if not Level.search_count([("code", "=", code)]):
                Level.create({"code": code, "name": label, "sequence": order * 10,
                              "subject_ids": [(6, 0, subject.ids)]})
    for name, (label, hint) in MEMORIZED.items():
        subject = by_name.get(name)
        if subject and not subject.wahy_signup_memorized_label:
            subject.write({"wahy_signup_memorized_label": label, "wahy_signup_memorized_hint": hint})


def post_init_hook(env):
    seed_form_sources(env)
    seed_subject_levels(env)
