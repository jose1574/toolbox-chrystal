from calendar import monthrange
from datetime import date, datetime, timedelta
import re
import uuid

from sqlalchemy import func, or_, text

from app import db
from app.models import (
    Department,
    InventoryOperation,
    Product,
    Profile,
    ProductCounterConflict,
    ProductCounterCount,
    ProductCounterFrequency,
    ProductCounterOrder,
    ProductCounterOrderCollaborator,
    ProductCounterOrderItem,
    ProductCounterPeriod,
    ProductCounterPeriodEdit,
    ProductCounterReport,
    ProductCounterSettings,
    ProductsStock,
    ProductsUnit,
    Store,
    Tax,
    Unit,
    User,
)

# Estados de reporte
REPORT_DRAFT = "DRAFT"
REPORT_PENDING_REVIEW = "PENDING_REVIEW"
REPORT_APPROVED = "APPROVED"
REPORT_RETURNED = "RETURNED"
REPORT_CONFLICT = "CONFLICT"

REPORT_STATUS_LABELS = {
    REPORT_DRAFT: "Borrador",
    REPORT_PENDING_REVIEW: "Por revisar",
    REPORT_APPROVED: "Aprobado",
    REPORT_RETURNED: "Devuelto",
    REPORT_CONFLICT: "En conflicto",
}

ORDER_STATUS_LABELS = {
    "PENDING": "Pendiente",
    "IN_PROGRESS": "En curso",
    "COMPLETED": "Completada",
}

PRODUCT_ACTIVE_STATUS = "01"

MONTH_NAMES_ES = [
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]

FREE_PAGE_SIZE = 50

# Frecuencia con la que cada producto vuelve a estar "por contar"
FREQUENCY_LABELS = {
    "WEEKLY": "Semanal",
    "MONTHLY": "Mensual",
    "QUARTERLY": "Trimestral",
    "ANNUAL": "Anual",
}
FREQUENCY_DAYS = {
    "WEEKLY": 7,
    "MONTHLY": 30,
    "QUARTERLY": 90,
    "ANNUAL": 365,
}
# Días de anticipación con los que un producto pasa a "por vencer"
DUE_SOON_DAYS = 7

DUE_STATUS_LABELS = {
    "never": "Nunca contado",
    "overdue": "Vencido",
    "soon": "Por vencer",
    "ok": "Al día",
}
DUE_FILTER_LABELS = {
    "due": "Por contar",
    "never": "Nunca contados",
    "soon": "Cercanos",
    "ok": "Al día",
    "": "Todos",
}


# ============================================================================
# Configuración, roles y período
# ============================================================================

def get_settings():
    return ProductCounterSettings.get_or_create_default()


def is_supervisor(user):
    """Determina si el usuario tiene rol Supervisor según su perfil ERP."""
    if user is None:
        return False
    settings = get_settings()
    profile_code = (user.profile or "").strip().upper()
    if not profile_code:
        return False
    return profile_code in settings.supervisor_profiles_list


def role_label(user):
    return "Supervisor" if is_supervisor(user) else "Contador"


def get_settings_view():
    """Datos para la pantalla de configuración: perfiles ERP y sus usuarios."""
    settings = get_settings()
    selected = set(settings.supervisor_profiles_list)

    active_users = (
        User.query.filter(User.status == "01").order_by(User.code).all()
    )
    users_by_profile = {}
    for user in active_users:
        key = (user.profile or "").strip().upper()
        users_by_profile.setdefault(key, []).append(user)

    rows = []
    seen = set()
    for profile in Profile.query.order_by(Profile.code).all():
        key = (profile.code or "").strip().upper()
        seen.add(key)
        rows.append(
            {
                "code": key,
                "description": profile.description or key,
                "users": users_by_profile.get(key, []),
                "selected": key in selected,
            }
        )

    # Perfiles supervisores que ya no existen en el ERP: se muestran igual
    # para que el usuario pueda quitarlos.
    for key in sorted(selected - seen):
        rows.append(
            {
                "code": key,
                "description": "(perfil no encontrado en el ERP)",
                "users": users_by_profile.get(key, []),
                "selected": True,
            }
        )

    supervisor_users = [
        user
        for row in rows
        if row["selected"]
        for user in row["users"]
    ]
    supervisor_users.sort(key=lambda u: u.code)

    return {
        "settings": settings,
        "profile_rows": rows,
        "supervisor_users": supervisor_users,
        "supervisor_profile_count": len(selected),
    }


def save_supervisor_profiles(profile_codes, user_code):
    """Guarda los perfiles que otorgan rol Supervisor."""
    cleaned = sorted(
        {
            str(code).strip().upper()
            for code in (profile_codes or [])
            if str(code).strip()
        }
    )
    if not cleaned:
        raise ValueError("Selecciona al menos un perfil de supervisor.")

    settings = get_settings()
    settings.supervisor_profiles_list = cleaned
    settings.updated_by = user_code
    settings.updated_at = datetime.utcnow()
    db.session.commit()
    return cleaned


def get_recount_frequency():
    """(código, días) de la frecuencia de reconteo activa."""
    settings = get_settings()
    code = (settings.recount_frequency or "MONTHLY").strip().upper()
    if code not in FREQUENCY_DAYS:
        code = "MONTHLY"
    return code, FREQUENCY_DAYS[code]


def save_recount_frequency(frequency, user_code):
    """Guarda la frecuencia con la que cada producto vuelve a estar por contar."""
    code = (frequency or "").strip().upper()
    if code not in FREQUENCY_DAYS:
        raise ValueError("Frecuencia no válida.")
    settings = get_settings()
    settings.recount_frequency = code
    settings.updated_by = user_code
    settings.updated_at = datetime.utcnow()
    db.session.commit()
    return code


# ============================================================================
# Excepciones de frecuencia (por departamento y por producto)
# ============================================================================

def get_frequency_overrides():
    """(dept_code -> frecuencia, product_code -> frecuencia) con excepciones."""
    by_department = {}
    by_product = {}
    for row in ProductCounterFrequency.query.all():
        key = (row.scope_code or "").strip().upper()
        if not key:
            continue
        if row.scope == ProductCounterFrequency.SCOPE_DEPARTMENT:
            by_department[key] = row.frequency
        elif row.scope == ProductCounterFrequency.SCOPE_PRODUCT:
            by_product[key] = row.frequency
    return by_department, by_product


def resolve_frequency(
    product_code, department_code, by_department, by_product, default_code
):
    """Frecuencia efectiva: producto > departamento > global."""
    product_key = (product_code or "").strip().upper()
    department_key = (department_code or "").strip().upper()
    code = by_product.get(product_key) or by_department.get(department_key)
    code = (code or default_code or "MONTHLY").strip().upper()
    if code not in FREQUENCY_DAYS:
        code = "MONTHLY"
    return code, FREQUENCY_DAYS[code]


def save_frequency_overrides(dept_values, product_values, user_code):
    """Guarda las excepciones enviadas en el formulario de configuración.

    Valores vacíos eliminan la excepción (el producto/departamento vuelve
    a heredar la frecuencia global).
    """
    saved = 0
    removed = 0
    entries = []
    for scope, values in (
        (ProductCounterFrequency.SCOPE_DEPARTMENT, dept_values or {}),
        (ProductCounterFrequency.SCOPE_PRODUCT, product_values or {}),
    ):
        for raw_code, raw_freq in values.items():
            code = str(raw_code).strip().upper()
            freq = str(raw_freq or "").strip().upper()
            if not code:
                continue
            if freq and freq not in FREQUENCY_DAYS:
                raise ValueError(f"Frecuencia no válida: {freq}.")
            entries.append((scope, code, freq))

    for scope, code, freq in entries:
        row = ProductCounterFrequency.query.filter_by(
            scope=scope, scope_code=code
        ).first()
        if not freq:
            if row is not None:
                db.session.delete(row)
                removed += 1
            continue
        if row is None:
            row = ProductCounterFrequency(scope=scope, scope_code=code)
            db.session.add(row)
            saved += 1
        row.frequency = freq
        row.updated_by = user_code
        row.updated_at = datetime.utcnow()

    db.session.commit()
    return saved, removed


def list_departments():
    """Departamentos activos [(código, nombre)] para el formulario."""
    return [
        (row.code, row.description)
        for row in Department.query.order_by(Department.description).all()
    ]


def search_products_for_frequency(term, limit=15):
    """Busca productos activos para agregar una excepción de frecuencia."""
    term = (term or "").strip()
    if not term:
        return []
    like = f"%{term}%"
    return (
        db.session.query(Product.code, Product.description, Product.department)
        .filter(
            Product.status == PRODUCT_ACTIVE_STATUS,
            or_(Product.code.ilike(like), Product.description.ilike(like)),
        )
        .order_by(Product.description)
        .limit(limit)
        .all()
    )


# ============================================================================
# Productos por contar (ciclo de reconteo)
# ============================================================================

def _last_counts_subquery():
    """Último conteo registrado por producto (cualquier período/usuario)."""
    return (
        db.session.query(
            ProductCounterCount.product_code.label("product_code"),
            func.max(ProductCounterCount.count_date).label("last_count"),
        )
        .group_by(ProductCounterCount.product_code)
        .subquery()
    )


def _due_status(last_count, days, today):
    """Estado de reconteo de un producto según su último conteo."""
    if last_count is None:
        return "never", None
    counted_on = (
        last_count.date() if isinstance(last_count, datetime) else last_count
    )
    due_date = counted_on + timedelta(days=days)
    if due_date < today:
        return "overdue", due_date
    if due_date < today + timedelta(days=DUE_SOON_DAYS):
        return "soon", due_date
    return "ok", due_date


def _due_rows():
    """Filas ligeras (código, nombre, departamento, último conteo) de los activos."""
    last = _last_counts_subquery()
    return (
        db.session.query(
            Product.code,
            Product.description,
            Product.department,
            last.c.last_count,
        )
        .outerjoin(last, last.c.product_code == Product.code)
        .filter(Product.status == PRODUCT_ACTIVE_STATUS)
        .all()
    )


def _due_context():
    """(código global, días globales, excepciones dept, excepciones producto)."""
    freq, days = get_recount_frequency()
    by_department, by_product = get_frequency_overrides()
    return freq, days, by_department, by_product


def get_due_stats():
    """Conteo de productos por estado de reconteo (con excepciones)."""
    freq, days, by_department, by_product = _due_context()
    default_days = days
    today = date.today()
    stats = {"never": 0, "overdue": 0, "soon": 0, "ok": 0}
    for _code, _description, department, last_count in _due_rows():
        _freq_code, eff_days = resolve_frequency(
            _code, department, by_department, by_product, freq
        )
        status, _due = _due_status(last_count, eff_days, today)
        stats[status] += 1
    stats["due_total"] = stats["never"] + stats["overdue"]
    stats["frequency"] = freq
    stats["frequency_days"] = default_days
    stats["dept_overrides"] = len(by_department)
    stats["product_overrides"] = len(by_product)
    stats["has_overrides"] = bool(by_department or by_product)
    return stats


