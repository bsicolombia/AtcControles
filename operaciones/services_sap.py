from almacen.retencion import podar_cargas
import hashlib
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Min, Q, Sum
from openpyxl import load_workbook

from almacen import config_sap as cfg
from almacen.models import Asignacion, Producto
from operaciones.models import (
    CargaSAP, MovimientoSAP, Operacion, RegistroSAP, TipoOperacion,
)

E = RegistroSAP.Estado
COLUMNAS_CANTIDAD = ("ctd_en_um_entrada", "cantidad")
DIAS_GRACIA_SAP = cfg.DIAS_GRACIA_SAP


class ErrorArchivo(Exception):
    pass


# ---------------------------------------------------------------- catálogo
CATALOGO = {
    "NETO_CERO": (
            "Neto cero",
            "BAJA",
            "El consumo y las correcciones de SAP se compensan. "
            "El resultado neto para esta orden y material es cero."
        ),
    "ORDEN_NO_EJECUTADA": ("Orden no ejecutada en CICB", "ALTA",
        "SAP descontó material en una orden que CICB tiene como no ejecutada. "
        "Revisar la anomalía registrada y corregir donde esté mal."),
    "CONSUMO_ANULADO_EN_SAP": (
            "SAP sin consumo neto, CICB tiene instalado",
            "ALTA",
            "SAP tiene un consumo y una corrección que dejan el neto en cero, "
            "pero CICB tiene material instalado. Verifique la instalación y los movimientos."
        ),
    "REVERSION_SIN_CONSUMO": ("Corrección sin consumo en el archivo", "MEDIA",
        "SAP devolvió material a una orden cuyo consumo no viene en este MB51. "
        "Exporte el MB51 desde una fecha anterior o revise la orden."),
    "ORDEN_NO_EXISTE": ("Orden no existe en CICB", "MEDIA",
        "SAP descontó material en una orden que no está en CICB. Regístrela o verifique el número."),
    "SIN_MATERIAL_EN_ORDEN": ("Orden sin ese material", "MEDIA",
        "La orden existe pero no tiene ese material instalado en CICB."),
    "CANTIDAD_DIFIERE": ("Cantidad distinta", "MEDIA",
        "Revise la instalación en CICB o el descuento en SAP."),
    "PRODUCTO_NO_EXISTE": ("Producto no existe en CICB", "MEDIA",
        "Verifique el código. Si es válido, créelo en el catálogo."),
    "CANTIDAD_INVALIDA": ("Cantidad inválida", "BAJA",
        "Cantidad ilegible o no entera en el Excel."),
    "FALTA_DATO": ("Fila incompleta", "BAJA",
        "La fila necesita orden y código de material."),
}
CATALOGO_ALERTAS = {
    "AJUSTE_AUDITORIA": (
        "Ajuste de auditoría (702/708)", "ALTA",
        "SAP ajustó el inventario de este material (cuadre de auditoría). "
        "No es una instalación: confirme con almacén y VANTI el motivo de la diferencia."),
    "FUERA_DE_ALCANCE_CON_ORDEN": (
        "Material fuera de alcance consumido en una orden", "ALTA",
        "Este material no debería llegar a BSI, pero SAP lo descontó en una orden. "
        "Verifique si se digitó mal el material o si debe agregarse a los conciliables."),
    "FUERA_DE_ALCANCE": (
        "Material fuera de alcance con movimientos", "MEDIA",
        "El material no está en la lista de conciliables pero aparece en el archivo. "
        "Confirme por qué se mueve en este almacén."),
    "CONSUMO_SIN_ORDEN": (
        "Consumo o corrección sin orden", "MEDIA",
        "SAP descontó o devolvió material sin número de orden, por eso no se puede "
        "cruzar contra CICB. Pida a VANTI la orden asociada."),
    "TRASLADO_ABIERTO": (
        "Traslado sin cerrar", "MEDIA",
        "Hay un traslado de salida sin su entrada que lo compense. "
        "El material puede estar en tránsito o perdido."),
    "CLASE_DESCONOCIDA": (
        "Clase de movimiento no reconocida", "MEDIA",
        "La clase no está clasificada en config_sap. Defínala como consumo, "
        "corrección, recepción, ajuste o traslado."),
    "DEVOLUCION_VANTI": (
        "Devolución a VANTI (312)", "BAJA",
        "Se anuló una recepción. Confirme que coincide con lo devuelto físicamente."),
}

