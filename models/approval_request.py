from markupsafe import Markup, escape

from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from .equipment_fill import FILL_TYPES_BY_SCOPE


class ApprovalRequest(models.Model):
    _name = 'approval.request'
    _inherit = ['approval.request', 'equipment.department.target']

    is_equipment_request = fields.Boolean(
        related='category_id.is_equipment_request', store=True, index=True,
    )
    has_equipment_scope = fields.Selection(related='category_id.has_equipment_scope')
    has_equipment_department = fields.Selection(related='category_id.has_equipment_department')
    has_equipment_project = fields.Selection(related='category_id.has_equipment_project')
    has_equipment_category = fields.Selection(related='category_id.has_equipment_category')
    has_equipment_quantity = fields.Selection(
        related='category_id.has_equipment_quantity', string="Quantity Field",
    )
    has_equipment_justification = fields.Selection(related='category_id.has_equipment_justification')

    equipment_plan_id = fields.Many2one(
        'equipment.plan', string="Equipment Plan", tracking=True, check_company=True,
        domain="[('company_id', '=', company_id), ('state', '=', 'approved')]",
    )
    equipment_plan_scope = fields.Selection(
        [('department', 'Department'), ('project', 'Project')],
        tracking=True,
    )
    equipment_department_id = fields.Many2one(
        'hr.department', tracking=True, check_company=True,
        domain="[('company_id', '=', company_id)]",
    )
    equipment_department_ids = fields.Many2many(
        'hr.department',
        'approval_request_equipment_department_rel',
        'request_id',
        'department_id',
        string="Departments",
        check_company=True,
        domain="[('company_id', '=', company_id)]",
    )
    equipment_category_id = fields.Many2one(
        'maintenance.equipment.category', tracking=True, check_company=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    equipment_date_start = fields.Date(string="Date Start", tracking=True)
    equipment_date_end = fields.Date(string="Date End", tracking=True)
    requested_equipment_qty = fields.Integer(string="Requested Quantity", default=1, tracking=True)
    allowed_equipment_category_ids = fields.Many2many(
        'maintenance.equipment.category',
        compute='_compute_allowed_equipment_categories',
        compute_sudo=True,
    )
    equipment_justification_reason = fields.Selection(
        [
            ('replacement', 'Replacement'),
            ('expansion', 'New / Expansion'),
            ('project_ramp', 'Project Ramp-up'),
        ],
        tracking=True,
    )
    equipment_executed = fields.Boolean(copy=False, readonly=True)
    equipment_unfilled_qty = fields.Integer(
        copy=False, readonly=True,
        help="Approved units that have not yet been filled or opened for purchase.",
    )
    equipment_open_qty = fields.Integer(
        copy=False, readonly=True,
        help="Units opened for purchase and not yet fulfilled by created equipment.",
    )
    equipment_unit_ids = fields.One2many('equipment.request.unit', 'request_id', copy=False)

    active_equipment_plan_id = fields.Many2one(
        'equipment.plan', compute='_compute_equipment_quota', compute_sudo=True,
    )
    active_equipment_plan_name = fields.Char(compute='_compute_equipment_quota', compute_sudo=True)
    planned_equipment_qty = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    actual_equipment_qty = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    pending_equipment_qty = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    approved_open_equipment_qty = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    pipeline_equipment_qty = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    remaining_equipment_quota = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    equipment_forecast_balance = fields.Integer(compute='_compute_equipment_quota', compute_sudo=True)
    equipment_quota_status = fields.Selection(
        [
            ('within_plan', 'Within Plan'),
            ('exceeds_plan', 'Over-Quota / Exceeds Plan'),
            ('no_plan', 'No Active Plan Found'),
        ],
        compute='_compute_equipment_quota',
        compute_sudo=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        requests._materialize_equipment_project_departments()
        return requests

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_equipment_department_materialize'):
            self._materialize_equipment_project_departments()
        return res

    @api.depends('equipment_plan_id', 'equipment_plan_id.line_ids')
    def _compute_allowed_equipment_categories(self):
        for request in self:
            request.allowed_equipment_category_ids = request.equipment_plan_id.line_ids.category_id

    @api.onchange('equipment_plan_id')
    def _onchange_equipment_plan_id(self):
        plan = self.equipment_plan_id
        if not plan:
            return
        self.equipment_plan_scope = plan.plan_scope
        self.equipment_department_mode = 'existing'
        self.equipment_new_department_name = False
        if plan.plan_scope == 'department':
            self.equipment_department_id = plan.department_id
            self.equipment_department_ids = [Command.clear()]
        else:
            self.equipment_department_id = False
            self.equipment_department_ids = [Command.set(plan.department_ids.ids)]
        if self.equipment_category_id and self.equipment_category_id not in plan.line_ids.category_id:
            self.equipment_category_id = False
        self._sync_equipment_dates_from_plan_line()

    @api.onchange('equipment_plan_scope')
    def _onchange_equipment_plan_scope(self):
        if self.equipment_plan_id:
            return
        if self.equipment_plan_scope == 'department':
            self.equipment_department_ids = [Command.clear()]
            self.equipment_department_mode = 'existing'
            self.equipment_new_department_name = False
        elif self.equipment_plan_scope == 'project':
            self.equipment_department_id = False

    @api.onchange('equipment_category_id')
    def _onchange_equipment_category_id(self):
        self._sync_equipment_dates_from_plan_line()

    def _sync_equipment_dates_from_plan_line(self):
        line = self._matching_equipment_plan_line(self.equipment_plan_id)
        if line:
            self.equipment_date_start = line.date_start
            self.equipment_date_end = line.date_end
        elif self.equipment_plan_id:
            self.equipment_date_start = self.equipment_plan_id.date_start
            self.equipment_date_end = self.equipment_plan_id.date_end

    def _equipment_inputs_ready(self):
        self.ensure_one()
        if (
            not self.is_equipment_request
            or not self.equipment_plan_id
            or not self.equipment_category_id
            or not self.equipment_plan_scope
            or not self.equipment_date_start
            or not self.equipment_date_end
        ):
            return False
        if self.equipment_plan_scope == 'department':
            return bool(self.equipment_department_id)
        return bool(self.equipment_department_ids)

    def _equipment_zero_vals(self, is_equipment):
        return {
            'active_equipment_plan_id': False,
            'active_equipment_plan_name': False,
            'planned_equipment_qty': 0,
            'actual_equipment_qty': 0,
            'pending_equipment_qty': 0,
            'approved_open_equipment_qty': 0,
            'pipeline_equipment_qty': 0,
            'remaining_equipment_quota': 0,
            'equipment_forecast_balance': 0,
            'equipment_quota_status': 'no_plan' if is_equipment else False,
        }

    @api.depends(
        'is_equipment_request', 'equipment_plan_id', 'equipment_plan_scope',
        'equipment_department_id', 'equipment_department_ids', 'equipment_category_id',
        'equipment_date_start', 'equipment_date_end', 'requested_equipment_qty',
        'company_id', 'request_status', 'equipment_open_qty', 'equipment_unfilled_qty',
    )
    def _compute_equipment_quota(self):
        for request in self:
            vals = request._equipment_zero_vals(request.is_equipment_request)
            if request._equipment_inputs_ready():
                plan = request.equipment_plan_id
                line = request._matching_equipment_plan_line(plan)
                actual = request._equipment_actual_qty()
                pending = request._equipment_pending_qty()
                approved_open = request._equipment_approved_open_qty()
                pipeline = pending + approved_open
                planned = line.planned_quantity if line else 0
                if request.request_status in ('new', 'pending'):
                    own_hold = request.requested_equipment_qty or 0
                elif request.request_status == 'approved':
                    own_hold = (request.equipment_open_qty or 0) + (request.equipment_unfilled_qty or 0)
                else:
                    own_hold = 0
                remaining = planned - actual - pipeline
                balance = remaining - own_hold
                vals.update({
                    'active_equipment_plan_id': plan.id if line else False,
                    'active_equipment_plan_name': plan.display_name if line else False,
                    'planned_equipment_qty': planned,
                    'actual_equipment_qty': actual,
                    'pending_equipment_qty': pending,
                    'approved_open_equipment_qty': approved_open,
                    'pipeline_equipment_qty': pipeline,
                    'remaining_equipment_quota': remaining,
                    'equipment_forecast_balance': balance,
                    'equipment_quota_status': (
                        'within_plan' if line and balance >= 0 else
                        'exceeds_plan' if line else
                        'no_plan'
                    ),
                })
            elif request.is_equipment_request:
                vals['equipment_forecast_balance'] = -(request.requested_equipment_qty or 0)
            request.update(vals)

    def _matching_equipment_plan_line(self, plan):
        self.ensure_one()
        if not plan:
            return self.env['equipment.plan.line']
        lines = plan.line_ids.filtered(lambda line: line.category_id == self.equipment_category_id)
        return lines[:1]

    def _equipment_actual_qty(self):
        """Active equipment in the request departments and category."""
        self.ensure_one()
        departments = (
            self.equipment_department_id
            if self.equipment_plan_scope == 'department'
            else self.equipment_department_ids
        )
        if not departments:
            return 0
        return self.env['maintenance.equipment'].sudo().search_count([
            ('active', '=', True),
            ('company_id', '=', self.company_id.id),
            ('category_id', '=', self.equipment_category_id.id),
            ('department_id', 'in', departments.ids),
        ])

    def _sibling_equipment_request_domain(self):
        self.ensure_one()
        domain = [
            ('is_equipment_request', '=', True),
            ('company_id', '=', self.company_id.id),
            ('equipment_plan_id', '=', self.equipment_plan_id.id),
            ('equipment_category_id', '=', self.equipment_category_id.id),
        ]
        if isinstance(self.id, int):
            domain.append(('id', '!=', self.id))
        return domain

    def _sum_sibling_equipment_requests(self, extra_domain, field_name):
        self.ensure_one()
        rows = self.env['approval.request']._read_group(
            self._sibling_equipment_request_domain() + extra_domain,
            [],
            ['%s:sum' % field_name],
        )
        return (rows[0][0] or 0) if rows else 0

    def _equipment_pending_qty(self):
        return self._sum_sibling_equipment_requests(
            [('request_status', '=', 'pending')],
            'requested_equipment_qty',
        )

    def _equipment_approved_open_qty(self):
        purchase = self._sum_sibling_equipment_requests(
            [('request_status', '=', 'approved'), ('equipment_open_qty', '>', 0)],
            'equipment_open_qty',
        )
        waiting = self._sum_sibling_equipment_requests(
            [('request_status', '=', 'approved'), ('equipment_unfilled_qty', '>', 0)],
            'equipment_unfilled_qty',
        )
        return purchase + waiting

    def _check_equipment_ready(self):
        self.ensure_one()
        labels = []
        if not self.equipment_plan_id:
            labels.append(_("Equipment Plan"))
        elif self.equipment_plan_id.state != 'approved':
            raise ValidationError(_("Select an approved equipment plan before submitting."))
        if not self.equipment_plan_scope:
            labels.append(_("Scope"))
        if self.equipment_plan_scope == 'department' and not self.equipment_department_id:
            labels.append(_("Department"))
        if self.equipment_plan_scope == 'project' and not self.equipment_department_ids:
            labels.append(_("Department"))
        if not self.equipment_category_id:
            labels.append(_("Equipment Category"))
        if not self.equipment_date_start:
            labels.append(_("Date Start"))
        if not self.equipment_date_end:
            labels.append(_("Date End"))
        if not self.equipment_justification_reason:
            labels.append(_("Justification"))
        if labels:
            raise ValidationError(_(
                "Complete the equipment requisition before submitting: %s.",
                ", ".join(labels),
            ))
        if (
            self.equipment_date_start
            and self.equipment_date_end
            and self.equipment_date_start > self.equipment_date_end
        ):
            raise ValidationError(_("The end date must be on or after the start date."))
        if self.requested_equipment_qty < 1:
            raise ValidationError(_("Requested quantity must be at least 1."))
        if not self._matching_equipment_plan_line(self.equipment_plan_id):
            raise ValidationError(_(
                "The selected equipment category is not on equipment plan %s.",
                self.equipment_plan_id.display_name,
            ))

    def action_confirm(self):
        equipment = self.filtered('is_equipment_request')
        for request in equipment:
            if request.equipment_plan_id:
                request._apply_equipment_plan_targets()
            request._check_equipment_ready()
        return super().action_confirm()

    def _apply_equipment_plan_targets(self):
        self.ensure_one()
        plan = self.equipment_plan_id
        vals = {
            'equipment_plan_scope': plan.plan_scope,
            'equipment_department_mode': 'existing',
            'equipment_new_department_name': False,
        }
        if plan.plan_scope == 'department':
            vals['equipment_department_id'] = plan.department_id.id
            vals['equipment_department_ids'] = [Command.clear()]
        else:
            vals['equipment_department_id'] = False
            vals['equipment_department_ids'] = [Command.set(plan.department_ids.ids)]
        self.with_context(skip_equipment_department_materialize=True).write(vals)

    def _sync_equipment_execution(self, previous_status):
        for request in self.filtered('is_equipment_request'):
            old = previous_status.get(request.id)
            if old != 'approved' and request.request_status == 'approved':
                request._reserve_equipment_units()
            elif old == 'approved' and request.request_status in ('cancel', 'refused'):
                request._release_unfilled_equipment_units()
                if request.equipment_executed:
                    request._warn_equipment_target_unchanged()

    def _reserve_equipment_units(self):
        self.ensure_one()
        unfilled = max(self.requested_equipment_qty - len(self.equipment_unit_ids), 0)
        self.equipment_unfilled_qty = unfilled
        if unfilled:
            self.message_post(body=_(
                "%(qty)s unit(s) are waiting. Use Fill units to record a project transfer, "
                "an internal transfer, or to open purchase.",
                qty=unfilled,
            ))

    def _release_unfilled_equipment_units(self):
        self.ensure_one()
        if not self.equipment_unfilled_qty:
            return
        quantity = self.equipment_unfilled_qty
        self.equipment_unfilled_qty = 0
        self.message_post(body=_(
            "%(qty)s unit(s) were still empty. They were released. "
            "Equipment moves already applied were left in place.",
            qty=quantity,
        ))

    def action_fill_equipment_units(self):
        self.ensure_one()
        if not self.env.user.has_group('maintenance.group_equipment_manager'):
            raise UserError(_("Only an equipment manager can fill equipment units."))
        if self.request_status != 'approved' or self.equipment_unfilled_qty < 1:
            raise UserError(_("There is no empty unit to fill."))
        departments = self.equipment_department_ids
        line_vals = {}
        if len(departments) == 1:
            line_vals['department_id'] = departments.id
        wizard = self.env['equipment.request.fill'].create({
            'request_id': self.id,
            'line_ids': [
                Command.create(line_vals) for _index in range(self.equipment_unfilled_qty)
            ],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Fill units'),
            'res_model': 'equipment.request.fill',
            'view_mode': 'form',
            'res_id': wizard.id,
            'target': 'new',
        }

    def apply_equipment_fill(self, choices):
        self.ensure_one()
        if self.request_status != 'approved':
            raise UserError(_("Fill units is available after the request is approved."))
        chosen = [
            (fill_type, equipment, department)
            for fill_type, equipment, department in choices
            if fill_type
        ]
        if not chosen:
            raise UserError(_("Choose how to fill at least one unit. An empty row stays open."))
        if len(chosen) > self.equipment_unfilled_qty:
            raise UserError(_(
                "Only %(qty)s unit(s) are still open.",
                qty=self.equipment_unfilled_qty,
            ))
        seen = self.env['maintenance.equipment']
        resolved = []
        for fill_type, equipment, department in chosen:
            target = self._equipment_target_department(fill_type, department)
            self._check_equipment_fill_choice(fill_type, equipment, target)
            if fill_type != 'open_purchase' and equipment in seen:
                raise UserError(_("%s is selected on more than one unit.", equipment.display_name))
            if fill_type != 'open_purchase':
                seen |= equipment
            resolved.append((fill_type, equipment, target))
        open_quantity = 0
        for fill_type, equipment, target in resolved:
            if fill_type == 'open_purchase':
                open_quantity += 1
                created = self._create_purchase_equipment(target)
                self.env['equipment.request.unit'].sudo().create({
                    'request_id': self.id,
                    'fill_type': 'open_purchase',
                    'equipment_id': created.id,
                    'department_id': target.id if target else False,
                })
                continue
            self._apply_equipment_fill(fill_type, equipment, target)
            self.env['equipment.request.unit'].sudo().create({
                'request_id': self.id,
                'fill_type': fill_type,
                'equipment_id': equipment.id,
                'department_id': target.id,
            })
        self.sudo().write({
            'equipment_unfilled_qty': self.equipment_unfilled_qty - len(chosen),
        })
        if open_quantity:
            self.sudo().write({
                'equipment_executed': True,
                'equipment_open_qty': (self.equipment_open_qty or 0) + open_quantity,
            })
            self.message_post(body=_(
                "Opened purchase for %(qty)s unit(s) of %(category)s.",
                qty=open_quantity,
                category=self.equipment_category_id.display_name,
            ))

    def _equipment_target_department(self, fill_type, department):
        self.ensure_one()
        if self.equipment_plan_scope == 'department':
            return self.equipment_department_id
        if fill_type == 'open_purchase':
            if department and department in self.equipment_department_ids:
                return department
            if len(self.equipment_department_ids) == 1:
                return self.equipment_department_ids
            raise UserError(_("Choose which department receives this purchased equipment."))
        if department and department in self.equipment_department_ids:
            return department
        if len(self.equipment_department_ids) == 1:
            return self.equipment_department_ids
        raise UserError(_("Choose which department receives this equipment."))

    def _check_equipment_fill_choice(self, fill_type, equipment, department):
        self.ensure_one()
        allowed = FILL_TYPES_BY_SCOPE.get(self.equipment_plan_scope, ())
        if fill_type not in allowed:
            if self.equipment_plan_scope == 'project':
                raise UserError(_("A project request accepts a project transfer or opening purchase."))
            raise UserError(_("A department request accepts an internal transfer or opening purchase."))
        if fill_type == 'open_purchase':
            return
        if not equipment:
            raise UserError(_("Select the equipment for this unit."))
        if not equipment.active or equipment.company_id != self.company_id:
            raise UserError(_("%s is not active equipment of this company.", equipment.display_name))
        if equipment.category_id != self.equipment_category_id:
            raise UserError(_(
                "%(equipment)s is in category %(category)s, not %(target)s.",
                equipment=equipment.display_name,
                category=equipment.category_id.display_name or _("none"),
                target=self.equipment_category_id.display_name,
            ))
        if self.equipment_unit_ids.filtered(lambda unit: unit.equipment_id == equipment):
            raise UserError(_("%s already fills a unit on this request.", equipment.display_name))
        if fill_type in ('internal_transfer', 'project_transfer'):
            self._assert_equipment_not_already_in_department(equipment, department)

    def _assert_equipment_not_already_in_department(self, equipment, department):
        equipment_sudo = equipment.sudo()
        if equipment_sudo.department_id == department:
            raise UserError(_(
                "%(equipment)s is already assigned to %(department)s.",
                equipment=equipment.display_name,
                department=department.display_name,
            ))

    def _apply_equipment_fill(self, fill_type, equipment, department):
        self.ensure_one()
        previous = equipment.sudo().department_id
        equipment.sudo().write({
            'equipment_assign_to': 'department',
            'department_id': department.id,
            'employee_id': False,
            'assign_date': fields.Date.context_today(self),
        })
        label = _("project transfer") if fill_type == 'project_transfer' else _("internal transfer")
        equipment.message_post(body=_(
            "Moved to %(department)s by %(kind)s from equipment requisition %(request)s.",
            department=department.display_name,
            kind=label,
            request=self.display_name,
        ))
        if previous and previous != department:
            self.message_post(body=_(
                "%(equipment)s filled one unit by %(kind)s from %(source)s to %(department)s.",
                equipment=equipment.display_name,
                kind=label,
                source=previous.display_name,
                department=department.display_name,
            ))
        else:
            self.message_post(body=_(
                "%(equipment)s filled one unit by %(kind)s to %(department)s.",
                equipment=equipment.display_name,
                kind=label,
                department=department.display_name,
            ))

    def _create_purchase_equipment(self, department):
        self.ensure_one()
        vals = {
            'name': _("%(category)s (from %(request)s)",
                      category=self.equipment_category_id.display_name,
                      request=self.display_name),
            'category_id': self.equipment_category_id.id,
            'company_id': self.company_id.id,
            'equipment_assign_to': 'department' if department else 'other',
            'department_id': department.id if department else False,
            'assign_date': fields.Date.context_today(self),
            'note': Markup('<p>%s</p>') % escape(_(
                "Created from equipment requisition %s.",
                self.display_name,
            )),
        }
        equipment = self.env['maintenance.equipment'].sudo().create(vals)
        link = Markup(
            '<a href="#" data-oe-model="approval.request" data-oe-id="%s">%s</a>'
        ) % (self.id, escape(self.display_name))
        equipment.message_post(body=Markup("<p>%s %s</p>") % (
            escape(_("Equipment opened for purchase.")),
            link,
        ))
        return equipment

    def _warn_equipment_target_unchanged(self):
        self.ensure_one()
        body = _(
            "This equipment requisition left the approved state. "
            "%(open)s approved unit(s) are still open on this request.",
            open=self.equipment_open_qty,
        )
        self.message_post(body=body)

    def action_open_active_equipment_plan(self):
        self.ensure_one()
        plan = self.equipment_plan_id or self.active_equipment_plan_id
        if not plan:
            raise UserError(_("No equipment plan is linked to this request."))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'equipment.plan',
            'view_mode': 'form',
            'res_id': plan.id,
        }
