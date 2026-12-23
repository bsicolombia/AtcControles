from almacen.config_sap import CODIGOS_EXCLUIDOS_VANTI
from .reportes.comunes import _nombre, _cedula 
from openpyxl import Workbook
from django.shortcuts import get_object_or_404
from collections import OrderedDict
from .etiquetas import ETIQUETAS_ERRORES
from urllib.parse import urlencode
from django.contrib.auth import get_user_model
from django.db.models import (
    Q,
    F,
    Sum,
    Count,
    Max,
    Min,
    Case,
    When,
    Value,
    IntegerField,
)
from django.db.models.functions import Coalesce
from django.urls import reverse
from xml.sax.saxutils import escape
from operaciones.models import Producto, RegistroSAP, Mb51
from almacen.models import Asignacion, RemisionIngreso, IVT, MovimientoInventario, EntregaMaterial, Inconsistencia, UnidadSerializada
from types import SimpleNamespace
from django.shortcuts import get_object_or_404
from .models import EntregaMaterial
from .reportes.comunes import _nombre, _cedula

User = get_user_model()

def _excluido(producto):
    return (producto.codigo_producto or "").strip().upper() in CODIGOS_EXCLUIDOS_VANTI

def _ids_excluidos():
    """IDs de los productos que no se concilian con SAP."""
    return [
        p.pk for p in Producto.objects.only("pk", "codigo_producto")
        if _excluido(p)
    ]

def tecnicos_queryset():
    return (
        User.objects
        .filter(groups__name="TECNICO")
        .select_related("supervisor")
        .order_by("first_name", "last_name", "username")
        .distinct()
    )

def _datos_vacios():
    return {
        "entregado": 0,   # todo lo entregado y no devuelto
        "asignados": 0,   # entregado y no devuelto
        "five": 0,
        "sap": 0,
        "debe_tener": 0,
    }


def _asignado_total_por_producto():
    """Total entregado y no devuelto (mismo criterio que la tabla por técnico)."""
    registros = (
        Asignacion.objects
        .exclude(estado=Asignacion.Estado.DEVUELTA)
        .values("producto_id")
        .annotate(total=Sum(Coalesce(F("cantidad"), 0)))
    )
    return {r["producto_id"]: r["total"] or 0 for r in registros}

def _five_total_por_producto():
    """
    Total instalado según CICB, agrupado por producto.
    - Asignación INSTALADA -> cuenta su cantidad completa
    - Otras (no devueltas) -> cuenta cantidad_instalada
    """
    registros = (
        Asignacion.objects
        .exclude(estado=Asignacion.Estado.DEVUELTA)
        .values("producto_id")
        .annotate(
            total=Sum(
                Case(
                    When(
                        estado=Asignacion.Estado.INSTALADA,
                        then=Coalesce(F("cantidad"), 0),
                    ),
                    default=Coalesce(F("cantidad_instalada"), 0),
                    output_field=IntegerField(),
                )
            )
        )
    )

    return {r["producto_id"]: r["total"] or 0 for r in registros}


def _five_total_por_tecnico_producto():
    """
    Total instalado según CICB, agrupado por técnico y producto.

    - Asignación INSTALADA: cuenta cantidad completa.
    - Otras asignaciones no devueltas: cuenta cantidad_instalada.
    """
    registros = (
        Asignacion.objects
        .exclude(estado=Asignacion.Estado.DEVUELTA)
        .values("tecnico_id", "producto_id")
        .annotate(
            total=Sum(
                Case(
                    When(
                        estado=Asignacion.Estado.INSTALADA,
                        then=Coalesce(F("cantidad"), 0),
                    ),
                    default=Coalesce(F("cantidad_instalada"), 0),
                    output_field=IntegerField(),
                )
            )
        )
    )

    return {
        (r["tecnico_id"], r["producto_id"]): r["total"] or 0
        for r in registros
    }


def _sap_total_por_producto():
    """
    Total reportado por SAP en la última carga, agrupado por producto.
    Los productos excluidos no se concilian: SAP se toma igual a CICB.
    """
    ultima_carga = Mb51.objects.order_by("-fecha", "-pk").first()
    datos = {}

    if ultima_carga:
        registros = (
            RegistroSAP.objects
            .filter(
                carga=ultima_carga,
                producto__isnull=False,
                tecnico__isnull=False,
            )
            .values("producto_id")
            .annotate(total=Sum("cantidad"))
        )
        datos = {r["producto_id"]: r["total"] or 0 for r in registros}

    # NUEVO: excluidos -> SAP igual a CICB
    five = _five_total_por_producto()
    for pid in _ids_excluidos():
        datos[pid] = five.get(pid, 0)

    return datos
