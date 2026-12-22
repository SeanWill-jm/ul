from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestOrderPad(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.uld = cls.env["res.company"].create({"name": "Pad Wholesale", "parent_id": cls.parent.id})
        cls.retail = cls.env["res.company"].create({"name": "Pad Retail", "parent_id": cls.parent.id})
        companies = cls.parent | cls.uld | cls.retail
        cls.env.user.company_ids |= companies
        cls.pricelist = cls.env["product.pricelist"].create({
            "name": "Pad", "company_id": cls.uld.id, "currency_id": cls.uld.currency_id.id})
        cls.uld.write({"order_pad_enabled": True, "order_pad_pricelist_id": cls.pricelist.id})
        cls.tax = cls.env["account.tax"].create({
            "name": "Pad GCT", "amount": 15, "company_id": cls.parent.id,
            "country_id": cls.parent.account_fiscal_country_id.id})
        Product = cls.env["product.product"]
        common = {"is_storable": True, "list_price": 999, "taxes_id": [(6, 0, cls.tax.ids)]}
        cls.glue = Product.create({**common, "name": "Wood Glue", "default_code": "PAD1", "allowed_branch_ids": [(6, 0, cls.uld.ids)]})
        cls.tape = Product.create({**common, "name": "Drip Tape", "default_code": "PAD2", "allowed_branch_ids": [(6, 0, cls.uld.ids)]})
        cls.bath = Product.create({**common, "name": "Bath Mat", "default_code": "PAD3", "allowed_branch_ids": [(6, 0, cls.retail.ids)]})
        cls.env["product.pricelist.item"].create([
            {"pricelist_id": cls.pricelist.id, "applied_on": "1_product", "product_tmpl_id": p.product_tmpl_id.id,
             "compute_price": "fixed", "fixed_price": price}
            for p, price in ((cls.glue, 296.04), (cls.bath, 50))])
        cls.customer = cls.env["res.partner"].create({"name": "Pad Hardware Ltd", "customer_rank": 1})
        kw = {"company_id": cls.uld.id, "company_ids": [(6, 0, cls.uld.ids)]}
        cls.rep = new_test_user(cls.env, "pad_rep", groups="sales_team.group_sale_salesman", **kw)
        cls.rep2 = new_test_user(cls.env, "pad_rep2", groups="sales_team.group_sale_salesman_all_leads", **kw)
        cls.manager = new_test_user(cls.env, "pad_mgr", groups="sales_team.group_sale_manager", **kw)
        cls.clerk = new_test_user(cls.env, "pad_clerk", groups="base.group_user", **kw)

    def pad(self, user=None):
        return self.env["ul.order.pad"].with_user(user or self.rep).with_company(self.uld)

    def test_catalogue(self):
        products = {p["code"]: p for p in self.pad().get_products()["products"]}
        self.assertEqual(set(products), {"PAD1", "PAD2"}, "only this branch's products")
        self.assertAlmostEqual(products["PAD1"]["price"], 296.04)
        self.assertFalse(products["PAD2"]["price"], "never fall back on the retail price")
        self.assertEqual([p["code"] for p in self.pad().get_products(search="glue pad1")["products"]], ["PAD1"])
        self.assertTrue(self.pad().get_config()["categories"] is not None)

    def test_sellable_products_first(self):
        # "Drip Tape" comes first alphabetically but has no wholesale price.
        self.assertEqual([p["code"] for p in self.pad().get_products()["products"]], ["PAD1", "PAD2"])

    def test_exact_code_first(self):
        self.tape.default_code = "AD1"
        found = self.pad().get_products(search="ad1")["products"]
        self.assertEqual([p["code"] for p in found], ["AD1", "PAD1"])

    def test_on_sale(self):
        self.assertEqual(self.pad().get_products(mode="sale")["total"], 0)
        now = fields.Datetime.now()
        item = self.env["product.pricelist.item"].create({
            "pricelist_id": self.pricelist.id, "applied_on": "1_product",
            "product_tmpl_id": self.glue.product_tmpl_id.id, "compute_price": "fixed", "fixed_price": 225.65,
            "date_start": now - timedelta(days=1), "date_end": now + timedelta(days=1)})
        result = self.pad().get_products(mode="sale")["products"]
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0]["price"], 225.65)
        self.assertAlmostEqual(result[0]["regular"], 296.04)
        item.date_end = now - timedelta(hours=1)
        self.assertEqual(self.pad().get_products(mode="sale")["total"], 0)

    def test_submit_matches_quote_and_is_idempotent(self):
        lines = [{"id": self.glue.id, "qty": 3}]
        quote = self.pad().quote_cart(lines, self.customer.id)
        self.assertAlmostEqual(quote["untaxed"], 888.12)
        self.assertAlmostEqual(quote["tax"], 133.22)
        result = self.pad().submit_order("tok1", self.customer.id, lines, reference="PO 9", note="Call first")
        order = self.env["sale.order"].browse(result["id"])
        self.assertEqual(order.state, "sale")
        self.assertEqual(order.company_id, self.uld)
        self.assertEqual(order.user_id, self.rep)
        self.assertEqual(order.client_order_ref, "PO 9")
        self.assertAlmostEqual(order.amount_total, quote["total"])
        self.assertTrue(order.picking_ids)
        self.assertNotIn("done", order.picking_ids.mapped("state"))
        again = self.pad().submit_order("tok1", self.customer.id, lines)
        self.assertEqual(again["id"], result["id"], "a retry must not create a second order")

    def test_save_for_later(self):
        result = self.pad().submit_order("tok2", self.customer.id, [{"id": self.glue.id, "qty": 1}], confirm=False)
        self.assertFalse(result["confirmed"])

    def test_refusals(self):
        one = lambda p, q=1: [{"id": p.id, "qty": q}]
        with self.assertRaises(UserError):
            self.pad().submit_order("a", self.customer.id, one(self.tape))
        with self.assertRaises(UserError):
            self.pad().submit_order("b", self.customer.id, one(self.bath))
        with self.assertRaises(UserError):
            self.pad().submit_order("c", False, one(self.glue))
        with self.assertRaises(ValidationError):
            self.pad().submit_order("d", self.customer.id, one(self.glue, -2))
        with self.assertRaises(AccessError):
            self.pad(self.clerk).get_config()
        with self.assertRaises(UserError):
            self.env["ul.order.pad"].with_company(self.retail).get_config()

    def test_orders_visibility(self):
        self.pad().submit_order("tok3", self.customer.id, [{"id": self.glue.id, "qty": 2}])
        self.assertEqual(self.pad().get_orders()["total"], 1)
        self.assertEqual(self.pad(self.rep2).get_orders()["total"], 0, "reps only list their own orders")
        orders = self.pad(self.manager).get_orders("Pad Hardware")
        self.assertEqual(orders["total"], 1)
        lines = self.pad().get_order_lines(orders["orders"][0]["id"])
        self.assertEqual(lines["lines"], [{"id": self.glue.id, "qty": 2.0}])
