"""Keep Wahy people linked to Odoo's own contacts and employees.

Every teacher has one employee and one contact (the employee's work contact),
every family has one customer contact, every student has a contact under its
family, and every internal user with a Wahy role has an employee. Existing
records are matched by their links, then by a unique email or phone, before
anything new is created, so running the link step twice creates no duplicates.
"""
import re

from odoo import api, fields, models

STAFF_GROUP = "wahy_core.group_wahy_staff"


ROLE_GROUPS = ["owner", "management", "accountant", "coordination", "sales", "marketing", "teacher"]


def _role_title(env, user=None, role=None):
    """The academy role's own (translated) name, used as the employee's job title."""
    for name in ([role] if role else ROLE_GROUPS):
        group = env.ref("wahy_core.group_wahy_" + name, raise_if_not_found=False)
        if group and (role or user.has_group(group.get_external_id()[group.id])):
            return group.with_context(lang=(user.lang if user else None) or env.lang).name
    return False


def _tag(partners, xmlid):
    tag = partners.env.ref("wahy_management." + xmlid, raise_if_not_found=False)
    if tag:
        partners.sudo().filtered(lambda p: tag not in p.category_id).write({"category_id": [(4, tag.id)]})


def _digits(value):
    digits = re.sub(r"\D", "", value or "")
    return digits[-9:] if len(digits) >= 7 else ""


def _unique(records):
    return records if len(records) == 1 else records.browse()


def _match_employee(env, user=None, email=None, phone=None, taken=()):
    employees = env["hr.employee"].sudo().with_context(active_test=False)
    if user:
        found = user.sudo().with_context(active_test=False).employee_ids
        found = found.filtered(lambda e: e.company_id == env.company)[:1] or found[:1]
        if found and found.id not in taken:
            return found
    if email and email.strip():
        found = _unique(employees.search([("work_email", "=ilike", email.strip())], limit=2))
        if found and found.id not in taken:
            return found
    key = _digits(phone)
    if key:
        candidates = employees.search(["|", ("mobile_phone", "like", key), ("work_phone", "like", key)], limit=10)
        found = _unique(candidates.filtered(
            lambda e: key in (_digits(e.mobile_phone), _digits(e.work_phone))))
        if found and found.id not in taken:
            return found
    return employees.browse()


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True, copy=False, index="btree_not_null",
                                 ondelete="set null")

    @api.model_create_multi
    def create(self, vals_list):
        teachers = super().create(vals_list)
        if not self.env.context.get("wahy_skip_people_links"):
            teachers._wahy_link_people()
        return teachers

    def write(self, vals):
        result = super().write(vals)
        if self.env.context.get("wahy_skip_people_links"):
            return result
        if "employee_id" in vals or "user_id" in vals:
            self._wahy_link_people()
        synced = {key: vals[key] for key in ("name", "email", "phone") if key in vals}
        if synced:
            self._wahy_sync_people(synced)
        return result

    def _wahy_link_people(self, create_missing=True):
        """Link each teacher to an employee and its contact, creating them if needed."""
        Teacher = self.sudo().with_context(active_test=False, wahy_skip_people_links=True)
        for teacher in Teacher.browse(self.ids):
            employee = teacher.employee_id
            if not employee:
                taken = set(Teacher.search([("employee_id", "!=", False)]).employee_id.ids)
                employee = _match_employee(self.env, teacher.user_id, teacher.email, teacher.phone, taken)
                if not employee and create_missing:
                    user = teacher.user_id if teacher.user_id and not teacher.user_id.employee_ids else False
                    employee = self.env["hr.employee"].sudo().create({
                        "name": teacher.name,
                        "work_email": teacher.email or False,
                        "mobile_phone": teacher.phone or False,
                        "user_id": user.id if user else False,
                        "company_id": self.env.company.id,
                        "job_title": _role_title(self.env, role="teacher"),
                        **({"image_1920": teacher.image_1920} if teacher.image_1920 else {}),
                    })
                if employee:
                    teacher.employee_id = employee
            if employee and not employee.job_title:
                employee.job_title = _role_title(self.env, role="teacher")
            if employee and teacher.user_id and not employee.user_id and not teacher.user_id.employee_ids:
                employee.user_id = teacher.user_id
            contact = employee.work_contact_id or teacher.user_id.partner_id
            if contact and teacher.partner_id != contact:
                teacher.partner_id = contact
            if contact:
                _tag(contact, "partner_tag_teacher")

    def _wahy_sync_people(self, vals):
        for teacher in self.sudo():
            employee = teacher.employee_id
            if not employee:
                continue
            employee_vals = {}
            if "name" in vals and vals["name"]:
                employee_vals["name"] = vals["name"]
            if "email" in vals:
                employee_vals["work_email"] = vals["email"] or False
            if "phone" in vals:
                employee_vals["mobile_phone"] = vals["phone"] or False
            if employee_vals:
                employee.write(employee_vals)
            contact = teacher.partner_id
            if contact and not contact.user_ids and "name" in vals and vals["name"]:
                contact.name = vals["name"]

    def action_create_employee(self):
        self.ensure_one()
        if not self.employee_id:
            self._wahy_link_people()
        return self.action_open_employee()

    def action_open_contact(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "res.partner", "res_id": self.partner_id.id,
                "views": [(False, "form")], "name": self.partner_id.name}


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    @api.model_create_multi
    def create(self, vals_list):
        families = super().create(vals_list)
        families._wahy_mark_customers()
        return families

    def _wahy_mark_customers(self):
        partners = self.sudo().partner_id
        if "customer_rank" in partners._fields:
            partners.filtered(lambda p: not p.customer_rank)._increase_rank("customer_rank")
        _tag(partners, "partner_tag_family")