def list_due_products(status_filter="", search="", page=1, page_size=FREE_PAGE_SIZE):
    """Lista paginada de productos por contar con sus estadísticas.

    status_filter: "due" (nunca contado + vencido), "soon", "ok" o "" (todos).
    """
    freq, days, by_department, by_product = _due_context()
    today = date.today()
    term = (search or "").strip().lower()

    stats = {"never": 0, "overdue": 0, "soon": 0, "ok": 0}
    items = []
    for code, description, department, last_count in _due_rows():
        freq_code, eff_days = resolve_frequency(
            code, department, by_department, by_product, freq
        )
        status, due_date = _due_status(last_count, eff_days, today)
        stats[status] += 1

        if status_filter == "due" and status not in ("never", "overdue"):
            continue
        if status_filter == "never" and status != "never":
            continue
        if status_filter == "soon" and status != "soon":
            continue
        if status_filter == "ok" and status != "ok":
            continue
        if term and term not in (code or "").lower() and term not in (
            description or ""
        ).lower():
            continue

        override = "none"
        if (code or "").strip().upper() in by_product:
            override = "product"
        elif (department or "").strip().upper() in by_department:
            override = "department"

        items.append(
            {
                "code": code,
                "description": description,
                "department": department,
                "frequency": freq_code,
                "frequency_label": FREQUENCY_LABELS.get(freq_code, freq_code),
                "frequency_days": eff_days,
                "override": override,
                "last_count": (
                    last_count.date()
                    if isinstance(last_count, datetime)
                    else last_count
                ),
                "due_date": due_date,
                "days_left": (due_date - today).days if due_date else None,
                "status": status,
                "status_label": DUE_STATUS_LABELS[status],
            }
        )

    order = {"never": 0, "overdue": 1, "soon": 2, "ok": 3}
    items.sort(
        key=lambda row: (
            order[row["status"]],
            row["due_date"] or date.min,
            (row["description"] or "").lower(),
        )
    )

    total = len(items)
    pages = max((total + page_size - 1) // page_size, 1)
    page = min(max(page, 1), pages)
    start = (page - 1) * page_size

    stats.update(
        {
            "due_total": stats["never"] + stats["overdue"],
            "frequency": freq,
            "frequency_days": days,
            "dept_overrides": len(by_department),
            "product_overrides": len(by_product),
            "has_overrides": bool(by_department or by_product),
            "total": total,
            "page": page,
            "pages": pages,
        }
    )
    return items[start:start + page_size], stats


def get_or_create_active_period(user_code=None):
    """Devuelve el período abierto que contiene hoy; lo crea si no existe."""
    today = date.today()
    period = (
        ProductCounterPeriod.query.filter(
            ProductCounterPeriod.status == "OPEN",
            ProductCounterPeriod.date_from <= today,
            ProductCounterPeriod.date_to >= today,
        )
        .order_by(ProductCounterPeriod.id.desc())
        .first()
    )
    if period is not None:
        return period

    # Un cierre anticipado abre el período siguiente (aún no contiene hoy):
    # se trabaja en él en lugar de recrear el mes actual.
    period = (
        ProductCounterPeriod.query.filter(ProductCounterPeriod.status == "OPEN")
        .order_by(ProductCounterPeriod.date_from.asc())
        .first()
    )
    if period is not None:
        return period

    _, last_day = monthrange(today.year, today.month)
    period = ProductCounterPeriod(
        name=f"{MONTH_NAMES_ES[today.month]} {today.year}",
        date_from=date(today.year, today.month, 1),
        date_to=date(today.year, today.month, last_day),
        status="OPEN",
        created_by=user_code,
    )
    db.session.add(period)
    db.session.commit()
    return period


def get_period_summary(period):
    """Resumen del período para el modal de cierre (supervisor)."""
    open_orders = (
        db.session.query(func.count(ProductCounterOrder.id))
        .filter(
            ProductCounterOrder.period_id == period.id,
            ProductCounterOrder.status.in_(["PENDING", "IN_PROGRESS", "SUBMITTED"]),
        )
        .scalar()
        or 0
    )
    open_conflicts = (
        db.session.query(func.count(ProductCounterConflict.id))
        .join(
            ProductCounterOrder,
            ProductCounterConflict.order_id == ProductCounterOrder.id,
        )
        .filter(
            ProductCounterOrder.period_id == period.id,
            ProductCounterConflict.status == CONFLICT_OPEN,
        )
        .scalar()
        or 0
    )
    return {
        "counts": ProductCounterCount.query.filter_by(period_id=period.id).count(),
        "pending_reports": ProductCounterReport.query.filter_by(
            period_id=period.id, status=REPORT_PENDING_REVIEW
        ).count(),
        "returned_reports": ProductCounterReport.query.filter_by(
            period_id=period.id, status=REPORT_RETURNED
        ).count(),
        "draft_reports": ProductCounterReport.query.filter_by(
            period_id=period.id, status=REPORT_DRAFT
        ).count(),
        "open_orders": open_orders,
        "open_conflicts": open_conflicts,
    }


def next_period_after(period):
    """Período que se abriría al cerrar el dado (siguiente mes calendario)."""
    next_from = period.date_to + timedelta(days=1)
    if next_from.day != 1:
        if next_from.month == 12:
            next_from = date(next_from.year + 1, 1, 1)
        else:
            next_from = date(next_from.year, next_from.month + 1, 1)
    _, last_day = monthrange(next_from.year, next_from.month)
    return {
        "name": f"{MONTH_NAMES_ES[next_from.month]} {next_from.year}",
        "date_from": date(next_from.year, next_from.month, 1),
        "date_to": date(next_from.year, next_from.month, last_day),
    }


def update_period(period, name, date_from, date_to, user_code):
    """Edita manualmente el período abierto (nombre y rango de fechas).

    Reglas:
      * solo períodos OPEN;
      * fecha final >= fecha inicial;
      * el rango no puede solaparse con otro período abierto;
      * si el rango ya no contiene hoy, el período sigue siendo el activo
        (no se crea uno nuevo mientras exista algún OPEN).
    """
    if period is None:
        raise ValueError("No hay período para editar.")
    if period.status != "OPEN":
        raise ValueError("Solo se puede editar un período abierto.")

    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("El nombre del período es obligatorio.")
    if len(clean_name) > 100:
        raise ValueError("El nombre no puede superar los 100 caracteres.")

    if date_from is None or date_to is None:
        raise ValueError("Indica ambas fechas del período.")
    if date_to < date_from:
        raise ValueError("La fecha final no puede ser anterior a la inicial.")

    count_bounds = db.session.query(
        func.min(ProductCounterCount.count_date),
        func.max(ProductCounterCount.count_date),
    ).filter(ProductCounterCount.period_id == period.id).first()
    first_count = count_bounds[0].date() if count_bounds and count_bounds[0] else None
    last_count = count_bounds[1].date() if count_bounds and count_bounds[1] else None
    if first_count and date_from > first_count:
        raise ValueError(
            "La fecha inicial no puede ser posterior a conteos ya registrados "
            f"(el primero es del {first_count.strftime('%d/%m/%Y')})."
        )
    if last_count and date_to < last_count:
        raise ValueError(
            "La fecha final no puede ser anterior a conteos ya registrados "
            f"(el último es del {last_count.strftime('%d/%m/%Y')})."
        )

    conflict = (
        ProductCounterPeriod.query.filter(
            ProductCounterPeriod.status == "OPEN",
            ProductCounterPeriod.id != period.id,
            ProductCounterPeriod.date_from <= date_to,
            ProductCounterPeriod.date_to >= date_from,
        )
        .first()
    )
    if conflict is not None:
        raise ValueError(
            f"El rango se solapa con el período abierto «{conflict.name}» "
            f"({conflict.date_from.strftime('%d/%m/%Y')} – "
            f"{conflict.date_to.strftime('%d/%m/%Y')})."
        )

    changed = (
        period.name != clean_name
        or period.date_from != date_from
        or period.date_to != date_to
    )
    if not changed:
        return False

    db.session.add(
        ProductCounterPeriodEdit(
            period_id=period.id,
            old_name=period.name,
            new_name=clean_name,
            old_date_from=period.date_from,
            new_date_from=date_from,
            old_date_to=period.date_to,
            new_date_to=date_to,
            edited_by=user_code,
        )
    )
    period.name = clean_name
    period.date_from = date_from
    period.date_to = date_to
    db.session.commit()
    return changed


def get_period_edit_history(period_id, limit=5):
    """Últimos cambios manuales del período, del más reciente al más antiguo."""
    return (
        ProductCounterPeriodEdit.query.filter_by(period_id=period_id)
        .order_by(ProductCounterPeriodEdit.edited_at.desc(), ProductCounterPeriodEdit.id.desc())
        .limit(limit)
        .all()
    )


def close_period(period, user_code):
    """Cierra el período actual y abre el siguiente.

    Bloquea el cierre si quedan reportes pendientes de aprobación: esas
    operaciones siguen esperando en Chyrstal y deben resolverse primero.
    """
    if period.status != "OPEN":
        raise ValueError("El período ya está cerrado.")

    summary = get_period_summary(period)
    if summary["pending_reports"]:
        raise ValueError(
            f"Hay {summary['pending_reports']} reporte(s) pendientes de aprobación. "
            "Aprueba o devuélvelos antes de cerrar el período."
        )

    upcoming = next_period_after(period)
    overlapping_open_period = (
        ProductCounterPeriod.query.filter(
            ProductCounterPeriod.status == "OPEN",
            ProductCounterPeriod.id != period.id,
            ProductCounterPeriod.date_from <= upcoming["date_to"],
            ProductCounterPeriod.date_to >= upcoming["date_from"],
        )
        .first()
    )
    if overlapping_open_period is not None:
        raise ValueError(
            f"No se puede abrir {upcoming['name']} porque se solapa con el "
            f"período abierto «{overlapping_open_period.name}». "
            "Edita o cierra ese período primero."
        )

    next_period = ProductCounterPeriod(
        name=upcoming["name"],
        date_from=upcoming["date_from"],
        date_to=upcoming["date_to"],
        status="OPEN",
        created_by=user_code,
    )
    period.status = "CLOSED"
    db.session.add(next_period)
    db.session.commit()
    return next_period


def get_panel_stats(period, user_code, is_supervisor=False):
    """Estadísticas del panel principal: avance del período y órdenes del usuario."""
    total_products = (
        db.session.query(func.count(Product.code))
        .filter(Product.status == PRODUCT_ACTIVE_STATUS)
        .scalar()
        or 0
    )

    counted_products = (
        db.session.query(func.count(func.distinct(ProductCounterCount.product_code)))
        .filter(ProductCounterCount.period_id == period.id)
        .scalar()
        or 0
    )

    orders_assigned = (
        db.session.query(func.count(ProductCounterOrder.id))
        .filter(
            ProductCounterOrder.period_id == period.id,
            ProductCounterOrder.assigned_to == user_code,
            ProductCounterOrder.status != "COMPLETED",
        )
        .scalar()
        or 0
    )
    pending_reports = ProductCounterReport.query.filter_by(
        period_id=period.id, status=REPORT_PENDING_REVIEW
    ).count()

    # Conflictos abiertos de las órdenes visibles para el usuario
    conflict_query = (
        db.session.query(func.count(ProductCounterConflict.id))
        .join(
            ProductCounterOrder,
            ProductCounterConflict.order_id == ProductCounterOrder.id,
        )
        .filter(
            ProductCounterOrder.period_id == period.id,
            ProductCounterConflict.status == CONFLICT_OPEN,
        )
    )
    if not is_supervisor:
        collab_ids = db.session.query(
            ProductCounterOrderCollaborator.order_id
        ).filter(ProductCounterOrderCollaborator.user_code == user_code)
        conflict_query = conflict_query.filter(
            or_(
                ProductCounterOrder.assigned_to == user_code,
                ProductCounterOrder.id.in_(collab_ids.subquery()),
            )
        )
    open_conflicts = conflict_query.scalar() or 0

    # Devueltos: el contador debe corregir y reenviar
    returned_reports = ProductCounterReport.query.filter_by(
        period_id=period.id, created_by=user_code, status=REPORT_RETURNED
    ).count()

    # Órdenes activas (supervisor: todas; contador: las suyas)
    order_query = ProductCounterOrder.query.filter(
        ProductCounterOrder.period_id == period.id,
        ProductCounterOrder.status.in_(["PENDING", "IN_PROGRESS"]),
    )
    if not is_supervisor:
        collab_ids = db.session.query(
            ProductCounterOrderCollaborator.order_id
        ).filter(ProductCounterOrderCollaborator.user_code == user_code)
        order_query = order_query.filter(
            or_(
                ProductCounterOrder.assigned_to == user_code,
                ProductCounterOrder.id.in_(collab_ids.subquery()),
            )
        )
    active_orders = order_query.count()

    pending = max(total_products - counted_products, 0)
    percent = round((counted_products / total_products) * 100) if total_products else 0

    # Productos que ya vencieron su frecuencia de reconteo
    due_stats = get_due_stats()

    return {
        "total_products": total_products,
        "counted_products": counted_products,
        "pending_products": pending,
        "percent": min(percent, 100),
        "orders_assigned": orders_assigned,
        "pending_reports": pending_reports,
        "open_conflicts": open_conflicts,
        "returned_reports": returned_reports,
        "active_orders": active_orders,
        "due_products": due_stats["due_total"],
    }


def count_status_summary(user_code):
    """Resumen de conteos para el historial (contados / pendientes)."""
    return {
        "my_counts": ProductCounterCount.query.filter_by(user_code=user_code).count(),
        "my_reports": ProductCounterReport.query.filter_by(created_by=user_code).count(),
    }


# ============================================================================
# Catálogos auxiliares
# ============================================================================

def get_store(store_code):
    if not store_code:
        return None
    return Store.query.filter_by(code=store_code).first()


def get_stores():
    return Store.query.order_by(Store.code).all()


def get_departments():
    return Department.query.order_by(Department.description).all()


def get_unit_map(product_codes):
    if not product_codes:
        return {}
    return {
        code: description
        for code, description in (
            db.session.query(ProductsUnit.product_code, Unit.description)
            .join(Unit, Unit.code == ProductsUnit.unit)
            .filter(
                ProductsUnit.product_code.in_(list(product_codes)),
                ProductsUnit.main_unit.is_(True),
            ).all()
        )
    }


def search_order_products(search="", department="", limit=60):
    """Catálogo compacto para seleccionar productos en una orden."""
    query = Product.query.filter(Product.status == PRODUCT_ACTIVE_STATUS)
    term = (search or "").strip()
    if term:
        like_term = f"%{term}%"
        query = query.filter(
            or_(
                Product.code.ilike(like_term),
                Product.description.ilike(like_term),
                Product.referenc.ilike(like_term),
            )
        )
    if department:
        query = query.filter(Product.department == department)
    products = query.order_by(Product.description).limit(limit).all()
    product_codes = [product.code for product in products]
    departments = {
        dept.code: dept.description
        for dept in Department.query.filter(
            Department.code.in_({p.department for p in products if p.department})
        ).all()
    } if products else {}
    units = {
        product_code: unit_description
        for product_code, unit_description in (
            db.session.query(ProductsUnit.product_code, Unit.description)
            .join(Unit, Unit.code == ProductsUnit.unit)
            .filter(
                ProductsUnit.product_code.in_(product_codes),
                ProductsUnit.main_unit.is_(True),
            )
            .all()
        )
    } if product_codes else {}
    return [
        {
            "product": product,
            "department": departments.get(product.department, "—"),
            "unit": units.get(product.code, "—"),
        }
        for product in products
    ]


def list_order_product_codes(search="", department=""):
    """Devuelve todos los códigos y nombres del filtro activo (para 'Seleccionar todo')."""
    query = db.session.query(Product.code, Product.description).filter(
        Product.status == PRODUCT_ACTIVE_STATUS
    )
    term = (search or "").strip()
    if term:
        like_term = f"%{term}%"
        query = query.filter(
            or_(
                Product.code.ilike(like_term),
                Product.description.ilike(like_term),
                Product.referenc.ilike(like_term),
            )
        )
    if department:
        query = query.filter(Product.department == department)
    rows = query.order_by(Product.description).all()
    return [{"code": code, "name": description} for code, description in rows]


def get_count_users(period_id, store_code, default_user_code):
    """Usuarios con conteos en el período/depósito (para el filtro 'Conteo de')."""
    codes = {
        row[0]
        for row in (
            db.session.query(ProductCounterCount.user_code)
            .filter(
                ProductCounterCount.period_id == period_id,
                ProductCounterCount.store_code == store_code,
            )
            .distinct()
            .all()
        )
        if row[0]
    }
    codes.add(default_user_code)

    users = User.query.filter(User.code.in_(codes)).order_by(User.code).all() if codes else []
    return users


def get_stock_map(product_codes, store_code):
    """Suma de existencia por producto para un depósito (agrupa ubicaciones)."""
    if not product_codes:
        return {}
    rows = (
        db.session.query(
            ProductsStock.product_code,
            func.coalesce(func.sum(ProductsStock.stock), 0.0),
        )
        .filter(
            ProductsStock.store == store_code,
            ProductsStock.product_code.in_(list(product_codes)),
        )
        .group_by(ProductsStock.product_code)
        .all()
    )
    return {code: float(qty) for code, qty in rows}


def _row_id(product_code):
    """id HTML seguro para el <tr> (códigos de producto con símbolos)."""
    return "pc-" + re.sub(r"[^A-Za-z0-9_-]", "_", str(product_code))


def _department_label(product, dept_map=None):
    if not product.department:
        return ""
    if dept_map is not None and product.department in dept_map:
        return dept_map[product.department]
    dept = Department.query.filter_by(code=product.department).first()
    return dept.description if dept else ""


# ============================================================================
# Reportes borrador (inventario libre)
# ============================================================================

def get_draft_report(user_code, period, store_code, create=False):
    """Reporte FREE en estado DRAFT del usuario para el período/depósito."""
    report = (
        ProductCounterReport.query.filter_by(
            period_id=period.id,
            store_code=store_code,
            created_by=user_code,
            kind="FREE",
            status=REPORT_DRAFT,
        )
        .order_by(ProductCounterReport.id.desc())
        .first()
    )
    if report is None and create:
        report = ProductCounterReport(
            code=f"PC-TMP-{uuid.uuid4().hex[:10]}",
            period_id=period.id,
            kind="FREE",
            store_code=store_code,
            created_by=user_code,
            status=REPORT_DRAFT,
        )
        db.session.add(report)
        db.session.flush()
        report.code = f"PC-{report.id:06d}"
        db.session.flush()
    return report


def get_report_counts(report):
    if report is None:
        return []
    return (
        ProductCounterCount.query.filter_by(report_id=report.id)
        .order_by(ProductCounterCount.product_code)
        .all()
    )


def _count_report_statuses(counts):
    """Estado del reporte al que pertenece cada conteo (para proteger enviados)."""
    ids = {c.report_id for c in counts if c.report_id}
    if not ids:
        return {}
    reports = ProductCounterReport.query.filter(
        ProductCounterReport.id.in_(list(ids))
    ).all()
    return {r.id: r.status for r in reports}


def get_display_counts(period_id, store_code, user_code, product_codes):
    """Último conteo por producto (del usuario o de todos si user_code es 'all')."""
    if not product_codes:
        return {}, {}
    query = ProductCounterCount.query.filter(
        ProductCounterCount.period_id == period_id,
        ProductCounterCount.store_code == store_code,
        ProductCounterCount.product_code.in_(list(product_codes)),
    )
    if user_code and user_code != "all":
        query = query.filter(ProductCounterCount.user_code == user_code)
    counts = (
        query.order_by(ProductCounterCount.count_date.desc(), ProductCounterCount.id.desc())
        .all()
    )
    latest = {}
    for c in counts:
        if c.product_code not in latest:
            latest[c.product_code] = c
    statuses = _count_report_statuses(list(latest.values()))
    return latest, statuses


def build_row(product, count, stock_map, dept_map, editable, error=None):
    """Fila de la tabla de conteo (compartida por lista y respuestas HTMX)."""
    if count is not None:
        system_qty = float(count.system_qty or 0)
        difference = float(count.difference or 0)
        operation_type = count.operation_type
        counted_qty = float(count.counted_qty or 0)
        in_draft = True  # el llamador lo ajusta si el conteo va en un reporte enviado
    else:
        system_qty = float(stock_map.get(product.code, 0.0))
        difference = None
        operation_type = None
        counted_qty = None
        in_draft = True

    return {
        "product": product,
        "row_id": _row_id(product.code),
        "department_label": _department_label(product, dept_map),
        "unit_label": "",
        "system_qty": system_qty,
        "counted_qty": counted_qty,
        "difference": difference,
        "operation_type": operation_type,
        "count": count,
        "editable": editable,
        "error": error,
        "count_deletable": in_draft,
    }


def build_row_for_product(product, period, store_code, user_code, editable, error=None):
    stock_map = get_stock_map([product.code], store_code)
    counts, statuses = get_display_counts(
        period.id, store_code, user_code, [product.code]
    )
    count = counts.get(product.code)
    row = build_row(product, count, stock_map, None, editable, error)
    row["unit_label"] = get_unit_map([product.code]).get(product.code, "—")
    if count is not None and count.report_id:
        row["count_deletable"] = statuses.get(count.report_id) == REPORT_DRAFT
    return row


# ============================================================================
# Inventario libre: listado con filtros
# ============================================================================

def list_free_inventory(period, store_code, view_user, current_user_code, status_filter, dept_filter, search, page):
    """Lista paginada de productos activos con sus conteos y filtros."""
    query = Product.query.filter(Product.status == PRODUCT_ACTIVE_STATUS)

    if dept_filter:
        query = query.filter(Product.department == dept_filter)

    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Product.code.ilike(term),
                Product.description.ilike(term),
                Product.referenc.ilike(term),
            )
        )

    count_exists_q = db.session.query(ProductCounterCount.id).filter(
        ProductCounterCount.period_id == period.id,
        ProductCounterCount.store_code == store_code,
        ProductCounterCount.product_code == Product.code,
    )
    if view_user and view_user != "all":
        count_exists_q = count_exists_q.filter(
            ProductCounterCount.user_code == view_user
        )
    count_exists = count_exists_q.exists()

    if status_filter == "counted":
        query = query.filter(count_exists)
    elif status_filter == "pending":
        query = query.filter(~count_exists)

    pagination = query.order_by(Product.description).paginate(
        page=page, per_page=FREE_PAGE_SIZE, error_out=False
    )

    products = pagination.items
    product_codes = [p.code for p in products]
    stock_map = get_stock_map(product_codes, store_code)
    counts, statuses = get_display_counts(
        period.id, store_code, view_user, product_codes
    )

    dept_codes = {p.department for p in products if p.department}
    dept_map = {}
    if dept_codes:
        dept_map = {
            d.code: d.description
            for d in Department.query.filter(Department.code.in_(dept_codes)).all()
        }
    unit_map = get_unit_map(product_codes)

    editable = view_user in (current_user_code, "all")
    rows = []
    for product in products:
        count = counts.get(product.code)
        row = build_row(product, count, stock_map, dept_map, editable)
        row["unit_label"] = unit_map.get(product.code, "—")
        if count is not None and count.report_id:
            row["count_deletable"] = statuses.get(count.report_id) == REPORT_DRAFT
        rows.append(row)

    return rows, pagination


