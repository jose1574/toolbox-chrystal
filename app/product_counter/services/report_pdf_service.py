"""Fallback PDF renderer for environments where wkhtmltopdf is unavailable."""

from io import BytesIO

import pymupdf as fitz


PAGE_WIDTH = 612
PAGE_HEIGHT = 792
LEFT = 36
RIGHT = 576

ROW_FONT = 7
LINE_HEIGHT = 9.2
ROW_MIN_HEIGHT = 20


def _wrap(text, width, font_size, font="helv"):
    text = str(text if text is not None else "—")
    words = text.split()
    if not words:
        return [""]
    lines = []
    line = ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if fitz.get_text_length(candidate, fontname=font, fontsize=font_size) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        if fitz.get_text_length(word, fontname=font, fontsize=font_size) <= width:
            line = word
            continue
        chunk = ""
        for char in word:
            if fitz.get_text_length(chunk + char, fontname=font, fontsize=font_size) > width:
                lines.append(chunk)
                chunk = char
            else:
                chunk += char
        line = chunk
    if line:
        lines.append(line)
    return lines or [""]


def _write(page, x, baseline, text, size, font="helv", color=None):
    """Inserta una línea de texto sin depender de cajas que puedan fallar."""
    kwargs = {"fontsize": size, "fontname": font}
    if color is not None:
        kwargs["color"] = color
    page.insert_text((x, baseline), str(text), **kwargs)


def _write_block(page, x, top, text, width, size, font="helv", color=None,
                 align=0, line_height=None):
    """Escribe texto envuelto dentro de un ancho y devuelve el y inferior."""
    line_height = line_height or size * 1.3
    lines = _wrap(text, width, size, font)
    baseline = top + size
    for line in lines:
        if align == 2:
            line_x = x + width - fitz.get_text_length(line, fontname=font, fontsize=size)
        elif align == 1:
            line_x = x + (width - fitz.get_text_length(line, fontname=font, fontsize=size)) / 2
        else:
            line_x = x
        _write(page, line_x, baseline, line, size, font, color)
        baseline += line_height
    return top + len(lines) * line_height


