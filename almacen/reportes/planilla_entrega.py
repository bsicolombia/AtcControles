from ..selectors import agrupar_items
from types import SimpleNamespace
from django.shortcuts import get_object_or_404
from ..models import EntregaMaterial
from ..reportes.comunes import _nombre, _cedula

BLOQUE_IZQUIERDO = [
    ("MEDIDORES", [
        ("2000005", "Medidor G4,0 Diafragma Izq 6m³/h Digital"),
        ("2000007", "Medidor G6,0 Diafragma Izq 10m³/hDigital"),
        ("2000009", "Medidor G10 Diafragma Izq 16m³/h"),
        ("2000013", "Medidor G40 Diafragma Izq 60m³/h Digital"),
        ("2000063", "Medidor G25 Diafragma Izq 40m³/h Digital"),
        ("2000064", "Medidor G2,5 Diafragma Izq 4m³/h Torn"),
        ("2000905", "Medidor G1,6 Diafragma Der 2,5m³/h Torn"),
        ("2000906", "Medidor G1,6 Diafragma Izq 2,5m³/h Torn"),
        ("2000925", "Medidor G4 Diaf. Izq 6m³/h Digital 152mm"),
        ("2000926", "Medidor G10 Diaf.Izq16m³/h Digital 209mm"),
        ("2000927", "Medidor G16 Diaf.Izq25m³/h Digital 209mm"),
        ("2001006", "Medidor G10 Diaf.Izq16m³/h Digital Slim"),
    ]),
    ("REGULADORES", [
        ("2600017", "Reg unica etapa cortexbaja 6m3/h"),
        ("2600951", "Reg primera etapa C1 0 - 10 m3/h TapaSeg"),
        ("2600952", "Reg primera etapa C1 0 - 40 m3/h TapaSeg"),
        ("2600953", "Reg primera etapa C1 11 - 25m3/h TapaSeg"),
        ("2600954", "Reg primera etapa C2 26 - 40m3/h TapaSeg"),
        ("2600955", "Reg primera etapa C3>81m3/h RP50 TapaSeg"),
        ("2600956", "Reg segunda etapa C1 0 - 10 m3/h TapaSeg"),
        ("2600957", "Reg segunda etapa C1 11 - 20m3/h TapaSeg"),
        ("2600958", "Reg segunda etapa C2 > 31 m3/h TapaSeg"),
        ("2600959", 'Reg unica etapa 0 - 4m3/h ½" h-h TapaSeg'),
        ("2600960", 'Reg unica etapa 0 - 4m3/h ½" h-m26 TapaS'),
        ("2600961", "Reg unica etapa C1 5 - 10 m3/h TapaSeg"),
        ("2600962", "Reg unica etapa C2 11 - 25 m3/h TapaSeg"),
        ("2600963", "Reg unica etapa C3 26 - 40 m3/h TapaSeg"),
        ("2600964", "Reg unica etapa cortexbaja 6m3/h TapaSeg"),
    ]),
    ("VALVULAS", [
        ("3000072", 'Valv bola BR ½"hNPTx½"hNPT maneral corto'),
        ("3000074", 'Valv bola BR ½"mNPTx½"hNPT tuerca m26'),
        ("3000075", 'Valv bola BR ½"mNPTx½"hNPT tuerca m32'),
        ("3000076", 'Valv bola BR ¾"hNPTx¾"hNPT'),
        ("3000078", 'Valv bola BR 1/8"mNPT toma de presion'),
    ]),
    ("CONECTORES", [
        ("3000009", "Conector medidor G1,6 - G2,5"),
        ("3000010", "Conector medidor G1,6 toma de presion"),
        ("3000012", "Conector medidor G4,0 toma de presion"),
        ("3000013", 'Conector medidor rosca 1¼"'),
        ("3000014", 'Conector medidor rosca 1½"'),
        ("3001513", 'Conector medidor G25 G2 ½"'),
        ("3001517", 'Conector medidor G25 G2 ½" toma presion'),
    ]),
    ("ADAPTADORES", [
        ("3000003", 'Adaptador BR ¾" mNPT x m26'),
        ("3000004", 'Adaptador BR elevador ½"m26 x ½"mNPT'),
    ]),
    ("T8", [
        ("T81", "Dispositivo T8 1/2"),
        ("T82", "Dispositivo T8 3/4"),
    ]),
    ("EMPAQUES", [
        ("EM01", "Empaque 3/4"),
        ("3000024", "Empaque caucho conec domic 21,4x15x4,3mm"),
        ("EM03", "Empaque universal"),
    ]),
]

