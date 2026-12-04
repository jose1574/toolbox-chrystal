from datetime import datetime

from flask import Response, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from app import db
from app.models import (
    Product,
    ProductCounterConflict,
    ProductCounterOrderItem,
    ProductCounterPeriod,
    User,
)
from app.product_counter import product_counter_bp
from app.product_counter.services import product_counter_service as service
from app.product_counter.services.report_pdf_service import render_report_pdf
from app.reports.utils import render_pdf

STORE_SESSION_KEY = "product_counter_store"
FOCUS_PRODUCT_SESSION_KEY = "product_counter_focus_product"


def _find_next_pending_code(rows, current_code):
    """Encuentra el siguiente producto pendiente y editable tras current_code."""
    if not rows:
        return None
    codes = [r["product"].code for r in rows]
    try:
        idx = codes.index(current_code)
    except ValueError:
        idx = -1
    ordered = rows[idx + 1:] + rows[:max(idx, 0)]
    for candidate in ordered:
        if (
            candidate["product"].code != current_code
            and candidate.get("editable")
            and candidate["item"].status != "COUNTED"
        ):
            return candidate["product"].code
    return None


def _is_partial_htmx():
    return bool(request.headers.get("HX-Request")) and request.args.get("partial") == "1"


def _page_context(**extra):
    """Contexto compartido: rol actual, período activo y etiquetas."""
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    store = service.get_store(store_code)
    context = {
        "period": period,
        "store": store,
        "role_label": service.role_label(current_user),
        "is_supervisor": service.is_supervisor(current_user),
        "report_status_labels": service.REPORT_STATUS_LABELS,
        "order_status_labels": service.ORDER_STATUS_LABELS,
    }
    context.update(extra)
    return context


@product_counter_bp.route("/")
@login_required
def panel():
    period = service.get_or_create_active_period(current_user.code)
    is_sup = service.is_supervisor(current_user)
    stats = service.get_panel_stats(period, current_user.code, is_sup)
    extra = {}
    if is_sup:
        extra["period_summary"] = service.get_period_summary(period)
        extra["upcoming_period"] = service.next_period_after(period)
        extra["period_edit_history"] = service.get_period_edit_history(period.id)
    return render_template(
        "product_counter/panel.html",
        **_page_context(
            period=period, stats=stats, is_supervisor_page=is_sup, **extra
        ),
    )


@product_counter_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    """Configuración del módulo: perfiles con rol Supervisor (solo supervisor)."""
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden configurar el módulo.", "warning")
        return redirect(url_for("product_counter.panel"))

    if request.method == "POST":
        if "save_frequency_overrides" in request.form:
            dept_values = {
                key[len("dept:"):]: value
                for key, value in request.form.items()
                if key.startswith("dept:")
            }
            product_values = {
                key[len("product:"):]: value
                for key, value in request.form.items()
                if key.startswith("product:")
            }
            try:
                saved, removed = service.save_frequency_overrides(
                    dept_values, product_values, current_user.code
                )
                flash(
                    f"Frecuencias por departamento/producto actualizadas "
                    f"({saved} guardadas, {removed} eliminadas).",
                    "success",
                )
            except ValueError as exc:
                flash(str(exc), "warning")
            return redirect(url_for("product_counter.settings") + "#frequency")
        if "recount_frequency" in request.form:
            try:
                service.save_recount_frequency(
                    request.form.get("recount_frequency"),
                    current_user.code,
                )
                flash("Frecuencia de reconteo actualizada.", "success")
            except ValueError as exc:
                flash(str(exc), "warning")
        else:
            try:
                service.save_supervisor_profiles(
                    request.form.getlist("supervisor_profiles"),
                    current_user.code,
                )
                flash("Perfiles de supervisor actualizados.", "success")
            except ValueError as exc:
                flash(str(exc), "warning")
        return redirect(url_for("product_counter.settings"))

    view = service.get_settings_view()
    frequency, frequency_days = service.get_recount_frequency()
    by_department, by_product = service.get_frequency_overrides()
    departments = service.list_departments()
    return render_template(
        "product_counter/settings.html",
        **_page_context(
            period=service.get_or_create_active_period(current_user.code),
            is_supervisor_page=True,
            frequency=frequency,
            frequency_days=frequency_days,
            frequency_label=service.FREQUENCY_LABELS[frequency],
            frequency_options=[
                (code, days) for code, days in service.FREQUENCY_DAYS.items()
            ],
            frequency_labels=service.FREQUENCY_LABELS,
            frequency_options_full=service.FREQUENCY_LABELS,
            dept_overrides=by_department,
            product_overrides=by_product,
            departments=departments,
            **view,
        ),
    )


@product_counter_bp.route("/settings/frequency/search")
@login_required
def settings_frequency_search():
    """Buscador de productos para agregar una excepción de frecuencia."""
    if not service.is_supervisor(current_user):
        return {"results": []}, 403
    term = (request.args.get("q") or "").strip()
    rows = service.search_products_for_frequency(term)
    return {
        "results": [
            {
                "code": code,
                "description": description,
                "department": department,
            }
            for code, description, department in rows
        ]
    }


