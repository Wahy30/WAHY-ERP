from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestStateTimezone(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Zone = cls.env["wahy.state.timezone"]
        cls.us = cls.env.ref("base.us")

    def state(self, code):
        return self.env["res.country.state"].search([("country_id", "=", self.us.id), ("code", "=", code)])

    def ids(self, found):
        return [z["id"] for z in found["zones"]]

    def test_every_us_state_and_territory_has_a_zone(self):
        states = self.env["res.country.state"].search([("country_id", "=", self.us.id),
                                                        ("code", "not in", ["AA", "AE", "AP"])])
        self.assertGreaterEqual(len(states), 56)
        for state in states:
            self.assertEqual(self.Zone.wahy_zones_for(self.us, state)["scope"], "state", state.code)

    def test_single_and_shared_states(self):
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, self.state("NY"))), ["America/New_York"])
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, self.state("CA"))), ["America/Los_Angeles"])
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, self.state("TX"))),
                         ["America/Chicago", "America/Denver"])
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, self.state("AZ")))[0], "America/Phoenix")
        self.assertIn("America/Adak", self.ids(self.Zone.wahy_zones_for(self.us, self.state("AK"))))
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, self.state("HI"))), ["Pacific/Honolulu"])

    def test_names_parents_understand(self):
        found = {z["id"]: z["name"] for z in self.Zone.wahy_zones_for(self.us, self.state("AZ"))["zones"]}
        self.assertEqual(found["America/Phoenix"], "Mountain Time (Phoenix, no daylight saving)")
        self.assertEqual(found["America/Denver"], "Mountain Time (Denver)")
        names = {z["id"]: z["name"] for z in self.Zone.wahy_all_zones()}
        self.assertEqual(names["America/New_York"], "Eastern Time (New York)")
        self.assertEqual(names["America/Los_Angeles"], "Pacific Time (Los Angeles)")
        self.assertTrue(names["Africa/Cairo"])

    def test_suggestion(self):
        tx = self.state("TX")
        self.assertEqual(self.Zone.wahy_pick_zone(self.us, tx, "America/Denver"), ("America/Denver", "device"))
        self.assertEqual(self.Zone.wahy_pick_zone(self.us, tx, "Africa/Cairo"), ("America/Chicago", "state_many"))
        self.assertEqual(self.Zone.wahy_pick_zone(self.us, self.state("NY"), None), ("America/New_York", "state"))
        egypt = self.env.ref("base.eg")
        self.assertEqual(self.Zone.wahy_pick_zone(egypt, None, None), ("Africa/Cairo", "country"))
        # A country with several zones and no state: the device's zone if it fits, else the parent chooses.
        canada = self.env.ref("base.ca")
        self.assertEqual(self.Zone.wahy_pick_zone(canada, None, "America/Toronto"), ("America/Toronto", "device"))
        self.assertEqual(self.Zone.wahy_pick_zone(canada, None, "Africa/Cairo"), (False, False))

    def test_fallbacks(self):
        # A state with no link uses its country's zones; a country with none offers every zone.
        new = self.env["res.country.state"].create({"name": "Test State", "code": "TSX", "country_id": self.us.id})
        self.assertEqual(self.Zone.wahy_zones_for(self.us, new)["scope"], "country")
        nowhere = self.env["res.country"].create({"name": "Testland", "code": "XZ"})
        self.assertEqual(self.Zone.wahy_zones_for(nowhere, None), {"scope": "all", "zones": []})

    def test_managed_from_odoo(self):
        new = self.env["res.country.state"].create({"name": "Test State", "code": "TSY", "country_id": self.us.id})
        row = self.Zone.create({"state_id": new.id, "tz": "America/Denver"})
        self.assertEqual(self.ids(self.Zone.wahy_zones_for(self.us, new)), ["America/Denver"])
        row.active = False
        self.assertEqual(self.Zone.wahy_zones_for(self.us, new)["scope"], "country")
        self.assertFalse(self.Zone.wahy_is_zone("Mars/Base"))