BLOQUE_DERECHO = [
    ("NIPLES", [
        ("N01", 'Niple galv ½"x01"'),
        ("N02", 'Niple galv ½"x01½"'),
        ("N03", 'Niple galv ½"x02"'),
        ("N04", 'Niple galv ½"x03"'),
        ("N05", 'Niple galv ½"x04"'),
        ("N06", 'Niple galv ½"x05"'),
        ("N07", 'Niple galv ½"x06"'),
        ("N08", 'Niple galv ½"x07"'),
        ("N09", 'Niple galv ¾"x01"'),
        ("N10", 'Niple galv ¾"x01½"'),
        ("N11", 'Niple galv ¾"x02"'),
        ("N12", 'Niple galv ¾"x03"'),
        ("N13", 'Niple galv ¾"x04"'),
        ("N14", 'Niple galv ¾"x05"'),
        ("N15", 'Niple galv ¾"x06"'),
        ("N16", 'Niple galv ¾"x07"'),
    ]),
    ("UNIONES", [
        ("U01", 'Union galv ½" roscable'),
        ("U02", 'Union galv ¾" roscable'),
        ("UHH1", 'Universal ½ plana h-h'),
    ]),
    ("CODOS", [
        ("C1", "Codo ½"),
        ("C2", "Codo ¾"),
        ("CC1", "Codo calle ½"),
        ("CC2", "Codo calle ¾"),
    ]),
    ("B", [
        ("B1", 'Bushing galv ¾" mnpt x ½" hnpt'),
    ]),
    ("AC", [
        ("AC", "Anticorrosivo"),
    ]),
    ("PEGANTE", [
        ("FA", "Fuerza alta"),
        ("FM", "Fuerza media"),
    ]),
]

# Códigos viejos que ahora se muestran bajo otro código en la planilla
ALIAS_CODIGOS = {"EM02": "3000024"}


def _asignados_unificados(e):
    """agrupar_items(e) con los códigos viejos sumados al código nuevo."""
    datos = {k: dict(v) for k, v in agrupar_items(e).items()}

    for viejo, nuevo in ALIAS_CODIGOS.items():
        if viejo not in datos:
            continue
        v = datos.pop(viejo)
        d = datos.setdefault(nuevo, {"cantidad": 0, "seriales": []})
        d["cantidad"] = (d.get("cantidad") or 0) + (v.get("cantidad") or 0)
        d["seriales"] = list(d.get("seriales", [])) + list(v.get("seriales", []))

    return datos


def _resumen_ivt(e):
    """Devuelve (consecutivo_inicial, cantidad, consecutivo_final)
    a partir de las líneas de IVT de la entrega o devolución."""
    rangos = list(
        e.items.filter(ivt_inicial__isnull=False)
        .values_list("ivt_inicial", "ivt_final")
    )
    if not rangos:
        return "", "", ""

    inicial = min(r[0] for r in rangos)
    final = max(r[1] for r in rangos)
    cantidad = sum(r[1] - r[0] + 1 for r in rangos)

    return f"{inicial:05d}", cantidad, f"{final:05d}"