@product_counter_bp.route("/due")
@login_required
def due():
    """Productos que deben volver a contarse según la frecuencia activa."""
    period = service.get_or_create_active_period(current_user.code)
    status_filter = request.args.get("status", "due")
    if status_filter not in service.DUE_FILTER_LABELS:
        status_filter = "due"
    search = (request.args.get("q") or "").strip()
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        page = 1

    rows, stats = service.list_due_products(status_filter, search, page)
    template_name = (
        "product_counter/partials/due_list.html"
        if _is_partial_htmx()
        else "product_counter/due.html"
    )
    return render_template(
        template_name,
        **_page_context(
            period=period,
            rows=rows,
            stats=stats,
            status_filter=status_filter,
            search=search,
            due_filters=service.DUE_FILTER_LABELS,
            due_status_labels=service.DUE_STATUS_LABELS,
            frequency_label=service.FREQUENCY_LABELS[stats["frequency"]],
            due_soon_days=service.DUE_SOON_DAYS,
        ),
    )


@product_counter_bp.route("/due/count/<product_code>")
@login_required
def due_count(product_code):
    """Siempre pide el depósito antes de abrir el conteo del producto."""
    product = Product.query.filter_by(code=product_code).first()
    if product is None:
        flash("No se encontró ese producto.", "warning")
        return redirect(url_for("product_counter.due"))

    # Forzar elección de depósito para evitar mostrar stock de un depósito anterior
    session.pop(STORE_SESSION_KEY, None)
    session[FOCUS_PRODUCT_SESSION_KEY] = product.code
    return redirect(url_for("product_counter.free_inventory"))


@product_counter_bp.route("/period/close", methods=["POST"])
@login_required
def period_close():
    """Cierra el período activo y abre el siguiente (solo supervisor)."""
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden cerrar el período.", "warning")
        return redirect(url_for("product_counter.panel"))

    period = service.get_or_create_active_period(current_user.code)
    try:
        next_period = service.close_period(period, current_user.code)
        flash(
            f"Período {period.name} cerrado. Se abrió {next_period.name}.",
            "success",
        )
    except ValueError as exc:
        flash(str(exc), "warning")
    return redirect(url_for("product_counter.panel"))