def _obtener_datos_sap():
    E = RegistroSAP.Estado

    registros = (
        RegistroSAP.objects
        .filter(
            estado__in=[E.OK, E.ERROR],
            vigente=True,
            tecnico__isnull=False,
            producto__isnull=False,
        )
        .values("tecnico_id", "producto_id")
        .annotate(total=Sum("cantidad"))
    )

    return {
        (r["tecnico_id"], r["producto_id"]): r["total"] or 0
        for r in registros
    }
 
def _unidades_con_sap(unidades):
    """
    IDs de unidades que SAP respalda.
    SAP reporta por (orden, material) con una cantidad. Esa cantidad se
    reparte entre las unidades instaladas en esa orden con ese material.
    """
    unidades = list(unidades)
    E = RegistroSAP.Estado

    ordenes = set()
    for u in unidades:
        if u.estado != UnidadSerializada.Estado.INSTALADO:
            continue
        a = _asignacion_relevante(u)
        if a and a.operacion_id:
            ordenes.add(a.operacion_id)

    if not ordenes:
        return set()

    # Cantidad que SAP reporta por (operación, producto)
    cupos = {
        (r["operacion_id"], r["producto_id"]): r["t"] or 0
        for r in (
            RegistroSAP.objects
            .filter(estado__in=[E.OK, E.ERROR], vigente=True)
            .filter(operacion_id__in=ordenes, producto__isnull=False)
            .values("operacion_id", "producto_id")
            .annotate(t=Sum("cantidad"))
        )
    }

    # Todas las unidades instaladas en esas órdenes (orden fijo)
    instaladas = (
        Asignacion.objects
        .filter(
            operacion_id__in=ordenes,
            estado=Asignacion.Estado.INSTALADA,
            unidad_serializada__isnull=False,
        )
        .order_by("unidad_serializada_id")
        .values_list("operacion_id", "producto_id", "unidad_serializada_id")
    )

    resultado, usados = set(), {}
    for op_id, prod_id, uid in instaladas:
        clave = (op_id, prod_id)
        if usados.get(clave, 0) < cupos.get(clave, 0):
            resultado.add(uid)
            usados[clave] = usados.get(clave, 0) + 1

    return resultado


def _asignacion_relevante(unidad):
    """Asignación que corresponde al estado actual de la unidad."""
    if unidad.estado == UnidadSerializada.Estado.ASIGNADO:
        estado = Asignacion.Estado.ASIGNADA
    elif unidad.estado == UnidadSerializada.Estado.INSTALADO:
        estado = Asignacion.Estado.INSTALADA
    else:
        return None
    return next(
        (a for a in getattr(unidad, "asignaciones_lista", []) if a.estado == estado),
        None,
    )


def _remisiones_busqueda(q):
    """Remisiones cuyo número coincide con lo buscado."""
    q = (q or "").strip()
    if not q:
        return []
    return list(
        RemisionIngreso.objects
        .filter(numero_remision__icontains=q)
        .order_by("-fecha_registro")
    )


def _recibido_por_remision(remisiones):
    """
    producto_id -> lo que llegó SOLO en esas remisiones.
    - Por cantidad: suma de movimientos de ingreso.
    - Serializados: unidades de la remisión, por estado actual.
    """
    ids = [r.pk for r in remisiones]
    datos = {}
    if not ids:
        return datos

    def fila(pid):
        return datos.setdefault(pid, {
            "recibido": 0, "disponible": 0,
            "asignado": 0, "instalado": 0, "danado": 0,
        })

    movs = (
        MovimientoInventario.objects
        .filter(
            remision_id__in=ids,
            producto__tipo_inventario=Producto.TipoInventario.CANTIDAD,
        )
        .values("producto_id")
        .annotate(t=Sum("cantidad"))
    )
    for m in movs:
        fila(m["producto_id"])["recibido"] += m["t"] or 0

    E = UnidadSerializada.Estado
    mapa = {
        E.DISPONIBLE: "disponible", E.ASIGNADO: "asignado",
        E.INSTALADO: "instalado", E.DAÑADO: "danado",
    }
    unidades = (
        UnidadSerializada.objects
        .filter(remision_id__in=ids)
        .values("producto_id", "estado")
        .annotate(n=Count("id"))
    )
    for u in unidades:
        f = fila(u["producto_id"])
        f["recibido"] += u["n"]
        clave = mapa.get(u["estado"])
        if clave:
            f[clave] += u["n"]

    return datos


