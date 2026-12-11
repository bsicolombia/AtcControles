import json

from almacen import services
from almacen.models import Asignacion, Inconsistencia, Producto

def _fijar_pruebas_minimas(operacion, activo):
    datos = dict(operacion.datos_origen or {})
    if activo:
        datos["pruebas_minimas"] = True
    else:
        datos.pop("pruebas_minimas", None)
    if datos != (operacion.datos_origen or {}):
        operacion.datos_origen = datos
        operacion.save(update_fields=["datos_origen", "fecha_modificacion"])

def _fijar_actividad(operacion, actividad):
    """Guarda la actividad de mantenimiento elegida en el formulario."""
    nuevo = actividad.pk if actividad else None
    if operacion.actividad_id != nuevo:
        operacion.actividad = actividad
        operacion.save(update_fields=["actividad", "fecha_modificacion"])


# ============================================================
# INSTALAR / DEVOLVER · PANTALLA DEL TÉCNICO (varios materiales)
# ============================================================
def _datos_pendientes_tecnico(tecnico, operacion=None):
    pendientes = (
        Asignacion.objects
        .filter(
            tecnico=tecnico,
            estado=Asignacion.Estado.ASIGNADA
        )
        .select_related(
            "producto",
            "producto__categoria",
            "unidad_serializada",
        )
        .order_by("producto__nombre", "producto__medida", "id")
    )

    pend = {}
    seriales = []

    def es_serial_individual(producto):
        return (
            producto.es_serializado
            and producto.requiere_numero_serie
        )

    def agregar_serial(a):
        u = a.unidad_serializada

        seriales.append({
            "id": u.pk,
            "serial": u.numero_serie or u.codigo,
            "codigo": u.codigo,
            "producto": a.producto_id,
            "categoria": a.producto.categoria_id,
            "nombre": a.producto.nombre_completo,
        })

    # --------------------------------------------------------
    # ASIGNACIONES PENDIENTES DEL TÉCNICO
    # --------------------------------------------------------
    for a in pendientes:
        if a.cantidad_pendiente <= 0:
            continue

        if a.unidad_serializada_id and es_serial_individual(a.producto):
            # MEDIDORES: selección individual por serial.
            agregar_serial(a)

        else:
            # REG, VAL y materiales normales: por cantidad.
            pend[a.producto_id] = (
                pend.get(a.producto_id, 0) + a.cantidad_pendiente
            )

    # --------------------------------------------------------
    # ASIGNACIONES YA INSTALADAS DE LA OPERACIÓN EN EDICIÓN
    # --------------------------------------------------------
    if operacion is not None:
        instaladas = (
            Asignacion.objects
            .filter(
                operacion=operacion,
                estado=Asignacion.Estado.INSTALADA
            )
            .select_related(
                "producto",
                "producto__categoria",
                "unidad_serializada",
            )
        )

        for a in instaladas:
            if a.unidad_serializada_id and es_serial_individual(a.producto):
                # Los medidores instalados siguen apareciendo individualmente
                # para que se conserven al editar la operación.
                agregar_serial(a)

            else:
                # REG, VAL y materiales normales se contabilizan por cantidad.
                pend[a.producto_id] = (
                    pend.get(a.producto_id, 0) + a.cantidad
                )

    # --------------------------------------------------------
    # LISTA DE MATERIALES POR CANTIDAD
    # --------------------------------------------------------
    cantidad = []
    productos = Producto.objects.filter(estado=True).exclude(
        tipo_inventario=Producto.TipoInventario.SERIALIZADO,
        requiere_numero_serie=True,
    ).select_related("categoria").order_by("nombre", "medida")

    for p in productos:
        total = pend.get(p.pk, 0)
        if total <= 0 and not p.es_serializado:
            continue
        cantidad.append({
            "id": p.pk,
            "codigo": p.codigo_producto or "",
            "nombre": p.nombre_completo,
            "pendiente": total,
            "asignado": total > 0,
            "unico": p.es_serializado,          # REG / VAL
            "categoria": p.categoria_id,
            "categoria_nombre": p.categoria.nombre,
            "maximo": p.categoria.max_por_orden or 1,
        })

    return cantidad, seriales

