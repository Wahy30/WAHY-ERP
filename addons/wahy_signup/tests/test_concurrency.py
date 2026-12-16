"""Real concurrency: two separate database transactions at the same moment, each in its own thread and cursor.

The data is committed for these tests (separate transactions can't see each other's uncommitted rows) and cleaned up
afterwards. The sequential tests in test_signup.py stay as they are."""
import threading
import uuid

from odoo import SUPERUSER_ID, api, fields
from odoo.orm.registry import Registry
from odoo.tests import TransactionCase, tagged

from odoo.addons.wahy_inbox_agents.models.booking_request import english_label


@tagged("post_install", "-at_install")
class TestRealConcurrency(TransactionCase):

    def setUp(self):
        super().setUp()
        code = str(uuid.uuid4().int % 90000 + 10000)
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            subject = env["wahy.subject"].create({"name": f"Concurrency {code}"})
            teacher = env["wahy.teacher"].create({"name": f"Concurrency teacher {code}", "timezone": "Africa/Cairo",
                                                  "subject_ids": [(6, 0, subject.ids)]})
            for day in range(7):
                env["wahy.availability"].create({"teacher_id": teacher.id, "weekday": str(day),
                                                 "start_hour": 6.0, "end_hour": 23.0})
            families = env["wahy.family"].create([{"name": f"Concurrency A {code}", "phone": f"+9998{code}1"},
                                                  {"name": f"Concurrency B {code}", "phone": f"+9998{code}2"}])
            kids = env["wahy.child"].create([{"name": "Kid A", "family_id": families[0].id},
                                             {"name": "Kid B", "family_id": families[1].id}])
            slot = [s for s in env["wahy.trial.finder"].wahy_find(lambda utc: english_label(utc, "UTC"), limit=20,
                                                                  days=10, subject=subject)
                    if s["teacherId"] == teacher.id][0]
            # Rows other modules write when these commits happen (the decision engine's events and runs) are
            # removed afterwards too, so they don't reach other tests.
            self.marks = {}
            for table in ("wahy_decision_event", "wahy_decision_run", "wahy_decision_log"):
                cr.execute("SELECT to_regclass(%s)", [table])
                if cr.fetchone()[0]:
                    cr.execute(f"SELECT coalesce(max(id), 0) FROM {table}")  # noqa: S608 - fixed table names
                    self.marks[table] = cr.fetchone()[0]
            cr.commit()
            self.ids = {"subject": subject.id, "teacher": teacher.id, "families": families.ids, "kids": kids.ids,
                        "starts_at": fields.Datetime.to_datetime(slot["startsAt"])}
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            ids = self.ids
            requests = env["wahy.agent.booking.request"].search([("family_id", "in", ids["families"])])
            env["wahy.trial.hold"].search([("teacher_id", "=", ids["teacher"])]).unlink()
            env["wahy.session"].search([("teacher_id", "=", ids["teacher"])]).unlink()
            env["mail.mail"].search([("model", "=", requests._name), ("res_id", "in", requests.ids)]).unlink()
            requests.with_context(wahy_booking_flow=True).unlink()
            env["mail.activity"].search([("res_model", "=", "wahy.family"),
                                         ("res_id", "in", ids["families"])]).unlink()
            env["wahy.child"].browse(ids["kids"]).unlink()
            # Wahy keeps its customers: the two test families are archived, as the CRM asks.
            env["wahy.family"].browse(ids["families"]).write({"active": False})
            env["wahy.availability"].search([("teacher_id", "=", ids["teacher"])]).unlink()
            env["wahy.teacher"].browse(ids["teacher"]).write({"active": False})
            for table in ("wahy_decision_log", "wahy_decision_run", "wahy_decision_event"):
                if table in self.marks:
                    cr.execute(f"DELETE FROM {table} WHERE id > %s", [self.marks[table]])  # noqa: S608
            cr.commit()

    def _request_values(self, index):
        return {"name": f"concurrency {index}", "family_id": self.ids["families"][index],
                "child_id": self.ids["kids"][index], "teacher_id": self.ids["teacher"],
                "starts_at": self.ids["starts_at"], "minutes": 30, "role_code": "form", "source": "form",
                "subject_id": self.ids["subject"]}

    def _together(self, *actions):
        """Run each action in its own thread and transaction, started at the same moment. Returns, in order, True
        for an action that committed or the exception that rolled it back."""
        gate = threading.Barrier(len(actions))
        results = [None] * len(actions)

        def run(i, action):
            with self.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                cr.execute("SET LOCAL lock_timeout = '20s'")
                try:
                    gate.wait(timeout=30)
                    action(env)
                    cr.commit()
                    results[i] = True
                except Exception as exc:  # noqa: BLE001 - the refusal is what the test reads
                    cr.rollback()
                    results[i] = exc

        threads = [threading.Thread(target=run, args=(i, a)) for i, a in enumerate(actions)]
        # While tests run, this thread holds the registry lock. It does nothing while it waits, so it lets go of
        # the lock until the threads are done, and takes it back after.
        lock = Registry._lock
        saved = lock._release_save() if lock._is_owned() else None
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
        finally:
            if saved is not None:
                lock._acquire_restore(saved)
        self.assertFalse([t for t in threads if t.is_alive()], "a transaction did not finish")
        return results

    def _count(self, model, domain):
        with self.registry.cursor() as cr:
            return api.Environment(cr, SUPERUSER_ID, {})[model].search_count(domain)

    def _make_request(self):
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            request_id = env["wahy.agent.booking.request"]._flow().create(self._request_values(0)).id
            cr.commit()
        return request_id

    def test_two_families_ask_for_the_same_time_at_once(self):
        def ask(index):
            return lambda env: env["wahy.agent.booking.request"]._flow().create(self._request_values(index))

        results = self._together(ask(0), ask(1))
        self.assertEqual(results.count(True), 1, results)
        self.assertFalse([r for r in results if "deadlock" in str(r)], "the second one waits, it doesn't deadlock")
        self.assertEqual(self._count("wahy.trial.hold", [("teacher_id", "=", self.ids["teacher"]),
                                                         ("state", "=", "held")]), 1)
        self.assertEqual(self._count("wahy.agent.booking.request", [("family_id", "in", self.ids["families"])]), 1)

    def test_approval_and_manual_booking_at_once(self):
        request_id = self._make_request()

        def approve(env):
            env["wahy.agent.booking.request"].browse(request_id).action_approve()

        def manual(env):
            env["wahy.session"].create({"name": "manual", "kind": "trial", "state": "booked",
                                        "starts_at": self.ids["starts_at"], "duration_minutes": 30,
                                        "teacher_id": self.ids["teacher"], "child_id": self.ids["kids"][1]})

        results = self._together(approve, manual)
        self.assertIs(results[0], True, results)
        self.assertIsNot(results[1], True, "the held time is not taken by a manual booking")
        self.assertNotIn("deadlock", str(results[1]))
        self.assertEqual(self._count("wahy.session", [("teacher_id", "=", self.ids["teacher"]),
                                                      ("starts_at", "=", self.ids["starts_at"])]), 1)

    def test_two_staff_approve_the_same_request_at_once(self):
        request_id = self._make_request()

        def approve(env):
            env["wahy.agent.booking.request"].browse(request_id).action_approve()

        results = self._together(approve, approve)
        self.assertEqual(results.count(True), 1, results)
        self.assertFalse([r for r in results if "deadlock" in str(r)], results)
        self.assertEqual(self._count("wahy.session", [("teacher_id", "=", self.ids["teacher"]),
                                                      ("starts_at", "=", self.ids["starts_at"])]), 1)
