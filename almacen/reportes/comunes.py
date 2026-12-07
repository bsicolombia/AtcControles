from django.http import HttpResponse
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter



def _respuesta_excel(nombre):
    response = HttpResponse(
        content_type=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )
    response["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return response


def _hoja_carta(ws, vertical=True):
    """Impresión en carta, 1 página de ancho, encabezado repetido."""
    from openpyxl.worksheet.properties import PageSetupProperties

    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation = (
        ws.ORIENTATION_PORTRAIT if vertical else ws.ORIENTATION_LANDSCAPE
    )
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_margins.left = ws.page_margins.right = 0.25
    ws.page_margins.top = ws.page_margins.bottom = 0.4
    ws.print_options.horizontalCentered = True

def _estilo_tabla(ws, fila_enc, anchos, color="1E3A5F"):
    """Estiliza el encabezado de la fila indicada y fija anchos de columna."""
    for celda in ws[fila_enc]:
        if celda.value is None:
            continue
        celda.font = Font(bold=True, color="FFFFFF", size=9)
        celda.fill = PatternFill("solid", fgColor=color)
        celda.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
    ws.row_dimensions[fila_enc].height = 30

    for i, ancho in enumerate(anchos, 1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    for fila in ws.iter_rows(min_row=fila_enc + 1):
        for celda in fila:
            celda.font = Font(size=9)
            celda.alignment = Alignment(vertical="center", wrap_text=True)

    ws.freeze_panes = ws.cell(fila_enc + 1, 1)
    ws.print_title_rows = f"{fila_enc}:{fila_enc}"
    ws.auto_filter.ref = (
        f"A{fila_enc}:{get_column_letter(len(anchos))}{ws.max_row}"
    )


def _respuesta_pdf(nombre, elementos, titulo, orientacion="vertical"):
    """
    elementos acepta:
      {"titulo": "..."}        -> título de sección
      [[fila], ...]            -> tabla con columnas iguales
      ([[fila], ...], pesos)   -> tabla con anchos relativos por columna
    vertical = carta vertical (cabe en una hoja de ancho).
    """
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import landscape, legal, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle,
    )

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{nombre}"'

    pagina = letter if orientacion == "vertical" else landscape(legal)
    doc = SimpleDocTemplate(
        response, pagesize=pagina,
        leftMargin=8 * mm, rightMargin=8 * mm,
        topMargin=10 * mm, bottomMargin=10 * mm, title=titulo,
    )

    azul = colors.HexColor("#1e3a5f")
    st_titulo = ParagraphStyle(
        "T", fontName="Helvetica-Bold", fontSize=13, leading=16,
        alignment=TA_CENTER, textColor=azul, spaceAfter=8,
    )
    st_seccion = ParagraphStyle(
        "S", fontName="Helvetica-Bold", fontSize=8.5, leading=11,
        textColor=azul, spaceBefore=7, spaceAfter=4,
    )

    historia = [Paragraph(escape(str(titulo)), st_titulo)]

    for el in elementos:
        if isinstance(el, dict) and "titulo" in el:
            historia.append(Paragraph(escape(str(el["titulo"])), st_seccion))
            continue

        pesos = None
        if isinstance(el, tuple):
            el, pesos = el
        if not el:
            continue

        n = len(el[0])
        pesos = pesos or [1] * n
        size = 7.5 if n <= 6 else 6.5 if n <= 9 else 6

        st_hdr = ParagraphStyle(
            "H", fontName="Helvetica-Bold", fontSize=size, leading=size + 1,
            alignment=TA_CENTER, textColor=colors.white,
        )
        st_txt = ParagraphStyle(
            "C", fontName="Helvetica", fontSize=size, leading=size + 1,
        )
        st_num = ParagraphStyle(
            "N", parent=st_txt, alignment=TA_CENTER,
        )

        datos = []
        for i, fila in enumerate(el):
            celdas = []
            for v in fila:
                txt = escape(str(v if v is not None else ""))
                if i == 0:
                    celdas.append(Paragraph(txt, st_hdr))
                else:
                    es_num = isinstance(v, (int, float))
                    celdas.append(Paragraph(txt, st_num if es_num else st_txt))
            datos.append(celdas)

        total = float(sum(pesos))
        tabla = LongTable(
            datos,
            colWidths=[doc.width * p / total for p in pesos],
            repeatRows=1, hAlign="LEFT",
        )
        tabla.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), azul),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f1f5f9")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        historia.append(tabla)
        historia.append(Spacer(1, 6))

    doc.build(historia)
    return response


def formato_fecha(d):
    return d.strftime("%d/%m/%Y") if d else ""

# ---------- helpers ----------
def _nombre(u):
    return (u.get_full_name() or u.username) if u else ""

def _cedula(u):
    return getattr(u, "cedula", "") or ""