@product_counter_bp.route("/period/edit", methods=["POST"])
@login_required
def period_edit():
    """Edita el nombre y las fechas del período abierto (solo supervisor)."""
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden editar el período.", "warning")
        return redirect(url_for("product_counter.panel"))

    period = service.get_or_create_active_period(current_user.code)
    try:
        try:
            date_from = datetime.strptime(
                request.form.get("date_from", ""), "%Y-%m-%d"
            ).date()
            date_to = datetime.strptime(
                request.form.get("date_to", ""), "%Y-%m-%d"
            ).date()
        except ValueError as exc:
            raise ValueError("Indica fechas válidas para el período.") from exc
        service.update_period(
            period,
            request.form.get("name"),
            date_from,
            date_to,
            current_user.code,
        )
        flash("Período actualizado correctamente.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    return redirect(url_for("product_counter.panel"))


# ============================================================================
# Inventario libre (Fase 2)
# ============================================================================

@product_counter_bp.route("/free-inventory")
@login_required
def free_inventory():
    period = service.get_or_create_active_period(current_user.code)

    if request.args.get("reset_store") == "1":
        session.pop(STORE_SESSION_KEY, None)
        session.pop(FOCUS_PRODUCT_SESSION_KEY, None)

    store_code = session.get(STORE_SESSION_KEY)

    # Paso 1: elegir depósito para iniciar el conteo
    if not store_code:
        focus_code = session.get(FOCUS_PRODUCT_SESSION_KEY)
        focus_product_obj = (
            Product.query.filter_by(code=focus_code).first() if focus_code else None
        )
        return render_template(
            "product_counter/free_inventory_select.html",
            **_page_context(
                stores=service.get_stores(),
                focus_product=focus_code,
                focus_product_obj=focus_product_obj,
            ),
        )

    # Paso 2: listado con filtros
    status_filter = request.args.get("status", "all")
    dept_filter = request.args.get("department", "")
    view_user = request.args.get("user", "") or current_user.code
    search = request.args.get("q", "")
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        page = 1

    rows, pagination = service.list_free_inventory(
        period=period,
        store_code=store_code,
        view_user=view_user,
        current_user_code=current_user.code,
        status_filter=status_filter,
        dept_filter=dept_filter,
        search=search,
        page=page,
    )

    draft = service.get_draft_report(current_user.code, period, store_code)
    draft_count = len(service.get_report_counts(draft)) if draft else 0

    query_args = {
        "status": status_filter,
        "department": dept_filter,
        "user": view_user,
        "q": search,
    }

    template_name = (
        "product_counter/partials/free_list.html"
        if _is_partial_htmx()
        else "product_counter/free_inventory.html"
    )
    return render_template(
        template_name,
        **_page_context(
            rows=rows,
            pagination=pagination,
            query_args=query_args,
            departments=service.get_departments(),
            count_users=service.get_count_users(
                period.id, store_code, current_user.code
            ),
            view_user=view_user,
            draft=draft,
            draft_count=draft_count,
            open_product=request.args.get("open_product", ""),
        ),
    )


@product_counter_bp.route("/free-inventory/select-store", methods=["POST"])
@login_required
def free_inventory_select_store():
    store_code = (request.form.get("store_code") or "").strip()
    store = service.get_store(store_code)
    if store is None:
        flash("Selecciona un depósito válido para iniciar el conteo.", "warning")
        return redirect(url_for("product_counter.free_inventory"))
    session[STORE_SESSION_KEY] = store.code
    focus_product = session.pop(FOCUS_PRODUCT_SESSION_KEY, None)
    if focus_product:
        return redirect(
            url_for(
                "product_counter.free_inventory",
                q=focus_product,
                open_product=focus_product,
            )
        )
    return redirect(url_for("product_counter.free_inventory"))


@product_counter_bp.route("/free-inventory/change-store")
@login_required
def free_inventory_change_store():
    session.pop(STORE_SESSION_KEY, None)
    return redirect(url_for("product_counter.free_inventory"))


@product_counter_bp.route("/free-inventory/product/<product_code>")
@login_required
def free_inventory_product(product_code):
    """Detalle de un producto para el modal (HTMX)."""
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    if not store_code:
        return ("", 400)

    from app.models import Product

    product = Product.query.filter_by(code=product_code).first()
    if product is None:
        return ("", 404)

    view_user = request.args.get("user", "") or current_user.code
    effective_user = current_user.code if view_user == "all" else view_user
    editable = effective_user == current_user.code
    row = service.build_row_for_product(
        product, period, store_code, effective_user, editable=editable
    )
    return render_template(
        "product_counter/partials/free_detail.html",
        row=row,
        store=service.get_store(store_code),
        notice=None,
    )


@product_counter_bp.route("/free-inventory/count", methods=["POST"])
@login_required
def free_inventory_count():
    """Guarda el conteo de un producto (HTMX: detalle + fila de lista)."""
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    if not store_code:
        return ("", 400)

    product_code = request.form.get("product_code") or ""
    counted_raw = request.form.get("counted_qty") or ""

    try:
        row = service.save_count(
            current_user.code, period, store_code, product_code, counted_raw
        )
    except ValueError as exc:
        # Reintenta renderizar la fila con el error y el valor anterior
        from app.models import Product

        product = Product.query.filter_by(code=product_code).first()
        if product is None:
            return ("", 400)
        row = service.build_row_for_product(
            product, period, store_code, current_user.code, editable=True,
            error=str(exc),
        )
        return render_template(
            "product_counter/partials/free_count_response.html",
            row=row, store=service.get_store(store_code), notice=None,
        )

    draft = service.get_draft_report(current_user.code, period, store_code)
    draft_count = len(service.get_report_counts(draft)) if draft else 0
    return render_template(
        "product_counter/partials/free_count_response.html",
        row=row,
        store=service.get_store(store_code),
        draft_count=draft_count,
        notice="Conteo guardado.",
    )


@product_counter_bp.route("/free-inventory/count/delete", methods=["POST"])
@login_required
def free_inventory_count_delete():
    """Quita el conteo en borrador de un producto (HTMX)."""
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    if not store_code:
        return ("", 400)

    product_code = request.form.get("product_code") or ""
    try:
        row = service.delete_count(
            current_user.code, period, store_code, product_code
        )
    except ValueError:
        return ("", 400)

    draft = service.get_draft_report(current_user.code, period, store_code)
    draft_count = len(service.get_report_counts(draft)) if draft else 0
    return render_template(
        "product_counter/partials/free_count_response.html",
        row=row,
        store=service.get_store(store_code),
        draft_count=draft_count,
        notice="Conteo quitado.",
    )


@product_counter_bp.route("/free-inventory/summary")
@login_required
def free_inventory_summary():
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    if not store_code:
        flash("Primero selecciona un depósito para iniciar el conteo.", "warning")
        return redirect(url_for("product_counter.free_inventory"))

    draft = service.get_draft_report(current_user.code, period, store_code)
    if draft is None:
        flash("No hay conteos pendientes de enviar.", "info")
        return redirect(url_for("product_counter.free_inventory"))

    summary = service.get_summary_context(draft)
    if summary["total_counted"] == 0:
        flash("Aún no has registrado conteos para enviar.", "info")
        return redirect(url_for("product_counter.free_inventory"))

    return render_template(
        "product_counter/free_inventory_summary.html",
        **_page_context(report=draft, summary=summary),
    )


@product_counter_bp.route("/free-inventory/submit", methods=["POST"])
@login_required
def free_inventory_submit():
    """Envía el reporte al supervisor: operaciones pendientes + PENDING_REVIEW."""
    period = service.get_or_create_active_period(current_user.code)
    store_code = session.get(STORE_SESSION_KEY)
    if not store_code:
        flash("Primero selecciona un depósito para iniciar el conteo.", "warning")
        return redirect(url_for("product_counter.free_inventory"))

    try:
        report = service.submit_report(current_user.code, period, store_code)
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("product_counter.free_inventory_summary"))
    except Exception:
        flash(
            "No se pudieron crear las operaciones de ajuste. "
            "Tus conteos siguen guardados como borrador; intenta de nuevo.",
            "danger",
        )
        return redirect(url_for("product_counter.free_inventory_summary"))

    flash(
        f"Reporte {report.code} enviado a revisión. "
        "Las operaciones de inventario quedaron pendientes de aprobación.",
        "success",
    )
    return redirect(url_for("product_counter.free_inventory"))


