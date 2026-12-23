# operaciones/formato_fimatc.py
import unicodedata
from collections import defaultdict

from django.db.models import Prefetch
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from almacen.models import Asignacion, IVT

MEDIO, TRES = '1/2"', '3/4"'

# (título, [(código de producto, medida)])
VANTI = [
    ("CONECTORES", [("3000009", MEDIO), ("3000010", MEDIO), ("3000012", TRES), ("3000013", TRES)]),
    ("T8", [("T81", MEDIO), ("T82", TRES)]),
    ("ADAPTADORES", [("3000003", MEDIO), ("3000004", TRES)]),
    ("EMPAQUES", [("EM01", MEDIO), ("EM02", TRES)]),
]
BSI = [
    ("NIPLES", [(f"N{i:02d}", MEDIO if i <= 8 else TRES) for i in range(1, 17)]),
    ("UNIONES", [("U01", MEDIO), ("U02", TRES), ("UHH1", MEDIO)]),
    ("CODOS", [("C1", MEDIO), ("C2", TRES), ("CC1", MEDIO), ("CC2", TRES)]),
    ("B", [("B01", '1/2"-3/4"')]),
    ("AC", [("AC", "")]),
    ("PEGANTE", [("FA", ""), ("FM", "")]),
]
CODIGOS = [c for _, items in VANTI + BSI for c, _ in items]

PRIMERA_MATERIAL = 12                                     # columna L
PRIMERA_BSI = PRIMERA_MATERIAL + sum(len(i) for _, i in VANTI)
OTROS = PRIMERA_MATERIAL + len(CODIGOS)                   # lo que no está en el formato

LINEA = Side(style="thin")
BORDE = Border(left=LINEA, right=LINEA, top=LINEA, bottom=LINEA)


DESFASE = 2  # columnas FECHA y TÉCNICO, a la izquierda del formato


