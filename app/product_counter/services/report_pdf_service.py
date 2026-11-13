"""Fallback PDF renderer for environments where wkhtmltopdf is unavailable."""

from io import BytesIO

import pymupdf as fitz


PAGE_WIDTH = 612
PAGE_HEIGHT = 792
LEFT = 36
RIGHT = 576


def _wrap(text, width, font_size, font="helv"):
    text = str(text or "—")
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


def render_report_pdf(context):
    """Genera un PDF carta con cabecera, resumen y detalle multipágina."""
    doc = fitz.open()
    report = context["report"]
    counts = context["counts"]
    products = context["products"]
    summary = context["summary"]

    def new_page():
        return doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)

    page = new_page()
    y = 42
    page.insert_text((LEFT, y), context["title"], fontsize=17, fontname="hebo")
    y += 17
    page.insert_text(
        (LEFT, y + 2),
        f"Toolbox Chrystal · Generado {context['now']().strftime('%d/%m/%Y %H:%M')}",
        fontsize=8,
        fontname="helv",
        color=(0.35, 0.35, 0.35),
    )
    y += 14
    page.draw_line((LEFT, y), (RIGHT, y), color=(0.15, 0.15, 0.15), width=1.5)
    y += 14

    order = context.get("order")
    store = context.get("store")
    creator = context.get("creator")
    period = context.get("period")
    meta = [
        f"Reporte: {report.code} · {'Orden' if report.kind == 'ORDER' else 'Inventario libre'} · {context['status_label']}",
        f"Contador: {creator.description if creator else report.created_by} ({report.created_by})",
        f"Depósito: {store.description if store else report.store_code} ({report.store_code})",
        f"Período: {period.name if period else '—'} · Enviado: {report.submitted_at.strftime('%d/%m/%Y %H:%M') if report.submitted_at else '—'}",
    ]
    if order:
        meta.append(f"Orden: {order.code} — {order.name}")
    for line in meta:
        wrapped = _wrap(line, RIGHT - LEFT, 8)
        for part in wrapped:
            page.insert_text((LEFT, y), part, fontsize=8, fontname="helv")
            y += 11
    y += 7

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
        page.insert_text((x0 + 6, y + 13), label, fontsize=7, fontname="helv")
        page.insert_text((x0 + 6, y + 31), value, fontsize=10, fontname="hebo")
    y += 55
    page.insert_text((LEFT, y), "DETALLE DEL CONTEO", fontsize=10, fontname="hebo")
    y += 8

    columns = [LEFT, 104, 252, 292, 366, 418, 470, 522, RIGHT]
    headers = ["Código", "Producto", "Unidad", "Contó", "Sistema", "Contado", "Diferencia", "Operación"]
    row_font = 7

    def draw_table_header(target, top):
        target.draw_rect(
            fitz.Rect(LEFT, top, RIGHT, top + 22),
            color=(0.86, 0.88, 0.90),
            fill=(0.91, 0.92, 0.93),
            width=0.6,
        )
        for i, label in enumerate(headers):
            target.insert_textbox(
                fitz.Rect(columns[i] + 4, top + 4, columns[i + 1] - 4, top + 19),
                label,
                fontsize=7,
                fontname="hebo",
                align=2 if i in (2, 3, 4) else 0,
            )

    draw_table_header(page, y)
    y += 22

    for count in counts:
        product = products.get(count.product_code)
        values = [
            count.product_code,
            product.description if product else "Producto no disponible",
            context["units"].get(count.product_code, "—"),
            (context["count_users"].get(count.user_code).description
             if context["count_users"].get(count.user_code) else count.user_code),
            f"{float(count.system_qty or 0):.2f}",
            f"{float(count.counted_qty or 0):.2f}",
            f"{float(count.difference or 0):+.2f}",
            "Carga" if count.operation_type == "LOAD" else "Descarga" if count.operation_type == "DOWNLOAD" else "—",
        ]
        wrapped = [
            _wrap(value, columns[index + 1] - columns[index] - 8, row_font)
            for index, value in enumerate(values)
        ]
        height = max(22, max(len(lines) for lines in wrapped) * 10 + 8)
        if y + height > PAGE_HEIGHT - 45:
            page = new_page()
            y = 38
            page.insert_text((LEFT, y), f"{report.code} · Detalle del conteo (continuación)", fontsize=10, fontname="hebo")
            y += 10
            draw_table_header(page, y)
            y += 22

        page.draw_rect(fitz.Rect(LEFT, y, RIGHT, y + height), color=(0.65, 0.65, 0.65), width=0.45)
        for x in columns[1:-1]:
            page.draw_line((x, y), (x, y + height), color=(0.65, 0.65, 0.65), width=0.45)
        for i, lines in enumerate(wrapped):
            cell = fitz.Rect(columns[i] + 4, y + 4, columns[i + 1] - 4, y + height - 3)
            page.insert_textbox(
                cell,
                "\n".join(lines),
                fontsize=row_font,
                fontname="helv",
                align=2 if i in (4, 5, 6) else 0,
            )
        y += height

    participant_names = [
        f"{user.description} ({user.code})" for user in context.get("participants", [])
    ]
    if participant_names:
        y += 14
        if y > PAGE_HEIGHT - 60:
            page = new_page()
            y = 46
        page.insert_text((LEFT, y), "USUARIOS PARTICIPANTES", fontsize=9, fontname="hebo")
        y += 13
        for line in _wrap(" · ".join(participant_names), RIGHT - LEFT, 8):
            if y > PAGE_HEIGHT - 45:
                page = new_page()
                y = 46
            page.insert_text((LEFT, y), line, fontsize=8, fontname="helv")
            y += 11

    if report.status == "APPROVED":
        reviewer = context.get("reviewer")
        y += 16
        if y > PAGE_HEIGHT - 54:
            page = new_page()
            y = 46
        reviewer_name = reviewer.description if reviewer else report.reviewed_by
        approval = f"Aprobado por: {reviewer_name} · {report.reviewed_at.strftime('%d/%m/%Y %H:%M') if report.reviewed_at else '—'}"
        page.draw_rect(fitz.Rect(LEFT, y, RIGHT, y + 28), color=(0.4, 0.4, 0.4), width=0.7)
        page.insert_text((LEFT + 8, y + 18), approval, fontsize=8, fontname="helv")

    for page_number, page in enumerate(doc, start=1):
        page.insert_textbox(
            fitz.Rect(LEFT, PAGE_HEIGHT - 29, RIGHT, PAGE_HEIGHT - 16),
            f"Documento generado por Contador de Productos · {report.code} · Página {page_number}",
            fontsize=7,
            fontname="helv",
            align=1,
            color=(0.4, 0.4, 0.4),
        )

    output = BytesIO(doc.tobytes())
    doc.close()
    return output.getvalue()