def _fmt(n):
    return format(Decimal(n).normalize(), "f")


def alertas_carga(carga):
    """Hallazgos de todo el archivo de una carga (lee MovimientoSAP)."""
    if carga is None:
        return []

    grupos = {}
    traslados = defaultdict(list)

    def anotar(codigo, m):
        # Los traslados se agrupan por material (313 y 314 juntos).
        clase_clave = "" if codigo == "TRASLADO_ABIERTO" else m.clase
        k = (codigo, m.material, clase_clave)
        a = grupos.get(k)
        if a is None:
            a = grupos[k] = {
                "codigo": codigo, "material": m.material,
                "descripcion": m.descripcion, "clase": m.clase,
                "n": 0, "cantidad": Decimal(0),
                "ordenes": [], "documentos": [], "usuarios": [],
            }
        a["n"] += 1
        a["cantidad"] += m.cantidad
        for campo, valor in (("ordenes", m.orden),
                             ("documentos", m.documento),
                             ("usuarios", m.usuario_sap)):
            if valor and valor not in a[campo]:
                a[campo].append(valor)
        return a

    for m in MovimientoSAP.objects.filter(carga=carga).order_by("fila"):
        if not m.en_alcance:
            if m.material in cfg.MATERIALES_SIN_ALERTA:
                continue
            con_orden = m.tipo in cfg.TIPOS_CON_ORDEN and bool(m.orden)
            anotar("FUERA_DE_ALCANCE_CON_ORDEN" if con_orden else "FUERA_DE_ALCANCE", m)
        elif m.tipo == cfg.AJUSTE:
            anotar("AJUSTE_AUDITORIA", m)
        elif m.tipo == cfg.DEV_RECEPCION:
            anotar("DEVOLUCION_VANTI", m)
        elif m.tipo == cfg.OTRO:
            anotar("CLASE_DESCONOCIDA", m)
        elif m.tipo in cfg.TIPOS_CON_ORDEN and not m.orden:
            anotar("CONSUMO_SIN_ORDEN", m)
        elif m.tipo == cfg.TRASLADO:
            traslados[m.material].append(m)

    for material, movs in traslados.items():
        neto = sum((x.cantidad for x in movs), Decimal(0))
        if neto == 0:
            continue                      # salida y entrada se compensan
        a = None
        for x in movs:
            a = anotar("TRASLADO_ABIERTO", x)
        a["cantidad"] = neto
        a["clase"] = "/".join(sorted({x.clase for x in movs}))

    alertas = []
    for a in grupos.values():
        etiqueta, sev, accion = CATALOGO_ALERTAS[a["codigo"]]
        a.update(
            etiqueta=etiqueta, severidad=sev, accion=accion,
            texto=(f"{a['n']} movimiento(s) clase {a['clase']} · "
                   f"cantidad {_fmt(a['cantidad'])} · {a['descripcion'] or a['material']}"),
            ordenes=a["ordenes"][:5],
            documentos=a["documentos"][:5],
            usuarios=a["usuarios"][:3],
        )
        alertas.append(a)

    alertas.sort(key=lambda a: (ORDEN_SEV[a["severidad"]], a["codigo"], a["material"]))
    return alertas

TIPOS_ERROR = {k: v[0] for k, v in CATALOGO.items()}
ORDEN_SEV = {"ALTA": 0, "MEDIA": 1, "BAJA": 2}


def meta(codigo):
    etiqueta, sev, accion = CATALOGO.get(codigo, (codigo, "MEDIA", ""))
    return {"etiqueta": etiqueta, "severidad": sev, "accion": accion}


