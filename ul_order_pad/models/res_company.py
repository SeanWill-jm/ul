from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    order_pad_enabled = fields.Boolean(string="Order Pad")
    order_pad_pricelist_id = fields.Many2one(
        "product.pricelist",
        string="Order Pad Pricelist",
        domain="[('company_id', 'in', (False, id))]",
        help="Prices shown to the sales reps. A product without a rule on this "
             "pricelist is displayed but cannot be ordered.",
    )
    order_pad_new_days = fields.Integer(
        string="New Items Period (days)", default=60,
        help="Products created within this many days are listed under New Items.",
    )