# ============================================================================
# Inventario libre: guardar / quitar conteos
# ============================================================================

def save_count(user_code, period, store_code, product_code, counted_raw):
    """Guarda (o actualiza) el conteo de un producto con snapshot de sistema."""
    product = Product.query.filter_by(code=product_code).first()
    if product is None:
        raise ValueError("Producto no encontrado.")

    try:
        counted = float(str(counted_raw).replace(",", ".").strip())
    except (TypeError, ValueError):
        raise ValueError("Ingresa una cantidad válida.")
    if counted < 0:
        raise ValueError("La cantidad no puede ser negativa.")

    stock_map = get_stock_map([product_code], store_code)
    system_qty = float(stock_map.get(product_code, 0.0))
    difference = round(counted - system_qty, 4)
    if difference > 0:
        operation_type = "LOAD"
    elif difference < 0:
        operation_type = "DOWNLOAD"
    else:
        operation_type = None

    report = get_draft_report(user_code, period, store_code, create=True)

    count = (
        ProductCounterCount.query.filter_by(
            report_id=report.id,
            product_code=product_code,
            user_code=user_code,
        )
        .order_by(ProductCounterCount.id.desc())
        .first()
    )

    if count is None:
        count = ProductCounterCount(
            report_id=report.id,
            period_id=period.id,
            store_code=store_code,
            user_code=user_code,
            product_code=product_code,
            system_qty=system_qty,
            counted_qty=counted,
            difference=difference,
            operation_type=operation_type,
            status="COUNTED",
        )
        db.session.add(count)
    else:
        count.system_qty = system_qty
        count.counted_qty = counted
        count.difference = difference
        count.operation_type = operation_type
        count.status = "COUNTED"
        count.count_date = datetime.now()

    db.session.commit()

    row = build_row_for_product(product, period, store_code, user_code, editable=True)
    return row


