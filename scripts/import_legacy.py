"""Import a read-only legacy SQLite snapshot from an Odoo shell session."""
import hashlib
import json
import os
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from psycopg2 import IntegrityError


class LegacyImport:
    """Insert missing legacy records. Existing Odoo records retain their edits."""

    def __init__(self, env, source, users):
        self.env = env
        self.source = source
        self.source.row_factory = sqlite3.Row
        self.users = users
        self.counts = Counter()
        self.records = {}
        self.mail_context = {
            "active_test": False, "tracking_disable": True, "mail_create_nosubscribe": True,
        }

    def rows(self, table):
        # All table names come from the fixed import mapping below.
        columns = {row["name"] for row in self.source.execute(f"PRAGMA table_info({table})")}
        if not columns:
            raise ValueError(f"Snapshot is missing the {table} table.")
        where = " WHERE deleted_at IS NULL" if "deleted_at" in columns else ""
        return (dict(row) for row in self.source.execute(f"SELECT * FROM {table}{where} ORDER BY id"))

    def model(self, name):
        return self.env[name].with_context(**self.mail_context)

    def insert(self, name, source_id, vals, extra_key=(), create=None):
        model = self.model(name)
        domain = [("legacy_ref", "=", source_id), *extra_key]
        record = model.search(domain, limit=1)
        if not record:
            record = (create or model.create)({"legacy_ref": source_id, **vals})
            self.counts[name + ".created"] += 1
        else:
            self.counts[name + ".existing"] += 1
        self.records[(name, source_id)] = record
        return record

    def related(self, model, source_id):
        return self.records.get((model, source_id), self.env[model])

    def run(self):
        self.import_suppressions()
        self.import_families()
        self.import_teachers()
        self.import_subscriptions()
        self.import_sessions("lessons", "lesson")
        self.import_sessions("trials", "trial")
        self.import_progress()
        self.import_tasks()
        self.import_conversations()
        return dict(sorted(self.counts.items()))

    def import_suppressions(self):
        rows = [row for row in self.rows("opt_out_suppression")
                if row["channel"] == "messages" and not row["lifted_at"]]
        if not rows:
            return
        model = self.env["wahy.contact.suppression"]
        mode = os.environ.get("WAHY_LEGACY_SUPPRESSION_MODE")
        configs = self.env["ir.config_parameter"].sudo()
        param = "wahy_operations.legacy_suppression_pepper_sha256"
        existing = configs.get_str(param)
        if mode == "hmac":
            pepper = model._pepper()
            if not pepper:
                raise ValueError("Importing keyed consent records requires the original suppression pepper.")
            fingerprint = hashlib.sha256(pepper).hexdigest()
            if existing and existing != fingerprint:
                raise ValueError("The target database already uses a different suppression pepper.")
            configs.set_str(param, fingerprint)
        elif mode != "plain" or existing:
            raise ValueError("Confirm the source consent hash mode before importing active suppressions.")
        for row in rows:
            vals = {"kind": row["identity_kind"], "identity_hash": row["identity_hash"]}
            if not model.search([("kind", "=", vals["kind"]), ("identity_hash", "=", vals["identity_hash"])], limit=1):
                model.create(vals)
                self.counts["wahy.contact.suppression.created"] += 1

    def import_families(self):
        primary = {}
        for contact in self.rows("family_contacts"):
            family_id = contact["family_id"]
            if family_id not in primary or contact["is_primary"]:
                primary[family_id] = contact["phone_e164"]
        countries = dict(self.env["res.country"].search_fetch([], ["code"]).mapped(lambda country: (country.code, country.id)))
        for row in self.rows("families"):
            if row.get("merged_into_id") or row.get("anonymized_at"):
                self.counts["wahy.family.inactive_source_skipped"] += 1
                continue
            stage = row["stage_key"]
            if stage in ("paid", "active"):
                stage = "legacy_enrolled"
            if stage not in dict(self.model("wahy.family")._fields["stage"].selection):
                raise ValueError("Snapshot has an unsupported sales stage.")
            self.insert("wahy.family", row["id"], {
                "name": row["parent_name"] or "Family " + row["id"][-8:],
                "email": row["email"],
                "phone": primary.get(row["id"]),
                "country_id": countries.get((row["country"] or "").upper()),
                "timezone": row["timezone"],
                "language": row["language"] if row["language"] in ("ar", "en") else False,
                "owner_id": self.users.get(row["assignee_id"], False),
                "stage": stage,
                "closure_reason": row["lost_reason_key"] if stage == "lost" else row["disqualify_reason_key"] if stage == "disqualified" else False,
                "notes": row["notes"],
                "contact_opt_out": bool(row["contact_opt_out"]),
                "marketing_opt_out": bool(row["contact_opt_out"]),
            })
        for row in self.rows("children"):
            family = self.related("wahy.family", row["family_id"])
            if family:
                self.insert("wahy.child", row["id"], {"name": row["name"], "family_id": family.id, "notes": row["notes"]})
            else:
                self.counts["wahy.child.parent_skipped"] += 1

    def import_teachers(self):
        availability = list(self.rows("teacher_availability"))
        timezones = {}
        for row in availability:
            timezones.setdefault(row["teacher_id"], row["tz"])
        subjects_by_key = {
            key: self.env.ref("wahy_operations.subject_" + xmlid).id
            for key, xmlid in {
                "recitation": "recitation", "tajweed": "tajweed", "memorization": "memorization",
                "quran_circle": "circle", "islamic_studies": "islamic", "arabic": "arabic",
            }.items()
        }
        for row in self.rows("teachers"):
            subjects = json.loads(row["subjects"] or "[]")
            subject_ids = [subjects_by_key[subject] for subject in subjects if subject in subjects_by_key]
            self.insert("wahy.teacher", row["id"], {
                "name": row["name"], "active": bool(row["active"]), "gender": row["gender"],
                "max_weekly_minutes": row["max_weekly_minutes"], "subject_ids": [fields.Command.set(subject_ids)],
                "timezone": timezones.get(row["id"], "Africa/Cairo"),
                "user_id": self.users.get(row["user_id"], False),
            })
        for row in availability:
            teacher = self.related("wahy.teacher", row["teacher_id"])
            if not teacher:
                self.counts["wahy.availability.teacher_skipped"] += 1
                continue
            tz = row["tz"]
            if teacher.timezone != tz:
                self.counts["wahy.availability.mixed_timezones_skipped"] += 1
                continue
            self.insert("wahy.availability", row["id"], {
                "teacher_id": teacher.id, "weekday": str((row["weekday"] - 1) % 7),
                "start_hour": hour(row["start_local"]), "end_hour": hour(row["end_local"]),
            })

    def import_subscriptions(self):
        packages = {row["id"]: row for row in self.rows("packages")}
        for row in self.rows("subscriptions"):
            child = self.related("wahy.child", row["child_id"])
            teacher = self.related("wahy.teacher", row["teacher_id"])
            if not child or not teacher:
                self.counts["wahy.subscription.parent_skipped"] += 1
                continue
            package = packages.get(row["package_id"])
            if not package:
                raise ValueError("An active subscription references a missing package.")
            self.insert("wahy.subscription", row["id"], {
                "name": child.name + " / " + package["key"], "child_id": child.id, "teacher_id": teacher.id,
                "start_date": row["start_date"], "end_date": row["end_date"], "state": row["status"],
                "duration_minutes": str(package["lesson_minutes"]), "lessons_per_week": package["lessons_per_week"],
                "pause_return_date": row["pause_return_date"], "stop_reason": row["stop_reason_key"],
                "timezone": row["schedule_tz"],
            })
        for row in self.rows("schedules"):
            subscription = self.related("wahy.subscription", row["subscription_id"])
            if not subscription:
                self.counts["wahy.subscription.slot.parent_skipped"] += 1
                continue
            if row["tz"] != subscription.timezone:
                raise ValueError("A subscription schedule uses a different time zone from the subscription.")
            self.insert("wahy.subscription.slot", row["id"], {
                "subscription_id": subscription.id, "weekday": str((row["weekday"] - 1) % 7),
                "start_hour": hour(row["start_local"]),
            })

    def import_sessions(self, table, kind):
        rows = {row["id"]: row for row in self.rows(table)}
        trial_replacements = {row["rescheduled_from_id"]: row["id"] for row in rows.values() if row.get("rescheduled_from_id")}
        session_ids = {}
        visiting = set()

        def visit(source_id):
            if source_id in session_ids:
                return session_ids[source_id]
            if source_id in visiting:
                raise ValueError("A rescheduled session has a circular replacement chain.")
            row = rows.get(source_id)
            if row is None:
                return False
            subscription = self.related("wahy.subscription", row.get("subscription_id"))
            child = subscription.child_id if kind == "lesson" else self.related("wahy.child", row["child_id"])
            teacher = self.related("wahy.teacher", row["teacher_id"])
            if not child or not teacher:
                self.counts[f"{table}.parent_skipped"] += 1
                session_ids[source_id] = False
                return False
            visiting.add(source_id)
            replacement_id = False
            if row["status"] == "rescheduled":
                replacement_id = visit(row.get("rescheduled_to_id") if kind == "lesson" else trial_replacements.get(source_id))
                if not replacement_id:
                    raise ValueError(f"A rescheduled record in {table} has no eligible replacement.")
            record = self.insert("wahy.session", row["id"], {
                "name": ("Lesson" if kind == "lesson" else "Trial") + " / " + child.name,
                "kind": kind, "subscription_id": subscription.id, "child_id": child.id, "teacher_id": teacher.id,
                "starts_at": instant(row["starts_at"]), "duration_minutes": row["duration_min"],
                "state": row["status"], "changed_by": row.get("changed_by_party"),
                "replacement_id": replacement_id, "join_url": row.get("join_url"),
                "notes": row.get("note") if kind == "lesson" else row.get("report_plan"),
            }, (("kind", "=", kind),))
            session_ids[source_id] = record.id
            visiting.remove(source_id)
            return record.id

        for source_id in rows:
            visit(source_id)

    def import_progress(self):
        model = self.model("wahy.progress")
        rows = sorted(self.rows("progress_reports"), key=lambda row: row["version"])
        for row in rows:
            subscription = self.related("wahy.subscription", row["subscription_id"])
            teacher = self.related("wahy.teacher", row["teacher_id"])
            if not subscription or not teacher:
                self.counts["wahy.progress.parent_skipped"] += 1
                continue
            predecessor = self.related("wahy.progress", row["supersedes_id"])
            if row["supersedes_id"] and not predecessor:
                self.counts["wahy.progress.predecessor_skipped"] += 1
                continue
            self.insert("wahy.progress", row["id"], {
                "name": "Progress Report " + row["month"], "subscription_id": subscription.id,
                "teacher_id": teacher.id, "month": row["month"] + "-01",
                "rating": row["rating"], "memorized_from": row["memorized_from"],
                "memorized_to": row["memorized_to"], "surah_completed": bool(row["surah_completed"]),
                "teacher_notes": row["teacher_notes"], "support_points": row["support_points"],
                "next_month_plan": row["next_month_plan"], "state": row["content_state"],
                "current": not row["superseded_by_id"], "version": row["version"],
                "supersedes_id": predecessor.id, "correction_reason": row["correction_reason"],
                "legacy_delivery_state": row["send_state"] if row["send_state"] in ("sent", "failed") else False,
            }, create=model._import_legacy_revision)

    def import_tasks(self):
        for row in self.rows("tasks"):
            family = self.related("wahy.family", row["family_id"])
            teacher = self.related("wahy.teacher", row.get("teacher_id"))
            if (row["scope"] == "family" and not family) or (row["scope"] == "teacher" and not teacher):
                self.counts["wahy.followup.parent_skipped"] += 1
                continue
            due = row.get("due_at")
            self.insert("wahy.followup", row["id"], {
                "name": row["title"], "scope": row["scope"], "family_id": family.id if row["scope"] == "family" else False,
                "teacher_id": teacher.id if row["scope"] == "teacher" else False,
                "assignee_id": self.users.get(row.get("assignee_id"), False),
                "state": row["status"], "due_date": instant(due).date() if due else False,
                "due_at": instant(due) if due else False,
            })

    def import_conversations(self):
        for row in self.rows("message_log"):
            family = self.related("wahy.family", row["family_id"])
            if not family or not row["body"] or row["status"] not in ("received", "sent"):
                self.counts["wahy.conversation.unavailable_skipped"] += 1
                continue
            self.insert("wahy.conversation", row["id"], {
                "name": "Legacy conversation", "family_id": family.id, "channel": row["channel"],
                "direction": row["direction"], "body": row["body"], "occurred_at": instant(row["at"]),
            })