class WahyChild(models.Model):
    _inherit = "wahy.child"

    contact_id = fields.Many2one("res.partner", string="Student Contact Card", readonly=True, copy=False,
                                 index="btree_not_null", ondelete="set null")

    @api.model_create_multi
    def create(self, vals_list):
        students = super().create(vals_list)
        if not self.env.context.get("wahy_skip_people_links"):
            students._wahy_link_people()
        return students

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get("wahy_skip_people_links") and "family_id" in vals:
            self._wahy_link_people()
        if not self.env.context.get("wahy_skip_people_links") and "name" in vals:
            for student in self.sudo():
                if student.contact_id and student.contact_id != student.family_id.partner_id:
                    student.contact_id.name = student.name
        return result

    def _wahy_link_people(self):
        """Give each student a contact under its family's contact."""
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        for student in self.sudo().with_context(active_test=False, wahy_skip_people_links=True).browse(self.ids):
            family_contact = student.family_id.partner_id
            if student.is_self_paying:
                if student.contact_id != family_contact:
                    student.contact_id = family_contact
                _tag(family_contact, "partner_tag_student")
                continue
            if student.contact_id and student.contact_id.parent_id == family_contact:
                _tag(student.contact_id, "partner_tag_student")
                continue
            if student.contact_id and student.contact_id != family_contact and not student.contact_id.user_ids:
                # The student's family was changed before any lesson: move its card with it.
                student.contact_id.parent_id = family_contact
                _tag(student.contact_id, "partner_tag_student")
                continue
            existing = _unique(Partner.search([
                ("parent_id", "=", family_contact.id), ("name", "=ilike", student.name.strip()),
            ], limit=2))
            student.contact_id = existing or Partner.create({
                "name": student.name, "parent_id": family_contact.id, "type": "other",
            })
            _tag(student.contact_id, "partner_tag_student")


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if not self.env.context.get("wahy_skip_people_links"):
            users._wahy_ensure_staff_employee()
        return users

    def write(self, vals):
        roles_change = not self.env.context.get("wahy_skip_people_links") and any(
            key == "group_ids" or key.startswith(("sel_groups", "in_group", "privilege")) for key in vals)
        was_staff = self.filtered(lambda user: user.has_group(STAFF_GROUP)) if roles_change else self.browse()
        result = super().write(vals)
        if roles_change:
            self._wahy_ensure_staff_employee()
            # Removing the academy role archives the employee; nothing is deleted.
            left = was_staff.filtered(lambda user: not user.has_group(STAFF_GROUP))
            left.sudo().employee_ids.filtered("active").write({"active": False})
        return result

    def _wahy_ensure_staff_employee(self):
        """Every internal user with a Wahy role gets one employee (and so one contact)."""
        for user in self.sudo():
            if user.share or not user.active or user._is_superuser() or not user.has_group(STAFF_GROUP):
                continue
            _tag(user.partner_id, "partner_tag_staff")
            existing = user.with_context(active_test=False).employee_ids
            if existing:
                existing.filtered(lambda e: not e.active)[:1].write({"active": True})
                existing.filtered(lambda e: not e.job_title).write({"job_title": _role_title(self.env, user)})
                continue
            taken = set(self.env["hr.employee"].sudo().with_context(active_test=False).search(
                [("user_id", "!=", False)]).ids)
            email = user.email or (user.login if "@" in (user.login or "") else False)
            employee = _match_employee(self.env, None, email, user.partner_id.phone, taken)
            if employee:
                employee.user_id = user
            else:
                title = _role_title(self.env, user)
                self.env["hr.employee"].sudo().create({
                    "name": user.name, "user_id": user.id,
                    "company_id": user.company_id.id or self.env.company.id,
                    "job_title": title,
                })


def link_existing_people(env):
    """One-time, repeatable link of people created before this module."""
    env["res.users"].with_context(active_test=False).search([("share", "=", False)])._wahy_ensure_staff_employee()
    env["wahy.teacher"].with_context(active_test=False).search([])._wahy_link_people()
    families = env["wahy.family"].with_context(active_test=False).search([])
    families._wahy_mark_customers()
    env["wahy.child"].with_context(active_test=False).search([])._wahy_link_people()