def _anotar_remision(inventarios, q):
    """Agrega rem_* a cada inventario. Devuelve las remisiones encontradas."""
    remisiones = _remisiones_busqueda(q)
    datos = _recibido_por_remision(remisiones)

    for inv in inventarios:
        d = datos.get(inv.producto_id, {})
        inv.rem_recibido = d.get("recibido", 0)
        inv.rem_disponible = d.get("disponible", 0)
        inv.rem_asignado = d.get("asignado", 0)
        inv.rem_instalado = d.get("instalado", 0)
        inv.rem_danado = d.get("danado", 0)
        inv.rem_detalle = (
            f"{inv.rem_disponible} disp · {inv.rem_asignado} asig · "
            f"{inv.rem_instalado} inst · {inv.rem_danado} dañ"
            if inv.producto.es_serializado else "—"
        )
    return remisiones


# ============================================================
# CONSOLIDADO DE ASIGNACIONES, CICB Y SAP
# ============================================================
def _obtener_contexto_asignaciones(request):
    """
    Consolidado por técnico y material.

    ASIGNADOS:    material entregado y no devuelto.
    CICB:         cantidad instalada según CICB.
    SAP:          cantidad instalada reportada por SAP.
    DEBE_TENER:   ASIGNADOS - mayor valor entre CICB y SAP.
    DIFERENCIAS:  diferencia absoluta entre CICB y SAP.
    ERRORES:      una fila por tipo de Inconsistencia pendiente,
                  con su cantidad en la columna del material.
    IVT:          consolidado independiente por técnico.
    """

    q = request.GET.get("q", "").strip()
    estado_sel = request.GET.get("estado", "").strip()
    tecnico_sel = request.GET.get("tecnico", "").strip()
    ivt_estado_sel = request.GET.get("ivt_estado", "").strip()

    # =========================================================
    # ASIGNACIONES
    # =========================================================

    qs = (
        Asignacion.objects
        .select_related(
            "tecnico",
            "tecnico__supervisor",
            "producto",
            "producto__categoria",
            "unidad_serializada",
            "operacion",
        )
        .order_by("-fecha_asignacion", "-id")
    )

    if tecnico_sel.isdigit():
        qs = qs.filter(tecnico_id=int(tecnico_sel))

    if estado_sel:
        qs = qs.filter(estado=estado_sel)

    if q:
        filtros = (
            Q(tecnico__cedula__icontains=q)
            | Q(tecnico__first_name__icontains=q)
            | Q(tecnico__last_name__icontains=q)
            | Q(tecnico__username__icontains=q)
            | Q(tecnico__supervisor__first_name__icontains=q)
            | Q(tecnico__supervisor__last_name__icontains=q)
            | Q(tecnico__supervisor__username__icontains=q)
            | Q(producto__nombre__icontains=q)
            | Q(producto__codigo_producto__icontains=q)
            | Q(producto__marca__icontains=q)
            | Q(producto__referencia__icontains=q)
            | Q(producto__medida__icontains=q)
            | Q(producto__color__icontains=q)
            | Q(producto__presentacion__icontains=q)
            | Q(operacion__numero_orden__icontains=q)
            | Q(operacion__numero_cuenta_contrato__icontains=q)
            | Q(unidad_serializada__codigo__icontains=q)
            | Q(unidad_serializada__numero_serie__icontains=q)
        )

        unidad = (
            UnidadSerializada.objects
            .filter(Q(codigo__iexact=q) | Q(numero_serie__iexact=q))
            .first()
        )

        if unidad:
            qs = qs.filter(
                unidad_serializada=unidad,
                estado__in=[
                    Asignacion.Estado.ASIGNADA,
                    Asignacion.Estado.INSTALADA,
                ],
            )
        else:
            qs = qs.filter(filtros)

    # =========================================================
    # IVT (consulta independiente)
    # =========================================================

    ivt_queryset = (
        IVT.objects
        .select_related("tecnico", "operacion", "caja", "caja__remision")
        .filter(tecnico__isnull=False)
    )

    if tecnico_sel.isdigit():
        ivt_queryset = ivt_queryset.filter(tecnico_id=int(tecnico_sel))

    if ivt_estado_sel in IVT.Estado.values:
        ivt_queryset = ivt_queryset.filter(estado=ivt_estado_sel)

    if q:
        filtros_ivt = (
            Q(operacion__numero_orden__icontains=q)
            | Q(caja__remision__numero_remision__icontains=q)
        )
        if q.isdigit():
            filtros_ivt |= Q(numero=int(q))

        ivt_queryset = ivt_queryset.filter(filtros_ivt)

    # =========================================================
    # INCONSISTENCIAS PENDIENTES (técnico, material, tipo)
    # =========================================================

    inconsistencias_qs = Inconsistencia.objects.filter(
        tecnico__isnull=False,
        estado=Inconsistencia.Estado.PENDIENTE,
    )

    if tecnico_sel.isdigit():
        inconsistencias_qs = inconsistencias_qs.filter(
            tecnico_id=int(tecnico_sel)
        )

    if q:
        inconsistencias_qs = inconsistencias_qs.filter(
            Q(tecnico__cedula__icontains=q)
            | Q(tecnico__first_name__icontains=q)
            | Q(tecnico__last_name__icontains=q)
            | Q(tecnico__username__icontains=q)
            | Q(serial_reportado__icontains=q)
            | Q(producto__nombre__icontains=q)
            | Q(producto__codigo_producto__icontains=q)
            | Q(operacion__numero_orden__icontains=q)
        )

    inconsistencias_qs = inconsistencias_qs.exclude(producto_id__in=_ids_excluidos())

    errores_agrupados = list(
        inconsistencias_qs
        .values("tecnico_id", "producto_id", "tipo")
        .annotate(n=Count("id"))
    )

    errores_dict = {}    # (tecnico, producto, tipo) -> n
    errores_total = {}   # (tecnico, tipo) -> n  (incluye los sin material)

    for e in errores_agrupados:
        clave_total = (e["tecnico_id"], e["tipo"])
        errores_total[clave_total] = errores_total.get(clave_total, 0) + e["n"]

        if e["producto_id"]:
            errores_dict[(e["tecnico_id"], e["producto_id"], e["tipo"])] = e["n"]

    # =========================================================
    # AGRUPAR TÉCNICOS Y PRODUCTOS
    # =========================================================

    productos_dict = OrderedDict()
    tecnicos_dict = OrderedDict()

    datos_sap = _obtener_datos_sap()

    for asignacion in qs:
        producto = asignacion.producto
        tecnico = asignacion.tecnico

        productos_dict.setdefault(producto.pk, producto)

        bloque = tecnicos_dict.setdefault(
            tecnico.pk,
            {"tecnico": tecnico, "productos": {}},
        )

        datos = bloque["productos"].setdefault(producto.pk, _datos_vacios())

        if asignacion.estado == Asignacion.Estado.DEVUELTA:
            continue

        datos["asignados"] += asignacion.cantidad or 0

        if asignacion.estado == Asignacion.Estado.INSTALADA:
            datos["five"] += asignacion.cantidad or 0
        else:
            datos["five"] += asignacion.cantidad_instalada or 0

    # =========================================================
    # TÉCNICOS QUE SOLO TIENEN IVT O SOLO ERRORES
    # =========================================================

    ids_tecnicos_extra = set(
        ivt_queryset.values_list("tecnico_id", flat=True).distinct()
    )
    ids_tecnicos_extra |= {e["tecnico_id"] for e in errores_agrupados}
    ids_tecnicos_extra -= set(tecnicos_dict.keys())

    if ids_tecnicos_extra:
        for t in (
            User.objects
            .filter(pk__in=ids_tecnicos_extra)
            .select_related("supervisor")
        ):
            tecnicos_dict[t.pk] = {"tecnico": t, "productos": {}}

    # =========================================================
    # MATERIALES QUE SOLO TIENEN ERRORES
    # =========================================================

    ids_prod_extra = {
        e["producto_id"] for e in errores_agrupados if e["producto_id"]
    } - set(productos_dict.keys())

    if ids_prod_extra:
        for p in Producto.objects.filter(pk__in=ids_prod_extra):
            productos_dict[p.pk] = p

    # =========================================================
    # CONSOLIDADO IVT POR TÉCNICO
    # =========================================================

    ivt_por_tecnico = list(
        ivt_queryset
        .values(
            "tecnico_id",
            "tecnico__first_name",
            "tecnico__last_name",
            "tecnico__username",
        )
        .annotate(
            total=Count("id"),
            disponibles=Count("id", filter=Q(estado=IVT.Estado.DISPONIBLE)),
            asignados=Count("id", filter=Q(estado=IVT.Estado.ASIGNADO)),
            instalados=Count("id", filter=Q(estado=IVT.Estado.INSTALADO)),
            anulados=Count("id", filter=Q(estado=IVT.Estado.ANULADO)),
            perdidos=Count("id", filter=Q(estado=IVT.Estado.PERDIDO)),
            minimo_asignado=Min("numero", filter=Q(estado=IVT.Estado.ASIGNADO)),
            maximo_asignado=Max("numero", filter=Q(estado=IVT.Estado.ASIGNADO)),
            minimo_instalado=Min("numero", filter=Q(estado=IVT.Estado.INSTALADO)),
            maximo_instalado=Max("numero", filter=Q(estado=IVT.Estado.INSTALADO)),
        )
        .order_by("tecnico__first_name", "tecnico__last_name")
    )

    ivt_datos = {fila["tecnico_id"]: fila for fila in ivt_por_tecnico}

    ivt_vacio = {
        "total": 0, "disponibles": 0, "asignados": 0,
        "instalados": 0, "anulados": 0, "perdidos": 0,
        "minimo_asignado": None, "maximo_asignado": None,
        "minimo_instalado": None, "maximo_instalado": None,
    }

    # =========================================================
    # ORDENAR (técnicos por nombre, materiales por nombre/medida)
    # =========================================================

    productos = sorted(
        (p for p in productos_dict.values() if p is not None),
        key=lambda p: (
            str(p.codigo_producto or "").strip() == "3000024",
            (p.nombre or "").lower(),
            (p.medida or "").lower(),
        ),
    )

    bloques = sorted(
        tecnicos_dict.values(),
        key=lambda b: (
            (b["tecnico"].first_name or "").lower(),
            (b["tecnico"].last_name or "").lower(),
            b["tecnico"].username,
        ),
    )

    # =========================================================
    # CONSTRUIR FILAS POR TÉCNICO
    # =========================================================

    base_unidades = reverse("almacen:unidades")
    base_inventario = reverse("almacen:inventario")
    base_inconsistencias = reverse("almacen:inconsistencias")

    def url_celda(tecnico_pk, producto, tipo):
        if producto.es_serializado:
            estado = (
                UnidadSerializada.Estado.INSTALADO
                if tipo == "CICB"
                else UnidadSerializada.Estado.ASIGNADO
            )
            return f"{base_unidades}?" + urlencode({
                "tecnico": tecnico_pk,
                "producto": producto.pk,
                "estado": estado,
            })

        return f"{base_inventario}?" + urlencode({
            "tecnico": tecnico_pk,
            "q": producto.codigo_producto or producto.nombre,
        })

    tecnicos = []

    for bloque in bloques:
        tecnico = bloque["tecnico"]

        filas = {
            "ASIGNADOS": [],
            "DEBE_TENER": [],
            "CICB": [],
            "SAP": [],
            "DIFERENCIAS": [],
        }

        productos_detalle = []

        for producto in productos:
            datos = bloque["productos"].get(producto.pk, _datos_vacios())

            asignados = datos["asignados"]
            five = datos["five"]
            sap = datos_sap.get((tecnico.pk, producto.pk), 0)

            # NUEVO: si no se concilia, SAP se toma igual a CICB
            if _excluido(producto):
                sap = five

            mayor_instalado = max(five, sap)

            mayor_instalado = max(five, sap)
            debe_tener = max(asignados - mayor_instalado, 0)
            diferencia = abs(five - sap)
            coincide = sap == five

            def celda(cantidad, tipo):
                return {
                    "cantidad": cantidad,
                    "url": url_celda(tecnico.pk, producto, tipo),
                }

            filas["ASIGNADOS"].append(celda(asignados, "ASIGNADOS"))
            filas["DEBE_TENER"].append(celda(debe_tener, "DEBE_TENER"))
            filas["CICB"].append(celda(five, "CICB"))

            celda_sap = celda(sap, "SAP")
            celda_sap["coincide"] = coincide
            celda_sap["estado_conciliacion"] = "ok" if coincide else "error"
            filas["SAP"].append(celda_sap)

            filas["DIFERENCIAS"].append(celda(diferencia, "DIFERENCIAS"))

            productos_detalle.append({
                "producto": producto,
                "asignados": asignados,
                "five": five,
                "sap": sap,
                "mayor_instalado": mayor_instalado,
                "diferencia": diferencia,
                "debe_tener": debe_tener,
            })

        # -----------------------------------------------------
        # FILAS DE ERRORES: una por tipo de inconsistencia
        # -----------------------------------------------------

        filas_errores = []

        for tipo, etiqueta in Inconsistencia.Tipo.choices:
            celdas_error = []

            for producto in productos:
                n = errores_dict.get((tecnico.pk, producto.pk, tipo), 0)

                url = ""
                if n:
                    url = f"{base_inconsistencias}?" + urlencode({
                        "tipo": tipo,
                        "estado": "PENDIENTE",
                        "tecnico": tecnico.pk,
                        "producto": producto.pk,
                    })

                celdas_error.append({"cantidad": n, "url": url})

            total_tipo = errores_total.get((tecnico.pk, tipo), 0)

            filas_errores.append({
                "tipo": tipo,
                "etiqueta": etiqueta,
                "corto": ETIQUETAS_ERRORES.get(tipo, tipo),
                "celdas": celdas_error,
                "total": total_tipo,
                "url_total": (
                    f"{base_inconsistencias}?" + urlencode({
                        "tipo": tipo,
                        "estado": "PENDIENTE",
                        "tecnico": tecnico.pk,
                    })
                ) if total_tipo else "",
            })

        tecnicos.append({
            "tecnico": tecnico,
            "filas": filas,
            "errores": filas_errores,
            "productos_detalle": productos_detalle,
            "ivt": ivt_datos.get(tecnico.pk, ivt_vacio),
        })

    # =========================================================
    # RESUMEN GENERAL IVT (sin filtros de pantalla)
    # =========================================================

    ivt_total = IVT.objects.count()
    ivt_disponibles = IVT.objects.filter(estado=IVT.Estado.DISPONIBLE).count()

    # =========================================================
    # CONTEXTO
    # =========================================================

    return {
        "tecnicos": tecnicos,
        "productos": productos,

        "estados": Asignacion.Estado.choices,
        "ivt_estados": IVT.Estado.choices,

        "estado_sel": estado_sel,
        "ivt_estado_sel": ivt_estado_sel,

        "q": q,
        "tecnico_sel": tecnico_sel,
        "ivt_por_tecnico": ivt_por_tecnico,
        "ivt_disponibles": ivt_disponibles,
        "ivt_total": ivt_total,
    }


