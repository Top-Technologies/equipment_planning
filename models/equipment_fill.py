from odoo import api, fields, models, _
from odoo.exceptions import UserError


FILL_TYPE_SELECTION = [
    ('project_transfer', 'Project transfer'),
    ('internal_transfer', 'Internal transfer'),
    ('open_purchase', 'Open purchase'),
]

FILL_TYPES_BY_SCOPE = {
    'project': ('project_transfer', 'open_purchase'),
    'department': ('internal_transfer', 'open_purchase'),
}


class EquipmentRequestUnit(models.Model):
    _name = 'equipment.request.unit'
    _description = 'Filled equipment unit'
    _order = 'id'

    request_id = fields.Many2one(
        'approval.request', required=True, ondelete='cascade', index=True,
    )
    company_id = fields.Many2one(related='request_id.company_id', store=True, index=True)
    fill_type = fields.Selection(FILL_TYPE_SELECTION, required=True)
    equipment_id = fields.Many2one('maintenance.equipment', check_company=True)
    department_id = fields.Many2one('hr.department', check_company=True)

    _equipment_once_per_request = models.UniqueIndex(
        '(request_id, equipment_id) WHERE equipment_id IS NOT NULL',
        'This equipment already fills a unit on the request.',
    )


class EquipmentRequestFill(models.TransientModel):
    _name = 'equipment.request.fill'
    _description = 'Fill equipment units'

    request_id = fields.Many2one('approval.request', required=True, readonly=True)
    equipment_plan_scope = fields.Selection(related='request_id.equipment_plan_scope')
    line_ids = fields.One2many('equipment.request.fill.line', 'wizard_id')

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('maintenance.group_equipment_manager'):
            raise UserError(_("Only an equipment manager can fill equipment units."))
        self.request_id.apply_equipment_fill([
            (line.fill_type, line.equipment_id, line.department_id) for line in self.line_ids
        ])
        return {'type': 'ir.actions.act_window_close'}


class EquipmentRequestFillLine(models.TransientModel):
    _name = 'equipment.request.fill.line'
    _description = 'Equipment unit to fill'

    wizard_id = fields.Many2one('equipment.request.fill', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='wizard_id.request_id.company_id')
    department_ids = fields.Many2many(related='wizard_id.request_id.equipment_department_ids')
    category_id = fields.Many2one(related='wizard_id.request_id.equipment_category_id')
    fill_type = fields.Selection(FILL_TYPE_SELECTION)
    equipment_id = fields.Many2one(
        'maintenance.equipment',
        domain="[('company_id', '=', company_id), ('active', '=', True), ('category_id', '=', category_id)]",
    )
    department_id = fields.Many2one(
        'hr.department',
        domain="[('id', 'in', department_ids)]",
    )

    @api.onchange('fill_type')
    def _onchange_fill_type(self):
        if self.fill_type == 'open_purchase':
            self.equipment_id = False
