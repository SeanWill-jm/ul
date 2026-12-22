import { Component, onWillStart, useEffect, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { formatCurrency } from "@web/core/currency";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const { DateTime } = luxon;
const STATUS = {
    quotation: _t("Saved, not confirmed"),
    confirmed: _t("Confirmed"),
    partial: _t("Partly delivered"),
    delivered: _t("Delivered"),
};

function newToken() {
    const bytes = window.crypto.getRandomValues(new Uint8Array(16));
    return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class OrderPad extends Component {
    static template = "ul_order_pad.OrderPad";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.root = useRef("root");
        this.state = useState({
            ready: false,
            error: "",
            config: {},
            view: "catalog",
            mode: "all",
            categoryId: false,
            search: "",
            catalog: { products: [], page: 1, pages: 1, total: 0 },
            loading: false,
            orders: { orders: [], page: 1, pages: 1, total: 0 },
            orderSearch: "",
            customerTerm: "",
            customers: [],
            pickingCustomer: false,
            quote: null,
            quoting: false,
            submitting: false,
            done: null,
        });
        this.qty = useState({});
        this.cart = useState({ lines: [], customer: null, reference: "", note: "", token: "" });
        // Late answers of an older request must never overwrite a newer one.
        this.requests = { catalog: 0, quote: 0, customers: 0, orders: 0 };

        this.searchCustomers = useDebounced(() => this._searchCustomers(), 250);
        this.refreshQuote = useDebounced(() => this._refreshQuote(), 300);

        onWillStart(async () => {
            try {
                this.state.config = await this.call("get_config");
            } catch (error) {
                this.state.error = error.data?.message || _t("The Order Pad could not be opened.");
                return;
            }
            this.restoreCart();
            await this.loadCatalog(1);
            this.state.ready = true;
        });
        useEffect(
            () => this.saveCart(),
            () => [JSON.stringify(this.cart)]
        );
        useEffect(
            () => {
                if (this.root.el) {
                    this.root.el.scrollTop = 0;
                }
            },
            () => [this.state.view, this.state.catalog.page, this.state.categoryId, this.state.mode]
        );
    }

    call(method, args = [], kwargs = {}) {
        return this.orm.call("ul.order.pad", method, args, kwargs);
    }

    money(amount) {
        return formatCurrency(amount || 0, this.state.config.currency_id);
    }

    date(value) {
        return deserializeDateTime(value).toLocaleString(DateTime.DATETIME_MED);
    }

    status(key) {
        return STATUS[key] || key;
    }

    number(value) {
        return Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
    }

    logoUrl() {
        return `/web/image/res.company/${this.state.config.company.id}/logo`;
    }

    imageUrl(product) {
        const unique = (product.write_date || "").replace(/\D/g, "");
        return `/web/image/product.product/${product.id}/image_256?unique=${unique}`;
    }

    // ---------------------------------------------------------------- cart
    get storageKey() {
        return `ul_order_pad.${user.userId}.${this.state.config.company.id}`;
    }

    get itemCount() {
        return this.cart.lines.length;
    }

    restoreCart() {
        try {
            const saved = JSON.parse(browser.localStorage.getItem(this.storageKey) || "null");
            if (saved && Array.isArray(saved.lines)) {
                Object.assign(this.cart, saved);
            }
        } catch {
            // An unreadable saved cart is simply ignored.
        }
        this.cart.token = this.cart.token || newToken();
    }

    saveCart() {
        if (!this.state.ready) {
            return;
        }
        try {
            browser.localStorage.setItem(this.storageKey, JSON.stringify(this.cart));
        } catch {
            // Storage unavailable: the cart lives as long as the screen.
        }
    }

    resetCart() {
        Object.assign(this.cart, {
            lines: [], customer: null, reference: "", note: "", token: newToken(),
        });
        this.state.quote = null;
    }

    inCart(productId) {
        return this.cart.lines.find((line) => line.id === productId)?.qty || 0;
    }

    onQtyInput(product, ev) {
        this.qty[product.id] = ev.target.value;
    }

    addToCart(product) {
        const qty = parseFloat(this.qty[product.id] ?? "1");
        if (!(qty > 0)) {
            this.notification.add(_t("Enter a quantity greater than zero."), { type: "warning" });
            return;
        }
        this.addLine(product.id, qty);
        this.qty[product.id] = "1";
        this.notification.add(_t("%(qty)s x %(name)s added", { qty, name: product.name }), {
            type: "success",
        });
    }

    addLine(id, qty) {
        const line = this.cart.lines.find((l) => l.id === id);
        if (line) {
            line.qty += qty;
        } else {
            this.cart.lines.push({ id, qty });
        }
    }

    setLineQty(id, value) {
        const line = this.cart.lines.find((l) => l.id === id);
        const qty = parseFloat(value);
        if (line && qty > 0) {
            line.qty = qty;
        }
        // Also redraws the stored quantity after an invalid entry.
        this.refreshQuote();
    }

    stepLine(id, delta) {
        const qty = this.inCart(id) + delta;
        if (qty > 0) {
            this.setLineQty(id, qty);
        }
    }

    removeLine(id) {
        this.cart.lines = this.cart.lines.filter((l) => l.id !== id);
        this.refreshQuote();
    }

    async _refreshQuote() {
        const request = ++this.requests.quote;
        this.state.quoting = true;
        try {
            const quote = await this.call("quote_cart", [
                this.cart.lines.map(({ id, qty }) => ({ id, qty })),
                this.cart.customer?.id || false,
            ]);
            if (request !== this.requests.quote) {
                return;
            }
            if (quote.removed.length) {
                this.cart.lines = this.cart.lines.filter((l) => !quote.removed.includes(l.id));
                this.notification.add(
                    _t("Items that are no longer sold by this company were removed from the cart."),
                    { type: "warning" }
                );
            }
            this.state.quote = quote;
        } finally {
            if (request === this.requests.quote) {
                this.state.quoting = false;
            }
        }
    }

    get canSubmit() {
        const { quote, quoting, submitting } = this.state;
        return Boolean(
            this.cart.customer && this.cart.lines.length && quote && !quoting && !submitting &&
            quote.lines.every((line) => line.priced)
        );
    }

    async submit(confirm) {
        if (!this.canSubmit) {
            return;
        }
        this.state.submitting = true;
        try {
            const result = await this.call("submit_order", [], {
                token: this.cart.token,
                partner_id: this.cart.customer.id,
                lines: this.cart.lines.map(({ id, qty }) => ({ id, qty })),
                confirm,
                reference: this.cart.reference,
                note: this.cart.note,
            });
            this.resetCart();
            this.state.done = result;
            this.state.view = "done";
            this.loadCatalog(this.state.catalog.page);
        } finally {
            this.state.submitting = false;
        }
    }

    // ------------------------------------------------------------ customer
    openCustomerPicker() {
        this.state.pickingCustomer = true;
        this.state.customerTerm = "";
        this._searchCustomers();
    }

    closeCustomerPicker() {
        this.state.pickingCustomer = false;
    }

    onPickerKeydown(ev) {
        if (ev.key === "Escape") {
            this.closeCustomerPicker();
        }
    }

    onCustomerInput(ev) {
        this.state.customerTerm = ev.target.value;
        this.searchCustomers();
    }

    async _searchCustomers() {
        const request = ++this.requests.customers;
        const customers = await this.call("search_customers", [this.state.customerTerm]);
        if (request === this.requests.customers) {
            this.state.customers = customers;
        }
    }

    chooseCustomer(customer) {
        this.cart.customer = { id: customer.id, name: customer.name };
        this.state.pickingCustomer = false;
        // Prices can depend on the customer.
        this.loadCatalog(this.state.catalog.page);
        if (this.state.view === "cart") {
            this._refreshQuote();
        }
    }

    // ------------------------------------------------------------- catalog
    async loadCatalog(page) {
        const request = ++this.requests.catalog;
        this.state.loading = true;
        const { mode, search, categoryId } = this.state;
        try {
            const params = {
                mode, search, category_id: categoryId, page,
                partner_id: this.cart.customer?.id || false,
            };
            const catalog = await this.call("get_products", [], params);
            if (request === this.requests.catalog) {
                this.state.catalog = catalog;
            }
        } finally {
            if (request === this.requests.catalog) {
                this.state.loading = false;
            }
        }
    }

    openCatalog(mode = "all", categoryId = false) {
        Object.assign(this.state, { view: "catalog", mode, categoryId, search: "" });
        return this.loadCatalog(1);
    }

    onCategoryChange(ev) {
        return this.openCatalog("all", parseInt(ev.target.value) || false);
    }

    onSearch() {
        this.state.view = "catalog";
        return this.loadCatalog(1);
    }

    get catalogTitle() {
        const { mode, categoryId, config } = this.state;
        if (mode === "new") {
            return _t("New Items");
        }
        if (mode === "sale") {
            return _t("On Sale");
        }
        const category = config.categories.find((c) => c.id === categoryId);
        return category ? category.name : _t("All Products");
    }

    show(view) {
        this.state.view = view;
    }

    openCart() {
        this.state.view = "cart";
        this._refreshQuote();
    }

    // -------------------------------------------------------------- orders
    async openOrders(page = 1) {
        this.state.view = "orders";
        const request = ++this.requests.orders;
        const orders = await this.call("get_orders", [this.state.orderSearch, page]);
        if (request === this.requests.orders) {
            this.state.orders = orders;
        }
    }

    openOrder(id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "sale.order",
            res_id: id,
            views: [[false, "form"]],
        });
    }

    async orderAgain(id) {
        const result = await this.call("get_order_lines", [id]);
        for (const line of result.lines) {
            this.addLine(line.id, line.qty);
        }
        if (!this.cart.customer) {
            this.cart.customer = result.partner;
        }
        if (result.removed) {
            this.notification.add(
                _t("%s item(s) are no longer sold and were left out.", result.removed),
                { type: "warning" }
            );
        }
        this.openCart();
    }
}

registry.category("actions").add("ul_order_pad", OrderPad);