def delete_count(user_code, period, store_code, product_code):
    """Quita el conteo en borrador de un producto (no toca reportes enviados)."""
    product = Product.query.filter_by(code=product_code).first()
    if product is None:
        raise ValueError("Producto no encontrado.")

    draft = get_draft_report(user_code, period, store_code, create=False)
    if draft is not None:
        count = (
            ProductCounterCount.query.filter_by(
                report_id=draft.id,
                product_code=product_code,
                user_code=user_code,
            )
            .order_by(ProductCounterCount.id.desc())
            .first()
        )
        if count is not None:
            db.session.delete(count)
            db.session.commit()
        else:
            # Conteos huérfanos (report_id nulo) también son borradores
            orphan = (
                ProductCounterCount.query.filter_by(
                    report_id=None,
                    period_id=period.id,
                    store_code=store_code,
                    user_code=user_code,
                    product_code=product_code,
                )
                .first()
            )
            if orphan is not None:
                db.session.delete(orphan)
                db.session.commit()

    row = build_row_for_product(product, period, store_code, user_code, editable=True)
    return row


# ============================================================================
# Resumen y envío al supervisor
# ============================================================================

def summarize_counts(counts):
    """Agrupa conteos en sobrantes (LOAD), faltantes (DOWNLOAD) e iguales."""
    positives = [c for c in counts if float(c.difference or 0) > 0]
    negatives = [c for c in counts if float(c.difference or 0) < 0]
    zeros = [c for c in counts if float(c.difference or 0) == 0]

    def by_product(items):
        return sorted(items, key=lambda c: c.product_code)

    return {
        "positives": by_product(positives),
        "negatives": by_product(negatives),
        "zeros": by_product(zeros),
        "total_positive": sum(float(c.difference or 0) for c in positives),
        "total_negative": sum(float(c.difference or 0) for c in negatives),
    }


def get_summary_context(report):
    """Datos completos del resumen: conteos + descripciones de producto."""
    counts = get_report_counts(report)
    summary = summarize_counts(counts)
    product_codes = {c.product_code for c in counts}
    products = {}
    if product_codes:
        products = {
            p.code: p
            for p in Product.query.filter(Product.code.in_(list(product_codes))).all()
        }
    summary["counts"] = counts
    summary["products"] = products
    summary["total_counted"] = len(counts)
    return summary


def _create_adjustment_operation(op_type, store_code, user_code, items):
    """Crea una operación agrupada (LOAD o DOWNLOAD) con wait=True en Chyrstal.

    Un solo header con todas las líneas del reporte (granularidad 1 LOAD +
    1 DOWNLOAD por reporte). Devuelve el correlativo o None si no hay ítems.
    """
    if not items:
        return None

    store = get_store(store_code)
    label = "Sobrantes" if op_type == "LOAD" else "Faltantes"

    sql_header = text(
        """
        SELECT set_inventory_operation(:p_correlative, :p_operation_type, :p_document_no,
        :p_emission_date, :p_wait, :p_description, :p_user_code, :p_station, :p_store, :p_locations,
        :p_destination_store, :p_destination_location, :p_operation_comments, :p_total_amount,
        :p_total_net, :p_total_tax, :p_total, :p_coin_code, :p_internal_use)
        """
    )
    sql_detail = text(
        """
        SELECT set_inventory_operation_details(:p_main_correlative, :p_line, :p_code_product,
        :p_description_product, :p_referenc, :p_mark, :p_model, :p_amount, :p_store, :p_locations,
        :p_destination_store, :p_destination_location, :p_unit, :p_conversion_factor, :p_unit_type,
        :p_unitary_cost, :p_buy_tax, :p_aliquot, :p_total_cost, :p_total_tax, :p_total, :p_coin_code,
        :p_change_price)
        """
    )

    header_params = {
        "p_correlative": None,
        "p_operation_type": op_type,
        "p_document_no": None,
        "p_emission_date": datetime.now().date(),
        "p_wait": True,
        "p_description": f"Conteo de inventario ({label}) {store.description if store else store_code}",
        "p_user_code": user_code,
        "p_station": "00",
        "p_store": store_code,
        "p_locations": "00",
        "p_destination_store": store_code,
        "p_destination_location": "00",
        "p_operation_comments": f"Generado desde Contador de Productos Toolbox ({label.lower()})",
        "p_total_amount": 0.0,
        "p_total_net": 0.0,
        "p_total_tax": 0.0,
        "p_total": 0.0,
        "p_coin_code": "02",
        "p_internal_use": False,
    }

    correlative = db.session.execute(sql_header, header_params).scalar()
    if not correlative:
        raise Exception(f"No se pudo crear la operación {op_type}.")

    for count in items:
        data_row = (
            db.session.query(ProductsUnit, Product, Tax)
            .join(Product, ProductsUnit.product_code == Product.code)
            .outerjoin(Tax, Product.buy_tax == Tax.code)
            .filter(
                ProductsUnit.product_code == count.product_code,
                ProductsUnit.main_unit == True,  # noqa: E712
            )
            .first()
        )
        if not data_row:
            continue
        pu, prod, tax = data_row
        db.session.execute(
            sql_detail,
            {
                "p_main_correlative": correlative,
                "p_line": 0,
                "p_code_product": count.product_code,
                "p_description_product": prod.description,
                "p_referenc": prod.referenc,
                "p_mark": prod.mark,
                "p_model": prod.model,
                "p_amount": abs(float(count.difference or 0)),
                "p_store": store_code,
                "p_locations": "00",
                "p_destination_store": store_code,
                "p_destination_location": "00",
                "p_unit": int(pu.correlative),
                "p_conversion_factor": 0.0,
                "p_unit_type": 0,
                "p_unitary_cost": 0.0,
                "p_buy_tax": prod.buy_tax,
                "p_aliquot": tax.aliquot if tax else 0.0,
                "p_total_cost": 0.0,
                "p_total_tax": 0.0,
                "p_total": 0.0,
                "p_coin_code": "02",
                "p_change_price": False,
            },
        )

    return correlative


def submit_report(user_code, period, store_code):
    """Envía el reporte al supervisor: crea las operaciones pendientes
    (1 LOAD + 1 DOWNLOAD agrupadas, wait=True) y pasa DRAFT → PENDING_REVIEW.
    """
    report = get_draft_report(user_code, period, store_code, create=False)
    if report is None:
        raise ValueError("No hay conteos pendientes de enviar.")

    counts = get_report_counts(report)
    if not counts:
        raise ValueError("No hay conteos pendientes de enviar.")

    returned_reports = ProductCounterReport.query.filter_by(
        period_id=period.id,
        store_code=store_code,
        created_by=user_code,
        kind="FREE",
        status=REPORT_RETURNED,
    ).all()
    if any(_report_has_waiting_operations(returned) for returned in returned_reports):
        raise ValueError(
            "Hay operaciones de un reporte devuelto que siguen pendientes en Chyrstal. "
            "No se puede reenviar para evitar duplicar ajustes; solicita su cancelación "
            "por el procedimiento autorizado del ERP."
        )

    return _submit_report(report, counts, store_code, user_code)


def _report_has_waiting_operations(report):
    for correlative in (
        report.load_operation_correlative,
        report.download_operation_correlative,
    ):
        if correlative is None:
            continue
        operation = db.session.get(InventoryOperation, correlative)
        if operation is None or operation.wait is True:
            return True
    return False