def hour(value):
    hours, minutes = (int(part) for part in value.split(":"))
    return hours + minutes / 60


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Snapshot contains a timestamp without its time zone.")
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def main(env):
    path = Path(os.environ["WAHY_LEGACY_DB"]).resolve(strict=True)
    apply = os.environ.get("WAHY_LEGACY_APPLY") == "1"
    user_map_path = os.environ.get("WAHY_LEGACY_USER_MAP")
    users = {}
    if user_map_path:
        mapping = json.loads(Path(user_map_path).read_text())
        for source_id, login in mapping.items():
            user = env["res.users"].search([("login", "=", login), ("share", "=", False)], limit=1)
            if not user:
                raise SystemExit("The user map includes an unknown or inactive internal login.")
            users[source_id] = user.id
    try:
        with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as source:
            source.execute("PRAGMA query_only = ON")
            source.execute("PRAGMA trusted_schema = OFF")
            source.execute("BEGIN")
            counts = LegacyImport(env, source, users).run()
            env.flush_all()
        if apply:
            env.cr.commit()
        else:
            env.cr.rollback()
    except (IntegrityError, UserError, ValidationError, ValueError, sqlite3.Error) as exc:
        env.cr.rollback()
        error_type = type(exc).__name__
        result = {"outcome": "rolled_back", "error": error_type}
        if type(exc) is ValueError and exc.args and str(exc).startswith((
            "Snapshot ", "An active subscription ", "A subscription schedule ", "A rescheduled ",
            "Importing keyed ", "The target database ", "Confirm the source ",
        )):
            result["reason"] = str(exc)
        print(json.dumps(result))
        raise SystemExit(1) from None
    print(json.dumps({"outcome": "imported" if apply else "dry_run_rolled_back", "counts": counts}, sort_keys=True))


if "env" in globals():
    main(env)