def tipos_por_severidad(sev):
    return [k for k, v in CATALOGO.items() if v[1] == sev]


# ---------------------------------------------------------------- lectura
def _s(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _col(nombre):
    t = unicodedata.normalize("NFD", str(nombre or ""))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def _num(v):
    """Acepta -1, '-1', '1.234,50', '2-' (signo al final, estilo SAP)."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    t = str(v).strip().replace(" ", "")
    if t.endswith("-"):
        t = "-" + t[:-1]
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def _fecha(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v or "").strip()[:10]
    for f in ("%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    return None


def _hash(archivo):
    h = hashlib.sha256()
    archivo.seek(0)
    for chunk in archivo.chunks():
        h.update(chunk)
    archivo.seek(0)
    return h.hexdigest()


def leer_excel(archivo):
    """Devuelve TODAS las filas del MB51, ya clasificadas por tipo de movimiento."""
    try:
        wb = load_workbook(archivo, read_only=True, data_only=True)
    except Exception as exc:
        raise ErrorArchivo("El archivo no es un Excel .xlsx válido.") from exc

    filas = wb.active.iter_rows(values_only=True)
    try:
        encabezado = next(filas)
    except StopIteration:
        raise ErrorArchivo("El archivo está vacío.")

    cols = [_col(c) for c in encabezado]
    col_cant = next((c for c in COLUMNAS_CANTIDAD if c in cols), None)
    faltan = [n for n, c in (("Orden", "orden"), ("Material", "material"),
                             ("Clase de movimiento", "clase_de_movimiento"),
                             ("Fecha contabiliz.", "fecha_contabiliz")) if c not in cols]
    if not col_cant:
        faltan.append("Ctd.en UM entrada")
    if faltan:
        raise ErrorArchivo("Faltan columnas obligatorias: " + ", ".join(faltan) + ".")

    movs = []
    for n, fila in enumerate(filas, start=2):
        if not any(c not in (None, "") for c in fila):
            continue
        d = dict(zip(cols, fila))
        orden = normalizar_orden(d.get("orden"))
        if set(orden) == {"0"}:
            orden = ""
        clase = _s(d.get("clase_de_movimiento")).upper()
        movs.append({
            "fila": n,
            "fecha": _fecha(d.get("fecha_contabiliz")),
            "orden": orden,
            "codigo": _s(d.get("material")).upper(),
            "descripcion": _s(d.get("descripcion_material")),
            "documento": _s(d.get("documento_material")),
            "clase": clase,
            "tipo": cfg.tipo_movimiento(clase),
            "reserva": _s(d.get("reserva")),
            "cliente": _s(d.get("cliente")),
            "usuario_sap": _s(d.get("nombre_del_usuario")),
            "cantidad_raw": d.get(col_cant),
        })
    return movs

def normalizar_orden(valor):
    if valor is None:
        return ""

    texto = str(valor).strip()

    if re.fullmatch(r"\d+\.0+", texto):
        texto = texto.split(".")[0]

    return texto

def agrupar(movs):
    """Une los movimientos Z por (orden, material). SAP neto = -(suma)."""
    grupos = {}
    for m in movs:
        g = grupos.setdefault((m["orden"], m["codigo"]), {
            "fila": m["fila"], "orden": m["orden"], "codigo": m["codigo"],
            "descripcion": m["descripcion"], "suma": Decimal(0), "invalida": "",
            "documentos": set(), "clases": set(), "fechas": [],
            "movimientos": 0, "manual": False,
        })
        g["movimientos"] += 1
        g["clases"].add(m["clase"])
        if m["documento"]:
            g["documentos"].add(m["documento"])
        if m["fecha"]:
            g["fechas"].append(m["fecha"])
        if m["reserva"] in ("", "0"):
            g["manual"] = True            # lo descontó almacén a mano en SAP
        cant = _num(m["cantidad_raw"])
        if cant is None:
            g["invalida"] = _s(m["cantidad_raw"]) or "(vacía)"
        else:
            g["suma"] += cant

    resultado = []
    for g in grupos.values():
        g["neto"] = -g["suma"]
        g["documentos"] = sorted(g["documentos"])
        g["clases"] = sorted(g["clases"])
        g["fecha_ult"] = max(g["fechas"]) if g["fechas"] else None
        resultado.append(g)
    return resultado


def _clave(g):
    return hashlib.sha1(f"{g['orden']}|{g['codigo']}".encode()).hexdigest()


def _cantidad_entera(g):
    n = g["neto"]
    return int(n) if n > 0 and n == n.to_integral_value() else None


def fecha_inicio(hasta=None):
    """Desde cuándo se concilia. Devuelve (fecha, ajustada).

    1) Si config_sap.FECHA_INICIO_CONCILIACION está definida, se usa esa.
    2) Si no, la primera orden de CICB.
    3) Si esa orden es POSTERIOR al final del archivo (no hay nada que cruzar),
       se toman los últimos 30 días del archivo y ajustada=True.
    """
    if cfg.FECHA_INICIO_CONCILIACION:
        return cfg.FECHA_INICIO_CONCILIACION, False
    primera = Operacion.objects.aggregate(m=Min("fecha_operacion"))["m"]
    if primera is None:
        return (hasta - timedelta(days=30) if hasta else date.min), bool(hasta)
    if hasta and primera > hasta:
        return hasta - timedelta(days=30), True
    return primera, False


# ---------------------------------------------------------------- contexto
class _Contexto:
    def __init__(self, grupos):
        ordenes = {g["orden"] for g in grupos}
        codigos = {g["codigo"] for g in grupos if g["codigo"]}

        self.productos = {
            p.codigo_producto.strip().upper(): p
            for p in Producto.objects.filter(codigo_producto__in=codigos)
        }
        self.ops = {
            o.numero_orden: o
            for o in Operacion.objects.select_related("anomalia", "tecnico")
            .filter(numero_orden__in=ordenes)
        }
        # Instalado en CICB por (orden, producto)
        self.five = defaultdict(int)
        EA = Asignacion.Estado
        for a in (Asignacion.objects
                  .filter(operacion__numero_orden__in=ordenes)
                  .exclude(estado=EA.DEVUELTA)
                  .select_related("operacion")):
            q = a.cantidad if a.estado == EA.INSTALADA else a.cantidad_instalada
            self.five[(a.operacion.numero_orden, a.producto_id)] += q or 0


# ---------------------------------------------------------------- conciliación
def _item(label, five, sap, ok):
    return {"label": label, "five": five or "", "sap": sap or "", "ok": bool(ok)}


def _res(estado, tipo, diag, comp, op=None, prod=None):
    return {"estado": estado, "tipo": tipo, "diag": diag,
            "comp": comp, "op": op, "uni": None, "prod": prod}


def conciliar(g, ctx):
    """Devuelve el resultado, o None si no hay nada que reportar (SAP en 0 y CICB en 0)."""
    ERR = E.ERROR
    orden, cod = g["orden"], g["codigo"]
    op = ctx.ops.get(orden)
    prod = ctx.productos.get(cod)
    nombre = g["descripcion"] or cod

    if not cod:
        return _res(ERR, "FALTA_DATO", "La fila trae orden pero no código de material.", {}, op)

    if g["invalida"]:
        return _res(ERR, "CANTIDAD_INVALIDA",
                    f"La cantidad '{g['invalida']}' de {nombre} no es un número válido.",
                    {}, op, prod)

    neto = g["neto"]
    if neto != neto.to_integral_value():
        return _res(ERR, "CANTIDAD_INVALIDA",
                    f"Los movimientos de {nombre} en la orden {orden} suman {neto} (no es entero).",
                    {}, op, prod)

    if prod is None:
        return _res(ERR, "PRODUCTO_NO_EXISTE",
                    f"El material {cod} ({g['descripcion']}) no existe en CICB. "
                    "Verifique que el código sea el mismo de SAP.", {}, op)

    five = ctx.five.get((orden, prod.pk), 0) if op else 0

    if neto < 0:
        return _res(ERR, "REVERSION_SIN_CONSUMO",
                    f"SAP devolvió {-int(neto)} × {nombre} a la orden {orden} "
                    "pero el consumo no viene en este archivo.", {}, op, prod)

    if neto == 0:
        if five > 0:
            comp = {
                "cantidad": _item("Cantidad", five, 0, False)
            }

            return _res(
                ERR,
                "CONSUMO_ANULADO_EN_SAP",
                f"SAP tiene un neto de 0 para {nombre} en la orden {orden}, "
                f"pero CICB tiene {five} instalado(s).",
                comp,
                op,
                prod,
            )

        return _res(
            E.NETO_CERO,
            "NETO_CERO",
            f"El neto de SAP para {nombre} en la orden {orden} es cero. "
            "El consumo y las correcciones se compensan.",
            {
                "cantidad": _item("Cantidad", 0, 0, True)
            },
            op,
            prod,
        )

    cant = int(neto)

    if op is None:
        return _res(ERR, "ORDEN_NO_EXISTE", f"La orden {orden} no existe en CICB.", {}, None, prod)

    if op.estado in Operacion.ESTADOS_NEGATIVOS:
        anom = f" Anomalía: {op.anomalia}." if op.anomalia_id else ""
        return _res(ERR, "ORDEN_NO_EJECUTADA",
                    f"SAP descontó material en la orden {orden}, pero en CICB está "
                    f"{op.get_estado_display().lower()}.{anom}", {}, op, prod)

    comp = {
        "orden": _item("Orden", op.numero_orden, orden, True),
        "material": _item("Material", prod.codigo_producto, cod, True),
        "cantidad": _item("Cantidad", five, cant, five == cant),
    }

    if five == 0:
        return _res(ERR, "SIN_MATERIAL_EN_ORDEN",
                    f"SAP descontó {cant} × {prod.nombre_completo} en la orden {orden}, "
                    "pero CICB no tiene ese material instalado en ella.", comp, op, prod)
    if five != cant:
        return _res(ERR, "CANTIDAD_DIFIERE",
                    f"{prod.nombre_completo} en la orden {orden}: CICB={five} / SAP={cant}.",
                    comp, op, prod)

    return _res(E.OK, "", "Todo coincide.", comp, op, prod)


# ---------------------------------------------------------------- vigencia
def _quien(previo, nuevo):
    sap = previo.cantidad != nuevo.cantidad
    a = (previo.comparacion or {}).get("cantidad", {}).get("five")
    b = (nuevo.comparacion or {}).get("cantidad", {}).get("five")
    if sap and a != b:
        return "AMBOS"
    return "SAP" if sap else "CICB"


def _actualizar_vigencia(carga, registros):
    """Un error de una carga anterior queda 'resuelto' si ahora ese (orden, material) está OK."""
    nuevos = {r.clave_unica: r for r in registros}
    if not nuevos:
        return
    tocados = []
    for ant in (RegistroSAP.objects
                .filter(estado=E.ERROR, vigente=True, clave_unica__in=nuevos)
                .exclude(carga=carga)):
        nuevo = nuevos[ant.clave_unica]
        if nuevo.estado == E.OK:
            ant.resuelto = True
            ant.resuelto_en = carga
            ant.resuelto_por = _quien(ant, nuevo)
            tocados.append(ant)
    RegistroSAP.objects.bulk_update(tocados, ["resuelto", "resuelto_en", "resuelto_por"])

# ---------------------------------------------------------------- carga
@transaction.atomic
def procesar_carga(archivo, usuario):
    movs = leer_excel(archivo)

    en_lista = [m for m in movs if m["codigo"] in cfg.MATERIALES_CONCILIABLES]
    if not en_lista:
        raise ErrorArchivo(
            "El archivo no trae movimientos de los materiales configurados "
            "para la conciliación."
        )

    # Para conciliar contra CICB solo consumos y correcciones Z con orden.
    z = [
        m for m in en_lista
        if m["tipo"] in cfg.TIPOS_CON_ORDEN
        and m["orden"]
        and m["clase"] not in cfg.CLASES_IGNORADAS
    ]

    hasta_archivo = max((m["fecha"] for m in movs if m["fecha"]), default=None)
    inicio, inicio_ajustado = fecha_inicio(hasta_archivo)

    grupos = agrupar(z)

    carga = CargaSAP.objects.create(
        archivo=archivo,
        usuario=usuario,
        hash_archivo=_hash(archivo),
    )

    # Se guarda TODO el archivo; `en_alcance` marca lo que sí se concilia.
    # Lo que queda fuera de alcance alimenta las alertas del archivo.
    MovimientoSAP.objects.bulk_create(
        [
            MovimientoSAP(
                carga=carga,
                fila=m["fila"],
                fecha=m["fecha"],
                documento=m["documento"],
                material=m["codigo"],
                descripcion=m["descripcion"],
                cantidad=_num(m["cantidad_raw"]) or Decimal(0),
                clase=m["clase"],
                tipo=m["tipo"],
                orden=m["orden"],
                reserva=m["reserva"],
                cliente=m["cliente"],
                usuario_sap=m["usuario_sap"],
                manual=m["reserva"] in ("", "0"),
                en_alcance=m["codigo"] in cfg.MATERIALES_CONCILIABLES,
            )
            for m in movs
        ],
        batch_size=1000,
    )

    ctx = _Contexto(grupos)
    registros = []
    ok = err = neteados = 0

    for g in grupos:
        r = conciliar(g, ctx)
        if r is None:
            continue

        op = r["op"]
        reg = RegistroSAP(
            carga=carga,
            fila=g["fila"],
            numero_orden=g["orden"],
            codigo_producto=g["codigo"],
            cantidad=_cantidad_entera(g) or 0,
            cantidad_sap_original=format(g["neto"].normalize(), "f"),
            clave_unica=_clave(g),
            estado=r["estado"],
            tipo_error=r["tipo"],
            diagnostico=r["diag"],
            comparacion={
                **r["comp"],
                "documentos": g["documentos"],
                "clases": g["clases"],
                "manual": g["manual"],
                "fecha": g["fecha_ult"].isoformat() if g["fecha_ult"] else "",
                "descripcion": g["descripcion"],
            },
            operacion=op,
            producto=r["prod"],
            tecnico=op.tecnico if op else None,
            cuenta_contrato=op.numero_cuenta_contrato if op else "",
            vigente=True,
        )
        reg.error = reg.diagnostico if reg.estado == E.ERROR else ""
        registros.append(reg)

        if reg.estado == E.OK:
            ok += 1
        elif reg.estado == E.NETO_CERO:
            neteados += 1
        elif reg.estado == E.ERROR:
            err += 1

    RegistroSAP.objects.bulk_create(registros, batch_size=500)
    _actualizar_vigencia(carga, registros)

    RegistroSAP.objects.exclude(carga=carga).filter(vigente=True).update(vigente=False)

    # --- Totales y datos informativos: TODO antes del save ---------------
    carga.total_filas = len(registros)
    carga.filas_ok = ok
    carga.filas_error = err
    carga.filas_neto_cero = neteados
    carga.filas_ignoradas = 0

    extras = {
        "fecha_inicio": inicio,
        "inicio_ajustado": inicio_ajustado,
        "fecha_hasta_archivo": hasta_archivo,
        "grupos_anteriores": 0,
        "filas_fuera_alcance": len(movs) - len(en_lista),
        "filas_sin_orden": sum(1 for m in en_lista if m["tipo"] not in cfg.TIPOS_CON_ORDEN),
    }
    campos_modelo = {f.name for f in CargaSAP._meta.concrete_fields}
    for nombre, valor in extras.items():
        setattr(carga, nombre, valor)          # siempre disponible en memoria

    carga.save(update_fields=[
        "total_filas", "filas_ok", "filas_error", "filas_neto_cero", "filas_ignoradas",
        *[n for n in extras if n in campos_modelo],   # solo los que son campos reales
    ])

    # Máximo 10 cargas MB51: se borra la más antigua (registro + archivo).
    podar_cargas(CargaSAP)

    return carga

# ---------------------------------------------------------------- control de movimientos
def resumen_movimientos(carga):
    """Por material: recibido de VANTI, consumido, corregido, ajustes y neto instalado."""
    if carga is None:
        return []
    T = cfg
    filas = (
        MovimientoSAP.objects.filter(carga=carga, en_alcance=True)
        .values("material", "descripcion")
        .annotate(
            recibido=Sum("cantidad", filter=Q(tipo=T.RECEPCION)),
            dev_recibido=Sum("cantidad", filter=Q(tipo=T.DEV_RECEPCION)),
            consumo=Sum("cantidad", filter=Q(tipo=T.CONSUMO)),
            correccion=Sum("cantidad", filter=Q(tipo=T.CORRECCION)),
            ajuste=Sum("cantidad", filter=Q(tipo=T.AJUSTE)),
            movimientos=Count("id"),
        )
        .order_by("material")
    )
    out = []
    for f in filas:
        z = lambda k: f[k] or Decimal(0)
        out.append({
            **f,
            "recibido": z("recibido") + z("dev_recibido"),   # 311 + 312 (negativo)
            "consumo": -z("consumo"),
            "correccion": z("correccion"),
            "ajuste": -z("ajuste"),
            "instalado_neto": -(z("consumo") + z("correccion")),
        })
    return out


# ---------------------------------------------------------------- pendientes
def instalados_sin_sap():
    """TODO lo instalado en CICB (orden + material) que la ÚLTIMA carga no ha verificado.
    Se excluyen solo las órdenes sin ODS (RSO...) y los materiales fuera de alcance."""
    ultima = CargaSAP.objects.order_by("-fecha", "-pk").first()
    if not ultima:
        return Asignacion.objects.none()

    reportado = RegistroSAP.objects.filter(
        carga=ultima, estado=E.OK,
        operacion_id=OuterRef("operacion_id"),
        producto_id=OuterRef("producto_id"),
    )
    qs = (
        Asignacion.objects
        .filter(estado=Asignacion.Estado.INSTALADA, operacion__isnull=False,
                producto__codigo_producto__in=cfg.MATERIALES_CONCILIABLES)
        .annotate(reportado=Exists(reportado))
        .filter(reportado=False)
    )
    for p in TipoOperacion.objects.exclude(prefijo_sin_ods="").values_list("prefijo_sin_ods", flat=True):
        qs = qs.exclude(operacion__numero_orden__regex=rf"^{re.escape(p)}\d+$")

    return (qs.select_related("producto", "unidad_serializada", "operacion", "tecnico")
              .order_by("fecha_instalacion"))


def limite_gracia():
    from django.utils import timezone
    return timezone.localdate() - timedelta(days=DIAS_GRACIA_SAP)

def agrupar_por_orden(registros, orden_numeros):
    """Une los RegistroSAP (orden+material) en una fila por orden.
    Estado de la orden: ERROR si cualquier material falla; si no, OK si hay
    algún material conciliado; si no, NETO_CERO."""
    ordenes = {n: {
        "orden": n, "materiales": [], "tecnico": None, "cuenta": "",
        "fecha": "", "tipos": {}, "n_error": 0, "n_ok": 0, "n_neto_cero": 0,
    } for n in orden_numeros}

    for r in registros:
        o = ordenes[r.numero_orden]
        o["materiales"].append(r)
        o["tecnico"] = o["tecnico"] or r.tecnico
        o["cuenta"] = o["cuenta"] or r.cuenta_contrato
        o["fecha"] = max(o["fecha"], (r.comparacion or {}).get("fecha", ""))
        if r.estado == E.ERROR:
            o["n_error"] += 1
            o["tipos"].setdefault(r.tipo_error, meta(r.tipo_error))
        elif r.estado == E.OK:
            o["n_ok"] += 1
        elif r.estado == E.NETO_CERO:
            o["n_neto_cero"] += 1

    for o in ordenes.values():
        if o["n_error"]:
            o["estado"] = "ERROR"
        elif o["n_ok"]:
            o["estado"] = "OK"
        else:
            o["estado"] = "NETO_CERO"
        o["tipos"] = sorted(
            ({"codigo": k, **v} for k, v in o["tipos"].items()),
            key=lambda t: ORDEN_SEV[t["severidad"]],
        )
        o["severidad"] = o["tipos"][0]["severidad"] if o["tipos"] else ""
    return list(ordenes.values())

import logging

_ESTADOS_BUENOS = (E.OK, E.NETO_CERO)
_ERRORES_DE_ARCHIVO = ("CANTIDAD_INVALIDA", "FALTA_DATO")   # no dependen de CICB


def reconciliar_ordenes(numeros):
    """Recalcula contra CICB los registros de la ÚLTIMA carga de esas órdenes.
    Se llama cuando CICB cambia (se registra/edita/reabre una orden)."""
    numeros = {str(n).strip() for n in (numeros or []) if n}
    if not numeros:
        return 0
    ultima = CargaSAP.objects.order_by("-fecha", "-pk").first()
    if not ultima:
        return 0

    regs = list(
        RegistroSAP.objects
        .filter(carga=ultima, numero_orden__in=numeros)
        .exclude(tipo_error__in=_ERRORES_DE_ARCHIVO)
    )
    if not regs:
        return 0

    ctx = _Contexto([{"orden": r.numero_orden, "codigo": r.codigo_producto} for r in regs])
    conservar = ("documentos", "clases", "manual", "fecha", "descripcion")
    cambiados = []

    for reg in regs:
        viejo = reg.comparacion or {}
        g = {
            "orden": reg.numero_orden,
            "codigo": reg.codigo_producto,
            "descripcion": viejo.get("descripcion", ""),
            "neto": _num(reg.cantidad_sap_original) or Decimal(0),
            "invalida": "",
        }
        r = conciliar(g, ctx)
        if r is None:
            continue

        op = r["op"]
        antes = (reg.estado, reg.tipo_error, reg.diagnostico)

        reg.estado = r["estado"]
        reg.tipo_error = r["tipo"]
        reg.diagnostico = r["diag"]
        reg.error = r["diag"] if r["estado"] == E.ERROR else ""
        reg.comparacion = {**r["comp"], **{k: viejo[k] for k in conservar if k in viejo}}
        reg.operacion = op
        reg.producto = r["prod"] or reg.producto
        reg.tecnico = op.tecnico if op else None
        reg.cuenta_contrato = op.numero_cuenta_contrato if op else ""

        # marca como resuelto lo que estaba en error y ahora cuadra (y desmarca si se vuelve a romper)
        if antes[0] == E.ERROR and reg.estado in _ESTADOS_BUENOS:
            reg.resuelto, reg.resuelto_en, reg.resuelto_por = True, ultima, "CICB"
        elif reg.estado == E.ERROR:
            reg.resuelto, reg.resuelto_en, reg.resuelto_por = False, None, ""

        if antes != (reg.estado, reg.tipo_error, reg.diagnostico):
            cambiados.append(reg)

    if cambiados:
        RegistroSAP.objects.bulk_update(
            cambiados,
            ["estado", "tipo_error", "diagnostico", "error", "comparacion", "operacion",
             "producto", "tecnico", "cuenta_contrato", "resuelto", "resuelto_en", "resuelto_por"],
        )
        from almacen.context_processors import invalidar_burbujas_conciliacion
        invalidar_burbujas_conciliacion()      # la burbuja se refresca al instante
    return len(cambiados)


def reconciliar_ordenes_seguro(*numeros):
    """Para llamar desde las vistas: corre al terminar la transacción y NUNCA
    rompe el guardado de la orden si algo falla."""
    def _correr():
        try:
            reconciliar_ordenes(numeros)
        except Exception:
            logging.getLogger(__name__).exception("No se pudo re-cruzar con SAP %s", numeros)
    transaction.on_commit(_correr)