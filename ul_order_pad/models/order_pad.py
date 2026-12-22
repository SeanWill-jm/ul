from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command, Domain

PAGE_SIZE = 20


class UlOrderPad(models.AbstractModel):
    """Server side of the Order Pad screen.

    Records are read and written with the rights of the connected user: the
    standard Sales access rights and record rules decide what a rep can do.
    """

    _name = "ul.order.pad"
    _description = "Sales Rep Order Pad"

    # ------------------------------------------------------------------
    # Guards and helpers
    # ------------------------------------------------------------------
    @api.model
    def _pad_company(self):
        if not self.env.user.has_group("sales_team.group_sale_salesman"):
            raise AccessError(_("The Order Pad is reserved for sales users."))
        company = self.env.company
        if not company.order_pad_enabled or not company.order_pad_pricelist_id:
            raise UserError(_(
                "The Order Pad is not set up for %s. Switch company, or ask an "
                "administrator to set it up in the Sales settings.", company.name))
        return company

    @api.model
    def _pad_pricelist(self, company, partner=None):
        """The customer's own pricelist when one was explicitly assigned,
        otherwise the pricelist of the pad."""
        if partner:
            own = partner.with_company(company).specific_property_product_pricelist
            if own:
                return own
        return company.order_pad_pricelist_id

    @api.model
    def _pad_partner_domain(self, company):
        # sudo: only the ids of the parent companies are used. A rep limited to
        # the branch cannot read the parent company itself.
        return Domain([
            ("company_id", "in", [False, *company.sudo().parent_ids.ids]),
            ("type", "=", "contact"),
            ("parent_id", "=", False),
            ("customer_rank", ">", 0),
        ])

    @api.model
    def _pad_partner(self, company, partner_id):
        if not partner_id:
            return self.env["res.partner"]
        partner = self.env["res.partner"].search(
            Domain("id", "=", partner_id) & self._pad_partner_domain(company), limit=1)
        if not partner:
            raise UserError(_("This customer is not available. Please choose another one."))
        return partner

    @api.model
    def _pad_product_domain(self, company):
        # Products explicitly assigned to this branch. Products without any
        # Allowed Branch are left out: nobody has decided yet who sells them.
        return Domain([
            ("sale_ok", "=", True),
            ("allowed_branch_ids", "in", company.ids),
        ])

    @api.model
    def _pad_prices(self, pricelist, products):
        """{product_id: {"price", "regular"}}; price is False without a rule."""
        now = fields.Datetime.now()
        computed = pricelist._compute_price_rule(products, 1.0, date=now)
        Item = self.env["product.pricelist.item"]
        result = {}
        for product in products:
            price, rule_id = computed[product.id]
            rule = Item.browse(rule_id)
            if not rule or price <= 0:
                result[product.id] = {"price": False, "regular": False}
                continue
            regular = False
            if rule.date_start or rule.date_end:
                usual = pricelist._get_applicable_rules(product, now).filtered(
                    lambda r, p=product: not r.date_start and not r.date_end
                    and r._is_applicable_for(p, 1.0))[:1]
                if usual:
                    usual_price = usual._compute_price(
                        product, 1.0, product.uom_id, now, currency=pricelist.currency_id)
                    if usual_price > price:
                        regular = usual_price
            result[product.id] = {"price": price, "regular": regular}
        return result

    @api.model
    def _pad_on_sale_domain(self, pricelist):
        now = fields.Datetime.now()
        items = self.env["product.pricelist.item"].search(
            Domain("pricelist_id", "=", pricelist.id)
            & (Domain("date_start", "!=", False) | Domain("date_end", "!=", False))
            & (Domain("date_start", "=", False) | Domain("date_start", "<=", now))
            & (Domain("date_end", "=", False) | Domain("date_end", ">=", now)))
        domain = Domain.FALSE
        if any(item.applied_on == "3_global" for item in items):
            return Domain.TRUE
        for item in items:
            if item.applied_on == "2_product_category":
                domain |= Domain("categ_id", "child_of", item.categ_id.id)
        return (
            domain
            | Domain("product_tmpl_id", "in", items.filtered(
                lambda i: i.applied_on == "1_product").product_tmpl_id.ids)
            | Domain("id", "in", items.filtered(
                lambda i: i.applied_on == "0_product_variant").product_id.ids)
        )

    # ------------------------------------------------------------------
    # Catalogue
    # ------------------------------------------------------------------
    @api.model
    def get_config(self):
        company = self._pad_company()
        currency = company.order_pad_pricelist_id.currency_id
        groups = self.env["product.product"]._read_group(
            self._pad_product_domain(company), ["categ_id"], ["__count"])
        categories = sorted((
            {"id": categ.id, "name": categ.complete_name or categ.name, "count": count}
            for categ, count in groups if categ
        ), key=lambda c: c["name"].lower())
        return {
            "company": {"id": company.id, "name": company.name, "has_logo": bool(company.logo)},
            "user": self.env.user.name,
            "is_manager": self.env.user.has_group("sales_team.group_sale_manager"),
            "currency_id": currency.id,
            "categories": categories,
        }

    @api.model
    def get_products(self, mode="all", search="", category_id=False, page=1, partner_id=False):
        company = self._pad_company()
        pricelist = self._pad_pricelist(company, self._pad_partner(company, partner_id))
        domain = self._pad_product_domain(company)
        order = "categ_id, name, id"
        if category_id:
            domain &= Domain("categ_id", "child_of", int(category_id))
        for word in (search or "").split():
            domain &= (
                Domain("name", "ilike", word)
                | Domain("default_code", "ilike", word)
                | Domain("barcode", "ilike", word)
            )
        if mode == "new":
            since = fields.Datetime.now() - timedelta(days=company.order_pad_new_days or 60)
            domain &= Domain("create_date", ">=", since)
            order = "create_date desc, id desc"
        elif mode == "sale":
            domain &= self._pad_on_sale_domain(pricelist)

        Product = self.env["product.product"]
        product_ids = Product.search(domain, order=order).ids
        if mode != "new":
            product_ids = self._pad_sellable_first(company, pricelist, product_ids)
        if (search or "").strip():
            # The item whose code was typed in full comes before partial matches.
            exact = set(Product.search(
                Domain("id", "in", product_ids)
                & (Domain("default_code", "=ilike", search.strip())
                   | Domain("barcode", "=", search.strip()))).ids)
            product_ids = sorted(product_ids, key=lambda i: i not in exact)
        total = len(product_ids)
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(1, int(page)), pages)
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
        products = Product.with_context(warehouse_id=warehouse.id).browse(
            product_ids[(page - 1) * PAGE_SIZE:page * PAGE_SIZE])
        prices = self._pad_prices(pricelist, products)
        return {
            "total": total, "page": page, "pages": pages,
            "products": [{
                "id": product.id,
                "code": product.default_code or "",
                "name": product.name,
                "uom": product.uom_id.name,
                "stock": product.free_qty if product.is_storable else None,
                "write_date": fields.Datetime.to_string(product.write_date),
                **prices[product.id],
            } for product in products],
        }

    @api.model
    def _pad_sellable_first(self, company, pricelist, product_ids):
        """Keep the order, but list what a rep can sell today first: priced and
        in stock, then priced, then the rest."""
        products = self.env["product.product"].browse(product_ids)
        # Sets instead of matching every rule with every product: a few thousand
        # products times as many rules takes far too long.
        rules = pricelist._get_applicable_rules(products, fields.Datetime.now()).filtered(
            lambda r: r.min_quantity <= 1)
        by_level = rules.grouped("applied_on")
        no_rule = rules.browse()
        if by_level.get("3_global"):
            priced = set(product_ids)
        else:
            domain = (
                Domain("id", "in", by_level.get("0_product_variant", no_rule).product_id.ids)
                | Domain("product_tmpl_id", "in", by_level.get("1_product", no_rule).product_tmpl_id.ids)
                | Domain("categ_id", "child_of", by_level.get("2_product_category", no_rule).categ_id.ids)
            )
            priced = set(products.search(Domain("id", "in", product_ids) & domain).ids)
        in_stock = {
            product.id for product, quantity in self.env["stock.quant"]._read_group(
                [("product_id", "in", product_ids), ("company_id", "=", company.id),
                 ("location_id.usage", "=", "internal")],
                ["product_id"], ["quantity:sum"],
            ) if quantity > 0
        }
        return sorted(product_ids, key=lambda i: (i not in priced, i not in in_stock))

    @api.model
    def search_customers(self, term=""):
        company = self._pad_company()
        domain = self._pad_partner_domain(company)
        for word in (term or "").split():
            domain &= (
                Domain("name", "ilike", word) | Domain("ref", "ilike", word)
                | Domain("phone", "ilike", word) | Domain("email", "ilike", word)
            )
        partners = self.env["res.partner"].search(domain, order="name, id", limit=20)
        return [{
            "id": p.id, "name": p.name, "ref": p.ref or "",
            "detail": ", ".join(x for x in (p.street, p.city, p.phone) if x),
        } for p in partners]

    # ------------------------------------------------------------------
    # Cart and orders
    # ------------------------------------------------------------------
    @api.model
    def _pad_clean_lines(self, company, lines):
        """Return [(product, qty)], keeping the cart order; refuse bad input."""
        quantities = {}
        for line in lines or []:
            try:
                product_id, qty = int(line["id"]), float(line["qty"])
            except (KeyError, TypeError, ValueError):
                raise ValidationError(_("The cart contains an invalid line.")) from None
            if not 0 < qty < 1e9:
                raise ValidationError(_("Quantities must be greater than zero."))
            quantities[product_id] = quantities.get(product_id, 0.0) + qty
        products = self.env["product.product"].search(
            Domain("id", "in", list(quantities)) & self._pad_product_domain(company))
        available = set(products.ids)
        return (
            [(products.browse(pid), qty) for pid, qty in quantities.items() if pid in available],
            [pid for pid in quantities if pid not in available],
        )

    @api.model
    def _pad_order_vals(self, company, partner, pricelist, lines):
        return {
            "company_id": company.id,
            "partner_id": partner.id,
            "pricelist_id": pricelist.id,
            "order_line": [
                Command.create({"product_id": product.id, "product_uom_qty": qty})
                for product, qty in lines
            ],
        }

    @api.model
    def quote_cart(self, lines, partner_id=False):
        """Price the cart exactly as the order will be, without saving anything."""
        company = self._pad_company()
        partner = self._pad_partner(company, partner_id)
        pricelist = self._pad_pricelist(company, partner)
        cleaned, removed = self._pad_clean_lines(company, lines)
        products = self.env["product.product"].union(*(p for p, _qty in cleaned))
        prices = self._pad_prices(pricelist, products) if products else {}
        order = self.env["sale.order"].new(self._pad_order_vals(
            company, partner or company.partner_id, pricelist, cleaned))
        return {
            "lines": [{
                "id": product.id,
                "code": product.default_code or "",
                "name": product.name,
                "uom": product.uom_id.name,
                "qty": qty,
                "priced": bool(prices[product.id]["price"]),
                "price": line.price_reduce_taxexcl,
                "tax": line.price_tax,
                "total": line.price_total,
            } for (product, qty), line in zip(cleaned, order.order_line)],
            "removed": removed,
            "untaxed": order.amount_untaxed,
            "tax": order.amount_tax,
            "total": order.amount_total,
            "warning": (partner and order.partner_credit_warning) or "",
        }

    @api.model
    def submit_order(self, token, partner_id, lines, confirm=True, reference="", note=""):
        company = self._pad_company()
        if not token:
            raise ValidationError(_("Missing submission identifier. Please reload the page."))
        Order = self.env["sale.order"]
        existing = Order.search([("order_pad_token", "=", token)], limit=1)
        if existing:
            return self._pad_order_result(existing)

        partner = self._pad_partner(company, partner_id)
        if not partner:
            raise UserError(_("Please choose a customer."))
        pricelist = self._pad_pricelist(company, partner)
        cleaned, removed = self._pad_clean_lines(company, lines)
        if removed:
            raise UserError(_(
                "Some items in the cart are no longer available. Review the cart and submit again."))
        if not cleaned:
            raise UserError(_("The cart is empty."))
        products = self.env["product.product"].union(*(p for p, _qty in cleaned))
        prices = self._pad_prices(pricelist, products)
        unpriced = products.filtered(lambda p: not prices[p.id]["price"])
        if unpriced:
            raise UserError(_(
                "These items have no wholesale price yet, please remove them: %s",
                ", ".join(unpriced.mapped("display_name"))))

        order = Order.create({
            **self._pad_order_vals(company, partner, pricelist, cleaned),
            "user_id": self.env.uid,
            "origin": _("Order Pad"),
            "client_order_ref": (reference or "").strip()[:100] or False,
            "order_pad_token": token,
        })
        if (note or "").strip():
            order.message_post(body=_("Note from the sales rep: %s", note.strip()[:2000]))
        if confirm:
            order.action_confirm()
        return self._pad_order_result(order)

    @api.model
    def _pad_order_result(self, order):
        return {
            "id": order.id, "name": order.name, "customer": order.partner_id.name,
            "total": order.amount_total, "confirmed": order.state == "sale",
        }

    @api.model
    def get_orders(self, search="", page=1):
        company = self._pad_company()
        domain = Domain([("company_id", "=", company.id), ("state", "!=", "cancel")])
        if not self.env.user.has_group("sales_team.group_sale_manager"):
            domain &= Domain("user_id", "=", self.env.uid) | Domain("create_uid", "=", self.env.uid)
        term = (search or "").strip()
        if term:
            domain &= (
                Domain("name", "ilike", term) | Domain("partner_id.name", "ilike", term)
                | Domain("client_order_ref", "ilike", term)
            )
        Order = self.env["sale.order"]
        total = Order.search_count(domain)
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(1, int(page)), pages)
        orders = Order.search(
            domain, order="date_order desc, id desc", limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        return {
            "total": total, "page": page, "pages": pages,
            "orders": [{
                "id": o.id, "name": o.name, "customer": o.partner_id.name,
                "rep": o.user_id.name or "",
                "date": fields.Datetime.to_string(o.date_order),
                "tax": o.amount_tax, "amount": o.amount_total,
                "status": self._pad_status(o),
            } for o in orders],
        }

    @api.model
    def _pad_status(self, order):
        if order.state != "sale":
            return "quotation"
        if order.delivery_status == "full":
            return "delivered"
        if order.delivery_status == "partial":
            return "partial"
        return "confirmed"

    @api.model
    def get_order_lines(self, order_id):
        """Lines of a past order, to order the same items again."""
        company = self._pad_company()
        order = self.env["sale.order"].search(
            [("id", "=", int(order_id)), ("company_id", "=", company.id)], limit=1)
        lines = [
            {"id": line.product_id.id, "qty": line.product_uom_id._compute_quantity(
                line.product_uom_qty, line.product_id.uom_id)}
            for line in order.order_line
            if line.product_id and not line.display_type and line.product_uom_qty > 0
        ]
        cleaned, removed = self._pad_clean_lines(company, lines)
        return {
            "partner": {"id": order.partner_id.id, "name": order.partner_id.name},
            "lines": [{"id": p.id, "qty": qty} for p, qty in cleaned],
            "removed": len(removed),
        }
