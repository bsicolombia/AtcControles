# operaciones/exportar_excel.py
# 1. Arriba, junto a los otros imports
from .formato_fimatc import generar_formato

from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import HttpResponse, HttpResponseBadRequest
from django.utils import timezone
from django.utils.dateparse import parse_date
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from almacen.models import Asignacion, IVT
from operaciones.models import Operacion

COLUMNAS_ORDEN = [
    "N° orden", "Cuenta contrato", "Código ODS", "Tipo de operación",
    "Act Mtto", "Producto o servicio", "Técnico", "Estado", "Anomalía",
    "Fecha operación", "Fecha ejecución", "IVT", "Origen",
    "Observaciones", "Digitado por",
]
COLUMNAS_MATERIAL = [
    "Código material", "Material", "Categoría", "Unidad de medida",
    "Cantidad instalada", "Serial", "Código unidad", "Fecha instalación",
    "Observaciones instalación",
]


def _nombre(usuario):
    return usuario.get_full_name() or usuario.get_username()


def _cantidad_instalada(a):
    # Misma regla que Inventario.instalado_five
    if a.estado == Asignacion.Estado.INSTALADA:
        return a.cantidad or 0
    return a.cantidad_instalada or 0


def _fila_orden(op):
    actividad = op.actividad
    return [
        op.numero_orden,
        op.numero_cuenta_contrato,
        op.tipo_operacion.codigo_ods,
        op.tipo_operacion.nombre,
        actividad.codigo if actividad else "",
        actividad.descripcion if actividad else "",
        _nombre(op.tecnico),
        op.get_estado_display(),
        str(op.anomalia) if op.anomalia else "",
        op.fecha_operacion,
        op.fecha_ejecucion,
        ", ".join(i.codigo for i in op.ivts_instalados),
        op.get_origen_display(),
        op.observaciones,
        _nombre(op.usuario),
    ]


def _fila_material(a):
    unidad = a.unidad_serializada
    return [
        a.producto.codigo_producto,
        a.producto.nombre_completo,
        a.producto.categoria.nombre,
        a.producto.get_unidad_medida_display(),
        _cantidad_instalada(a),
        (unidad.numero_serie or "") if unidad else "",
        unidad.codigo if unidad else "",
        a.fecha_instalacion,
        a.observaciones_instalacion or "",
    ]


def _escribir_hoja(ws, encabezados, filas):
    ws.append(encabezados)
    for fila in filas:
        ws.append([
            ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v
            for v in fila
        ])

    for row in ws.iter_rows(min_row=2):
        for celda in row:
            celda.font = Font(name="Arial")
            if isinstance(celda.value, str):
                celda.data_type = "s"  # un texto que empiece por "=" no es fórmula
            elif hasattr(celda.value, "year"):
                celda.number_format = "DD/MM/YYYY"

    for i, titulo in enumerate(encabezados, start=1):
        celda = ws.cell(row=1, column=i)
        celda.font = Font(name="Arial", bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1F4E78")
        celda.alignment = Alignment(vertical="center", wrap_text=True)
        ancho = 40 if titulo.startswith(("Material", "Observaciones", "Tipo", "Producto")) else 18
        ws.column_dimensions[get_column_letter(i)].width = ancho

    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions


def generar_libro(operaciones):
    operaciones = operaciones.select_related(
        "tipo_operacion", "actividad", "anomalia", "tecnico", "usuario",
    ).prefetch_related(
        Prefetch(
            "materiales",
            queryset=Asignacion.objects
            .exclude(estado=Asignacion.Estado.DEVUELTA)
            .select_related("producto__categoria", "unidad_serializada")
            .order_by("producto__nombre", "id"),
        ),
        Prefetch(
            "ivts",
            queryset=IVT.objects.filter(estado=IVT.Estado.INSTALADO).order_by("numero"),
            to_attr="ivts_instalados",
        ),
    )

    detalle, ordenes = [], []
    for op in operaciones:
        base = _fila_orden(op)
        materiales = [a for a in op.materiales.all() if _cantidad_instalada(a) > 0]
        ordenes.append(base + [len(materiales)])
        if materiales:
            detalle.extend(base + _fila_material(a) for a in materiales)
        else:
            detalle.append(base + [""] * len(COLUMNAS_MATERIAL))

    libro = Workbook()
    hoja = libro.active
    hoja.title = "Órdenes y material"
    _escribir_hoja(hoja, COLUMNAS_ORDEN + COLUMNAS_MATERIAL, detalle)
    _escribir_hoja(
        libro.create_sheet("Órdenes"),
        COLUMNAS_ORDEN + ["Líneas de material"],
        ordenes,
    )
    return libro


@login_required
def exportar_ordenes_excel(request):
    """Filtros opcionales: ?desde=AAAA-MM-DD&hasta=AAAA-MM-DD&tecnico=ID&estado=EJECUTADA"""
    qs = Operacion.objects.order_by("fecha_operacion", "id")

    try:
        for parametro, filtro in (("desde", "fecha_operacion__gte"),
                                  ("hasta", "fecha_operacion__lte")):
            texto = request.GET.get(parametro)
            if texto:
                fecha = parse_date(texto)
                if not fecha:
                    raise ValueError
                qs = qs.filter(**{filtro: fecha})
        if request.GET.get("tecnico"):
            qs = qs.filter(tecnico_id=int(request.GET["tecnico"]))
    except ValueError:
        return HttpResponseBadRequest("Filtro no válido.")

    if request.GET.get("estado"):
        qs = qs.filter(estado=request.GET["estado"])

    respuesta = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    respuesta["Content-Disposition"] = (
       f'attachment; filename="FIMATC001_{timezone.localtime():%Y%m%d_%H%M%S}.xlsx"'
    )
    generar_formato(qs).save(respuesta)
    return respuesta