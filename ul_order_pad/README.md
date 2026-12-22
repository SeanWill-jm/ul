# UL Order Pad (Odoo 19.0, Odoo.sh)

Catalogue-style ordering screen for UL Distributors' sales reps, at **Sales > Order Pad**.
It replaces uldistributors.com; orders are ordinary Odoo sales orders.

Depends on `sale_stock` and `product_branch_assortment` (already in this repository).

## Install
1. Add the `ul_order_pad` folder to a **staging** branch and let Odoo.sh build it.
2. Apps > Update Apps List > install **UL Order Pad**.
3. Check Sales > Configuration > Settings > **Order Pad** with UL Distributors selected.
   On installation it is switched on for the company named "UL Distributors" with the
   pricelist "ULD Wholesale". If either name differs, set them there by hand.
4. Test with a rep's login, then merge to production.

## Rules
- **Products**: "Can be sold" products whose Allowed Branches include the company.
- **Prices**: the customer's own assigned pricelist if there is one, otherwise the pad's
  pricelist. A product without a price rule is shown but cannot be ordered; the retail
  price is never used instead.
- **On Sale**: products with a pricelist rule that has a start or end date active now.
- **New Items**: products created in the last 60 days (setting).
- **Customers**: top-level contacts already flagged as customers in Odoo.
- **Confirm Order** confirms the sales order and creates its Pick and Delivery transfers.
  **Save for later** leaves a quotation.
- Reps list their own orders; Sales Administrators list all of the company's orders.
- A repeated submission (double tap, retry) returns the first order.

Locking confirmed orders is not part of this module.

## Tests
`odoo-bin -d <db> -i ul_order_pad --test-tags /ul_order_pad --stop-after-init`