def _sin_tildes(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()


def _celda(ws, fila, col, valor="", hasta_fila=None, hasta_col=None,
           negrita=False, vertical=False, tam=9):
    hasta_fila, hasta_col = hasta_fila or fila, (hasta_col or col) + DESFASE
    col += DESFASE
    for f in range(fila, hasta_fila + 1):
        for c in range(col, hasta_col + 1):
            ws.cell(f, c).border = BORDE
    celda = ws.cell(fila, col, valor)
    if isinstance(valor, str):
        celda.data_type = "s"
    celda.font = Font(name="Arial", size=tam, bold=negrita)
    celda.alignment = Alignment(horizontal="center", vertical="center",
                                wrap_text=True, text_rotation=90 if vertical else 0)
    if (hasta_fila, hasta_col) != (fila, col):
        ws.merge_cells(start_row=fila, start_column=col,
                       end_row=hasta_fila, end_column=hasta_col)


def _encabezado(ws, periodo):
    _celda(ws, 1, 1, "SIGLAS DEL TIPO DE OPERACIÓN", hasta_col=7, negrita=True)
    _celda(ws, 2, 1, "RCM = REPARACIÓN CM", hasta_col=5)
    _celda(ws, 2, 6, "SCI = SUSPENSIÓN CON INSERTO", hasta_col=7)
    _celda(ws, 3, 1, "VC = VISITA COTIZACIÓN", hasta_col=5)
    _celda(ws, 3, 6, "AC = AUMENTO DE CAPACIDAD", hasta_col=7)
    _celda(ws, 2, 9, "FIMATC001-FORMATO DE INSTALACIÓN DE MATERIALES Y EJECUCIÓN DIARIA POR TÉCNICO",
           hasta_col=36, negrita=True, tam=11)
    _celda(ws, 3, 9, "FECHA DE EJECUCIÓN", hasta_col=11, negrita=True)
    _celda(ws, 3, 12, periodo, hasta_col=36, tam=11)

    _celda(ws, 4, -1, "DATOS DE LA ORDEN", hasta_col=7, negrita=True, tam=11)
    _celda(ws, 5, -1, "FECHA DE EJECUCIÓN", hasta_fila=7, negrita=True)
    _celda(ws, 5, 0, "TÉCNICO", hasta_fila=7, negrita=True)
    _celda(ws, 4, 8, "ACCESORIOS DE VANTI", hasta_col=PRIMERA_BSI - 1, negrita=True)
    _celda(ws, 4, PRIMERA_BSI, "ACCESORIOS BSI", hasta_col=OTROS - 1, negrita=True)

    _celda(ws, 5, 1, "EJECUCIÓN", hasta_fila=6, hasta_col=7, negrita=True)
    _celda(ws, 5, 8, "MEDIDOR", hasta_fila=6, hasta_col=9, negrita=True)
    _celda(ws, 5, 10, "REGULADOR", hasta_fila=6, negrita=True)
    _celda(ws, 5, 11, "VÁLVULA", hasta_fila=6, negrita=True)

    fijos = ["EFECTIVA", "TIPO DE OPERACIÓN", "CLASE DE ACTIVIDAD", "TIENE ORDEN SI/NO",
             "ORDEN DE TRABAJO", "CUENTA CONTRATO No.", "IVT No.", "SERIAL",
             "CÓDIGO MATERIAL", "CÓDIGO MATERIAL", "CÓDIGO MATERIAL"]
    for col, titulo in enumerate(fijos, start=1):
        _celda(ws, 7, col, titulo, negrita=True, vertical=col <= 4)

    col = PRIMERA_MATERIAL
    for titulo, items in VANTI + BSI:
        _celda(ws, 5, col, titulo, hasta_col=col + len(items) - 1, negrita=True, tam=8)
        for codigo, medida in items:
            _celda(ws, 6, col, medida, tam=7)
            _celda(ws, 7, col, codigo, negrita=True, vertical=True)
            col += 1
    _celda(ws, 4, OTROS, "OTROS MATERIALES", hasta_fila=7, negrita=True)


def _fila_orden(op):
    cantidades = defaultdict(int)
    seriales, medidores, reguladores, valvulas, otros = [], [], [], [], []

    for a in op.materiales.all():
        cantidad = (a.cantidad if a.estado == Asignacion.Estado.INSTALADA
                    else a.cantidad_instalada) or 0
        if not cantidad:
            continue
        producto = a.producto
        codigo = producto.codigo_producto.strip().upper()
        categoria = _sin_tildes(producto.categoria.nombre)
        unidad = a.unidad_serializada

        if "MEDIDOR" in categoria:
            seriales.append((unidad.numero_serie or unidad.codigo) if unidad else "")
            medidores.append(codigo)
        elif "REGULADOR" in categoria:
            reguladores.append(codigo)
        elif "VALVULA" in categoria:
            valvulas.append(codigo)
        elif codigo in CODIGOS:
            cantidades[codigo] += cantidad
        else:
            otros.append(f"{codigo} {producto.nombre} x{cantidad}")

    tipo = op.tipo_operacion.codigo_ods
    return [
        "SI" if op.estado in op.ESTADOS_EJECUTADOS else "NO",
        tipo[1:] if tipo.startswith("Z") else tipo,
        op.actividad.codigo if op.actividad else "",
        "NO" if op.es_sin_ods else "SI",
        op.numero_orden,
        op.numero_cuenta_contrato,
        "\n".join(i.codigo for i in op.ivts_instalados),
        "\n".join(seriales),
        "\n".join(medidores),
        "\n".join(reguladores),
        "\n".join(valvulas),
        *[cantidades.get(c) for c in CODIGOS],
        "\n".join(otros),
    ]


def generar_formato(operaciones):
    """Todas las órdenes en una sola hoja, por fecha y técnico."""
    operaciones = operaciones.select_related(
        "tipo_operacion", "actividad", "tecnico",
    ).prefetch_related(
        Prefetch("materiales",
                 queryset=Asignacion.objects
                 .exclude(estado=Asignacion.Estado.DEVUELTA)
                 .select_related("producto__categoria", "unidad_serializada")),
        Prefetch("ivts",
                 queryset=IVT.objects.filter(estado=IVT.Estado.INSTALADO).order_by("numero"),
                 to_attr="ivts_instalados"),
    )

    registros = []
    for op in operaciones:
        tecnico = op.tecnico.get_full_name() or op.tecnico.get_username()
        registros.append((op.fecha_ejecucion or op.fecha_operacion, tecnico, op))
    registros.sort(key=lambda x: (x[0], x[1], x[2].numero_orden))

    periodo = ""
    if registros:
        desde, hasta = f"{registros[0][0]:%d/%m/%Y}", f"{registros[-1][0]:%d/%m/%Y}"
        periodo = desde if desde == hasta else f"{desde} a {hasta}"

    libro = Workbook()
    ws = libro.active
    ws.title = "FIMATC001"
    _encabezado(ws, periodo)

    filas = [[f"{fecha:%d/%m/%Y}", tecnico, *_fila_orden(op)]
             for fecha, tecnico, op in registros]
    for f, fila in enumerate(filas, start=8):
        for col, valor in enumerate(fila, start=1 - DESFASE):
            _celda(ws, f, col, valor)
        lineas = max(str(v or "").count("\n") + 1 for v in fila)
        ws.row_dimensions[f].height = max(20, 13 * lineas)

    anchos = [13, 24, 5, 8, 8, 6, 14, 14, 9, 16, 11, 11, 11] + [4.5] * len(CODIGOS) + [30]
    for col, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(col)].width = ancho
    ws.row_dimensions[2].height = ws.row_dimensions[3].height = 24
    ws.row_dimensions[7].height = 70

    ws.auto_filter.ref = f"A7:{get_column_letter(len(anchos))}{max(7 + len(filas), 7)}"
    ws.freeze_panes = "J8"
    ws.print_title_rows = "1:7"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_LEGAL
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToHeight = 0

    return libro