def construir_pdf(e):
    """Recibe la entrega (o el formato vacio) y devuelve los bytes del PDF.
    Hoja 1: materiales + resumen IVT. Hoja 2: accesorios + texto legal + firmas."""
    from io import BytesIO
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import (
        Flowable, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
        Table, TableStyle,
    )

    es_devolucion = e.tipo == EntregaMaterial.Tipo.DEVOLUCION

    titulo_izq = (
        "DEVOLUCION DE MATERIAL A TECNICOS ATC"
        if es_devolucion else
        "ASIGNACION DE MATERIAL A TECNICOS ATC"
    )
    titulo_der = (
        "DEVOLUCION DE ACCESORIOS A TECNICOS ATC"
        if es_devolucion else
        "ASIGNACION DE ACCESORIOS A TECNICOS ATC"
    )
    etiqueta_fecha = "FECHA DEVOLUCION" if es_devolucion else "FECHA ASIGNACION"

    nombre_tecnico = escape(str(_nombre(e.tecnico) or ""))
    cedula_tecnico = escape(str(_cedula(e.tecnico) or ""))
    nombre_asigna = ""
    cargo_asigna = ""
    fecha_txt = escape(e.fecha.strftime("%d/%m/%Y"))

    asignados = _asignados_unificados(e)

    ivt_ini, ivt_cant, ivt_fin = _resumen_ivt(e)
    h_ivt = 16

    # ------------------------------------------------------------
    # Documento
    # ------------------------------------------------------------
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        title=f"Planilla {e.codigo}",
        leftMargin=0.5 * cm,
        rightMargin=0.5 * cm,
        topMargin=0.5 * cm,
        bottomMargin=0.5 * cm,
    )

    # El frame de SimpleDocTemplate trae 6pt de padding por lado.
    ancho_util = doc.width - 12
    alto_util = doc.height - 12 - 6  # 6pt de seguridad

    gris_hdr = colors.HexColor("#D9E1F2")
    gris_cat = colors.HexColor("#F2F4F8")

    def estilo(nombre, size, bold=False, align=TA_CENTER, leading=None):
        return ParagraphStyle(
            nombre,
            fontName="Helvetica-Bold" if bold else "Helvetica",
            fontSize=size,
            leading=leading or size + 1.5,
            alignment=align,
        )

    st_tit = estilo("Titulo", 12, True, leading=14)
    st_sub = estilo("Sub", 7.5, True)
    st_hdr = estilo("Hdr", 8.5, True)
    st_cod = estilo("Cod", 8, False)
    st_cod_b = estilo("CodB", 8, True)
    st_txt_c = estilo("TxtC", 9, False)
    st_txt_l = estilo("TxtL", 9, False, align=TA_LEFT)
    st_cant = estilo("Cant", 8.5, True)
    st_ser = estilo("Ser", 5.2, False)      # 16 dígitos en un solo renglón
    st_legal = estilo("Legal", 8.5, False, align=TA_JUSTIFY, leading=12)
    st_lbl = estilo("Lbl", 8, True, align=TA_LEFT)
    st_val = estilo("Val", 8.5, False, align=TA_LEFT)
    st_lbl_s = estilo("LblS", 6.5, True, align=TA_LEFT)
    st_val_s = estilo("ValS", 7.5, True, align=TA_LEFT)

    # Etiquetas de categoria partidas en dos lineas (como en la planilla)
    etiquetas_cat = {
        "ADAPTADORES": "ADAPT\nADORES",
        "PEGANTE": "PEGAN\nTE",
    }

    class TextoVertical(Flowable):
        """Texto girado 90 grados que se ajusta al alto de la celda."""

        def __init__(self, texto, ancho, alto, size=7.5):
            super().__init__()
            self.lineas = str(texto or "").split("\n")
            self.w = ancho
            self.h = alto
            self.base = size

        def wrap(self, availWidth, availHeight):
            return self.w, self.h

        def draw(self):
            fuente = "Helvetica-Bold"
            mayor = max(stringWidth(t, fuente, 1) for t in self.lineas) or 1
            size = min(
                self.base,
                (self.h - 4) / mayor,
                (self.w - 2) / (len(self.lineas) * 1.2),
            )
            lead = size * 1.2
            c = self.canv
            c.saveState()
            c.setFont(fuente, size)
            c.translate(self.w / 2, self.h / 2)
            c.rotate(90)
            n = len(self.lineas)
            for i, t in enumerate(self.lineas):
                dy = ((n - 1) / 2 - i) * lead
                c.drawCentredString(0, dy - size * 0.3, t)
            c.restoreState()

    # ------------------------------------------------------------
    # Columnas (9): categoria | codigo | texto | cantidad | 5 seriales
    # ------------------------------------------------------------
    base = [0.8, 1.9, 6.4, 1.6] + [2.0] * 5
    esc = ancho_util / (sum(base) * cm)
    anchos_col = [b * cm * esc for b in base]
    ancho_cat = anchos_col[0]

    def cabecera(titulo_bloque):
        filas = [
            [
                Paragraph(f"NUMERO PLANILLA<br/>{escape(str(e.codigo))}", st_sub),
                "",
                Paragraph(escape(titulo_bloque), st_tit),
                "", "", "", "", "", "",
            ],
            [
                "",
                Paragraph("TECNICO", st_sub),
                Paragraph(nombre_tecnico, st_hdr),
                "",
                Paragraph(etiqueta_fecha, st_sub),
                Paragraph(fecha_txt, st_hdr),
                "", "", "",
            ],
            [
                "",
                Paragraph("CODIGO MATERIAL", st_sub),
                Paragraph("TEXTO MATERIALES", st_sub),
                Paragraph("CANTIDAD", st_sub),
                Paragraph("SERIAL", st_sub),
                "", "", "", "",
            ],
        ]
        estilos = [
            ("GRID", (1, 0), (8, 2), 0.8, colors.black),
            ("BACKGROUND", (1, 0), (8, 2), gris_hdr),
            # Número de planilla: ocupa las dos primeras columnas
            ("SPAN", (0, 0), (1, 0)),
            ("BOX", (0, 0), (1, 0), 0.8, colors.black),
            ("BACKGROUND", (0, 0), (1, 0), gris_hdr),
            ("SPAN", (2, 0), (8, 0)),
            ("SPAN", (2, 1), (3, 1)),
            ("SPAN", (5, 1), (8, 1)),
            ("SPAN", (4, 2), (8, 2)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ]
        return filas, estilos

    def construir_tabla(titulo_bloque, categorias, alto_fila, alto_hdr, centrar_texto):
        filas, estilos = cabecera(titulo_bloque)
        alturas = list(alto_hdr)
        st_texto = st_txt_c if centrar_texto else st_txt_l
        ancho_texto = anchos_col[2] - 8  # ancho de la celda sin márgenes

        def nombre_en_un_renglon(texto):
            """Reduce la letra solo si el nombre no cabe en un renglón."""
            ancho = stringWidth(texto, st_texto.fontName, st_texto.fontSize)
            size = st_texto.fontSize * min(1, ancho_texto / ancho) if ancho else st_texto.fontSize
            ajustado = ParagraphStyle(
                "Ajustado", parent=st_texto, fontSize=size, leading=size + 1.5
            )
            return Paragraph(escape(texto), ajustado)

        fila_idx = 3
        for nombre_cat, items_cat in categorias:
            inicio = fila_idx
            for cod, texto in items_cat:
                info = asignados.get(str(cod).strip().upper(), {})
                cantidad = info.get("cantidad", "")
                seriales = list(info.get("seriales", []))[:5]
                seriales += [""] * (5 - len(seriales))

                filas.append([
                    "",
                    Paragraph(escape(str(cod)), st_cod_b if cantidad else st_cod),
                    nombre_en_un_renglon(str(texto)),
                    Paragraph(escape(str(cantidad)) if cantidad else "", st_cant),
                    *[Paragraph(escape(str(s)), st_ser) for s in seriales],
                ])
                alturas.append(alto_fila)
                fila_idx += 1

            fin = fila_idx - 1
            n = fin - inicio + 1
            filas[inicio][0] = TextoVertical(
                etiquetas_cat.get(nombre_cat, nombre_cat),
                ancho_cat,
                n * alto_fila,
            )
            if n > 1:
                estilos.append(("SPAN", (0, inicio), (0, fin)))
            estilos.extend([
                ("BOX", (0, inicio), (0, fin), 0.8, colors.black),
                ("BACKGROUND", (0, inicio), (0, fin), gris_cat),
                # Linea gruesa entre categorias
                ("LINEBELOW", (0, fin), (8, fin), 0.9, colors.black),
            ])

        # Cuadricula de los items
        estilos.extend([
            ("GRID", (1, 3), (8, -1), 0.5, colors.black),
            ("VALIGN", (0, 3), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 3), (0, -1), 0),
            ("RIGHTPADDING", (0, 3), (0, -1), 0),
            ("TOPPADDING", (0, 3), (0, -1), 0),
            ("BOTTOMPADDING", (0, 3), (0, -1), 0),
            # Seriales: casi sin margen para que el número se vea completo
            ("LEFTPADDING", (4, 3), (8, -1), 1),
            ("RIGHTPADDING", (4, 3), (8, -1), 1),
        ])

        t = Table(filas, colWidths=anchos_col, rowHeights=alturas, hAlign="CENTER")
        t.setStyle(TableStyle(estilos))
        return t

    alto_hdr = [32, 24, 22]  # la etiqueta de fecha cabe en 2 líneas
    suma_hdr = sum(alto_hdr)

    # ------------------------------------------------------------
    # HOJA 1: materiales + resumen IVT -> llena toda la pagina
    # ------------------------------------------------------------
    n_izq = sum(len(i) for _, i in BLOQUE_IZQUIERDO)
    alto_fila_izq = min(18, (alto_util - suma_hdr) / n_izq)
    tabla_izq = construir_tabla(
        titulo_izq, BLOQUE_IZQUIERDO,
        alto_fila_izq, alto_hdr, centrar_texto=False,
    )

    # ------------------------------------------------------------
    # HOJA 2: accesorios + texto legal + firmas
    # ------------------------------------------------------------
    n_der = sum(len(i) for _, i in BLOQUE_DERECHO)
    h_legal = 2.6 * cm
    h_firma_legal = 1.4 * cm
    h_firmas_fila = 1.45 * cm
    h_espacio = 14
    fijo = (
        suma_hdr + h_legal + h_firma_legal
        + 3 * h_firmas_fila + 2 * h_espacio
        + h_ivt + 4
    )
    alto_fila_der = min(17, (alto_util - fijo) / n_der)
    tabla_der = construir_tabla(
        titulo_der, BLOQUE_DERECHO,
        alto_fila_der, alto_hdr, centrar_texto=True,
    )

    w = ancho_util

    # --- Caja de texto legal + firma de recibido ---
    texto_legal = (
        "Yo <b>_______________________________</b> "
        "identificado con numero de cedula "
        "<b>_______________</b> "
        "de la ciudad _________________ he recibido a partir de la fecha "
        "los elementos de trabajo consignados en este formato, asumiendo "
        "la responsabilidad sobre el uso y cuidado de las mismas, entiendo "
        "que estas son para uso exclusivo de las actividades dispuestas por "
        "<b>BSI COLOMBIA S.A.</b> Así mismo autorizo a que sea descontado "
        "el valor de los elementos de trabajo en caso de pérdida, robo o "
        "cuando se presente un daño en las mismas, siempre y cuando su "
        "causa no sea por defecto de fábrica."
    )
    t_legal = Table(
        [
            [Paragraph(texto_legal, st_legal), "", "", ""],
            ["", Paragraph("FIRMA:", st_lbl), "", ""],
        ],
        colWidths=[0.12 * w, 0.10 * w, 0.38 * w, 0.40 * w],
        rowHeights=[h_legal, h_firma_legal],
        hAlign="CENTER",
    )
    t_legal.setStyle(TableStyle([
        ("SPAN", (0, 0), (3, 0)),
        ("BOX", (0, 0), (-1, -1), 1, colors.black),
        ("VALIGN", (0, 0), (3, 0), "TOP"),
        ("VALIGN", (0, 1), (-1, 1), "BOTTOM"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, 0), 8),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
        ("LINEBELOW", (2, 1), (2, 1), 0.7, colors.black),
    ]))

    # --- Caja del resumen IVT (hoja 1) ---
    t_ivt = Table(
        [[
            Paragraph("IVT CONSECUTIVO INICIAL:", st_lbl_s), Paragraph(escape(str(ivt_ini)), st_val_s),
            Paragraph("CANTIDAD:", st_lbl_s),                Paragraph(escape(str(ivt_cant)), st_val_s),
            Paragraph("CONSECUTIVO FINAL:", st_lbl_s),       Paragraph(escape(str(ivt_fin)), st_val_s),
        ]],
        colWidths=[0.22 * w, 0.14 * w, 0.12 * w, 0.12 * w, 0.18 * w, 0.22 * w],
        rowHeights=[h_ivt],
        hAlign="CENTER",
    )
    t_ivt.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
        ("BACKGROUND", (0, 0), (0, 0), gris_hdr),
        ("BACKGROUND", (2, 0), (2, 0), gris_hdr),
        ("BACKGROUND", (4, 0), (4, 0), gris_hdr),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))

    # --- Caja de nombres / cargos / firmas ---
    def lbl(t):
        return Paragraph(t, st_lbl)

    def val(t):
        return Paragraph(t, st_val)

    t_firmas = Table(
        [
            [lbl("NOMBRE DE QUIEN ASIGNA:"), val(nombre_asigna),
             lbl("NOMBRE DE QUIEN AUTORIZA:"), ""],
            [lbl("CARGO:"), val(cargo_asigna), lbl("CARGO:"), ""],
            [lbl("FIRMA:"), "", lbl("FIRMA:"), ""],
        ],
        colWidths=[0.22 * w, 0.27 * w, 0.22 * w, 0.29 * w],
        rowHeights=[h_firmas_fila] * 3,
        hAlign="CENTER",
    )
    t_firmas.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (1, 0), (1, -1), 0.7, colors.black),
        ("LINEBELOW", (3, 0), (3, -1), 0.7, colors.black),
    ]))

    doc.build([
        tabla_izq,
        PageBreak(),
        tabla_der,
        Spacer(1, 4),
        t_ivt,
        Spacer(1, h_espacio),
        t_legal,
        Spacer(1, h_espacio),
        t_firmas,
    ])

    return buf.getvalue()