# ============================================================================
# Órdenes de inventario (Fase 3)
# ============================================================================

@product_counter_bp.route("/orders")
@login_required
def orders():
    if not service.is_supervisor(current_user):
        return redirect(url_for("product_counter.order_history"))

    period = service.get_or_create_active_period(current_user.code)
    return render_template(
        "product_counter/orders.html",
        **_page_context(
            period=period,
            orders_list=[],
            is_supervisor_page=True,
            show_history=False,
            status_filter="",
            view_all=False,
            search="",
            order_statuses=service.ORDER_STATUS_LABELS_EXTENDED,
            stores=service.get_stores(),
            assignable_users=service.get_users_for_assignment(),
            product_choices=service.search_order_products(),
            departments=service.get_departments(),
        ),
    )


@product_counter_bp.route("/orders/history")
@login_required
def order_history():
    period = service.get_or_create_active_period(current_user.code)
    is_sup = service.is_supervisor(current_user)
    status_filter = request.args.get("status", "")
    # Las órdenes de otros usuarios no son disponibles públicamente.
    # Un contador solo ve aquellas a las que fue asignado o agregado.
    view_all = False
    search = (request.args.get("q") or "").strip()
    period_id = request.args.get("period_id", type=int)
    selected_period = (
        ProductCounterPeriod.query.filter_by(id=period_id).first()
        if period_id
        else None
    )

    orders_list = service.get_orders_for_user(
        selected_period, current_user.code, is_sup, status_filter,
        include_available=view_all,
        search=search,
    )

    template_name = (
        "product_counter/partials/orders_history_list.html"
        if _is_partial_htmx()
        else "product_counter/orders.html"
    )
    return render_template(
        template_name,
        **_page_context(
            period=period,
            orders_list=orders_list,
            is_supervisor_page=is_sup,
            status_filter=status_filter,
            view_all=view_all,
            search=search,
            show_history=True,
            periods=ProductCounterPeriod.query.order_by(
                ProductCounterPeriod.date_from.desc()
            ).all(),
            selected_period_id=period_id,
            selected_period_name=selected_period.name if selected_period else None,
            order_statuses=service.ORDER_STATUS_LABELS_EXTENDED,
            stores=service.get_stores(),
        ),
    )


@product_counter_bp.route("/orders/product-search")
@login_required
def order_product_search():
    return render_template(
        "product_counter/partials/order_product_results.html",
        product_choices=service.search_order_products(
            request.args.get("q", ""),
            request.args.get("department", ""),
        ),
    )


@product_counter_bp.route("/orders/product-search/all")
@login_required
def order_product_search_all():
    """Devuelve todos los códigos filtrados para selección en bloque."""
    items = service.list_order_product_codes(
        request.args.get("q", ""),
        request.args.get("department", ""),
    )
    return {"items": items, "total": len(items)}


@product_counter_bp.route("/orders/create", methods=["POST"])
@login_required
def order_create():
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden crear órdenes.", "warning")
        return redirect(url_for("product_counter.orders"))

    period = service.get_or_create_active_period(current_user.code)
    try:
        order = service.create_order(current_user.code, period, request.form)
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("product_counter.orders"))
    except Exception:
        flash("No se pudo crear la orden.", "danger")
        return redirect(url_for("product_counter.orders"))

    flash(f"Orden {order.code} creada y asignada.", "success")
    return redirect(url_for("product_counter.order_detail", order_id=order.id, created=1))


def _get_accessible_order_or_404(order_id, allow_open_view=False):
    order = service.get_order_or_404(order_id)
    is_sup = service.is_supervisor(current_user)
    allowed = service.user_can_view_order(
        order, current_user.code, is_sup
    ) if allow_open_view else service.user_can_access_order(
        order, current_user.code, is_sup
    )
    if not allowed:
        return None
    return order


