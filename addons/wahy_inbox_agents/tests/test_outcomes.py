"""Phase 5 groundwork: each agent run records what it ended in, and what a person did with a draft.
The quality numbers (wahy_agent_kpi) read only these records."""
import uuid
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import AgentCase, ai_answer
from .test_analysis import RUN_AI, fake_ai, reading


@tagged("post_install", "-at_install")
class TestOutcomes(AgentCase):
    def setUp(self):
        super().setUp()
        self.Log = self.env["wahy.agent.context.log"].sudo()

    def last_log(self, row):
        return self.Log.search([("family_id", "=", row.family_id.id)], limit=1)

    def run_cron(self, row, draft):
        with patch(RUN_AI, side_effect=fake_ai(reading("question", "reply"), ai_answer(draft))):
            row.inbox_agent_due = fields.Datetime.now()
            self.model._cron_wahy_agents()

    def test_auto_reply_is_recorded_as_sent(self):
        row = self.auto_chat("20500000001")
        self.run_cron(row, "أهلًا بيك في أكاديمية وحي")
        self.assertEqual(self.last_log(row).outcome, "sent")

    def test_held_draft_is_recorded_and_staff_sending_it_unchanged_counts_as_is(self):
        row = self.auto_chat("20500000002")
        draft = "تم الحجز لابنك يوم السبت"
        self.run_cron(row, draft)
        log = self.last_log(row)
        self.assertEqual(log.outcome, "held")
        row.inbox_reply(draft, str(uuid.uuid4()), row.id)
        self.assertEqual(log.staff_result, "sent_as_is")
        self.assertTrue(log.staff_at)

    def test_staff_draft_edited_counts_as_edited(self):
        row = self.receive("Do you teach tajweed?", peer="20500000003")
        with patch(RUN_AI, side_effect=fake_ai(reading("question"), ai_answer("Yes we do."))):
            row.inbox_agent()
        log = self.last_log(row)
        self.assertEqual(log.outcome, "draft")
        row.inbox_reply("Yes! Our Quran classes cover Tajweed step by step.", str(uuid.uuid4()), row.id)
        self.assertEqual(log.staff_result, "edited")
        # A second reply on the same chat does not change the recorded decision.
        latest = self.model.search(row._thread_domain(), limit=1)
        row.inbox_reply("Anything else?", str(uuid.uuid4()), latest.id)
        self.assertEqual(log.staff_result, "edited")

    def test_outcome_cannot_be_written_by_hand(self):
        row = self.auto_chat("20500000004")
        self.run_cron(row, "أهلًا بيك")
        log = self.last_log(row)
        with self.assertRaises(AccessError):
            log.write({"outcome": "held"})
        with self.assertRaises(AccessError):
            log.with_context(wahy_context_log=True).write({"family_id": False})
        self.assertEqual(log.outcome, "sent")