class _ColumnaIVT:
    """Columna ficticia para mostrar el IVT junto a los materiales."""
    pk = "IVT"
    nombre = "Informe de Visita Técnica (IVT)"
    nombre_completo = "Informe de Visita Técnica (IVT)"
    medida = ""
    codigo_producto = "IVT"


COLUMNA_IVT = _ColumnaIVT()


def _matriz_entregas(request):
    qs = (
        EntregaMaterial.objects
        .select_related("tecnico", "entregado_por")
        .prefetch_related("items__producto")
    )

    tecnico = request.GET.get("tecnico", "").strip()
    desde = request.GET.get("desde", "").strip()
    hasta = request.GET.get("hasta", "").strip()
    q = request.GET.get("q", "").strip()
    tipo = request.GET.get("tipo", "").strip()

    if tipo in (
        EntregaMaterial.Tipo.ENTREGA,
        EntregaMaterial.Tipo.DEVOLUCION,
    ):
        qs = qs.filter(tipo=tipo)

    if tecnico.isdigit():
        qs = qs.filter(tecnico_id=int(tecnico))

    if desde:
        qs = qs.filter(fecha__gte=desde)

    if hasta:
        qs = qs.filter(fecha__lte=hasta)

    if q:
        qs = qs.filter(
            Q(codigo__icontains=q)
            | Q(items__serial__icontains=q)
            | Q(items__producto__nombre__icontains=q)
            | Q(items__producto__codigo_producto__icontains=q)
            | Q(tecnico__first_name__icontains=q)
            | Q(tecnico__last_name__icontains=q)
            | Q(tecnico__username__icontains=q)
            | Q(tecnico__cedula__icontains=q)
        ).distinct()

    columnas = {}
    filas = []

    for documento in qs.order_by("-fecha", "-id"):
        cantidades = {}

        for item in documento.items.all():

            if item.es_ivt:
                clave, columna = "IVT", COLUMNA_IVT
            elif item.producto_id:
                clave, columna = item.producto_id, item.producto
            else:
                continue

            columnas.setdefault(clave, columna)
            cantidades[clave] = cantidades.get(clave, 0) + item.cantidad

        filas.append({
            "entrega": documento,
            "cants": cantidades,
            "total": sum(cantidades.values()),
        })

    # El IVT siempre va de último
    cols = sorted(
        columnas.values(),
        key=lambda p: (p is COLUMNA_IVT, p.nombre or "", p.medida or ""),
    )

    for fila in filas:
        fila["celdas"] = [fila["cants"].get(c.pk, 0) for c in cols]

    totales = [
        sum(fila["cants"].get(c.pk, 0) for fila in filas)
        for c in cols
    ]

    return {
        "filas": filas,
        "cols": cols,
        "totales": totales,
        "total_general": sum(totales),
        "tecnico_sel": tecnico,
        "desde": desde,
        "hasta": hasta,
        "q": q,
        "tipo_sel": tipo,
    }