def _submit_report(report, counts, store_code, user_code):
    """Crea las operaciones pendientes y pasa DRAFT → PENDING_REVIEW."""
    summary = summarize_counts(counts)

    try:
        load_corr = _create_adjustment_operation(
            "LOAD", store_code, user_code, summary["positives"]
        )
        download_corr = _create_adjustment_operation(
            "DOWNLOAD", store_code, user_code, summary["negatives"]
        )

        report.load_operation_correlative = load_corr
        report.download_operation_correlative = download_corr
        report.status = REPORT_PENDING_REVIEW
        report.submitted_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return report


# ============================================================================
# Órdenes de inventario (Fase 3)
# ============================================================================

CONFLICT_OPEN = "OPEN"
CONFLICT_RESOLVED = "RESOLVED"

CONFLICT_STATUS_LABELS = {
    CONFLICT_OPEN: "Abierto",
    CONFLICT_RESOLVED: "Resuelto",
}

# Tolerancia para considerar dos conteos iguales (misma que MI BOJO)
COUNT_TOLERANCE = 0.000001

ORDER_STATUS_LABELS_EXTENDED = {
    **ORDER_STATUS_LABELS,
    "SUBMITTED": "Por revisar",
}


def get_orders_for_user(
    period, user_code, is_supervisor, status_filter="", include_available=False,
    search="",
):
    """Órdenes del período: el supervisor ve todas; el contador, las suyas
    (asignadas o donde fue agregado como colaborador por un supervisor)."""
    query = ProductCounterOrder.query
    if period is not None:
        query = query.filter(ProductCounterOrder.period_id == period.id)
    term = (search or "").strip()
    if term:
        like_term = f"%{term}%"
        query = query.filter(
            or_(
                ProductCounterOrder.name.ilike(like_term),
                ProductCounterOrder.code.ilike(like_term),
            )
        )
    collab_ids = db.session.query(
        ProductCounterOrderCollaborator.order_id
    ).filter(ProductCounterOrderCollaborator.user_code == user_code)
    user_collaboration_ids = {
        row[0] for row in collab_ids.all()
    }

    if not is_supervisor:
        query = query.filter(
            or_(
                ProductCounterOrder.assigned_to == user_code,
                ProductCounterOrder.id.in_(user_collaboration_ids or {-1}),
            )
        )

    if status_filter:
        query = query.filter(ProductCounterOrder.status == status_filter)

    orders = query.order_by(ProductCounterOrder.created_at.desc()).all()
    if not orders:
        return []

    order_ids = [o.id for o in orders]
    period_names = {
        row.id: row.name
        for row in ProductCounterPeriod.query.filter(
            ProductCounterPeriod.id.in_({o.period_id for o in orders})
        ).all()
    }

    # Totales por orden (ítems, contados, conflictos abiertos)
    item_totals = dict(
        db.session.query(
            ProductCounterOrderItem.order_id,
            func.count(ProductCounterOrderItem.id),
        )
        .filter(ProductCounterOrderItem.order_id.in_(order_ids))
        .group_by(ProductCounterOrderItem.order_id)
        .all()
    )
    item_counted = dict(
        db.session.query(
            ProductCounterOrderItem.order_id,
            func.count(ProductCounterOrderItem.id),
        )
        .filter(
            ProductCounterOrderItem.order_id.in_(order_ids),
            ProductCounterOrderItem.status == "COUNTED",
        )
        .group_by(ProductCounterOrderItem.order_id)
        .all()
    )
    conflict_totals = dict(
        db.session.query(
            ProductCounterConflict.order_id,
            func.count(ProductCounterConflict.id),
        )
        .filter(
            ProductCounterConflict.order_id.in_(order_ids),
            ProductCounterConflict.status == CONFLICT_OPEN,
        )
        .group_by(ProductCounterConflict.order_id)
        .all()
    )

    result = []
    for order in orders:
        result.append(
            {
                "order": order,
                "period_name": period_names.get(order.period_id, "—"),
                "total_items": item_totals.get(order.id, 0),
                "counted_items": item_counted.get(order.id, 0),
                "open_conflicts": conflict_totals.get(order.id, 0),
                "can_join": (
                    not is_supervisor
                    and order.assigned_to != user_code
                    and order.id not in user_collaboration_ids
                    and order.status in ("PENDING", "IN_PROGRESS")
                ),
            }
        )
    return result


def get_order_or_404(order_id):
    return db.session.get(ProductCounterOrder, order_id)


def user_can_access_order(order, user_code, is_supervisor):
    if order is None:
        return False
    if is_supervisor or order.assigned_to == user_code:
        return True
    return (
        ProductCounterOrderCollaborator.query.filter_by(
            order_id=order.id, user_code=user_code
        ).first()
        is not None
    )


def user_can_view_order(order, user_code, is_supervisor):
    """Una orden solo es visible para sus participantes definidos."""
    return user_can_access_order(order, user_code, is_supervisor)


def join_order(order, user_code):
    """Las colaboraciones se asignan explícitamente al crear o editar la orden."""
    raise ValueError(
        "Esta orden tiene participantes definidos. Solicita al supervisor que te agregue como colaborador."
    )


def get_order_collaborators(order):
    rows = (
        db.session.query(User)
        .join(
            ProductCounterOrderCollaborator,
            ProductCounterOrderCollaborator.user_code == User.code,
        )
        .filter(ProductCounterOrderCollaborator.order_id == order.id)
        .order_by(User.code)
        .all()
    )
    return rows


def get_users_for_assignment():
    """Usuarios activos que pueden ser asignatarios/colaboradores."""
    return (
        User.query.filter(User.status == "01").order_by(User.code).all()
    )


def create_order(user_code, period, form):
    """Crea una orden con sus ítems a partir del formulario del supervisor."""
    name = (form.get("name") or "").strip()
    store_code = (form.get("store_code") or "").strip()
    assigned_to = (form.get("assigned_to") or "").strip()
    collaborators = form.getlist("collaborators")
    products_raw = form.get("products") or ""

    if not name:
        raise ValueError("La orden necesita un nombre.")
    if not get_store(store_code):
        raise ValueError("Selecciona un depósito válido.")
    if not assigned_to:
        raise ValueError("Asigna la orden a un contador.")

    product_codes = []
    seen = set()
    for chunk in products_raw.replace("\r", "\n").replace(",", "\n").split("\n"):
        code = chunk.strip().upper()
        if code and code not in seen:
            seen.add(code)
            product_codes.append(code)

    if not product_codes:
        raise ValueError("Agrega al menos un producto a la orden.")

    existing = {
        p.code
        for p in Product.query.filter(Product.code.in_(product_codes)).all()
    }
    missing = [c for c in product_codes if c not in existing]
    if missing:
        raise ValueError(
            "Códigos de producto no encontrados: " + ", ".join(missing[:10])
            + ("..." if len(missing) > 10 else "")
        )

    try:
        order = ProductCounterOrder(
            code="OC-TMP",
            name=name,
            period_id=period.id,
            assigned_to=assigned_to,
            store_code=store_code,
            created_by=user_code,
            status="PENDING",
        )
        db.session.add(order)
        db.session.flush()
        order.code = f"OC-{order.id:06d}"

        for code in product_codes:
            db.session.add(
                ProductCounterOrderItem(order_id=order.id, product_code=code)
            )

        for collab in collaborators:
            collab = (collab or "").strip()
            if collab and collab != assigned_to:
                db.session.add(
                    ProductCounterOrderCollaborator(
                        order_id=order.id,
                        user_code=collab,
                        added_by=user_code,
                    )
                )

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return order


def add_order_products(order, user_code, products_raw):
    """Agrega productos a una orden existente (sin duplicar)."""
    if order.status in ("SUBMITTED", "COMPLETED"):
        raise ValueError("La orden ya fue enviada; no se pueden agregar productos.")

    codes = []
    seen = set()
    for chunk in (products_raw or "").replace("\r", "\n").replace(",", "\n").split("\n"):
        code = chunk.strip().upper()
        if code and code not in seen:
            seen.add(code)
            codes.append(code)
    if not codes:
        raise ValueError("Escribe al menos un código de producto.")

    existing_products = {
        p.code for p in Product.query.filter(Product.code.in_(codes)).all()
    }
    missing = [c for c in codes if c not in existing_products]
    if missing:
        raise ValueError("Códigos no encontrados: " + ", ".join(missing[:10]))

    already = {
        i.product_code
        for i in ProductCounterOrderItem.query.filter(
            ProductCounterOrderItem.order_id == order.id,
            ProductCounterOrderItem.product_code.in_(codes),
        ).all()
    }

    added = 0
    try:
        for code in codes:
            if code not in already:
                db.session.add(
                    ProductCounterOrderItem(order_id=order.id, product_code=code)
                )
                added += 1
        if added:
            order.updated_at = datetime.now()
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    if added == 0:
        raise ValueError("Todos esos productos ya estaban en la orden.")
    return added


def remove_order_product(order, product_code):
    """Quita un producto todavía no contado de una orden abierta."""
    if order.status not in ("PENDING", "IN_PROGRESS"):
        raise ValueError("Solo se pueden editar órdenes pendientes o en curso.")

    item = ProductCounterOrderItem.query.filter_by(
        order_id=order.id, product_code=(product_code or "").strip().upper()
    ).first()
    if item is None:
        raise ValueError("Ese producto no está en la orden.")

    has_counts = ProductCounterCount.query.filter_by(
        order_id=order.id, product_code=item.product_code
    ).first()
    if has_counts or item.status == "COUNTED":
        raise ValueError(
            "No se puede quitar porque ya tiene conteos registrados. "
            "Se conserva para no perder el historial de quién contó."
        )

    try:
        db.session.delete(item)
        order.updated_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return item.product_code


def add_order_collaborator(order, user_code, collaborator_code):
    """Agrega un colaborador a la orden."""
    collaborator_code = (collaborator_code or "").strip()
    if not collaborator_code:
        raise ValueError("Selecciona un usuario.")
    if collaborator_code == order.assigned_to:
        raise ValueError("Ese usuario ya es el asignatario de la orden.")
    if (
        ProductCounterOrderCollaborator.query.filter_by(
            order_id=order.id, user_code=collaborator_code
        ).first()
    ):
        raise ValueError("Ese usuario ya es colaborador de la orden.")
    if not db.session.get(User, collaborator_code):
        raise ValueError("Usuario no encontrado.")

    try:
        db.session.add(
            ProductCounterOrderCollaborator(
                order_id=order.id,
                user_code=collaborator_code,
                added_by=user_code,
            )
        )
        order.updated_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise



def update_order_name(order, name):
    """Permite renombrar una orden abierta (pendiente o en curso)."""
    if order.status not in ("PENDING", "IN_PROGRESS"):
        raise ValueError("Solo se pueden editar órdenes pendientes o en curso.")
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("El nombre de la orden es obligatorio.")
    if len(clean_name) > 120:
        raise ValueError("El nombre no puede superar los 120 caracteres.")
    order.name = clean_name
    order.updated_at = datetime.now()
    db.session.commit()
    return order