@product_counter_bp.route("/orders/<int:order_id>")
@login_required
def order_detail(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))

    is_sup = service.is_supervisor(current_user)
    rows = service.get_order_rows(order, current_user.code, is_sup)
    ready, reason = service.order_ready_to_submit(order)

    return render_template(
        "product_counter/order_detail.html",
        **_page_context(
            order=order,
            rows=rows,
            collaborators=service.get_order_collaborators(order),
            order_status_label=service.ORDER_STATUS_LABELS_EXTENDED.get(
                order.status, order.status
            ),
            ready_to_submit=ready,
            submit_reason=reason,
            can_manage=is_sup,
            can_submit=is_sup or order.assigned_to == current_user.code,
            store=service.get_store(order.store_code),
            assignable_users=service.get_users_for_assignment(),
            departments=service.get_departments(),
            product_choices=service.search_order_products(),
            created_just_now=request.args.get("created") == "1",
        ),
    )


@product_counter_bp.route("/orders/<int:order_id>/print")
@login_required
def order_print(order_id):
    order = service.get_order_or_404(order_id)
    if not service.user_can_access_order(
        order, current_user.code, service.is_supervisor(current_user)
    ):
        return ("", 404)

    items = (
        ProductCounterOrderItem.query.filter_by(order_id=order.id)
        .order_by(ProductCounterOrderItem.product_code)
        .all()
    )
    product_codes = [item.product_code for item in items]
    products = {
        product.code: product
        for product in Product.query.filter(Product.code.in_(product_codes or [""])).all()
    }
    return render_template(
        "product_counter/order_print.html",
        order=order,
        period=db.session.get(ProductCounterPeriod, order.period_id),
        store=service.get_store(order.store_code),
        assigned_user=db.session.get(User, order.assigned_to),
        created_by_user=db.session.get(User, order.created_by),
        collaborators=service.get_order_collaborators(order),
        order_status_label=service.ORDER_STATUS_LABELS_EXTENDED.get(
            order.status, order.status
        ),
        units=service.get_unit_map(product_codes),
        items=items,
        products=products,
    )


@product_counter_bp.route("/orders/<int:order_id>/collaborate", methods=["POST"])
@login_required
def order_join(order_id):
    order = service.get_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if service.is_supervisor(current_user):
        flash("El supervisor ya tiene acceso a todas las órdenes.", "info")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))
    try:
        service.join_order(order, current_user.code)
        flash(f"Te uniste a la orden {order.code}.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo agregar la colaboración.", "danger")
    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route("/orders/<int:order_id>/count", methods=["POST"])
@login_required
def order_count(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        return ("", 403)

    is_sup = service.is_supervisor(current_user)
    product_code = request.form.get("product_code") or ""
    counted_raw = request.form.get("counted_qty") or ""
    observation = request.form.get("observation") or ""
    save_and_next = request.form.get("action") == "next"

    try:
        saved_row = service.save_order_count(
            order, current_user.code, product_code, counted_raw, observation
        )
    except ValueError as exc:
        rows = service.get_order_rows(order, current_user.code, is_sup)
        saved_row = next((r for r in rows if r["product"].code == product_code), None)
        if saved_row is None:
            return ("", 400)
        saved_row["error"] = str(exc)

    if saved_row is None:
        return ("", 400)

    all_rows = service.get_order_rows(order, current_user.code, is_sup)
    counted_items = sum(1 for r in all_rows if r["item"].status == "COUNTED")
    total_items = len(all_rows)
    ready, reason = service.order_ready_to_submit(order)
    store = service.get_store(order.store_code)

    detail_row = saved_row
    close_after = not saved_row.get("error")
    notice_msg = "Conteo guardado." if not saved_row.get("error") else None
    next_code = _find_next_pending_code(all_rows, product_code)

    if save_and_next and not saved_row.get("error") and next_code:
        next_row = next((r for r in all_rows if r["product"].code == next_code), None)
        if next_row is not None:
            detail_row = next_row
            close_after = False
            notice_msg = f"Guardado {product_code}. Siguiente pendiente:"
            next_code = _find_next_pending_code(all_rows, next_row["product"].code)

    return render_template(
        "product_counter/partials/order_count_response.html",
        row=saved_row,
        detail_row=detail_row,
        order=order,
        can_manage=is_sup,
        can_submit=is_sup or order.assigned_to == current_user.code,
        store=store,
        next_product_code=next_code,
        close_after_save=close_after,
        counted_items=counted_items,
        total_items=total_items,
        ready_to_submit=ready,
        submit_reason=reason,
        notice=notice_msg,
    )


@product_counter_bp.route("/orders/<int:order_id>/products/<product_code>")
@login_required
def order_product_detail(order_id, product_code):
    """Devuelve el panel táctil de un producto de una orden (HTMX)."""
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        return ("", 403)

    is_sup = service.is_supervisor(current_user)
    rows = service.get_order_rows(order, current_user.code, is_sup)
    row = next((item for item in rows if item["product"].code == product_code), None)
    if row is None:
        return ("Producto no encontrado en la orden.", 404)
    return render_template(
        "product_counter/partials/order_count_detail.html",
        row=row,
        order=order,
        can_manage=is_sup,
        store=service.get_store(order.store_code),
        next_product_code=_find_next_pending_code(rows, product_code),
        close_after_save=False,
    )


@product_counter_bp.route("/orders/<int:order_id>/products", methods=["POST"])
@login_required
def order_add_products(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden agregar productos.", "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))

    try:
        added = service.add_order_products(
            order, current_user.code, request.form.get("products")
        )
        flash(f"{added} producto(s) agregado(s) a la orden.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudieron agregar los productos.", "danger")

    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route(
    "/orders/<int:order_id>/products/<product_code>/remove", methods=["POST"]
)
@login_required
def order_remove_product(order_id, product_code):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        return ("", 404)
    if not service.is_supervisor(current_user):
        flash("Solo el supervisor puede editar los productos de la orden.", "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))

    try:
        removed = service.remove_order_product(order, product_code)
        flash(f"Se quitó el producto {removed} de la orden.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo quitar el producto de la orden.", "danger")
    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route("/orders/<int:order_id>/collaborators", methods=["POST"])
@login_required
def order_add_collaborator(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden agregar colaboradores.", "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))

    try:
        service.add_order_collaborator(
            order, current_user.code, request.form.get("collaborator")
        )
        flash("Colaborador agregado.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo agregar el colaborador.", "danger")

    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route("/orders/<int:order_id>/edit", methods=["POST"])
