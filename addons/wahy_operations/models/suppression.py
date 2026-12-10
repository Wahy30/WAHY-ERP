import base64
import hashlib
import hmac
import os
import re
import unicodedata

from odoo import api, fields, models


REMOVED_MARKS = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"))


def folded(value):
    """Match the legacy case and digit folding before checking both hash variants."""
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in unicodedata.normalize("NFKC", value).translate(REMOVED_MARKS)
    ).strip()


def identities(kind, value):
    value = folded(value)
    if kind == "email":
        value = value.lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            return set(), ""
        local, domain = value.rsplit("@", 1)
        canonical = local.split("+", 1)[0]
        domain = domain.rstrip(".")
        if domain in ("gmail.com", "googlemail.com"):
            canonical = canonical.replace(".", "")
            domain = "gmail.com"
        canonical = canonical + "@" + domain if canonical else ""
        return {value, canonical} - {""}, canonical
    digits = re.sub(r"[^0-9]", "", value)
    canonical = digits[2:] if digits.startswith("00") else digits
    if re.fullmatch(r"01[0125][0-9]{8}", canonical):
        canonical = "20" + canonical[1:]
    elif len(canonical) == 10 and canonical[:1] in "23456789":
        canonical = "1" + canonical
    for code in ("20", "44", "966", "971"):
        if canonical.startswith(code + "0"):
            canonical = code + canonical[len(code) + 1:]
            break
    return {item for item in (digits, canonical) if re.fullmatch("[1-9][0-9]{6,14}", item)}, canonical


class WahyContactSuppression(models.Model):
    _name = "wahy.contact.suppression"
    _description = "Wahy Legacy Contact Suppression"
    _rec_name = "kind"

    kind = fields.Selection([("email", "Email"), ("phone", "Phone")], required=True)
    identity_hash = fields.Char(required=True, groups="base.group_system")

    _identity_unique = models.Constraint("UNIQUE(kind, identity_hash)", "This contact suppression already exists.")

    @api.model
    def _pepper(self):
        encoded = os.environ.get("WAHY_LEGACY_SUPPRESSION_PEPPER", "")
        try:
            key = base64.b64decode(encoded, validate=True)
        except ValueError:
            return False
        return key if len(key) >= 32 else False

    @api.model
    def _is_blocked(self, kind, value):
        configs = self.env["ir.config_parameter"].sudo()
        fingerprint = configs.get_str("wahy_operations.legacy_suppression_pepper_sha256")
        key = self._pepper()
        if fingerprint and (not key or not hmac.compare_digest(hashlib.sha256(key).hexdigest(), fingerprint)):
            return True
        if not value:
            return False
        plain, canonical = identities(kind, value)
        hashes = {hashlib.sha256(candidate.encode()).hexdigest() for candidate in plain}
        if key and canonical:
            hashes.add(hmac.digest(key, f"v1|{kind}|{canonical}".encode(), "sha256").hex())
        return self.sudo().search_count([("kind", "=", kind), ("identity_hash", "in", list(hashes))], limit=1) > 0
