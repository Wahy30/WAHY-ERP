import csv
import io
import re
from datetime import date, datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.common import PLATFORMS
from ..services.base import NormalizedRow

# Column names found in Meta Ads Manager, Google Ads, TikTok and Snapchat exports
# (English and Arabic interfaces), normalized to lower case without symbols.
ALIASES = {
    "date": ["day", "date", "reporting starts", "date start", "by day", "stat time day", "start time", "اليوم",
             "التاريخ", "بدء إعداد التقارير", "تاريخ البدء"],
    "campaign_id": ["campaign id", "معرف الحملة"],
    "campaign_name": ["campaign name", "campaign", "اسم الحملة", "الحملة"],
    "adset_id": ["ad set id", "ad group id", "adgroup id", "ad squad id", "معرف مجموعة الإعلانات"],
    "adset_name": ["ad set name", "ad group", "ad group name", "adgroup name", "ad squad name",
                   "اسم مجموعة الإعلانات", "مجموعة الإعلانات"],
    "ad_id": ["ad id", "معرف الإعلان"],
    "ad_name": ["ad name", "ad", "اسم الإعلان", "الإعلان"],
    "creative_name": ["creative", "creative name", "المحتوى الإعلاني"],
    "country_code": ["country", "country code", "country/territory", "الدولة", "البلد"],
    "currency": ["currency", "account currency", "العملة"],
    "spend": ["amount spent", "spend", "cost", "total cost", "المبلغ الذي تم إنفاقه", "المبلغ المنفق", "التكلفة"],
    "impressions": ["impressions", "impr", "مرات الظهور"],
    "reach": ["reach", "الوصول"],
    "clicks": ["clicks", "link clicks", "clicks all", "swipe ups", "swipes", "النقرات", "نقرات الرابط"],
    "messages": ["messaging conversations started", "messaging conversations started 7d", "conversations started",
                 "محادثات الرسائل التي بدأت", "الرسائل"],
    "leads": ["leads", "results leads", "on facebook leads", "العملاء المحتملون"],
    "conversions": ["conversions", "results", "all conv", "conversion", "النتائج", "التحويلات"],
}


