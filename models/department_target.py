from odoo import Command, api, fields, models


class EquipmentDepartmentTarget(models.AbstractModel):
    _name = 'equipment.department.target'
    _description = 'Project department selection for equipment'

    equipment_department_mode = fields.Selection(
        [
            ('existing', 'Use existing departments'),
            ('create', 'Create a department'),
        ],
        string="Project Departments",
        default='existing',
    )
    equipment_new_department_name = fields.Char(string="Department Name")
    equipment_department_key = fields.Char(compute='_compute_equipment_department_key', store=True)

    @api.depends(
        'equipment_plan_scope',
        'equipment_department_id',
        'equipment_department_ids',
    )
    def _compute_equipment_department_key(self):
        for record in self:
            if record.equipment_plan_scope == 'department':
                ids = [record.equipment_department_id.id] if record.equipment_department_id else []
            else:
                ids = sorted(record.equipment_department_ids.ids)
            record.equipment_department_key = ','.join(
                str(department_id) for department_id in ids
            )

    def _materialize_equipment_project_departments(self):
        if self.env.context.get('skip_equipment_department_materialize'):
            return
        Department = self.env['hr.department']
        for record in self:
            if (
                record.equipment_plan_scope != 'project'
                or record.equipment_department_mode != 'create'
            ):
                continue
            name = (record.equipment_new_department_name or '').strip()
            if not name:
                continue
            department = Department.search([
                ('name', '=', name),
                ('company_id', '=', record.company_id.id),
            ], limit=1)
            if not department:
                department = Department.create({
                    'name': name,
                    'company_id': record.company_id.id,
                })
            record.with_context(skip_equipment_department_materialize=True).write({
                'equipment_department_ids': [Command.link(department.id)],
                'equipment_new_department_name': False,
                'equipment_department_mode': 'existing',
            })
