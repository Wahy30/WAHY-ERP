"""Which time zones a state or province uses.

Odoo knows the countries, their states and every IANA time zone, but not which zones a state uses. This table
holds that link. Countries come from res.country, states from res.country.state, zones from res.partner's tz list
(IANA), so nothing here repeats them. A state can have several zones; the lowest sequence is its usual one.

Friendly English names ("Central Time (Chicago)") come from Babel's copy of the Unicode CLDR, which Odoo ships,
and whether a zone has daylight saving comes from the IANA rules in pytz, so no list of names is kept in code.
"""
from datetime import datetime

import pytz
from babel.dates import get_timezone_location, get_timezone_name

from odoo import api, fields, models, tools
from odoo.addons.base.models.res_partner import _tz_get


def zone_has_dst(tz, year=None):
    """True when the zone's clock changes during the year (IANA rules)."""
    zone = pytz.timezone(tz)
    year = year or datetime.utcnow().year
    jan = zone.utcoffset(datetime(year, 1, 15, 12))
    jul = zone.utcoffset(datetime(year, 7, 15, 12))
    return jan != jul


def zone_label(tz):
    """English name a parent recognises: 'Central Time (Chicago)', 'Mountain Time (Phoenix, no daylight saving)'."""
    try:
        generic = get_timezone_name(tz, width="long", locale="en_US")
        city = get_timezone_location(tz, locale="en_US", return_city=True)
    except (LookupError, ValueError):
        generic, city = tz, ""
    extra = [city] if city and city not in generic else []
    if not zone_has_dst(tz) and tz not in ("UTC", "Etc/UTC") and _usually_has_dst(tz):
        extra.append("no daylight saving")
    return f"{generic} ({', '.join(extra)})" if extra else generic


def _usually_has_dst(tz):
    # Say "no daylight saving" only where it matters: the zone shares its name with zones that do change.
    generic = get_timezone_name(tz, width="long", locale="en_US")
    return any(zone_has_dst(other) for other in ("America/Denver", "America/Chicago", "America/New_York",
                                                  "America/Los_Angeles")
               if get_timezone_name(other, width="long", locale="en_US") == generic)


class StateTimezone(models.Model):
    _name = "wahy.state.timezone"
    _description = "Time zone used in a state or province"
    _order = "country_id, state_id, sequence, id"
    _rec_name = "tz"

    state_id = fields.Many2one("res.country.state", string="State / Province", required=True, ondelete="cascade",
                               index=True)
    country_id = fields.Many2one(related="state_id.country_id", store=True, string="Country")
    tz = fields.Selection(_tz_get, string="Time zone (IANA)", required=True)
    sequence = fields.Integer(default=10, help="The lowest one is the state's usual time zone.")
    label = fields.Char(string="Name shown", help="Leave empty to use the standard English name, "
                                                 "like 'Central Time (Chicago)'.")
    area = fields.Char(string="Where in the state", help="For states with more than one zone, e.g. 'El Paso'.")
    active = fields.Boolean(default=True)
    display_label = fields.Char(compute="_compute_display_label", string="Name")
    has_dst = fields.Boolean(compute="_compute_display_label", string="Daylight saving")

    _state_tz_unique = models.Constraint("UNIQUE(state_id, tz)", "This time zone is already linked to this state.")

    @api.depends("tz", "label")
    def _compute_display_label(self):
        for row in self:
            row.display_label = row.label or (zone_label(row.tz) if row.tz else False)
            row.has_dst = zone_has_dst(row.tz) if row.tz else False

    # Shared lookups, for the sign-up form and any other Wahy module -------------------------------------
    @api.model
    @tools.ormcache()
    def _wahy_all_zone_ids(self):
        return tuple(tz for tz, _name in _tz_get(self.env["res.partner"]))

    @api.model
    def wahy_is_zone(self, tz):
        return bool(tz) and tz in self._wahy_all_zone_ids()

    @api.model
    def wahy_zone_options(self, zones):
        return [{"id": tz, "name": zone_label(tz)} for tz in zones if self.wahy_is_zone(tz)]

    @api.model
    def wahy_all_zones(self):
        """Every zone Odoo accepts, with its English name, for search."""
        return self.wahy_zone_options(self._wahy_all_zone_ids())

    @api.model
    def wahy_zones_for(self, country=None, state=None):
        """The zones that fit a country or state, most likely first.

        scope is 'state' when the state is linked, 'country' when only the country is known (IANA's list for it),
        and 'all' when neither gives anything; the form then shows every zone.
        """
        country = country or (state.country_id if state else self.env["res.country"])
        if state:
            rows = self.sudo().search([("state_id", "=", state.id), ("active", "=", True)])
            if rows:
                return {"scope": "state", "zones": [
                    {"id": row.tz, "name": row.display_label, "area": row.area or ""} for row in rows]}
        if country and country.code:
            zones = [tz for tz in pytz.country_timezones.get(country.code.upper(), []) if self.wahy_is_zone(tz)]
            if zones:
                return {"scope": "country", "zones": [dict(z, area="") for z in self.wahy_zone_options(zones)]}
        return {"scope": "all", "zones": []}

    @api.model
    def wahy_pick_zone(self, country=None, state=None, device=None):
        """(zone, why) to suggest: the device's zone when it fits, else the state's usual zone, else the
        country's only zone. why is 'device', 'state' (the state has one zone), 'state_many' (the state has
        several and the device fits none, so the form asks the parent to check), 'country', or False when the
        parent must choose."""
        found = self.wahy_zones_for(country, state)
        ids = [z["id"] for z in found["zones"]]
        if device and device in ids:
            return device, "device"
        if found["scope"] == "state" and ids:
            return ids[0], "state" if len(ids) == 1 else "state_many"
        if len(ids) == 1:
            return ids[0], "country"
        if found["scope"] == "all" and self.wahy_is_zone(device):
            return device, "device"
        return False, False


class CountryState(models.Model):
    _inherit = "res.country.state"

    wahy_timezone_ids = fields.One2many("wahy.state.timezone", "state_id", string="Time zones")


class Country(models.Model):
    _inherit = "res.country"

    wahy_state_label = fields.Char(string="Name of its states", translate=True,
                                   help="What forms call this country's states, like State, Province or "
                                        "Governorate. Empty means 'State / Province'.")