@login_required
def order_edit(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden editar la orden.", "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))
    try:
        service.update_order_name(order, request.form.get("name"))
        flash("Nombre de la orden actualizado.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo actualizar la orden.", "danger")
    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route(
    "/orders/<int:order_id>/collaborators/<collaborator_code>/remove",
    methods=["POST"],
)
@login_required
def order_remove_collaborator(order_id, collaborator_code):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden quitar colaboradores.", "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))
    try:
        service.remove_order_collaborator(order, collaborator_code)
        flash("Colaborador quitado de la orden.", "success")
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo quitar el colaborador.", "danger")
    return redirect(url_for("product_counter.order_detail", order_id=order.id))


@product_counter_bp.route("/orders/<int:order_id>/submit", methods=["POST"])
@login_required
def order_submit(order_id):
    order = _get_accessible_order_or_404(order_id)
    if order is None:
        flash("Orden no encontrada o sin acceso.", "warning")
        return redirect(url_for("product_counter.order_history"))
    if not (
        service.is_supervisor(current_user)
        or order.assigned_to == current_user.code
    ):
        flash(
            "Solo el contador asignado o un supervisor puede enviar esta orden.",
            "warning",
        )
        return redirect(url_for("product_counter.order_detail", order_id=order.id))

    try:
        report = service.submit_order(order, current_user.code)
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("product_counter.order_detail", order_id=order.id))
    except Exception:
        flash(
            "No se pudieron crear las operaciones de ajuste. "
            "Los conteos siguen guardados; intenta de nuevo.",
            "danger",
        )
        return redirect(url_for("product_counter.order_detail", order_id=order.id))

    flash(
        f"Orden {order.code} enviada (reporte {report.code}) a revisión.",
        "success",
    )
    return redirect(url_for("product_counter.order_history"))


# ============================================================================
# Conflictos (Fase 3)
# ============================================================================

@product_counter_bp.route("/conflicts")
@login_required
def conflicts():
    period = service.get_or_create_active_period(current_user.code)
    is_sup = service.is_supervisor(current_user)
    status_filter = request.args.get("status", "")

    conflicts_list = service.get_conflicts_for_user(
        period, current_user.code, is_sup, status_filter
    )

    return render_template(
        "product_counter/conflicts.html",
        **_page_context(
            period=period,
            conflicts_list=conflicts_list,
            is_supervisor_page=is_sup,
            status_filter=status_filter,
            conflict_statuses=service.CONFLICT_STATUS_LABELS,
            conflict_counts=service.get_conflict_status_counts(
                period, current_user.code, is_sup
            ),
        ),
    )


@product_counter_bp.route(
    "/conflicts/<int:conflict_id>/recount", methods=["GET", "POST"]
)
@login_required
def conflict_recount(conflict_id):
    conflict = db.session.get(ProductCounterConflict, conflict_id)
    if conflict is None:
        flash("Conflicto no encontrado.", "warning")
        return redirect(url_for("product_counter.conflicts"))
    order = service.get_order_or_404(conflict.order_id)
    if not service.user_can_access_order(
        order, current_user.code, service.is_supervisor(current_user)
    ):
        flash("No tienes acceso a esta orden.", "warning")
        return redirect(url_for("product_counter.order_history"))

    if request.method == "POST":
        try:
            service.resolve_conflict(
                conflict, current_user.code, request.form.get("resolved_qty")
            )
            flash(
                f"Reconteo oficial registrado para {conflict.product_code}.",
                "success",
            )
            return redirect(
                url_for("product_counter.order_detail", order_id=order.id)
            )
        except ValueError as exc:
            flash(str(exc), "warning")
        except Exception:
            flash("No se pudo guardar el reconteo.", "danger")

    context = service.get_conflict_detail(conflict)
    return render_template(
        "product_counter/conflict_recount.html",
        **_page_context(
            **context,
            is_open=conflict.status == service.CONFLICT_OPEN,
            error=None,
        ),
    )