def remove_order_collaborator(order, collaborator_code):
    """Quita un colaborador de una orden abierta si aún no ha registrado conteos."""
    if order.status not in ("PENDING", "IN_PROGRESS"):
        raise ValueError("Solo se pueden editar órdenes pendientes o en curso.")
    collaborator_code = (collaborator_code or "").strip()
    row = ProductCounterOrderCollaborator.query.filter_by(
        order_id=order.id, user_code=collaborator_code
    ).first()
    if row is None:
        raise ValueError("Ese usuario no es colaborador de esta orden.")
    has_counts = ProductCounterCount.query.filter_by(
        order_id=order.id, user_code=collaborator_code
    ).first()
    if has_counts:
        raise ValueError(
            "No se puede quitar porque ya registró conteos en esta orden."
        )
    db.session.delete(row)
    order.updated_at = datetime.now()
    db.session.commit()
    return collaborator_code


def get_order_rows(order, viewer_code, is_supervisor):
    """Filas de la tabla de conteo de una orden (por producto)."""
    items = (
        ProductCounterOrderItem.query.filter_by(order_id=order.id)
        .order_by(ProductCounterOrderItem.product_code)
        .all()
    )
    if not items:
        return []

    product_codes = [i.product_code for i in items]
    products = {
        p.code: p
        for p in Product.query.filter(Product.code.in_(product_codes)).all()
    }
    stock_map = get_stock_map(product_codes, order.store_code)

    # Todos los conteos de la orden (último por usuario/producto)
    counts = (
        ProductCounterCount.query.filter_by(order_id=order.id)
        .order_by(ProductCounterCount.count_date.desc(), ProductCounterCount.id.desc())
        .all()
    )
    latest_by_key = {}
    for c in counts:
        key = (c.product_code, c.user_code)
        if key not in latest_by_key:
            latest_by_key[key] = c

    # Conflictos abiertos por producto
    open_conflicts = {
        c.product_code: c
        for c in ProductCounterConflict.query.filter_by(
            order_id=order.id, status=CONFLICT_OPEN
        ).all()
    }
    resolved_conflicts = {
        c.product_code: c
        for c in ProductCounterConflict.query.filter_by(
            order_id=order.id, status=CONFLICT_RESOLVED
        ).all()
    }

    editable_by_me = (
        order.status in ("PENDING", "IN_PROGRESS")
        and (is_supervisor or order.assigned_to == viewer_code
             or ProductCounterOrderCollaborator.query.filter_by(
                 order_id=order.id, user_code=viewer_code
             ).first() is not None)
    )

    dept_codes = {
        products[c].department
        for c in product_codes
        if c in products and products[c].department
    }
    dept_map = {}
    if dept_codes:
        dept_map = {
            d.code: d.description
            for d in Department.query.filter(Department.code.in_(dept_codes)).all()
        }
    unit_map = get_unit_map(product_codes)

    rows = []
    for item in items:
        product = products.get(item.product_code)
        if product is None:
            continue

        my_count = latest_by_key.get((item.product_code, viewer_code))
        all_counts = [
            c for (code, _u), c in latest_by_key.items() if code == item.product_code
        ]
        open_conflict = open_conflicts.get(item.product_code)
        resolved_conflict = resolved_conflicts.get(item.product_code)

        rows.append(
            {
                "item": item,
                "product": product,
                "row_id": _row_id(product.code),
                "order_id": order.id,
                "department_label": dept_map.get(product.department, ""),
                "unit_label": unit_map.get(product.code, "—"),
                "system_qty": float(stock_map.get(product.code, 0.0)),
                "my_count": my_count,
                "all_counts": all_counts,
                "other_counts": [c for c in all_counts if c.user_code != viewer_code],
                "open_conflict": open_conflict,
                "resolved_conflict": resolved_conflict,
                "editable": editable_by_me and open_conflict is None and resolved_conflict is None,
                "error": None,
            }
        )
    return rows


def save_order_count(order, viewer_code, product_code, counted_raw, observation=""):
    """Guarda el conteo de un ítem de orden y detecta conflictos con
    los conteos de otros usuarios sobre el mismo producto."""
    if order.status not in ("PENDING", "IN_PROGRESS"):
        raise ValueError("La orden ya fue enviada; no admite más conteos.")

    period = db.session.get(ProductCounterPeriod, order.period_id)
    if period is not None and period.status != "OPEN":
        raise ValueError(
            f"El período {period.name} está cerrado: no se pueden "
            "registrar conteos nuevos."
        )

    item = ProductCounterOrderItem.query.filter_by(
        order_id=order.id, product_code=product_code
    ).first()
    if item is None:
        raise ValueError("El producto no pertenece a esta orden.")

    try:
        counted = float(str(counted_raw).replace(",", ".").strip())
    except (TypeError, ValueError):
        raise ValueError("Ingresa una cantidad válida.")
    if counted < 0:
        raise ValueError("La cantidad no puede ser negativa.")
    observation = (observation or "").strip()
    if len(observation) > 1000:
        raise ValueError("La observación no puede superar 1000 caracteres.")

    stock_map = get_stock_map([product_code], order.store_code)
    system_qty = float(stock_map.get(product_code, 0.0))
    difference = round(counted - system_qty, 4)
    operation_type = (
        "LOAD" if difference > 0 else "DOWNLOAD" if difference < 0 else None
    )

    try:
        # 1) Upsert del conteo propio
        my_count = (
            ProductCounterCount.query.filter_by(
                order_id=order.id,
                product_code=product_code,
                user_code=viewer_code,
            )
            .order_by(ProductCounterCount.id.desc())
            .first()
        )
        if my_count is None:
            my_count = ProductCounterCount(
                report_id=None,
                period_id=order.period_id,
                order_id=order.id,
                store_code=order.store_code,
                user_code=viewer_code,
                product_code=product_code,
                system_qty=system_qty,
                counted_qty=counted,
                difference=difference,
                operation_type=operation_type,
                status="COUNTED",
            )
            db.session.add(my_count)
            db.session.flush()
        else:
            my_count.system_qty = system_qty
            my_count.counted_qty = counted
            my_count.difference = difference
            my_count.operation_type = operation_type
            my_count.status = "COUNTED"
            my_count.count_date = datetime.now()

        # 2) Ítem: estado y último en tocar
        item.counted_qty = counted
        item.counted_by = viewer_code
        item.counted_at = datetime.now()
        item.observation = observation or None
        item.status = "COUNTED"
        if order.status == "PENDING":
            order.status = "IN_PROGRESS"
        order.updated_at = datetime.now()

        # 3) Detección de conflictos con otros usuarios
        other_counts = (
            ProductCounterCount.query.filter(
                ProductCounterCount.order_id == order.id,
                ProductCounterCount.product_code == product_code,
                ProductCounterCount.user_code != viewer_code,
                ProductCounterCount.status.in_(["COUNTED", "RESOLVED"]),
            )
            .order_by(ProductCounterCount.id)
            .all()
        )

        # 3a) Si mi nuevo valor coincide con un conteo ajeno, cierra su conflicto
        for other in other_counts:
            if abs(float(other.counted_qty) - counted) <= COUNT_TOLERANCE:
                stale = ProductCounterConflict.query.filter_by(
                    order_id=order.id,
                    product_code=product_code,
                    status=CONFLICT_OPEN,
                ).first()
                if stale is not None:
                    stale.status = CONFLICT_RESOLVED
                    stale.resolved_qty = float(other.counted_qty)
                    stale.resolved_by = "SISTEMA"
                    stale.resolved_at = datetime.now()

        # 3b) Si difiere y no hay conflicto abierto, créalo
        conflict_exists = ProductCounterConflict.query.filter_by(
            order_id=order.id, product_code=product_code, status=CONFLICT_OPEN
        ).first()
        if conflict_exists is None:
            for other in other_counts:
                if other.status == "SUPERSEDED":
                    continue
                if abs(float(other.counted_qty) - counted) > COUNT_TOLERANCE:
                    # first = conteo ajeno más antiguo, second = el mío
                    if other.id < my_count.id:
                        first_id, second_id = other.id, my_count.id
                    else:
                        first_id, second_id = my_count.id, other.id
                    db.session.add(
                        ProductCounterConflict(
                            order_id=order.id,
                            product_code=product_code,
                            first_count_id=first_id,
                            second_count_id=second_id,
                            status=CONFLICT_OPEN,
                        )
                    )
                    break

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return get_order_row_for_product(order, viewer_code, product_code)


def get_order_row_for_product(order, viewer_code, product_code):
    """Reconstruye una sola fila tras guardar (respuesta HTMX)."""
    rows = get_order_rows(order, viewer_code, is_supervisor=False)
    # get_order_rows decide editable por rol real; para el propio conteo
    # necesitamos la fila aunque el viewer sea supervisor.
    for row in rows:
        if row["product"].code == product_code:
            row["editable"] = order.status in ("PENDING", "IN_PROGRESS") and (
                row["open_conflict"] is None and row["resolved_conflict"] is None
            )
            return row
    return None


# ============================================================================
# Conflictos (Fase 3)
# ============================================================================

def get_conflicts_for_user(period, user_code, is_supervisor, status_filter=""):
    """Conflictos de las órdenes visibles para el usuario."""
    query = (
        db.session.query(ProductCounterConflict, ProductCounterOrder)
        .join(
            ProductCounterOrder,
            ProductCounterConflict.order_id == ProductCounterOrder.id,
        )
        .filter(ProductCounterOrder.period_id == period.id)
    )

    if not is_supervisor:
        collab_ids = db.session.query(
            ProductCounterOrderCollaborator.order_id
        ).filter(ProductCounterOrderCollaborator.user_code == user_code)
        query = query.filter(
            or_(
                ProductCounterOrder.assigned_to == user_code,
                ProductCounterOrder.id.in_(collab_ids.subquery()),
            )
        )

    if status_filter in (CONFLICT_OPEN, CONFLICT_RESOLVED):
        query = query.filter(ProductCounterConflict.status == status_filter)

    rows = query.order_by(ProductCounterConflict.created_at.desc()).all()

    # Enriquecer con producto, orden y los dos conteos
    result = []
    product_codes = {c.product_code for c, _o in rows}
    products = {}
    if product_codes:
        products = {
            p.code: p
            for p in Product.query.filter(Product.code.in_(list(product_codes))).all()
        }

    count_ids = set()
    for c, _o in rows:
        count_ids.add(c.first_count_id)
        count_ids.add(c.second_count_id)
    counts_map = {}
    if count_ids:
        counts_map = {
            c.id: c
            for c in ProductCounterCount.query.filter(
                ProductCounterCount.id.in_(list(count_ids))
            ).all()
        }

    for conflict, order in rows:
        result.append(
            {
                "conflict": conflict,
                "order": order,
                "product": products.get(conflict.product_code),
                "first_count": counts_map.get(conflict.first_count_id),
                "second_count": counts_map.get(conflict.second_count_id),
                "status_label": CONFLICT_STATUS_LABELS.get(
                    conflict.status, conflict.status
                ),
            }
        )
    return result