# ============================================================
# DATOS DETALLADOS DEL TECNICO
# ============================================================
def _datos_reporte_tecnico(request):
    tecnico_id = request.GET.get("tecnico", "").strip()
    if not tecnico_id.isdigit():
        return None

    tecnico = User.objects.filter(pk=int(tecnico_id)).first()
    if not tecnico:
        return None

    q = request.GET.get("q", "").strip()
    estado_sel = request.GET.get("estado", "").strip()
    ivt_estado_sel = request.GET.get("ivt_estado", "").strip()

    asignaciones = (
        Asignacion.objects
        .select_related("tecnico", "tecnico__supervisor", "producto",
                        "unidad_serializada", "operacion")
        .filter(
            tecnico_id=tecnico.pk,
            estado__in=[Asignacion.Estado.ASIGNADA, Asignacion.Estado.INSTALADA],
        )
        .order_by("-fecha_asignacion", "-id")
    )
    if estado_sel:
        asignaciones = asignaciones.filter(estado=estado_sel)

    if q:
        unidad = (
            UnidadSerializada.objects
            .filter(Q(codigo__iexact=q) | Q(numero_serie__iexact=q))
            .first()
        )
        if unidad:
            asignaciones = asignaciones.filter(unidad_serializada=unidad)
        else:
            asignaciones = asignaciones.filter(
                Q(producto__nombre__icontains=q)
                | Q(producto__codigo_producto__icontains=q)
                | Q(producto__marca__icontains=q)
                | Q(producto__referencia__icontains=q)
                | Q(producto__medida__icontains=q)
                | Q(operacion__numero_orden__icontains=q)
                | Q(operacion__numero_cuenta_contrato__icontains=q)
                | Q(unidad_serializada__codigo__icontains=q)
                | Q(unidad_serializada__numero_serie__icontains=q)
            )

    ivts = (
        IVT.objects
        .select_related("tecnico", "operacion", "caja", "caja__remision")
        .filter(tecnico_id=tecnico.pk)
    )
    if ivt_estado_sel in IVT.Estado.values:
        ivts = ivts.filter(estado=ivt_estado_sel)
    if q:
        filtros_ivt = (
            Q(operacion__numero_orden__icontains=q)
            | Q(caja__remision__numero_remision__icontains=q)
        )
        if q.isdigit():
            filtros_ivt |= Q(numero=int(q))
        ivts = ivts.filter(filtros_ivt)

    asignaciones = list(asignaciones)
    ivts = list(ivts)

    total_asignado = sum(a.cantidad or 0 for a in asignaciones)
    total_instalado = sum(
        (a.cantidad or 0) if a.estado == Asignacion.Estado.INSTALADA
        else (a.cantidad_instalada or 0)
        for a in asignaciones
    )
    total_pendiente = sum(a.cantidad_pendiente for a in asignaciones)

    # ---- Consolidado CICB vs SAP por material (mismo cálculo de la pantalla) ----
    contexto = _obtener_contexto_asignaciones(request)
    tecnico_data = next(
        (t for t in contexto["tecnicos"] if t["tecnico"].pk == tecnico.pk),
        None,
    )
    detalle = tecnico_data["productos_detalle"] if tecnico_data else []
    total_sap = sum(p["sap"] for p in detalle)

    # Material por cantidad (no serializado) con algún movimiento
    material_cantidad = [
        p for p in detalle
        if not p["producto"].es_serializado
        and (p["asignados"] or p["five"] or p["sap"])
    ]

    # Serializados: en poder (sin instalar) vs instalados
    seriales_en_poder = [
        a for a in asignaciones
        if a.unidad_serializada_id and a.estado == Asignacion.Estado.ASIGNADA
    ]
    seriales_instalados = [
        a for a in asignaciones
        if a.unidad_serializada_id and a.estado == Asignacion.Estado.INSTALADA
    ]

    # Resumen de serializados por material (SAP vs CICB)
    serializados_resumen = [
        p for p in detalle
        if p["producto"].es_serializado
        and (p["asignados"] or p["five"] or p["sap"])
    ]

    inconsistencias = list(
        Inconsistencia.objects
        .filter(tecnico_id=tecnico.pk, estado=Inconsistencia.Estado.PENDIENTE)
        .exclude(producto_id__in=_ids_excluidos()) 
        .select_related("producto", "operacion")
        .order_by("tipo", "-pk")[:200]
    )

    supervisor = (
        tecnico.supervisor.get_full_name() or tecnico.supervisor.username
        if getattr(tecnico, "supervisor", None) else "Sin supervisor"
    )

    return {
        "tecnico": tecnico,
        "supervisor": supervisor,
        "asignaciones": asignaciones,
        "ivts": ivts,
        "total_asignado": total_asignado,
        "total_instalado": total_instalado,
        "total_pendiente": total_pendiente,
        "total_sap": total_sap,
        "diferencia": abs(total_instalado - total_sap),
        "material_cantidad": material_cantidad,
        "serializados_resumen": serializados_resumen,
        "seriales_en_poder": seriales_en_poder,
        "seriales_instalados": seriales_instalados,
        "inconsistencias": inconsistencias,
    }