@product_counter_bp.route("/conflicts/<int:conflict_id>/resolve", methods=["POST"])
@login_required
def conflict_resolve(conflict_id):
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden resolver conflictos.", "warning")
        return redirect(url_for("product_counter.conflicts"))

    conflict = db.session.get(ProductCounterConflict, conflict_id)
    if conflict is None:
        flash("Conflicto no encontrado.", "warning")
        return redirect(url_for("product_counter.conflicts"))

    try:
        service.resolve_conflict(
            conflict, current_user.code, request.form.get("resolved_qty")
        )
        flash(
            f"Conflicto de {conflict.product_code} resuelto "
            f"con cantidad {request.form.get('resolved_qty')}.",
            "success",
        )
    except ValueError as exc:
        flash(str(exc), "warning")
    except Exception:
        flash("No se pudo resolver el conflicto.", "danger")

    return redirect(url_for("product_counter.conflicts"))


# ============================================================================
# Reportes y aprobación del supervisor (Fase 4)
# ============================================================================

@product_counter_bp.route("/reports")
@login_required
def reports():
    period = service.get_or_create_active_period(current_user.code)
    is_sup = service.is_supervisor(current_user)
    status_filter = request.args.get("status", "")
    reports_list = service.get_reports_for_user(
        period, current_user.code, is_sup, status_filter
    )
    return render_template(
        "product_counter/reports.html",
        **_page_context(
            period=period,
            reports_list=reports_list,
            is_supervisor_page=is_sup,
            status_filter=status_filter,
            report_statuses=service.REPORT_STATUS_LABELS,
            status_counts=service.get_report_status_counts(
                period, current_user.code, is_sup
            ),
        ),
    )


def _get_accessible_report_or_none(report_id):
    report = service.get_report_or_404(report_id)
    if not service.user_can_access_report(
        report, current_user.code, service.is_supervisor(current_user)
    ):
        return None
    return report


@product_counter_bp.route("/reports/<int:report_id>")
@login_required
def report_detail(report_id):
    report = _get_accessible_report_or_none(report_id)
    if report is None:
        flash("Reporte no encontrado o sin acceso.", "warning")
        return redirect(url_for("product_counter.reports"))

    return render_template(
        "product_counter/report_detail.html",
        **_page_context(
            **service.get_report_detail(report),
            can_review=service.is_supervisor(current_user),
            status_label=service.REPORT_STATUS_LABELS.get(
                report.status, report.status
            ),
        ),
    )


@product_counter_bp.route("/reports/<int:report_id>/approve", methods=["POST"])
@login_required
def report_approve(report_id):
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden aprobar reportes.", "warning")
        return redirect(url_for("product_counter.reports"))

    report = service.get_report_or_404(report_id)
    if report is None:
        flash("Reporte no encontrado.", "warning")
        return redirect(url_for("product_counter.reports"))

    try:
        report = service.approve_report(report, current_user.code)
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(
            url_for("product_counter.report_detail", report_id=report.id)
        )
    except Exception:
        flash(
            "No se pudo completar la aprobación en Chyrstal. "
            "El reporte se mantiene pendiente; verifica las operaciones antes de reintentar.",
            "danger",
        )
        return redirect(
            url_for("product_counter.report_detail", report_id=report.id)
        )

    flash(f"Reporte {report.code} aprobado y aplicado en Chyrstal.", "success")
    return redirect(
        url_for("product_counter.report_detail", report_id=report.id)
    )


@product_counter_bp.route("/reports/<int:report_id>/return", methods=["POST"])
@login_required
def report_return(report_id):
    if not service.is_supervisor(current_user):
        flash("Solo los supervisores pueden devolver reportes.", "warning")
        return redirect(url_for("product_counter.reports"))
    report = service.get_report_or_404(report_id)
    if report is None:
        flash("Reporte no encontrado.", "warning")
        return redirect(url_for("product_counter.reports"))
    try:
        report = service.return_report(
            report, current_user.code, request.form.get("return_reason")
        )
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("product_counter.report_detail", report_id=report.id))
    except Exception:
        db.session.rollback()
        flash("No se pudo devolver el reporte.", "danger")
        return redirect(url_for("product_counter.report_detail", report_id=report.id))
    flash(f"Reporte {report.code} devuelto con observaciones.", "warning")
    return redirect(url_for("product_counter.report_detail", report_id=report.id))