def normalize_header(text):
    text = str(text or "").strip().lower()
    text = re.sub(r"\(([a-z]{3})\)", "", text)
    text = re.sub(r"[_\-./:]+", " ", text)
    text = re.sub(r"[^\w\s؀-ۿ]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def currency_in_header(text):
    match = re.search(r"\(([A-Z]{3})\)", str(text or ""))
    return match.group(1) if match else None


def parse_number(value):
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("٬", "").replace("٫", ".")
    text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    text = re.sub(r"[^\d.,\-]", "", text)
    if text.count(",") and text.count("."):
        text = text.replace(",", "")
    elif text.count(",") == 1 and len(text.split(",")[1]) != 3:
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return float(text) if text not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0


def parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def read_table(content, file_name):
    """Return (headers, rows) from CSV or XLSX bytes."""
    if (file_name or "").lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = workbook.worksheets[0]
        rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    else:
        text = None
        for encoding in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
    # Google Ads exports start with a title line and a date line before the header.
    for index, row in enumerate(rows[:10]):
        normalized = {normalize_header(cell) for cell in row}
        if any(alias in normalized for alias in ALIASES["spend"]) and any(
                alias in normalized for alias in ALIASES["date"]):
            return row, rows[index + 1:]
    raise UserError(_("No header row with a day column and a spend column was found in the file."))


def rows_from_table(headers, data, default_currency=None):
    mapping, file_currency = {}, None
    for position, header in enumerate(headers):
        key = normalize_header(header)
        for field, aliases in ALIASES.items():
            if key in aliases and field not in mapping:
                mapping[field] = position
                if field == "spend":
                    file_currency = currency_in_header(header)
    missing = [field for field in ("date", "spend") if field not in mapping]
    if missing:
        raise UserError(_("The file is missing these columns: %s", ", ".join(missing)))
    result, skipped = [], 0
    for raw in data:
        if not raw or all(cell in (None, "") for cell in raw):
            continue
        get = lambda field: raw[mapping[field]] if field in mapping and mapping[field] < len(raw) else None
        day = parse_date(get("date"))
        if not day:
            skipped += 1  # totals rows and notes
            continue
        campaign_name = get("campaign_name")
        campaign_id = get("campaign_id") or (campaign_name and "name:" + str(campaign_name).strip()[:200])
        adset_name, ad_name = get("adset_name"), get("ad_name")
        result.append(NormalizedRow(
            date=day.isoformat(), campaign_id=campaign_id, campaign_name=campaign_name,
            adset_id=get("adset_id") or (adset_name and campaign_id and "name:%s/%s" % (campaign_id, adset_name)),
            adset_name=adset_name,
            ad_id=get("ad_id") or (ad_name and campaign_id and "name:%s/%s/%s" % (campaign_id, adset_name or "", ad_name)),
            ad_name=ad_name, creative_name=get("creative_name"),
            country_code=country_code(get("country_code")),
            currency=(get("currency") or file_currency or default_currency or None),
            **{field: parse_number(get(field)) for field in
               ("spend", "impressions", "reach", "clicks", "messages", "leads", "conversions")},
        ))
    return result, skipped


COUNTRY_NAMES = {}


def country_code(value):
    text = str(value or "").strip()
    if len(text) == 2 and text.isalpha():
        return text.upper()
    return COUNTRY_NAMES.get(text.lower())


class WahyImportWizard(models.TransientModel):
    _name = "wahy.mi.import.wizard"
    _description = "Import Ad Spend File"

    account_id = fields.Many2one("wahy.mi.ad.account", required=True)
    platform = fields.Selection(related="account_id.platform")
    file = fields.Binary(required=True)
    file_name = fields.Char()
    note = fields.Html(compute="_compute_note")

    @api.depends("platform")
    def _compute_note(self):
        for wizard in self:
            wizard.note = _(
                "<p>Export a <b>daily</b> report (one row per day) from the platform as CSV or Excel. "
                "Columns used: Day, Campaign, Ad set / Ad group, Ad, Country, Amount spent / Cost, Impressions, "
                "Reach, Clicks, Messages, Leads, Results. Importing the same file twice updates the rows "
                "instead of adding them again.</p>")

    def action_import(self):
        self.ensure_one()
        self.account_id.check_access("write")
        content = self.file.content if self.file else b""
        global COUNTRY_NAMES
        if not COUNTRY_NAMES:
            for lang, _name in self.env["res.lang"].get_installed():
                for country in self.env["res.country"].with_context(lang=lang).search([]):
                    COUNTRY_NAMES[country.name.lower()] = country.code
        headers, data = read_table(content, self.file_name)
        rows, skipped = rows_from_table(headers, data, self.account_id.currency_id.name)
        if not rows:
            raise UserError(_("No daily rows were found in the file."))
        dates = sorted(row["date"] for row in rows)
        batch = self.env["wahy.mi.import.batch"].create({
            "name": _("File %s", self.file_name or ""), "account_id": self.account_id.id, "source": "file",
            "file_name": self.file_name, "date_from": dates[0], "date_to": dates[-1],
        })
        stats = self.env["wahy.mi.spend"]._upsert_rows(self.account_id, rows, batch, source="file")
        batch.write({"state": "done", "log": _("%s lines without a valid day were ignored (totals or notes).", skipped),
                     **stats})
        return {"type": "ir.actions.act_window", "res_model": "wahy.mi.import.batch", "res_id": batch.id,
                "view_mode": "form", "target": "current"}


LEAD_ALIASES = {
    "name": ["full name", "full_name", "name", "الاسم", "الاسم الكامل"],
    "phone": ["phone number", "phone_number", "phone", "رقم الهاتف", "الهاتف"],
    "email": ["email", "البريد الإلكتروني"],
    "created": ["created time", "created_time", "date", "تاريخ الإنشاء"],
    "campaign_id": ["campaign id", "campaign_id"],
    "campaign_name": ["campaign name", "campaign_name"],
    "adset_id": ["ad set id", "adset_id", "ad group id"],
    "ad_id": ["ad id", "ad_id"],
    "platform": ["platform", "المنصة"],
}


class WahyLeadImportWizard(models.TransientModel):
    """Leads downloaded from a platform's lead forms (Meta Instant Forms, TikTok, Google lead
    form extensions). Each lead is matched to a customer by phone, or added as a new customer,
    and gets a touchpoint with the campaign and ad it came from."""
    _name = "wahy.mi.lead.import.wizard"
    _description = "Import Platform Leads"

    platform = fields.Selection(PLATFORMS, required=True, default="meta")
    file = fields.Binary(required=True)
    file_name = fields.Char()
    owner_id = fields.Many2one("res.users", string="Sales Owner for New Customers", domain=[("share", "=", False)])

    def action_import(self):
        self.ensure_one()
        self.env["wahy.mi.touchpoint"].check_access("create")
        from odoo.addons.wahy_respondio.models.conversation import normalized_phone
        content = self.file.content if self.file else b""
        if (self.file_name or "").lower().endswith((".xlsx", ".xlsm")):
            import openpyxl
            sheet = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
        else:
            text = next((content.decode(e) for e in ("utf-8-sig", "utf-16", "cp1256") if self._decodes(content, e)),
                        content.decode("latin-1"))
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            rows = list(csv.reader(io.StringIO(text), dialect))
        if not rows:
            raise UserError(_("The file is empty."))
        header = [normalize_header(h) for h in rows[0]]
        position = {field: next((i for i, h in enumerate(header) if h in aliases), None)
                    for field, aliases in LEAD_ALIASES.items()}
        if position["phone"] is None or position["name"] is None:
            raise UserError(_("The leads file needs a name column and a phone column."))
        Family, Touch = self.env["wahy.family"].sudo(), self.env["wahy.mi.touchpoint"].sudo()
        created = matched = skipped = 0
        for raw in rows[1:]:
            get = lambda f: raw[position[f]] if position[f] is not None and position[f] < len(raw) else None
            phone = normalized_phone(str(get("phone") or "").replace("p:", "").strip())
            name = str(get("name") or "").strip()[:120]
            if not phone or not name:
                skipped += 1
                continue
            families = Family.search([("respondio_phone", "=", phone)], limit=2)
            if len(families) > 1:
                skipped += 1
                continue
            if not families:
                families = Family.create({"name": name, "phone": phone, "email": get("email") or False,
                                          "owner_id": self.owner_id.id or False})
                created += 1
            else:
                matched += 1
            when = parse_date(get("created"))
            values = {"utm_source": {"meta": "facebook"}.get(self.platform, self.platform),
                      "campaign_id": get("campaign_id"), "adset_id": get("adset_id"), "ad_id": get("ad_id"),
                      "utm_campaign": get("campaign_name")}
            touch = Touch._from_params(families, values, "lead_form",
                                       occurred_at=fields.Datetime.to_datetime(when) if when else None)
            if not touch:
                Touch.create({"family_id": families.id, "source_type": "lead_form", "platform": self.platform,
                              "note": _("Platform lead form")})
        self.env["wahy.mi.import.batch"].create({
            "name": _("Leads file %s", self.file_name or ""), "source": "leads", "file_name": self.file_name,
            "state": "done", "rows_created": created, "rows_updated": matched, "rows_skipped": skipped,
            "log": _("%(created)s new customers, %(matched)s matched by phone, %(skipped)s skipped "
                     "(no name or phone, or the phone belongs to several customers).",
                     created=created, matched=matched, skipped=skipped),
        })
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "sticky": True,
            "message": _("%(created)s new customers, %(matched)s matched by phone, %(skipped)s skipped.",
                         created=created, matched=matched, skipped=skipped)}}

    @staticmethod
    def _decodes(content, encoding):
        try:
            content.decode(encoding)
            return True
        except UnicodeDecodeError:
            return False
