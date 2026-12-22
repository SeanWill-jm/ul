from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    order_pad_enabled = fields.Boolean(related="company_id.order_pad_enabled", readonly=False)
    order_pad_pricelist_id = fields.Many2one(
        related="company_id.order_pad_pricelist_id", readonly=False,
        domain="[('company_id', 'in', (False, company_id))]",
    )
    order_pad_new_days = fields.Integer(related="company_id.order_pad_new_days", readonly=False)