@product_counter_bp.route("/reports/<int:report_id>/pdf")
@login_required
def report_pdf(report_id):
    report = _get_accessible_report_or_none(report_id)
    if report is None:
        return ("Reporte no encontrado o sin acceso.", 404)

    context = service.get_report_detail(report)
    context.update(
        {
            "title": f"Reporte de inventario {report.code}",
            "now": datetime.now,
            "status_label": service.REPORT_STATUS_LABELS.get(
                report.status, report.status
            ),
        }
    )
    try:
        pdf = render_pdf(
            "product_counter/report_pdf.html",
            context,
            paper_format="Letter",
            orientation="Portrait",
        )
    except RuntimeError as exc:
        if "wkhtmltopdf" not in str(exc).lower():
            return ("No se pudo generar el PDF del reporte.", 500)
        try:
            pdf = render_report_pdf(context)
        except Exception:
            return ("No se pudo generar el PDF del reporte.", 500)
    except Exception:
        return ("No se pudo generar el PDF del reporte.", 500)

    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"inline; filename={report.code}.pdf"},
    )


# ============================================================================
# Historial (stub hasta la Fase 5)
# ============================================================================

@product_counter_bp.route("/history")
@login_required
def history():
    active_period = service.get_or_create_active_period(current_user.code)
    is_sup = service.is_supervisor(current_user)
    try:
        period_id = max(int(request.args.get("period", active_period.id)), 1)
        page = max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        period_id, page = active_period.id, 1
    period = db.session.get(ProductCounterPeriod, period_id)
    if period is None:
        period = active_period
        period_id = period.id
    stores = service.get_stores()
    store_code = (request.args.get("store") or session.get(STORE_SESSION_KEY) or "").strip()
    if not service.get_store(store_code) and stores:
        store_code = stores[0].code
    raw_user = request.args.get("user")
    user_filter = "" if raw_user == "all" else (raw_user or current_user.code)
    status_filter = (request.args.get("status") or "").strip()
    department = (request.args.get("department") or "").strip()
    search = (request.args.get("q") or "").strip()
    rows, pagination, total_products, counted_total = service.get_product_history(
        period_id, store_code, user_filter, status_filter, department, search, page
    )
    count_users = service.get_count_users(period_id, store_code, current_user.code)
    template_name = (
        "product_counter/partials/history_products_list.html"
        if _is_partial_htmx()
        else "product_counter/history_products.html"
    )
    return render_template(
        template_name,
        **_page_context(
            period=period, rows=rows, pagination=pagination,
            total_products=total_products, counted_total=counted_total,
            pending_total=max(total_products - counted_total, 0),
            periods=ProductCounterPeriod.query.order_by(
                ProductCounterPeriod.date_from.desc()
            ).all(),
            stores=stores, count_users=count_users,
            selected_period=period_id, selected_store=store_code,
            selected_user=user_filter or "all", status_filter=status_filter,
            department=department, search=search, departments=service.get_departments(),
            is_supervisor_page=is_sup,
        ),
    )


@product_counter_bp.route("/history/product/<product_code>")
@login_required
def product_history_detail(product_code):
    active_period = service.get_or_create_active_period(current_user.code)
    try:
        period_id = max(int(request.args.get("period", active_period.id)), 1)
    except (TypeError, ValueError):
        period_id = active_period.id
    period = db.session.get(service.ProductCounterPeriod, period_id) or active_period
    store_code = (request.args.get("store") or session.get(STORE_SESSION_KEY) or "").strip()
    user_filter = request.args.get("user", "all")
    product, entries, unit = service.get_product_count_history(
        product_code, period.id, store_code,
        "" if user_filter == "all" else user_filter,
    )
    if product is None:
        flash("Producto no encontrado.", "warning")
        return redirect(url_for("product_counter.history"))
    return render_template(
        "product_counter/product_history_detail.html",
        **_page_context(
            product=product, entries=entries, unit=unit, period=period,
            store=service.get_store(store_code), user_filter=user_filter,
        ),
    )


@product_counter_bp.route("/history/reports")
@login_required
def history_reports():
    is_sup = service.is_supervisor(current_user)
    try:
        period_id = max(int(request.args.get("period", "") or 0), 0)
        page = max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        period_id, page = 0, 1
    store_code = (request.args.get("store") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    entries, pagination, periods, stores = service.get_report_history(
        current_user.code, is_sup, period_id=period_id,
        store_code=store_code, status_filter=status_filter, page=page,
    )
    return render_template(
        "product_counter/history.html",
        **_page_context(
            entries=entries, pagination=pagination, periods=periods,
            stores=stores, selected_period=period_id, selected_store=store_code,
            status_filter=status_filter, is_supervisor_page=is_sup,
            report_statuses=service.REPORT_STATUS_LABELS,
        ),
    )
