from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    order_pad_token = fields.Char(
        copy=False, readonly=True, index="btree_not_null",
        help="Identifies one submission from the Order Pad, so that a double tap "
             "or a retry on a weak connection never creates a second order.",
    )

    _order_pad_token_uniq = models.Constraint(
        "UNIQUE(order_pad_token)",
        "This order was already submitted from the Order Pad.",
    )