def _payload_desde_bd(operacion):
    """
    Devuelve lo instalado y lo reportado como inconsistencia
    en el formato que utiliza el formulario.
    """

    asignaciones = (
        Asignacion.objects
        .filter(
            operacion=operacion,
            estado=Asignacion.Estado.INSTALADA
        )
        .select_related("producto", "unidad_serializada")
        .order_by("pk")
    )

    seriales = {}
    cantidades = {}

    for a in asignaciones:

        # ÚNICAMENTE los productos SERIALIZADOS van por serial.
        if a.unidad_serializada_id and a.producto.requiere_numero_serie:
            u = a.unidad_serializada

            item = seriales.setdefault(a.producto_id, {
                "producto": a.producto_id,
                "categoria": a.producto.categoria_id,
                "nombre": a.producto.nombre_completo,
                "serializado": True,
                "cantidad": 0,
                "unidades": [],
            })

            item["unidades"].append({
                "id": u.id,
                "serial": u.numero_serie or u.codigo,
            })

        else:
            # REG/VAL con código interno cuentan como cantidad.
            item = cantidades.setdefault(a.producto_id, {
                "producto": a.producto_id,
                "nombre": a.producto.nombre_completo,
                "serializado": False,
                "cantidad": 0,
                "unidades": [],
            })

            item["cantidad"] += a.cantidad

    reportadas = (
        Inconsistencia.objects
        .filter(
            operacion=operacion,
            estado=Inconsistencia.Estado.PENDIENTE,
            instalado=False,
            producto__isnull=False,
        )
        .exclude(tipo__in=services.TIPOS_IVT)
        .select_related("producto")
    )

    for n in reportadas:
        p = n.producto

        # Los medidores siguen por serial.
        if p.es_serializado and n.serial_reportado:
            item = seriales.setdefault(p.pk, {
                "producto": p.pk,
                "categoria": p.categoria_id,
                "nombre": p.nombre_completo,
                "serializado": True,
                "cantidad": 0,
                "unidades": [],
            })

            item["unidades"].append({
                "id": n.unidad_serializada_id,
                "serial": n.serial_reportado,
                "tipo": n.tipo,
                "instala": False,
                "aviso": n.detalle,
            })

        else:
            item = cantidades.setdefault(p.pk, {
                "producto": p.pk,
                "nombre": p.nombre_completo,
                "serializado": False,
                "cantidad": 0,
                "unidades": [],
            })

            item["cantidad"] += n.cantidad

    return list(seriales.values()) + list(cantidades.values())

def _leer_payload(request):
    """
    Lee el JSON enviado por el formulario y lo normaliza al formato que
    espera services.sincronizar_materiales_operacion:
        [{"producto_id": int, "seriales": [str], "cantidad": int}]
    Acepta tanto "producto"/"unidades" como "producto_id"/"seriales".
    """
    crudo = request.POST.get("payload") or request.POST.get("materiales") or "[]"
    try:
        datos = json.loads(crudo)
    except (TypeError, ValueError):
        raise services.ErrorInventario("Los materiales enviados no son válidos.")

    if not isinstance(datos, list):
        raise services.ErrorInventario("Los materiales enviados no son válidos.")

    normalizado = []
    for item in datos:
        if not isinstance(item, dict):
            raise services.ErrorInventario("Los materiales enviados no son válidos.")

        seriales = item.get("seriales")
        if seriales is None:
            seriales = [
                (u.get("serial") if isinstance(u, dict) else u)
                for u in (item.get("unidades") or [])
            ]

        normalizado.append({
            "producto_id": item.get("producto_id", item.get("producto")),
            "seriales": seriales,
            "cantidad": item.get("cantidad") or 0,
        })
    return normalizado

def _previo_desde_post(request):
    crudo = request.POST.get("payload_ui")
    if crudo:
        try:
            datos = json.loads(crudo)
            if isinstance(datos, list):
                return datos          # solo repinta; lo que se guarda sale de "payload"
        except ValueError:
            pass
    """Reconstruye lo que el usuario escribió para repintar el formulario."""
    try:
        payload = _leer_payload(request)
    except services.ErrorInventario:
        return None
    nombres = {
        p.pk: p.nombre_completo
        for p in Producto.objects.filter(
            pk__in=[int(p["producto_id"]) for p in payload
                    if str(p["producto_id"]).isdigit()]
        )
    }
    return [
        {
            "producto": p["producto_id"],
            "nombre": nombres.get(int(p["producto_id"]), "Material"),
            "serializado": bool(p["seriales"]),
            "cantidad": 0 if p["seriales"] else p["cantidad"],
            "unidades": [{"id": None, "serial": s} for s in p["seriales"]],
        }
        for p in payload if str(p["producto_id"]).isdigit()
    ]