def get_conflict_status_counts(period, user_code, is_supervisor):
    """Conteo de conflictos por estado (abiertos / resueltos)."""
    query = (
        db.session.query(
            ProductCounterConflict.status, func.count(ProductCounterConflict.id)
        )
        .join(
            ProductCounterOrder,
            ProductCounterConflict.order_id == ProductCounterOrder.id,
        )
        .filter(ProductCounterOrder.period_id == period.id)
    )
    if not is_supervisor:
        collab_ids = db.session.query(
            ProductCounterOrderCollaborator.order_id
        ).filter(ProductCounterOrderCollaborator.user_code == user_code)
        query = query.filter(
            or_(
                ProductCounterOrder.assigned_to == user_code,
                ProductCounterOrder.id.in_(collab_ids.subquery()),
            )
        )
    return dict(query.group_by(ProductCounterConflict.status).all())


def get_conflict_detail(conflict):
    order = db.session.get(ProductCounterOrder, conflict.order_id)
    product = Product.query.filter_by(code=conflict.product_code).first()
    first = db.session.get(ProductCounterCount, conflict.first_count_id)
    second = db.session.get(ProductCounterCount, conflict.second_count_id)
    codes = {count.user_code for count in (first, second) if count}
    users = {
        user.code: user
        for user in User.query.filter(User.code.in_(codes)).all()
    } if codes else {}
    stock = get_stock_map([conflict.product_code], order.store_code) if order else {}
    unit = (
        db.session.query(Unit.description)
        .join(ProductsUnit, ProductsUnit.unit == Unit.code)
        .filter(ProductsUnit.product_code == conflict.product_code,
                ProductsUnit.main_unit.is_(True))
        .first()
    )
    return {
        "conflict": conflict,
        "order": order,
        "product": product,
        "first_count": first,
        "second_count": second,
        "first_user": users.get(first.user_code) if first else None,
        "second_user": users.get(second.user_code) if second else None,
        "system_qty": float(stock.get(conflict.product_code, 0.0)),
        "unit": unit[0] if unit else "—",
    }


def resolve_conflict(conflict, resolver_code, resolved_raw):
    """Resuelve un conflicto: registra el valor oficial como conteo nuevo
    (status RESOLVED) y marca los conteos previos como SUPERSEDED."""
    if conflict.status == CONFLICT_RESOLVED:
        raise ValueError("Ese conflicto ya fue resuelto.")

    try:
        resolved_qty = float(str(resolved_raw).replace(",", ".").strip())
    except (TypeError, ValueError):
        raise ValueError("Ingresa una cantidad válida.")
    if resolved_qty < 0:
        raise ValueError("La cantidad no puede ser negativa.")

    order = db.session.get(ProductCounterOrder, conflict.order_id)
    if order is None:
        raise ValueError("Orden no encontrada.")

    first = db.session.get(ProductCounterCount, conflict.first_count_id)
    system_qty = float(first.system_qty) if first else 0.0
    # Refresca snapshot desde el depósito de la orden
    stock_map = get_stock_map([conflict.product_code], order.store_code)
    system_qty = float(stock_map.get(conflict.product_code, system_qty))

    difference = round(resolved_qty - system_qty, 4)
    operation_type = (
        "LOAD" if difference > 0 else "DOWNLOAD" if difference < 0 else None
    )

    try:
        # Conteo oficial
        resolved_count = ProductCounterCount(
            report_id=None,
            period_id=order.period_id,
            order_id=order.id,
            store_code=order.store_code,
            user_code=resolver_code,
            product_code=conflict.product_code,
            system_qty=system_qty,
            counted_qty=resolved_qty,
            difference=difference,
            operation_type=operation_type,
            status="RESOLVED",
        )
        db.session.add(resolved_count)
        db.session.flush()

        # Los conteos en desacuerdo quedan como historia
        for cid in (conflict.first_count_id, conflict.second_count_id):
            other = db.session.get(ProductCounterCount, cid)
            if other is None:
                continue
            if abs(float(other.counted_qty) - resolved_qty) > COUNT_TOLERANCE:
                other.status = "SUPERSEDED"

        conflict.status = CONFLICT_RESOLVED
        conflict.resolved_qty = resolved_qty
        conflict.resolved_by = resolver_code
        conflict.resolved_at = datetime.now()

        # El ítem refleja el valor oficial
        item = ProductCounterOrderItem.query.filter_by(
            order_id=order.id, product_code=conflict.product_code
        ).first()
        if item is not None:
            item.counted_qty = resolved_qty
            item.counted_by = resolver_code
            item.counted_at = datetime.now()
            item.status = "COUNTED"

        order.updated_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def order_ready_to_submit(order):
    """(listo, motivo) — todos los ítems contados y sin conflictos abiertos."""
    total = ProductCounterOrderItem.query.filter_by(order_id=order.id).count()
    if total == 0:
        return False, "La orden no tiene productos."

    counted = ProductCounterOrderItem.query.filter_by(
        order_id=order.id, status="COUNTED"
    ).count()
    if counted < total:
        return False, f"Faltan {total - counted} productos por contar."

    open_conflicts = ProductCounterConflict.query.filter_by(
        order_id=order.id, status=CONFLICT_OPEN
    ).count()
    if open_conflicts:
        return False, f"Hay {open_conflicts} conflicto(s) sin resolver."

    return True, ""


def get_order_effective_counts(order):
    """Conteos finales por producto de la orden para armar el reporte:
    prioriza el conteo RESOLVED; si no, el último COUNTED por producto."""
    counts = (
        ProductCounterCount.query.filter(
            ProductCounterCount.order_id == order.id,
            ProductCounterCount.status.in_(["COUNTED", "RESOLVED"]),
        )
        .order_by(ProductCounterCount.count_date.desc(), ProductCounterCount.id.desc())
        .all()
    )
    effective = {}
    for c in counts:
        effective.setdefault(c.product_code, c)
    return list(effective.values())


def submit_order(order, user_code):
    """Envía la orden: reporte ORDER + operaciones pendientes + SUBMITTED."""
    ready, reason = order_ready_to_submit(order)
    if not ready:
        raise ValueError(reason)

    counts = get_order_effective_counts(order)
    if not counts:
        raise ValueError("No hay conteos para enviar.")

    returned_reports = ProductCounterReport.query.filter_by(
        order_id=order.id, status=REPORT_RETURNED
    ).all()
    if any(_report_has_waiting_operations(returned) for returned in returned_reports):
        raise ValueError(
            "Hay operaciones de un reporte devuelto que siguen pendientes en Chyrstal. "
            "No se puede reenviar para evitar duplicar ajustes; solicita su cancelación "
            "por el procedimiento autorizado del ERP."
        )

    try:
        report = ProductCounterReport.query.filter_by(
            order_id=order.id, status=REPORT_DRAFT
        ).first()
        if report is None:
            report = ProductCounterReport(
                code="OC-TMP",
                period_id=order.period_id,
                order_id=order.id,
                kind="ORDER",
                store_code=order.store_code,
                created_by=user_code,
                status=REPORT_DRAFT,
            )
            db.session.add(report)
            db.session.flush()
            report.code = f"PC-{report.id:06d}"
            db.session.flush()

        # Vincula los conteos efectivos al reporte
        for c in counts:
            c.report_id = report.id
        db.session.flush()

        _submit_report(report, counts, order.store_code, user_code)

        order.status = "SUBMITTED"
        order.updated_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return report


# ============================================================================
# Revisión de reportes (Fase 4)
# ============================================================================

def get_reports_for_user(period, user_code, is_supervisor, status_filter=""):
    """Reportes del período: el supervisor ve todos; cada contador, los propios."""
    query = ProductCounterReport.query.filter(
        ProductCounterReport.period_id == period.id
    )
    if not is_supervisor:
        query = query.filter(ProductCounterReport.created_by == user_code)
    if status_filter in REPORT_STATUS_LABELS:
        query = query.filter(ProductCounterReport.status == status_filter)

    reports = query.order_by(
        ProductCounterReport.submitted_at.desc(), ProductCounterReport.id.desc()
    ).all()
    report_ids = [report.id for report in reports]
    if not report_ids:
        return []

    totals = dict(
        db.session.query(
            ProductCounterCount.report_id,
            func.count(ProductCounterCount.id),
        )
        .filter(ProductCounterCount.report_id.in_(report_ids))
        .group_by(ProductCounterCount.report_id)
        .all()
    )
    users = {
        user.code: user
        for user in User.query.filter(
            User.code.in_({report.created_by for report in reports})
        ).all()
    }
    orders = {
        order.id: order
        for order in ProductCounterOrder.query.filter(
            ProductCounterOrder.id.in_(
                {report.order_id for report in reports if report.order_id}
            )
        ).all()
    } if any(report.order_id for report in reports) else {}

    return [
        {
            "report": report,
            "total_counted": totals.get(report.id, 0),
            "creator": users.get(report.created_by),
            "order": orders.get(report.order_id),
        }
        for report in reports
    ]


def get_report_or_404(report_id):
    return db.session.get(ProductCounterReport, report_id)


def get_report_status_counts(period, user_code, is_supervisor):
    """Conteo de reportes por estado para las tarjetas de resumen."""
    query = db.session.query(
        ProductCounterReport.status, func.count(ProductCounterReport.id)
    ).filter(ProductCounterReport.period_id == period.id)
    if not is_supervisor:
        query = query.filter(ProductCounterReport.created_by == user_code)
    return dict(query.group_by(ProductCounterReport.status).all())


def user_can_access_report(report, user_code, is_supervisor):
    return report is not None and (
        is_supervisor or report.created_by == user_code
    )


def get_report_detail(report):
    counts = get_report_counts(report)
    product_codes = {count.product_code for count in counts}
    products = {
        product.code: product
        for product in Product.query.filter(
            Product.code.in_(product_codes)
        ).all()
    } if product_codes else {}
    units = {
        code: description
        for code, description in (
            db.session.query(ProductsUnit.product_code, Unit.description)
            .join(Unit, Unit.code == ProductsUnit.unit)
            .filter(
                ProductsUnit.product_code.in_(product_codes),
                ProductsUnit.main_unit.is_(True),
            ).all()
        )
    } if product_codes else {}
    counted_user_codes = {count.user_code for count in counts}
    participant_codes = set(counted_user_codes)
    if report.order_id:
        participant_codes.update(
            row[0]
            for row in db.session.query(ProductCounterCount.user_code)
            .filter(ProductCounterCount.order_id == report.order_id)
            .distinct().all()
        )
        order = db.session.get(ProductCounterOrder, report.order_id)
        if order:
            participant_codes.add(order.assigned_to)
        participant_codes.update(
            row[0]
            for row in db.session.query(ProductCounterOrderCollaborator.user_code)
            .filter(ProductCounterOrderCollaborator.order_id == report.order_id)
            .all()
        )
    user_map = {
        user.code: user
        for user in User.query.filter(User.code.in_(participant_codes)).all()
    } if participant_codes else {}
    count_users = {code: user_map.get(code) for code in counted_user_codes}
    return {
        "report": report,
        "period": db.session.get(ProductCounterPeriod, report.period_id),
        "counts": counts,
        "products": products,
        "units": units,
        "count_users": count_users,
        "participants": list(user_map.values()),
        "creator": db.session.get(User, report.created_by),
        "reviewer": db.session.get(User, report.reviewed_by)
        if report.reviewed_by else None,
        "store": get_store(report.store_code),
        "order": db.session.get(ProductCounterOrder, report.order_id)
        if report.order_id else None,
        "summary": summarize_counts(counts),
    }