# ============================================================
# EXPORTACIONES DE INVENTARIO GENERAL Y REPORTE POR TECNICO
# ============================================================

from xml.sax.saxutils import escape
def _inventarios_para_exportar(request):
    """Mismos filtros de InventarioListView. Devuelve (inventarios, remisiones)."""

    from .views.inventario import InventarioListView

    vista = InventarioListView()
    vista.setup(request)
    inventarios = list(vista.get_queryset())

    five = _five_total_por_producto()
    sap = _sap_total_por_producto()
    asignado = _asignado_total_por_producto()

    for inv in inventarios:
        pid = inv.producto_id
        inv.five = five.get(pid, 0)
        inv.sap = sap.get(pid, 0)
        inv.asignado_estado = asignado.get(pid, 0)
        inv.disponible_vanti = (
            (inv.cantidad_actual or 0) + (inv.en_poder_tecnicos or 0)
        )

    remisiones = _anotar_remision(inventarios, request.GET.get("q", ""))
    return inventarios, remisiones

def agrupar_items(entrega):
    """Agrupa cantidades y seriales por código de material."""
    datos = {}

    for it in entrega.items.all():
        cod = str(it.codigo_material or "").strip().upper()

        if not cod:
            continue

        reg = datos.setdefault(
            cod,
            {"cantidad": 0, "seriales": []}
        )

        reg["cantidad"] += it.cantidad

        serial = (
            it.rango_ivt
            if it.es_ivt
            else (it.serial or "").strip()
        )

        if serial:
            reg["seriales"].append(str(serial))

    return datos