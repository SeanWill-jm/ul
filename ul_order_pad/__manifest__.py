{
    "name": "UL Order Pad",
    "summary": "Catalogue-style ordering screen for wholesale sales reps, inside the Sales app",
    "description": """
Catalogue-style ordering screen (Sales > Order Pad) where the wholesale sales
reps pick products, see their prices and stock, and confirm customer orders.
""",
    "version": "19.0.1.0.3",
    "category": "Sales/Sales",
    "author": "SWIT Global Consultants",
    "website": "https://switconsulting.com",
    "license": "LGPL-3",
    "depends": ["sale_stock", "product_branch_assortment"],
    "data": [
        "views/order_pad_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "ul_order_pad/static/src/order_pad/*",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