def approve_report(report, supervisor_code):
    """Procesa las operaciones pendientes del reporte y lo aprueba en una
    sola transacción. La función del ERP aplica cada operación antes de
    retirar su marca wait.
    """
    locked_report = (
        ProductCounterReport.query.filter_by(id=report.id)
        .with_for_update()
        .first()
    )
    if locked_report is None:
        raise ValueError("Reporte no encontrado.")
    if locked_report.status != REPORT_PENDING_REVIEW:
        raise ValueError("El reporte ya no está pendiente de revisión.")

    try:
        operation_ids = {
            correlative
            for correlative in (
                locked_report.load_operation_correlative,
                locked_report.download_operation_correlative,
            )
            if correlative is not None
        }
        operations = []
        for correlative in sorted(operation_ids):
            operation = (
                InventoryOperation.query.filter_by(correlative=correlative)
                .with_for_update()
                .first()
            )
            if operation is None:
                raise ValueError(
                    f"No se encontró la operación {correlative} en Chyrstal."
                )
            if operation.wait is not True:
                raise ValueError(
                    f"La operación {correlative} ya no está pendiente. "
                    "Verifica su estado en Chyrstal antes de continuar."
                )
            operations.append(operation)

        for operation in operations:
            db.session.execute(
                text("SELECT save_inventory_operation(:operation_correlative)"),
                {"operation_correlative": operation.correlative},
            )
            db.session.flush()
            operation.wait = False

        locked_report.status = REPORT_APPROVED
        locked_report.reviewed_by = supervisor_code
        locked_report.reviewed_at = datetime.now()
        locked_report.updated_at = datetime.now()

        if locked_report.order_id:
            order = (
                ProductCounterOrder.query.filter_by(id=locked_report.order_id)
                .with_for_update()
                .first()
            )
            if order is not None:
                order.status = "COMPLETED"
                order.updated_at = datetime.now()

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return locked_report


def return_report(report, supervisor_code, reason):
    """Devuelve un reporte para revisión posterior; nunca procesa operaciones."""
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("Escribe el motivo de la devolución.")
    locked_report = (
        ProductCounterReport.query.filter_by(id=report.id)
        .with_for_update()
        .first()
    )
    if locked_report is None:
        raise ValueError("Reporte no encontrado.")
    if locked_report.status != REPORT_PENDING_REVIEW:
        raise ValueError("El reporte ya no está pendiente de revisión.")
    locked_report.status = REPORT_RETURNED
    locked_report.return_reason = reason
    locked_report.reviewed_by = supervisor_code
    locked_report.reviewed_at = datetime.now()
    locked_report.updated_at = datetime.now()
    if locked_report.order_id:
        order = db.session.get(ProductCounterOrder, locked_report.order_id)
        if order and order.status == "SUBMITTED":
            order.status = "IN_PROGRESS"
            order.updated_at = datetime.now()
        for conflict in ProductCounterConflict.query.filter_by(
            order_id=locked_report.order_id, status=CONFLICT_RESOLVED
        ).all():
            conflict.status = CONFLICT_OPEN
            conflict.resolved_qty = None
            conflict.resolved_by = None
            conflict.resolved_at = None
    db.session.commit()
    return locked_report


def get_report_history(
    user_code, is_supervisor, period_id="", store_code="", status_filter="", page=1
):
    """Historial de reportes con filtros y paginación."""
    query = ProductCounterReport.query
    if not is_supervisor:
        query = query.filter(ProductCounterReport.created_by == user_code)
    if period_id:
        query = query.filter(ProductCounterReport.period_id == period_id)
    if store_code:
        query = query.filter(ProductCounterReport.store_code == store_code)
    if status_filter in REPORT_STATUS_LABELS:
        query = query.filter(ProductCounterReport.status == status_filter)

    pagination = query.order_by(
        ProductCounterReport.created_at.desc(), ProductCounterReport.id.desc()
    ).paginate(page=page, per_page=25, error_out=False)
    reports = pagination.items
    report_ids = [report.id for report in reports]
    totals = dict(
        db.session.query(
            ProductCounterCount.report_id,
            func.count(ProductCounterCount.id),
        )
        .filter(ProductCounterCount.report_id.in_(report_ids))
        .group_by(ProductCounterCount.report_id)
        .all()
    ) if report_ids else {}
    users = {
        user.code: user
        for user in User.query.filter(
            User.code.in_({report.created_by for report in reports})
        ).all()
    } if reports else {}
    orders = {
        order.id: order
        for order in ProductCounterOrder.query.filter(
            ProductCounterOrder.id.in_(
                {report.order_id for report in reports if report.order_id}
            )
        ).all()
    } if any(report.order_id for report in reports) else {}

    periods = ProductCounterPeriod.query.order_by(
        ProductCounterPeriod.date_from.desc()
    ).all()
    period_map = {period.id: period for period in periods}
    entries = [
        {
            "report": report,
            "total_counted": totals.get(report.id, 0),
            "creator": users.get(report.created_by),
            "order": orders.get(report.order_id),
            "period": period_map.get(report.period_id),
        }
        for report in reports
    ]
    return entries, pagination, periods, get_stores()


def get_product_history(
    period_id, store_code, user_code="", status_filter="", department="",
    search="", page=1
):
    """Listado de productos del historial, con último conteo y totales."""
    query = Product.query.filter(Product.status == PRODUCT_ACTIVE_STATUS)
    if department:
        query = query.filter(Product.department == department)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(Product.code.ilike(term), Product.description.ilike(term),
                Product.referenc.ilike(term))
        )

    count_query = ProductCounterCount.query.filter(
        ProductCounterCount.period_id == period_id,
        ProductCounterCount.store_code == store_code,
        ProductCounterCount.status.in_(["COUNTED", "RESOLVED"]),
    )
    if user_code:
        count_query = count_query.filter(ProductCounterCount.user_code == user_code)
    counted_codes = count_query.with_entities(
        ProductCounterCount.product_code
    ).distinct().subquery()
    if status_filter == "counted":
        query = query.filter(Product.code.in_(counted_codes))
    elif status_filter == "pending":
        query = query.filter(~Product.code.in_(counted_codes))

    total_products = query.count()
    pagination = query.order_by(Product.description).paginate(
        page=page, per_page=40, error_out=False
    )
    products = pagination.items
    product_codes = [product.code for product in products]

    counts_query = ProductCounterCount.query.filter(
        ProductCounterCount.period_id == period_id,
        ProductCounterCount.store_code == store_code,
        ProductCounterCount.product_code.in_(product_codes or ["__none__"]),
        ProductCounterCount.status.in_(["COUNTED", "RESOLVED"]),
    )
    if user_code:
        counts_query = counts_query.filter(ProductCounterCount.user_code == user_code)
    counts = counts_query.order_by(
        ProductCounterCount.count_date.desc(), ProductCounterCount.id.desc()
    ).all() if product_codes else []
    latest = {}
    for count in counts:
        latest.setdefault(count.product_code, count)

    dept_map = {
        dept.code: dept.description
        for dept in Department.query.filter(
            Department.code.in_({p.department for p in products if p.department})
        ).all()
    } if products else {}
    unit_map = {
        code: description
        for code, description in (
            db.session.query(ProductsUnit.product_code, Unit.description)
            .join(Unit, Unit.code == ProductsUnit.unit)
            .filter(
                ProductsUnit.product_code.in_(product_codes or ["__none__"]),
                ProductsUnit.main_unit.is_(True),
            ).all()
        )
    } if product_codes else {}
    user_codes = {count.user_code for count in counts}
    users = {
        user.code: user
        for user in User.query.filter(User.code.in_(user_codes)).all()
    } if user_codes else {}
    rows = [
        {
            "product": product,
            "department": dept_map.get(product.department, "—"),
            "unit": unit_map.get(product.code, "—"),
            "last_count": latest.get(product.code),
            "last_user": users.get(latest[product.code].user_code)
            if product.code in latest else None,
        }
        for product in products
    ]
    counted_total = (
        db.session.query(func.count(func.distinct(ProductCounterCount.product_code)))
        .filter(
            ProductCounterCount.period_id == period_id,
            ProductCounterCount.store_code == store_code,
            ProductCounterCount.status.in_(["COUNTED", "RESOLVED"]),
        )
        .filter(ProductCounterCount.user_code == user_code if user_code else True)
        .scalar() or 0
    )
    overall_products = Product.query.filter(
        Product.status == PRODUCT_ACTIVE_STATUS
    ).count()
    if department:
        overall_products = Product.query.filter(
            Product.status == PRODUCT_ACTIVE_STATUS,
            Product.department == department,
        ).count()
    if search:
        term = f"%{search.strip()}%"
        overall_query = Product.query.filter(Product.status == PRODUCT_ACTIVE_STATUS)
        overall_query = overall_query.filter(
            or_(Product.code.ilike(term), Product.description.ilike(term),
                Product.referenc.ilike(term))
        )
        if department:
            overall_query = overall_query.filter(Product.department == department)
        overall_products = overall_query.count()
    return rows, pagination, overall_products, counted_total


def get_product_count_history(product_code, period_id, store_code, user_code=""):
    product = Product.query.filter_by(code=product_code).first()
    if product is None:
        return None, [], "—"
    query = ProductCounterCount.query.filter_by(
        product_code=product_code,
        period_id=period_id,
        store_code=store_code,
    ).order_by(ProductCounterCount.count_date.desc(), ProductCounterCount.id.desc())
    if user_code:
        query = query.filter(ProductCounterCount.user_code == user_code)
    counts = query.all()
    user_codes = {count.user_code for count in counts}
    users = {
        user.code: user
        for user in User.query.filter(User.code.in_(user_codes)).all()
    } if user_codes else {}
    unit = (
        db.session.query(Unit.description)
        .join(ProductsUnit, ProductsUnit.unit == Unit.code)
        .filter(ProductsUnit.product_code == product_code,
                ProductsUnit.main_unit.is_(True))
        .first()
    )
    entries = [{"count": count, "user": users.get(count.user_code)} for count in counts]
    return product, entries, unit[0] if unit else "—"
