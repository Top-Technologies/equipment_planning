from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class EquipmentPlan(models.Model):
    _name = 'equipment.plan'
    _description = 'Equipment Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', required=True, index=True, tracking=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    state = fields.Selection(
        [('draft', 'Draft'), ('approved', 'Approved'), ('closed', 'Closed')],
        default='draft', required=True, tracking=True, index=True,
    )
    plan_scope = fields.Selection(
        [('department', 'Departmental'), ('project', 'Project-Based')],
        required=True, tracking=True, index=True,
    )
    department_id = fields.Many2one(
        'hr.department', check_company=True, tracking=True, index=True,
        domain="[('company_id', '=', company_id)]",
    )
    department_ids = fields.Many2many(
        'hr.department',
        'equipment_plan_department_rel',
        'plan_id',
        'department_id',
        string="Departments",
        check_company=True,
        domain="[('company_id', '=', company_id)]",
    )
    department_mode = fields.Selection(
        [
            ('existing', 'Use existing departments'),
            ('create', 'Create a department'),
        ],
        string="Project Departments",
        default='existing',
    )
    new_department_name = fields.Char(string="Department Name")
    department_key = fields.Char(compute='_compute_department_key', store=True)
    date_start = fields.Date(required=True, tracking=True, index=True)
    date_end = fields.Date(required=True, tracking=True, index=True)
    duration_days = fields.Integer(
        string="Duration", compute='_compute_duration_days', store=True,
        help="Number of days covered by this plan, including the start and end dates.",
    )
    line_ids = fields.One2many('equipment.plan.line', 'plan_id', copy=True)
    request_count = fields.Integer(compute='_compute_request_count')
    can_manage_plan = fields.Boolean(compute='_compute_can_manage_plan')

    @api.model_create_multi
    def create(self, vals_list):
        plans = super().create(vals_list)
        plans._materialize_project_departments()
        return plans

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_department_materialize'):
            self._materialize_project_departments()
        return res

    @api.depends('plan_scope', 'department_id', 'department_ids')
    def _compute_department_key(self):
        for plan in self:
            if plan.plan_scope == 'department':
                ids = [plan.department_id.id] if plan.department_id else []
            else:
                ids = sorted(plan.department_ids.ids)
            plan.department_key = ','.join(str(department_id) for department_id in ids)

    @api.depends_context('uid')
    def _compute_can_manage_plan(self):
        is_manager = self.env.user.has_group('maintenance.group_equipment_manager')
        for plan in self:
            plan.can_manage_plan = is_manager

    @api.depends('date_start', 'date_end')
    def _compute_duration_days(self):
        for plan in self:
            if plan.date_start and plan.date_end and plan.date_end >= plan.date_start:
                plan.duration_days = (plan.date_end - plan.date_start).days + 1
            else:
                plan.duration_days = 0

    @api.depends('line_ids', 'company_id')
    def _compute_request_count(self):
        Request = self.env['approval.request'].sudo()
        for plan in self:
            plan.request_count = Request.search_count(plan._request_domain())

    @api.onchange('plan_scope')
    def _onchange_plan_scope(self):
        if self.plan_scope == 'department':
            self.department_ids = [Command.clear()]
            self.department_mode = 'existing'
            self.new_department_name = False
        elif self.plan_scope == 'project':
            self.department_id = False

    @api.constrains('plan_scope', 'department_id', 'department_ids', 'department_mode', 'new_department_name')
    def _check_scope_target(self):
        for plan in self:
            if plan.plan_scope == 'department' and not plan.department_id:
                raise ValidationError(_("A departmental plan needs a department."))
            if plan.plan_scope == 'project' and not plan._has_project_departments():
                raise ValidationError(_(
                    "A project plan needs departments. Use existing departments or create one."
                ))

    def _has_project_departments(self):
        self.ensure_one()
        if self.department_ids:
            return True
        return self.department_mode == 'create' and bool((self.new_department_name or '').strip())

    def _materialize_project_departments(self):
        if self.env.context.get('skip_department_materialize'):
            return
        Department = self.env['hr.department']
        for plan in self:
            if plan.plan_scope != 'project' or plan.department_mode != 'create':
                continue
            name = (plan.new_department_name or '').strip()
            if not name:
                continue
            department = Department.search([
                ('name', '=', name),
                ('company_id', '=', plan.company_id.id),
            ], limit=1)
            if not department:
                department = Department.create({
                    'name': name,
                    'company_id': plan.company_id.id,
                })
            plan.with_context(skip_department_materialize=True).write({
                'department_ids': [Command.link(department.id)],
                'new_department_name': False,
                'department_mode': 'existing',
            })

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for plan in self:
            if plan.date_start and plan.date_end and plan.date_start > plan.date_end:
                raise ValidationError(_("The plan end date must be on or after the start date."))

    @api.constrains(
        'state', 'plan_scope', 'department_id', 'department_ids',
        'date_start', 'date_end', 'company_id',
    )
    def _check_approved_overlap(self):
        for plan in self.filtered(lambda item: item.state == 'approved'):
            domain = [
                ('id', '!=', plan.id),
                ('state', '=', 'approved'),
                ('company_id', '=', plan.company_id.id),
                ('plan_scope', '=', plan.plan_scope),
                ('date_start', '<=', plan.date_end),
                ('date_end', '>=', plan.date_start),
            ]
            if plan.plan_scope == 'department':
                domain.append(('department_id', '=', plan.department_id.id))
                overlap = self.sudo().search_count(domain)
            else:
                others = self.sudo().search(domain)
                departments = set(plan.department_ids.ids)
                overlap = others.filtered(lambda other: departments & set(other.department_ids.ids))
            if overlap:
                raise ValidationError(_(
                    "Another approved equipment plan already covers this period for the same department."
                ))

    def _request_domain(self):
        self.ensure_one()
        return [
            ('is_equipment_request', '=', True),
            ('equipment_plan_id', '=', self.id),
        ]

    def _check_can_manage(self):
        if any(not plan.can_manage_plan for plan in self):
            raise UserError(_("Only an equipment manager can update an equipment plan."))

    def action_view_requests(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'equipment_planning.approval_request_action_equipment'
        )
        action['domain'] = self._request_domain()
        action['view_mode'] = 'list,form'
        action['views'] = [
            (self.env.ref('equipment_planning.approval_request_view_list_equipment').id, 'list'),
            (self.env.ref('approvals.approval_request_view_form').id, 'form'),
        ]
        action.pop('res_id', None)
        context = {
            'active_id': False,
            'active_ids': [],
            'active_model': 'approval.request',
            'default_equipment_plan_id': self.id,
            'default_company_id': self.company_id.id,
        }
        category = self.env['approval.category'].search([
            ('is_equipment_request', '=', True),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        if category:
            context['default_category_id'] = category.id
        action['context'] = context
        return action

    def action_mark_approved(self):
        self._check_can_manage()
        self._materialize_project_departments()
        for plan in self:
            if plan.state != 'draft':
                raise UserError(_("Only a draft plan can be approved."))
            if not plan.line_ids:
                raise UserError(_("Add at least one equipment line before approving the plan."))
        self.write({'state': 'approved'})

    def action_close(self):
        self._check_can_manage()
        if any(plan.state != 'approved' for plan in self):
            raise UserError(_("Only an approved plan can be closed."))
        self.write({'state': 'closed'})

    def action_reset_draft(self):
        self._check_can_manage()
        self.write({'state': 'draft'})


class EquipmentPlanLine(models.Model):
    _name = 'equipment.plan.line'
    _description = 'Equipment Plan Line'
    _order = 'category_id, id'
    _check_company_auto = True

    plan_id = fields.Many2one('equipment.plan', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='plan_id.company_id', store=True)
    currency_id = fields.Many2one(related='plan_id.currency_id')
    plan_scope = fields.Selection(related='plan_id.plan_scope')
    category_id = fields.Many2one(
        'maintenance.equipment.category', required=True, index=True,
        check_company=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    date_start = fields.Date(string="Date Start")
    date_end = fields.Date(string="Date End")
    planned_quantity = fields.Integer(string="Planned Quantity", required=True, default=0)
    budgeted_cost = fields.Monetary(currency_field='currency_id', groups='maintenance.group_equipment_manager')
    note = fields.Text()

    _planned_quantity_positive = models.Constraint(
        'CHECK(planned_quantity >= 0)',
        'Planned quantity cannot be negative.',
    )

    @api.onchange('plan_id')
    def _onchange_plan_id_dates(self):
        if self.plan_id:
            if not self.date_start:
                self.date_start = self.plan_id.date_start
            if not self.date_end:
                self.date_end = self.plan_id.date_end

    @api.constrains('date_start', 'date_end', 'plan_id')
    def _check_line_dates(self):
        for line in self:
            if not line.date_start or not line.date_end:
                raise ValidationError(_("An equipment line needs a date start and a date end."))
            if line.date_start > line.date_end:
                raise ValidationError(_("The line end date must be on or after the start date."))
            plan = line.plan_id
            if plan.date_start and line.date_start < plan.date_start:
                raise ValidationError(_("The line start date must fall inside the plan period."))
            if plan.date_end and line.date_end > plan.date_end:
                raise ValidationError(_("The line end date must fall inside the plan period."))

    @api.constrains('plan_id', 'category_id')
    def _check_line_unique(self):
        for line in self:
            duplicate = self.search_count([
                ('id', '!=', line.id),
                ('plan_id', '=', line.plan_id.id),
                ('category_id', '=', line.category_id.id),
            ])
            if duplicate:
                raise ValidationError(_("Each equipment category can appear only once on an equipment plan."))