def construir_excel(e):
    """Recibe la entrega (o el formato vacio) y devuelve los bytes del Excel."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.pagebreak import Break

    es_devolucion = e.tipo == EntregaMaterial.Tipo.DEVOLUCION

    titulo_izq = (
        "DEVOLUCION DE MATERIAL A TECNICOS ATC"
        if es_devolucion else
        "ASIGNACION DE MATERIAL A TECNICOS ATC"
    )
    titulo_der = (
        "DEVOLUCION DE ACCESORIOS A TECNICOS ATC"
        if es_devolucion else
        "ASIGNACION DE ACCESORIOS A TECNICOS ATC"
    )
    etiqueta_fecha = (
        "FECHA DEVOLUCION" if es_devolucion
        else "FECHA ASIGNACION"
    )

    nombre_tecnico = str(_nombre(e.tecnico) or "")
    cedula_tecnico = str(_cedula(e.tecnico) or "")
    nombre_asigna = ""
    fecha_txt = e.fecha.strftime("%d/%m/%Y")

    asignados = _asignados_unificados(e)
    ivt_ini, ivt_cant, ivt_fin = _resumen_ivt(e)

    wb = Workbook()
    ws = wb.active
    ws.title = "ASIG IMPRIMIR"
    ws.sheet_view.showGridLines = False

    thin = Side(style="thin", color="000000")
    medium = Side(style="medium", color="000000")

    borde = Border(
        left=thin, right=thin, top=thin, bottom=thin
    )
    borde_fuerte = Border(
        left=medium, right=medium, top=medium, bottom=medium
    )

    fill_gris = PatternFill("solid", fgColor="D9E1F2")
    fill_categoria = PatternFill("solid", fgColor="F2F4F8")

    fuente_titulo = Font(name="Arial", size=11, bold=True)
    fuente_sub = Font(name="Arial", size=7, bold=True)
    fuente_encabezado = Font(name="Arial", size=7, bold=True)
    fuente_item = Font(name="Arial", size=9)
    fuente_item_bold = Font(name="Arial", size=9, bold=True)
    fuente_categoria = Font(name="Arial", size=8, bold=True)
    fuente_legal = Font(name="Arial", size=7)
    fuente_firma = Font(name="Arial", size=8, bold=True)

    alineacion_centro = Alignment(
        horizontal="center",
        vertical="center",
        wrap_text=True,
    )

    def aplicar_bordes(fila, col_inicio=1, col_fin=9):
        for col in range(col_inicio, col_fin + 1):
            ws.cell(fila, col).border = borde

    def combinar_si_corresponde(fila, col_inicio, col_fin):
        if col_inicio < col_fin:
            ws.merge_cells(
                start_row=fila,
                start_column=col_inicio,
                end_row=fila,
                end_column=col_fin,
            )

    def construir_bloque(fila_inicio, titulo, categorias, es_derecho=False):
        """
        Construye un bloque de 9 columnas:
        Categoría | Código | Texto | Cantidad | Serial 1..5
        """

        fila_titulo = fila_inicio
        fila_datos = fila_inicio + 1
        fila_encabezados = fila_inicio + 2
        fila = fila_inicio + 3

        # -------------------------------------------------
        # TÍTULO Y NÚMERO DE PLANILLA
        # -------------------------------------------------
        ws.cell(fila_titulo, 2, f"\n{e.codigo}")
        ws.cell(fila_titulo, 2).font = fuente_sub
        ws.cell(fila_titulo, 2).alignment = alineacion_centro

        combinar_si_corresponde(fila_titulo, 3, 9)
        celda_titulo = ws.cell(fila_titulo, 3, titulo)
        celda_titulo.font = fuente_titulo
        celda_titulo.alignment = alineacion_centro

        for col in range(1, 10):
            celda = ws.cell(fila_titulo, col)
            celda.fill = fill_gris
            celda.border = borde_fuerte
            celda.alignment = alineacion_centro

        # -------------------------------------------------
        # TÉCNICO Y FECHA
        # -------------------------------------------------
        ws.cell(fila_datos, 1, "TECNICO")
        ws.cell(fila_datos, 1).font = fuente_sub
        ws.cell(fila_datos, 1).alignment = alineacion_centro

        combinar_si_corresponde(fila_datos, 2, 4)
        ws.cell(fila_datos, 2, nombre_tecnico)
        ws.cell(fila_datos, 2).font = fuente_encabezado
        ws.cell(fila_datos, 2).alignment = alineacion_centro

        ws.cell(fila_datos, 5, etiqueta_fecha)
        ws.cell(fila_datos, 5).font = fuente_sub
        ws.cell(fila_datos, 5).alignment = alineacion_centro

        combinar_si_corresponde(fila_datos, 6, 9)
        ws.cell(fila_datos, 6, fecha_txt)
        ws.cell(fila_datos, 6).font = fuente_encabezado
        ws.cell(fila_datos, 6).alignment = alineacion_centro

        for col in range(1, 10):
            celda = ws.cell(fila_datos, col)
            celda.fill = fill_gris
            celda.border = borde_fuerte
            celda.alignment = alineacion_centro

        # -------------------------------------------------
        # ENCABEZADOS DE COLUMNAS
        # -------------------------------------------------
        ws.cell(fila_encabezados, 1, "")
        ws.cell(fila_encabezados, 2, "CODIGO MATERIAL")
        ws.cell(fila_encabezados, 3, "TEXTO MATERIALES")
        ws.cell(fila_encabezados, 4, "CANTIDAD")

        combinar_si_corresponde(fila_encabezados, 5, 9)
        ws.cell(fila_encabezados, 5, "SERIAL")

        for col in range(1, 10):
            celda = ws.cell(fila_encabezados, col)
            celda.font = fuente_sub
            celda.fill = fill_gris
            celda.border = borde_fuerte
            celda.alignment = alineacion_centro

        # -------------------------------------------------
        # MATERIALES Y CATEGORÍAS
        # -------------------------------------------------
        for nombre_cat, items_cat in categorias:
            inicio_categoria = fila

            for cod, texto in items_cat:
                info = asignados.get(str(cod).strip().upper(), {})
                cantidad = info.get("cantidad", "")

                seriales = list(info.get("seriales", []))[:5]
                seriales += [""] * (5 - len(seriales))

                c_codigo = ws.cell(fila, 2, cod)
                c_texto = ws.cell(fila, 3, texto)
                c_cantidad = ws.cell(
                    fila, 4, cantidad if cantidad else None
                )

                c_codigo.font = fuente_item_bold if cantidad else fuente_item
                c_texto.font = fuente_item
                c_cantidad.font = fuente_item_bold

                c_codigo.alignment = alineacion_centro
                c_texto.alignment = Alignment(
                    horizontal="left",
                    vertical="center",
                    wrap_text=True,
                )
                c_cantidad.alignment = alineacion_centro

                # Cinco columnas independientes para seriales.
                for indice, serial in enumerate(seriales):
                    celda = ws.cell(fila, 5 + indice, serial or None)
                    celda.font = Font(name="Arial", size=7)
                    celda.alignment = alineacion_centro

                for col in range(2, 10):
                    ws.cell(fila, col).border = borde

                ws.row_dimensions[fila].height = 14
                fila += 1

            fin_categoria = fila - 1

            if fin_categoria >= inicio_categoria:
                if fin_categoria > inicio_categoria:
                    ws.merge_cells(
                        start_row=inicio_categoria,
                        start_column=1,
                        end_row=fin_categoria,
                        end_column=1,
                    )

                celda_categoria = ws.cell(
                    inicio_categoria, 1, nombre_cat
                )
                celda_categoria.font = fuente_categoria
                celda_categoria.fill = fill_categoria
                celda_categoria.alignment = Alignment(
                    horizontal="center",
                    vertical="center",
                    textRotation=90,
                    wrap_text=True,
                )

                for r in range(inicio_categoria, fin_categoria + 1):
                    ws.cell(r, 1).fill = fill_categoria
                    ws.cell(r, 1).border = borde_fuerte

        # -------------------------------------------------
        # RESUMEN IVT + FIRMA DE LA PRIMERA PÁGINA
        # -------------------------------------------------
        if not es_derecho:
            # Resumen IVT: consecutivo inicial, cantidad y consecutivo final
            fila += 1
            ws.cell(fila, 2, "IVT INICIAL:").font = fuente_firma
            ws.cell(fila, 3, ivt_ini).alignment = alineacion_centro
            ws.cell(fila, 4, "CANT:").font = fuente_firma
            ws.cell(fila, 5, ivt_cant).alignment = alineacion_centro
            ws.cell(fila, 6, "IVT FINAL:").font = fuente_firma
            combinar_si_corresponde(fila, 7, 9)
            ws.cell(fila, 7, ivt_fin).alignment = alineacion_centro
            for col in range(2, 10):
                ws.cell(fila, col).border = borde
            ws.row_dimensions[fila].height = 20

            # Firma
            fila += 1
            ws.cell(fila, 3, "FIRMA:")
            ws.cell(fila, 3).font = fuente_firma
            ws.cell(fila, 3).alignment = alineacion_centro

            combinar_si_corresponde(fila, 4, 9)
            ws.cell(
                fila, 4,
                "____________________________________________",
            ).font = fuente_item
            ws.cell(fila, 4).alignment = alineacion_centro
            ws.row_dimensions[fila].height = 27

            return fila

        # -------------------------------------------------
        # TEXTO LEGAL DE LA SEGUNDA PÁGINA
        # -------------------------------------------------
        fila += 2
        fila_legal_inicio = fila
        fila_legal_fin = fila + 3

        combinar_si_corresponde(
            fila_legal_inicio, 1, 9
        )

        texto_legal = (
            "Yo _______________________________ "
            "identificado con numero de cedula "
            "_______________ "
            "de la ciudad _________________ he recibido a partir de la fecha "
            "los elementos de trabajo consignados en este formato, asumiendo "
            "la responsabilidad sobre el uso y cuidado de las mismas, entiendo "
            "que estas son para uso exclusivo de las actividades dispuestas por "
            "BSI COLOMBIA S.A. Así mismo autorizo a que sea descontado el valor "
            "de los elementos de trabajo en caso de pérdida, robo o cuando se "
            "presente un daño en las mismas, siempre y cuando su causa no sea "
            "por defecto de fábrica."
        )

        celda_legal = ws.cell(fila_legal_inicio, 1, texto_legal)
        celda_legal.font = fuente_legal
        celda_legal.alignment = Alignment(
            horizontal="justify",
            vertical="center",
            wrap_text=True,
        )

        for r in range(fila_legal_inicio, fila_legal_fin + 1):
            ws.row_dimensions[r].height = 16
            for col in range(1, 10):
                celda = ws.cell(r, col)
                celda.border = Border(
                    left=medium if col == 1 else Side(style=None),
                    right=medium if col == 9 else Side(style=None),
                    top=medium if r == fila_legal_inicio else Side(style=None),
                    bottom=medium if r == fila_legal_fin else Side(style=None),
                )

        # -------------------------------------------------
        # FIRMAS Y DATOS DE QUIEN ENTREGA
        # -------------------------------------------------
        fila = fila_legal_fin + 1

        # Firma principal
        ws.cell(fila, 2, "FIRMA:")
        ws.cell(fila, 2).font = fuente_firma
        combinar_si_corresponde(fila, 3, 5)
        ws.cell(fila, 3, "____________________________")
        ws.cell(fila, 3).alignment = alineacion_centro

        ws.cell(fila, 6, "FIRMA:")
        ws.cell(fila, 6).font = fuente_firma
        combinar_si_corresponde(fila, 7, 9)
        ws.cell(fila, 7, "____________________________")
        ws.cell(fila, 7).alignment = alineacion_centro
        ws.row_dimensions[fila].height = 28

        fila += 2

        # Nombre de quien asigna
        ws.cell(fila, 2, "NOMBRE DE QUIEN ASIGNA:")
        ws.cell(fila, 2).font = fuente_firma
        combinar_si_corresponde(fila, 3, 5)
        ws.cell(fila, 3, nombre_asigna or "________________________")
        ws.cell(fila, 3).font = fuente_item
        ws.cell(fila, 3).alignment = alineacion_centro

        ws.cell(fila, 6, "NOMBRE:")
        ws.cell(fila, 6).font = fuente_firma
        combinar_si_corresponde(fila, 7, 9)
        ws.cell(fila, 7, "________________________")
        ws.cell(fila, 7).alignment = alineacion_centro
        ws.row_dimensions[fila].height = 24

        fila += 1

        # Cargo
        ws.cell(fila, 2, "CARGO:")
        ws.cell(fila, 2).font = fuente_firma
        combinar_si_corresponde(fila, 3, 5)
        ws.cell(fila, 3, "________________________")
        ws.cell(fila, 3).alignment = alineacion_centro

        ws.cell(fila, 6, "CARGO:")
        ws.cell(fila, 6).font = fuente_firma
        combinar_si_corresponde(fila, 7, 9)
        ws.cell(fila, 7, "________________________")
        ws.cell(fila, 7).alignment = alineacion_centro
        ws.row_dimensions[fila].height = 24

        fila += 2

        # Firmas finales
        ws.cell(fila, 2, "FIRMA:")
        ws.cell(fila, 2).font = fuente_firma
        combinar_si_corresponde(fila, 3, 5)
        ws.cell(fila, 3, "____________________________")
        ws.cell(fila, 3).alignment = alineacion_centro

        ws.cell(fila, 6, "FIRMA:")
        ws.cell(fila, 6).font = fuente_firma
        combinar_si_corresponde(fila, 7, 9)
        ws.cell(fila, 7, "____________________________")
        ws.cell(fila, 7).alignment = alineacion_centro
        ws.row_dimensions[fila].height = 35

        return fila

    # -------------------------------------------------
    # ANCHOS DE LAS NUEVE COLUMNAS
    # -------------------------------------------------
    anchos = {
        "A": 4.5,
        "B": 12,
        "C": 42,
        "D": 11,
        "E": 15,
        "F": 15,
        "G": 15,
        "H": 15,
        "I": 15,
    }

    for columna, ancho in anchos.items():
        ws.column_dimensions[columna].width = ancho

    # -------------------------------------------------
    # PRIMERA PÁGINA: MATERIALES
    # -------------------------------------------------
    fin_izquierdo = construir_bloque(
        2,
        titulo_izq,
        BLOQUE_IZQUIERDO,
        es_derecho=False,
    )

    # Dejar espacio entre las dos planillas.
    fila_inicio_derecho = fin_izquierdo + 3

    # -------------------------------------------------
    # SEGUNDA PÁGINA: ACCESORIOS Y TEXTO LEGAL
    # -------------------------------------------------
    fin_derecho = construir_bloque(
        fila_inicio_derecho,
        titulo_der,
        BLOQUE_DERECHO,
        es_derecho=True,
    )

    # -------------------------------------------------
    # CONFIGURACIÓN DE IMPRESIÓN
    # -------------------------------------------------
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    ws.page_margins.left = 0.20
    ws.page_margins.right = 0.20
    ws.page_margins.top = 0.25
    ws.page_margins.bottom = 0.25
    ws.page_margins.header = 0.10
    ws.page_margins.footer = 0.10

    # Salto horizontal para que accesorios empiece en la página 2.
    ws.row_breaks.append(Break(id=fila_inicio_derecho - 1))

    ws.print_area = f"A2:I{fin_derecho}"
    ws.sheet_properties.pageSetUpPr.autoPageBreaks = False
    ws.print_options.horizontalCentered = True
    ws.sheet_view.zoomScale = 85

    # -------------------------------------------------
    # RESPUESTA EXCEL
    # -------------------------------------------------
    buf = BytesIO()
    wb.save(buf)

    return buf.getvalue()