def render_report_pdf(context):
    """Genera un PDF carta con cabecera, resumen y detalle multipágina."""
    doc = fitz.open()
    report = context["report"]
    counts = context["counts"]
    products = context["products"]
    summary = context["summary"]

    def new_page():
        return doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)

    def ensure_space(target_page, target_y, needed, continuation_title):
        """Salta de página si el bloque no cabe completo."""
        if target_y + needed <= PAGE_HEIGHT - 45:
            return target_page, target_y
        page = new_page()
        _write(page, LEFT, 44, continuation_title, 10, "hebo")
        return page, 56

    page = new_page()
    y = 46
    _write(page, LEFT, y, context["title"], 17, "hebo")
    y += 16
    _write(
        page, LEFT, y + 2,
        f"Toolbox Chrystal · Generado {context['now']().strftime('%d/%m/%Y %H:%M')}",
        8, "helv", (0.35, 0.35, 0.35),
    )
    y += 14
    page.draw_line((LEFT, y), (RIGHT, y), color=(0.15, 0.15, 0.15), width=1.5)
    y += 16

    order = context.get("order")
    store = context.get("store")
    creator = context.get("creator")
    period = context.get("period")
    submitted = (
        report.submitted_at.strftime("%d/%m/%Y %H:%M") if report.submitted_at else "—"
    )
    meta = [
        f"Reporte: {report.code} · {'Orden' if report.kind == 'ORDER' else 'Inventario libre'} · {context['status_label']}",
        f"Contador: {creator.description if creator else report.created_by} ({report.created_by})",
        f"Depósito: {store.description if store else report.store_code} ({report.store_code})",
        f"Período: {period.name if period else '—'} · Enviado: {submitted}",
    ]
    if order:
        meta.append(f"Orden: {order.code} — {order.name}")

    half = (RIGHT - LEFT) / 2
    row_top = y
    for index, line in enumerate(meta):
        column = index % 2
        _write_block(page, LEFT + column * half, row_top, line, half - 12, 8)
        if column == 1 or index == len(meta) - 1:
            row_top += 13
    y = row_top + 6

    cards = [
        ("Productos", str(len(counts))),
        ("Sobrantes / carga", f"{len(summary['positives'])} (+{summary['total_positive']:.2f})"),
        ("Faltantes / descarga", f"{len(summary['negatives'])} ({summary['total_negative']:.2f})"),
        ("Sin diferencia", str(len(summary["zeros"]))),
    ]
    card_width = (RIGHT - LEFT) / 4
    for index, (label, value) in enumerate(cards):
        x0 = LEFT + index * card_width
        rect = fitz.Rect(x0, y, x0 + card_width, y + 42)
        page.draw_rect(rect, color=(0.55, 0.55, 0.55), width=0.6)
        _write_block(page, x0 + 6, y + 7, label, card_width - 12, 7)
        _write(page, x0 + 6, y + 32, value, 10, "hebo")
    y += 56

    columns = [LEFT, 104, 252, 292, 366, 418, 470, 522, RIGHT]
    headers = ["Código", "Producto", "Unidad", "Contó", "Sistema", "Contado", "Diferencia", "Operación"]
    numeric = {4, 5, 6}

    def draw_table_header(target, top):
        target.draw_rect(
            fitz.Rect(LEFT, top, RIGHT, top + 20),
            color=(0.86, 0.88, 0.90),
            fill=(0.91, 0.92, 0.93),
            width=0.6,
        )
        for i, label in enumerate(headers):
            width = columns[i + 1] - columns[i] - 8
            _write_block(
                target, columns[i] + 4, top + 6, label, width, 7, "hebo",
                align=2 if i in numeric else 0,
            )

    page, y = ensure_space(page, y, 60, f"{report.code} · Detalle del conteo")
    _write(page, LEFT, y, "DETALLE DEL CONTEO", 10, "hebo")
    y += 10
    draw_table_header(page, y)
    y += 20

    for count in counts:
        product = products.get(count.product_code)
        values = [
            count.product_code,
            product.description if product else "Producto no disponible",
            context["units"].get(count.product_code, "—"),
            (
                context["count_users"].get(count.user_code).description
                if context["count_users"].get(count.user_code)
                else (count.user_code or "—")
            ),
            f"{float(count.system_qty or 0):.2f}",
            f"{float(count.counted_qty or 0):.2f}",
            f"{float(count.difference or 0):+.2f}",
            (
                "Carga" if count.operation_type == "LOAD"
                else "Descarga" if count.operation_type == "DOWNLOAD"
                else "Sin diferencia"
            ),
        ]
        wrapped = [
            _wrap(value, columns[index + 1] - columns[index] - 8, ROW_FONT)
            for index, value in enumerate(values)
        ]
        height = max(ROW_MIN_HEIGHT, max(len(lines) for lines in wrapped) * LINE_HEIGHT + 9)

        if y + height > PAGE_HEIGHT - 45:
            page = new_page()
            y = 44
            _write(page, LEFT, y, f"{report.code} · Detalle del conteo (continuación)", 10, "hebo")
            y += 10
            draw_table_header(page, y)
            y += 20

        page.draw_rect(fitz.Rect(LEFT, y, RIGHT, y + height), color=(0.65, 0.65, 0.65), width=0.45)
        for x in columns[1:-1]:
            page.draw_line((x, y), (x, y + height), color=(0.65, 0.65, 0.65), width=0.45)

        for i, lines in enumerate(wrapped):
            width = columns[i + 1] - columns[i] - 8
            _write_block(
                page, columns[i] + 4, y + 5, "\n".join(lines), width, ROW_FONT,
                align=2 if i in numeric else 0, line_height=LINE_HEIGHT,
            )
        y += height

    operations = [
        ("Carga (sobrantes)", report.load_operation_correlative),
        ("Descarga (faltantes)", report.download_operation_correlative),
    ]
    operations = [(label, code) for label, code in operations if code]
    if operations:
        page, y = ensure_space(page, y, 20 + len(operations) * 16,
                               f"{report.code} · Operaciones relacionadas")
        y += 14
        _write(page, LEFT, y, "OPERACIONES RELACIONADAS", 9, "hebo")
        y += 8
        header = fitz.Rect(LEFT, y, RIGHT, y + 18)
        page.draw_rect(header, color=(0.86, 0.88, 0.90), fill=(0.91, 0.92, 0.93), width=0.6)
        _write_block(page, LEFT + 4, y + 5, "Tipo", 180, 7, "hebo")
        _write_block(page, LEFT + 190, y + 5, "Correlativo", 150, 7, "hebo")
        _write_block(page, LEFT + 350, y + 5, "Estado", 180, 7, "hebo")
        y += 18
        state = "Procesada" if report.status == "APPROVED" else "Pendiente de aprobación"
        for label, code in operations:
            page.draw_rect(fitz.Rect(LEFT, y, RIGHT, y + 16), color=(0.65, 0.65, 0.65), width=0.45)
            _write_block(page, LEFT + 4, y + 4, label, 180, 7)
            _write_block(page, LEFT + 190, y + 4, code, 150, 7)
            _write_block(page, LEFT + 350, y + 4, state, 180, 7)
            y += 16

    participants = context.get("participants") or []
    if participants:
        names = " · ".join(f"{user.description} ({user.code})" for user in participants)
        block_height = len(_wrap(names, RIGHT - LEFT, 8)) * 11 + 22
        page, y = ensure_space(page, y, block_height,
                               f"{report.code} · Usuarios participantes")
        y += 16
        _write(page, LEFT, y, "USUARIOS PARTICIPANTES", 9, "hebo")
        y += 13
        y = _write_block(page, LEFT, y, names, RIGHT - LEFT, 8, line_height=11)

    if report.status == "APPROVED":
        reviewer = context.get("reviewer")
        reviewer_name = reviewer.description if reviewer else report.reviewed_by
        reviewed = (
            report.reviewed_at.strftime("%d/%m/%Y %H:%M") if report.reviewed_at else "—"
        )
        approval = f"Aprobado por: {reviewer_name} · {reviewed}"
        page, y = ensure_space(page, y, 46, f"{report.code} · Aprobación")
        y += 16
        page.draw_rect(fitz.Rect(LEFT, y, RIGHT, y + 30), color=(0.4, 0.4, 0.4), width=0.7)
        _write_block(page, LEFT + 8, y + 10, approval, RIGHT - LEFT - 16, 8)
        y += 30

    for page_number, target in enumerate(doc, start=1):
        footer = (
            f"Documento generado por Contador de Productos · {report.code}"
            f" · Página {page_number} de {doc.page_count}"
        )
        _write_block(
            target, LEFT, PAGE_HEIGHT - 32, footer, RIGHT - LEFT, 7,
            color=(0.4, 0.4, 0.4), align=1,
        )

    output = BytesIO(doc.tobytes())
    doc.close()
    return output.getvalue()
