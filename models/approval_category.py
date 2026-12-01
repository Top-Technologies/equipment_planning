from odoo import api, fields, models

from odoo.addons.approvals.models.approval_category import CATEGORY_SELECTION

EQUIPMENT_FLAG_FIELDS = (
    'has_equipment_scope',
    'has_equipment_department',
    'has_equipment_project',
    'has_equipment_category',
    'has_equipment_quantity',
    'has_equipment_justification',
)


class ApprovalCategory(models.Model):
    _inherit = 'approval.category'

    is_equipment_request = fields.Boolean(
        string="Equipment Requisition",
        help="Requests in this category carry an equipment requisition and show the plan check.",
    )
    has_equipment_scope = fields.Selection(
        CATEGORY_SELECTION, string="Equipment Scope", default='no', required=True,
    )
    has_equipment_department = fields.Selection(
        CATEGORY_SELECTION, string="Equipment Department", default='no', required=True,
    )
    has_equipment_project = fields.Selection(
        CATEGORY_SELECTION, string="Equipment Project", default='no', required=True,
    )
    has_equipment_category = fields.Selection(
        CATEGORY_SELECTION, string="Equipment Category", default='no', required=True,
    )
    has_equipment_quantity = fields.Selection(
        CATEGORY_SELECTION, string="Requested Quantity", default='no', required=True,
    )
    has_equipment_justification = fields.Selection(
        CATEGORY_SELECTION, string="Justification", default='no', required=True,
    )

    @api.onchange('is_equipment_request')
    def _onchange_is_equipment_request(self):
        if self.is_equipment_request:
            for field_name in EQUIPMENT_FLAG_FIELDS:
                if self[field_name] == 'no':
                    self[field_name] = 'required'

    @api.model
    def _equipment_category_vals(self, company):
        return {
            'name': 'Equipment Requisition',
            'company_id': company.id,
            'description': 'Equipment requisition against an approved equipment plan.',
            'sequence': 2,
            'is_equipment_request': True,
            'has_equipment_scope': 'required',
            'has_equipment_department': 'required',
            'has_equipment_project': 'required',
            'has_equipment_category': 'required',
            'has_equipment_quantity': 'required',
            'has_equipment_justification': 'required',
            'manager_approval': 'required',
            'approver_sequence': True,
            'approval_minimum': 1,
            'automated_sequence': True,
            'sequence_code': 'EQ',
            'requirer_document': 'optional',
        }

    @api.model
    def _ensure_equipment_categories(self, companies=None):
        companies = companies or self.env['res.company'].sudo().search([])
        existing = set(self.sudo().search([
            ('is_equipment_request', '=', True),
            ('company_id', 'in', companies.ids),
        ]).mapped('company_id').ids)
        vals_list = [
            self._equipment_category_vals(company)
            for company in companies
            if company.id not in existing
        ]
        if vals_list:
            self.sudo().create(vals_list)
