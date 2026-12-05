from django.db.models import Q
from django.db.models import Count
from ..models import Operacion,TipoOperacion
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode


ESTADOS_EJECUTADA = {e.value for e in Operacion.ESTADOS_EJECUTADOS}
ESTADOS_NO_EJECUTADA = {e.value for e in Operacion.ESTADOS_NEGATIVOS}

def _etiquetas_tipos():
    """{id_del_tipo: 'ZSCO · Nombre'}; reemplaza a Operacion.TipoOperacion.choices."""
    return {t.pk: t.etiqueta for t in TipoOperacion.objects.all()}



def _get(obj, clave, defecto=None):
    if isinstance(obj, dict):
        return obj.get(clave, defecto)
    return getattr(obj, clave, defecto)


def _con_tipo(url, tipo):
    if not url:
        return ""
    p = urlsplit(url)
    params = [(k, v) for k, v in parse_qsl(p.query) if k != "tipo"]
    params.append(("tipo", str(tipo)))
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(params), p.fragment))


def _tecnico_id_de_fila(fila):
    tid = _get(fila, "tecnico_id")
    if tid:
        return int(tid)
    for campo in ("url_ej", "url_no"):
        url = _get(fila, campo)
        if url:
            for k, v in parse_qsl(urlsplit(url).query):
                if k == "tecnico" and v.isdigit():
                    return int(v)
    return None


def agregar_tipos_resumen(resumen, qs, anio, mes):
    """A cada técnico del resumen le agrega `tipos`: una fila por tipo de operación."""
    if not resumen:
        return resumen

    etiquetas = _etiquetas_tipos()

    qs = qs.filter(fecha_operacion__year=anio)
    if resumen["nivel"] == "dia" and mes:
        qs = qs.filter(fecha_operacion__month=mes)
    campo = "fecha_operacion__month" if resumen["nivel"] == "mes" else "fecha_operacion__day"

    filas_db = (
        qs.order_by()
        .values("tecnico_id", "tipo_operacion", campo)
        .annotate(
            ej=Count("id", filter=Q(estado__in=ESTADOS_EJECUTADA)),
            no=Count("id", filter=Q(estado__in=ESTADOS_NO_EJECUTADA)),
        )
    )

    datos = {}
    for r in filas_db:
        datos.setdefault((r["tecnico_id"], r["tipo_operacion"]), {})[r[campo]] = (r["ej"], r["no"])

    for fila in resumen["filas"]:
        tid = _tecnico_id_de_fila(fila)
        celdas_padre = _get(fila, "celdas", [])
        url_total_ej = _get(fila, "url_ej", "")
        url_total_no = _get(fila, "url_no", "")

        tipos = []
        claves = {t for (tec, t) in datos if tec == tid}
        for tipo in sorted(claves, key=lambda t: etiquetas.get(t, str(t))):
            por_col = datos[(tid, tipo)]
            celdas, tot_ej, tot_no = [], 0, 0

            for i, padre in enumerate(celdas_padre):
                ej, no = por_col.get(i + 1, (0, 0))
                tot_ej += ej
                tot_no += no
                celdas.append({
                    "ej": ej,
                    "no": no,
                    "url_ej": _con_tipo(_get(padre, "url_ej", ""), tipo) if ej else "",
                    "url_no": _con_tipo(_get(padre, "url_no", ""), tipo) if no else "",
                })

            tipos.append({
                "tipo": tipo,
                "label": etiquetas.get(tipo, str(tipo)),
                "celdas": celdas,
                "total_ej": tot_ej,
                "total_no": tot_no,
                "total": tot_ej + tot_no,
                "url_ej": _con_tipo(url_total_ej, tipo) if tot_ej else "",
                "url_no": _con_tipo(url_total_no, tipo) if tot_no else "",
            })

        if isinstance(fila, dict):
            fila["tipos"] = tipos
        else:
            fila.tipos = tipos

    return resumen


def contadores_tipos(qs_sin_tipo, request):
    """Contadores por tipo de operación (clicables). Devuelve (items, url_todos, total)."""
    etiquetas = _etiquetas_tipos()
    tipo_sel = request.GET.get("tipo", "").strip()

    base = request.GET.copy()
    for k in ("page", "detalle", "tipo"):
        base.pop(k, None)

    filas = (
        qs_sin_tipo.order_by()
        .values("tipo_operacion")
        .annotate(
            total=Count("id"),
            ej=Count("id", filter=Q(estado__in=ESTADOS_EJECUTADA)),
            no=Count("id", filter=Q(estado__in=ESTADOS_NO_EJECUTADA)),
        )
    )

    items, total = [], 0
    for f in sorted(filas, key=lambda x: etiquetas.get(x["tipo_operacion"], "")):
        params = base.copy()
        params["tipo"] = str(f["tipo_operacion"])
        total += f["total"]
        items.append({
            "tipo": f["tipo_operacion"],
            "label": etiquetas.get(f["tipo_operacion"], str(f["tipo_operacion"])),
            "total": f["total"],
            "ej": f["ej"],
            "no": f["no"],
            "activo": tipo_sel == str(f["tipo_operacion"]),
            "url": "?" + params.urlencode(),
        })

    return items, "?" + base.urlencode(), total