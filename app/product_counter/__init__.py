from flask import Blueprint

product_counter_bp = Blueprint(
    "product_counter",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
    url_prefix="/product-counter",
)

from app.product_counter import routes
