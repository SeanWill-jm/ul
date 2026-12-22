from . import models


def post_init_hook(env):
    """Switch the pad on for UL Distributors when that company exists.

    Everything stays editable in Sales > Configuration > Settings > Order Pad.
    """
    company = env["res.company"].search([("name", "=", "UL Distributors")], limit=1)
    if not company:
        return
    pricelist = env["product.pricelist"].search(
        [("name", "=", "ULD Wholesale"), ("company_id", "=", company.id)], limit=1
    )
    company.write({
        "order_pad_enabled": bool(pricelist),
        "order_pad_pricelist_id": pricelist.id,
    })
