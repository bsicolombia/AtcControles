import json
import logging
import os

from collections import defaultdict
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Count, Min
from django.http import (
    HttpResponse,
    HttpResponseRedirect,
    FileResponse,
    Http404,
)
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import (
    CreateView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)
from django.contrib.auth.models import User
from openpyxl import Workbook

from .models import MovimientoSAP
from .actividad import registrar
from .resumen import MESES, url_con, resumen_ejecucion
from . import services_sap
from .forms import OperacionEditarForm

from operaciones.models import (
    Anomalia,
    Operacion,
    RegistroSAP,
    Mb51,
    TipoOperacion,
    contexto_tipos,
    RegistroActividad,
)

from almacen import services as services_inventario
from almacen.views import FormPageMixin
from almacen.forms import Mb51Form
from almacen.models import (
    Asignacion,
    Producto,
    Inconsistencia,
    Categoria,
    UnidadSerializada,
)

from usuarios.roles import (
    ADMINISTRADOR,
    ROLES_ALMACEN,
    DIGITADOR,
    COORDINADOR,
    ROLES_DIGITADOR,
)
from usuarios.mixins import RolRequeridoMixin

User = get_user_model()

E = RegistroSAP.Estado

E = RegistroSAP.Estado


from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from django.db.models import Count, Q

from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# Todos los estados "ejecutada" (incluye con fuga / sin fugas) y "no ejecutada"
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

def clasificar_ordenes(registros):
    por_orden = defaultdict(set)
    for orden, estado in (
        registros.order_by().values_list("numero_orden", "estado").distinct()
    ):
        por_orden[orden].add(estado)

    con_error, conciliadas, neto_cero = set(), set(), set()
    for orden, estados in por_orden.items():
        if E.ERROR in estados:
            con_error.add(orden)
        elif E.OK in estados:
            conciliadas.add(orden)
        elif E.NETO_CERO in estados:
            neto_cero.add(orden)
    return con_error, conciliadas, neto_cero

def _con_label(qs):
    return [
        {"codigo": x["tipo_error"],
         "label": services_sap.TIPOS_ERROR.get(x["tipo_error"], x["tipo_error"]),
         "n": x["n"]}
        for x in qs
    ]


class QuerystringMixin:
    """Deja en el contexto los filtros sin 'page' para armar la paginación."""
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        p = self.request.GET.copy()
        p.pop("page", None)
        ctx["querystring"] = p.urlencode()
        return ctx


# ---# ------------------------------------------------------------------ carga
class Mb51View(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = Mb51Form
    template_name = "operaciones/mb51_form.html"
    titulo = "Carga masiva SAP"
    subtitulo = "Compara el consumo de material por orden (MB51) contra lo instalado en CICB."
    boton = "Cargar y validar"
    cancel_url = reverse_lazy("almacen:asignaciones")

    def form_valid(self, form):
        try:
            carga = services_sap.procesar_carga(
                form.cleaned_data["archivo"], self.request.user
            )
        except services_sap.ErrorArchivo as exc:
            form.add_error("archivo", str(exc))
            return self.form_invalid(form)
        except Exception:
            logging.getLogger(__name__).exception("Error procesando archivo de SAP")
            form.add_error(
                "archivo",
                "No fue posible procesar el archivo. "
                "Verifique su contenido e inténtelo nuevamente.",
            )
            return self.form_invalid(form)

        # Alertas únicamente de ajustes 702 y 708 de materiales conciliables.
        # Si fallara, la carga ya quedó guardada: no debe romper la respuesta.
        try:
            n_alertas = len(services_sap.alertas_carga(carga))
        except Exception:
            logging.getLogger(__name__).exception("No se pudieron calcular las alertas de la carga")
            n_alertas = 0

        resumen = (
            f"Carga #{carga.pk}: "
            f"{carga.filas_ok} materiales conciliados, "
            f"{carga.filas_error} con error y "
            f"{carga.filas_neto_cero} con neto cero. "
            f"{carga.filas_sin_orden} movimientos Z sin orden. "
            f"{n_alertas} alerta(s) del archivo."
        )
        if carga.filas_error or n_alertas:
            messages.warning(self.request, resumen)
        else:
            messages.success(self.request, resumen)

        registrar(self.request, RegistroActividad.Accion.CARGA_SAP, f"Carga #{carga.pk}",
                detalle=resumen,
                datos={
                    "ok": carga.filas_ok,
                    "error": carga.filas_error,
                    "neto_cero": carga.filas_neto_cero,
                    "alertas": n_alertas,
                })

        from almacen.context_processors import invalidar_burbujas_conciliacion
        invalidar_burbujas_conciliacion()
        return HttpResponseRedirect(
            reverse("operaciones:mb51_detalle", kwargs={"pk": carga.pk})
        )


@login_required
def descargar_plantilla_sap(request):
    wb = Workbook()
    ws = wb.active
    ws.title = "SAP"
    ws.append(["numero_orden", "cuenta_contrato", "tipo_operacion",
               "numero_serie", "codigo_unidad", "codigo_producto", "cantidad"])
    ws.append(["1234567890", "9876543210", "Instalación", "SER123", "", "", ""])
    ws.append(["1234567890", "9876543210", "Instalación", "", "REG-001", "", ""])
    ws.append(["1234567890", "9876543210", "Instalación", "", "", "COD-001", "5"])
    resp = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    resp["Content-Disposition"] = 'attachment; filename="plantilla_sap.xlsx"'
    wb.save(resp)
    return resp
# ------------------------------------------------------------------ historial
class HistorialMb51View(QuerystringMixin, RolRequeridoMixin, ListView):
    roles_permitidos = ROLES_ALMACEN
    model = Mb51
    template_name = "operaciones/mb51_historial.html"
    context_object_name = "cargas"
    paginate_by = 25

    def get_queryset(self):
        qs = Mb51.objects.select_related("usuario").order_by("-fecha", "-pk")
        g = self.request.GET

        desde = g.get("desde", "").strip()
        hasta = g.get("hasta", "").strip()
        estado = g.get("estado", "").strip().upper()
        q = g.get("q", "").strip()

        if desde:
            qs = qs.filter(fecha__date__gte=desde)

        if hasta:
            qs = qs.filter(fecha__date__lte=hasta)

        if estado == "OK":
            qs = qs.filter(filas_error=0, filas_ok__gt=0)

        elif estado == "ERROR":
            qs = qs.filter(filas_error__gt=0)

        elif estado == "NETO_CERO":
            qs = qs.filter(filas_neto_cero__gt=0)

        if q:
            qs = qs.filter(
                Q(archivo__icontains=q)
                | Q(usuario__username__icontains=q)
            )

        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        ctx.update(desde=g.get("desde", ""), hasta=g.get("hasta", ""),
                   estado_sel=g.get("estado", ""), q=g.get("q", ""))

        cargas = list(ctx["cargas"])
        ids = [c.pk for c in cargas]

        # Errores por causa, contando ÓRDENES distintas
        filas = (
            RegistroSAP.objects
            .filter(
                carga_id__in=ids,
                estado=E.ERROR,
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
            )
            .values("carga_id", "tipo_error")
            .annotate(n=Count("numero_orden", distinct=True))
            .order_by("-n")
        )
        por_carga = defaultdict(list)
        for x in filas:
            por_carga[x["carga_id"]].append({
                "codigo": x["tipo_error"],
                "label": services_sap.TIPOS_ERROR.get(x["tipo_error"], x["tipo_error"]),
                "n": x["n"],
            })

        # Estados de cada orden DENTRO de su propia carga
        # (antes un error de otra carga sacaba la orden de "conciliadas")
        estados = defaultdict(lambda: defaultdict(set))
        for cid, orden, est in (
            RegistroSAP.objects
            .filter(
                carga_id__in=ids,
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
            )
            .exclude(estado=E.IGNORADO)
            .order_by()
            .values_list("carga_id", "numero_orden", "estado")
            .distinct()
        ):
            estados[cid][orden].add(est)

        for c in cargas:
            ordenes = estados.get(c.pk, {})

            # Cada orden cuenta una sola vez: ERROR > OK > NETO_CERO
            n_err = sum(1 for s in ordenes.values() if E.ERROR in s)
            n_ok = sum(
                1 for s in ordenes.values()
                if E.ERROR not in s and E.OK in s
            )

            c.errores_resumen = por_carga.get(c.pk, [])
            c.n_ordenes = len(ordenes)
            c.n_ordenes_error = n_err
            c.n_ordenes_ok = n_ok
            c.n_ordenes_neto_cero = len(ordenes) - n_err - n_ok

        ctx["cargas"] = cargas

        return ctx
class Mb51DetalleView(QuerystringMixin, RolRequeridoMixin, DetailView):
    roles_permitidos = ROLES_ALMACEN
    model = Mb51
    template_name = "operaciones/mb51_detalle.html"
    context_object_name = "carga"

    def get_queryset(self):
        return Mb51.objects.select_related("usuario")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET

        estado = g.get("estado", "").strip().upper()
        tipo_error = g.get("tipo_error", "").strip()
        q = g.get("q", "").strip()

        # Los registros antiguos IGNORADO no se mezclan con los nuevos estados.
        base = (
            self.object.registros
            .exclude(estado=E.IGNORADO)
            .filter(
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES
            )
        )

        ordenes_error, ordenes_ok, ordenes_nc = clasificar_ordenes(base)

        # Órdenes que corresponden al filtro de estado elegido.
        seleccion = {
            E.ERROR: ordenes_error,
            E.OK: ordenes_ok,
            E.NETO_CERO: ordenes_nc,
        }.get(estado)

        regs = base
        if seleccion is not None:
            regs = regs.filter(numero_orden__in=seleccion)

        # El tipo de error solo aplica cuando se consultan errores.
        if tipo_error and estado == E.ERROR:
            regs = regs.filter(estado=E.ERROR, tipo_error=tipo_error)
        else:
            tipo_error = ""

        # Búsqueda por orden, material, cuenta, técnico o diagnóstico.
        if q:
            regs = regs.filter(
                Q(numero_orden__icontains=q)
                | Q(codigo_producto__icontains=q)
                | Q(cuenta_contrato__icontains=q)
                | Q(tecnico__username__icontains=q)
                | Q(tecnico__first_name__icontains=q)
                | Q(tecnico__last_name__icontains=q)
                | Q(diagnostico__icontains=q)
            )

        # Una fila por orden, ordenada por la primera fila del Excel (máx. 100).
        numeros = (
            regs.values("numero_orden")
            .annotate(f=Min("fila"))
            .order_by("f", "numero_orden")
        )
        lista = list(numeros.values_list("numero_orden", flat=True)[:100])

        # Todos los materiales de las órdenes seleccionadas.
        detalle = (
            base.filter(numero_orden__in=lista)
            .select_related("producto", "tecnico")
            .order_by("fila")
        )

        # Tarjetas: cada orden cuenta una sola vez → la suma da n_ordenes.
        ctx["n_ordenes_error"] = len(ordenes_error)
        ctx["n_ordenes_ok"] = len(ordenes_ok)
        ctx["n_neto_cero"] = len(ordenes_nc)
        ctx["n_ordenes"] = len(ordenes_error) + len(ordenes_ok) + len(ordenes_nc)

        # Resumen de errores por causa (órdenes distintas por causa).
        ctx["resumen_errores"] = _con_label(
            base.filter(estado=E.ERROR)
            .values("tipo_error")
            .annotate(n=Count("numero_orden", distinct=True))
            .order_by("-n")
        )

        # Alertas únicamente de movimientos permitidos.
        alertas = services_sap.alertas_carga(self.object)

        ctx.update(
            ordenes=services_sap.agrupar_por_orden(detalle, lista),
            estado_sel=estado,
            tipo_error_sel=tipo_error,
            q=q,
            mostrando_neto_cero=(estado == E.NETO_CERO),
            alertas=alertas,
            n_alertas=len(alertas),
            n_alertas_altas=sum(1 for a in alertas if a["severidad"] == "ALTA"),
        )
        return ctx


# ------------------------------------------------------------------
# CICB vs SAP
# ------------------------------------------------------------------


# ------------------------------------------------------------------
# CICB vs SAP
# ------------------------------------------------------------------

class ConciliacionSAPView(
    QuerystringMixin,
    RolRequeridoMixin,
    TemplateView,
):
    roles_permitidos = ROLES_ALMACEN
    template_name = "operaciones/conciliacion_sap.html"

    def get_context_data(self, **kwargs):
        from django.db.models import Min

        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        E = RegistroSAP.Estado

        ultima = Mb51.objects.order_by("-fecha", "-pk").first()
        carga_sel = g.get("carga") or (str(ultima.pk) if ultima else "")
        tipo = g.get("tipo", "").strip()
        estado = g.get("estado", "").strip().upper()
        error = g.get("tipo_error", "").strip()
        q = g.get("q", "").strip()

        # Todos los registros de la carga (sin filtros): sirve para ver la orden completa
        base_carga = RegistroSAP.objects.filter(
            carga_id=int(carga_sel) if carga_sel.isdigit() else 0,
            codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
        )
        # Órdenes que tienen al menos un material con error (en toda la carga)
        ordenes_con_error = base_carga.filter(estado=E.ERROR).values("numero_orden")

        # Filtros de búsqueda
        qs = base_carga
        if tipo.isdigit():
            qs = qs.filter(producto__categoria_id=int(tipo))
        if error:
            qs = qs.filter(tipo_error=error)
        if q:
            qs = qs.filter(
                Q(numero_orden__icontains=q)
                | Q(cuenta_contrato__icontains=q)
                | Q(codigo_producto__icontains=q)
            )

        # ---------------- Contadores POR ORDEN ----------------
        n_ordenes = qs.order_by().values("numero_orden").distinct().count()
        n_error = (qs.filter(numero_orden__in=ordenes_con_error)
                   .order_by().values("numero_orden").distinct().count())
        n_ok = n_ordenes - n_error

        # ---------------- Pendientes (CICB sin conciliar) ----------------
        pendientes = list(services_sap.instalados_sin_sap()) if (
            ultima and carga_sel == str(ultima.pk)) else []

        if tipo.isdigit():
            categoria_id = int(tipo)
            pendientes = [a for a in pendientes
                          if a.producto and a.producto.categoria_id == categoria_id]

        if q:
            termino = q.casefold()
            filtrados = []
            for a in pendientes:
                unidad = getattr(a, "unidad_serializada", None)
                operacion = getattr(a, "operacion", None)
                tecnico = getattr(a, "tecnico", None)
                producto = getattr(a, "producto", None)
                valores = [
                    getattr(unidad, "numero_serie", ""),
                    getattr(unidad, "codigo", ""),
                    getattr(producto, "codigo_producto", ""),
                    getattr(producto, "nombre_completo", ""),
                    getattr(operacion, "numero_orden", ""),
                    getattr(operacion, "numero_cuenta_contrato", ""),
                    getattr(tecnico, "first_name", ""),
                    getattr(tecnico, "last_name", ""),
                    getattr(tecnico, "username", ""),
                ]
                if any(termino in str(v or "").casefold() for v in valores):
                    filtrados.append(a)
            pendientes = filtrados

        n_pendientes = len(pendientes)

        # ---------------- Filtro de resultado (a nivel de ORDEN) ----------------
        if estado == "PENDIENTE":
            resultados = qs.none()
        elif estado == E.ERROR:
            resultados = qs.filter(numero_orden__in=ordenes_con_error)
        elif estado == E.OK:
            resultados = qs.exclude(numero_orden__in=ordenes_con_error)
        else:
            resultados = qs

        # ---------------- Una fila por ORDEN, paginada por orden ----------------
        numeros = (resultados.values("numero_orden")
                   .annotate(f=Min("fila"))
                   .order_by("f", "numero_orden"))
        page_obj = Paginator(numeros, 50).get_page(g.get("page"))
        lista = [x["numero_orden"] for x in page_obj]

        detalle = (base_carga.filter(numero_orden__in=lista)
                   .select_related("producto__categoria", "operacion", "tecnico")
                   .order_by("fila"))
        ordenes = services_sap.agrupar_por_orden(detalle, lista)

        docs = defaultdict(set)
        for orden, material, documento in (
            MovimientoSAP.objects
            .filter(carga_id=int(carga_sel) if carga_sel.isdigit() else 0, orden__in=lista)
            .exclude(documento="")
            .values_list("orden", "material", "documento")
        ):
            docs[(orden, material)].add(documento)

        for o in ordenes:
            for r in o["materiales"]:
                r.documento_material = ", ".join(sorted(docs.get((r.numero_orden, r.codigo_producto), [])))

        ctx.update(
            page_obj=page_obj,
            ordenes=ordenes,
            categorias=Categoria.objects.exclude(prefijo="").order_by("nombre"),
            cargas=Mb51.objects.order_by("-fecha", "-pk")[:30],
            tipos_error=[
                {"codigo": k, "label": v}
                for k, v in services_sap.TIPOS_ERROR.items()
            ],
            carga_sel=carga_sel,
            tipo_sel=tipo,
            estado_sel=estado,
            error_sel=error,
            q=q,
            n_ordenes=n_ordenes,
            n_ok=n_ok,          # órdenes conciliadas
            n_error=n_error,    # órdenes con al menos un material en error
            instalados_pendientes=pendientes,
            n_pendientes=n_pendientes,
            mostrar_pendientes=(estado == "PENDIENTE"),
        )
        return ctx

class ConsultaOrdenView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "operaciones/consulta_orden.html"

    @staticmethod
    def _n(valor):
        return str(valor or "").strip().upper()

    @staticmethod
    def _filtrar(qs, q, estado, tipo, tecnico, anomalia):
        """Búsqueda, estado, tipo, técnico y anomalía. NO toca fechas."""
        if q:
            qs = qs.filter(
                Q(numero_orden__icontains=q)
                | Q(numero_cuenta_contrato__icontains=q)
            )

        if estado:
            qs = qs.filter(estado=estado)

        if tipo.isdigit():
            qs = qs.filter(tipo_operacion_id=int(tipo))

        if tecnico.isdigit():
            qs = qs.filter(tecnico_id=int(tecnico))

        if anomalia.isdigit():
            qs = qs.filter(anomalia_id=int(anomalia))

        return qs

    # ---------- detalle de una orden ----------
    def _detalle(self, ctx, operacion):
        OK = RegistroSAP.Estado.OK
        IGN = RegistroSAP.Estado.IGNORADO

        registros = list(
            RegistroSAP.objects
            .filter(
                Q(numero_orden=operacion.numero_orden)
                | Q(operacion=operacion),
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
            )
            .exclude(estado=IGN)
            .select_related(
                "carga",
                "producto",
                "operacion",
                "tecnico",
                "unidad_serializada",
            )
            .order_by("-carga__fecha", "-fila", "-pk")
            .distinct()
        )

        por_serie, por_unidad, por_producto = {}, {}, {}

        def guardar(indice, clave, r):
            """Un OK siempre gana; entre iguales gana el más reciente."""
            actual = indice.get(clave)

            if actual is None or (
                actual.estado != OK and r.estado == OK
            ):
                indice[clave] = r

        for r in registros:
            if r.numero_serie:
                guardar(por_serie, self._n(r.numero_serie), r)

            if r.codigo_unidad:
                guardar(por_unidad, self._n(r.codigo_unidad), r)

            if r.codigo_producto:
                guardar(por_producto, self._n(r.codigo_producto), r)

        materiales = list(
            operacion.materiales
            .exclude(estado=Asignacion.Estado.DEVUELTA)
            .select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            )
            .order_by("producto__nombre", "pk")
        )

        for m in materiales:
            u = (
                m.unidad_serializada
                if m.unidad_serializada_id
                else None
            )

            if u and u.numero_serie:
                # Medidor
                m.identificador_consulta = (
                    f"{u.numero_serie} / {m.producto.codigo_producto}"
                )
                m.tipo_identificador = "Serie / código de Material"

                m.sap = (
                    por_serie.get(self._n(u.numero_serie))
                    or por_unidad.get(self._n(u.codigo))
                )

            elif u:
                # Regulador, válvula
                m.identificador_consulta = ( 
                    f"{u.codigo} / {m.producto.codigo_producto}"
                )
                m.tipo_identificador = "Código de unidad / Código de Material"

                m.sap = por_unidad.get(self._n(u.codigo))

            else:
                # Material por cantidad
                m.identificador_consulta = (
                    f"{m.producto.codigo_producto}"
                )
                m.tipo_identificador = "Código de producto"

                m.sap = por_producto.get(
                    self._n(m.producto.codigo_producto)
                )

        inconsistencias = (
            Inconsistencia.objects
            .filter(operacion=operacion)
            .select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            )
            .order_by("estado", "-fecha")
        )

        # Historial de actividad de la orden
        historial = (
            RegistroActividad.objects
            .filter(
                referencia=operacion.numero_orden,
                accion__in=RegistroActividad.ACCIONES_ORDEN,
            )
            .select_related("usuario")
            .order_by("-fecha")
        )

        ctx.update(
            operacion=operacion,
            materiales=materiales,
            registros=registros,
            inconsistencias=inconsistencias,
            historial=historial,
        )

    # ---------- consulta por serie o código de unidad ----------
    def _bloques(self, q):
        bloques = []

        for u in (
            UnidadSerializada.objects
            .filter(
                Q(numero_serie__iexact=q)
                | Q(codigo__iexact=q)
            )
            .select_related("producto")
        ):
            filtro = Q(codigo_unidad=u.codigo)

            if u.numero_serie:
                filtro |= Q(numero_serie=u.numero_serie)

            bloques.append({
                "unidad": u,

                "asignaciones": (
                    u.asignaciones
                    .select_related("operacion", "tecnico")
                    .order_by("-id")
                ),

                "registros": (
                    RegistroSAP.objects
                    .filter(
                        filtro,
                        codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
                    )
                    .select_related("carga")
                    .order_by("-carga__fecha")
                ),
            })

        return bloques

    # ---------- contexto principal ----------
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        g = self.request.GET
        hoy = timezone.localdate()

        # Parámetros de búsqueda
        q = g.get("q", "").strip()
        estado = g.get("estado", "").strip()
        tipo = g.get("tipo", "").strip()
        tecnico = g.get("tecnico", "").strip()
        anomalia = g.get("anomalia", "").strip()
        detalle = g.get("detalle", "").strip()
        resultado = g.get("resultado", "").strip()

        # Nuevos filtros
        digitador = g.get("digitador", "").strip()
        origen = g.get("origen", "").strip()

        # Fechas
        anio_param = g.get("anio", "").strip()
        mes_param = g.get("mes", "").strip()
        fecha_param = g.get("fecha", "").strip()

        try:
            fecha_dt = (
                parse_date(fecha_param)
                if fecha_param
                else None
            )
        except ValueError:
            fecha_dt = None

        anio = (
            int(anio_param)
            if anio_param.isdigit()
            and 1900 <= int(anio_param) <= 2100
            else hoy.year
        )

        mes = (
            int(mes_param)
            if mes_param.isdigit()
            and 1 <= int(mes_param) <= 12
            else None
        )

        if fecha_dt:
            anio = fecha_dt.year
            mes = fecha_dt.month

        # Años disponibles
        anios_db = sorted(
            {
                d.year
                for d in Operacion.objects.dates(
                    "fecha_operacion",
                    "year",
                )
            },
            reverse=True,
        )

        if anio not in anios_db:
            anios_db.insert(0, anio)

        anios = [
            {
                "valor": a,
                "activo": a == anio,
                "url": url_con(
                    g,
                    anio=a,
                    mes=None,
                    fecha=None,
                ),
            }
            for a in anios_db
        ]

        # Contexto inicial
        ctx.update(
            q=q,
            estado_sel=estado,
            tipo_sel=tipo,
            tecnico_sel=tecnico,
            anomalia_sel=anomalia,
            resultado_sel=resultado,

            # Nuevos filtros
            digitador_sel=digitador,
            origen_sel=origen,

            anio_sel=anio_param,
            mes_sel=str(mes) if mes else "",
            fecha_sel=(
                fecha_dt.isoformat()
                if fecha_dt
                else ""
            ),

            anios=anios,
            meses=MESES,

            anomalias=Anomalia.objects.filter(activa=True),
            estados_orden=Operacion.Estado.choices,
            tipos_operacion=TipoOperacion.objects.all(),

            tecnicos=(
                User.objects
                .filter(is_active=True, rol="TECNICO")
                .order_by(
                    "first_name",
                    "last_name",
                    "username",
                )
            ),

            # Digitadores
            digitadores=(
                User.objects
                .filter(operaciones_creadas__isnull=False)
                .distinct()
                .order_by("first_name", "username")
            ),

            # Orígenes disponibles
            origenes=Operacion.Origen.choices,

            mostrar_listado=True,
        )


        # ---------------- Detalle de una orden ----------------
        if detalle:
            ctx["mostrar_listado"] = False

            op = (
                Operacion.objects
                .select_related(
                    "tecnico",
                    "anomalia",
                    "tipo_operacion",
                    "usuario",
                )
                .filter(numero_orden=detalle)
                .first()
            )

            if op:
                self._detalle(ctx, op)
            else:
                ctx["error_detalle"] = (
                    f"No se encontró la orden {detalle}."
                )

            return ctx

        # ---------------- Serie o código de unidad exactos ----------------
        if q:
            bloques = self._bloques(q)

            if bloques:
                ctx.update(
                    bloques=bloques,
                    mostrar_listado=False,
                )
                return ctx

        # ---------------- Resumen + listado ----------------

        base_sin_tipo = self._filtrar(
            Operacion.objects.select_related(
                "tecnico",
                "anomalia",
                "tipo_operacion",
                "usuario",
            ),
            q,
            estado,
            "",
            tecnico,
            anomalia,
        )

        # Filtro por digitador
        if digitador.isdigit():
            base_sin_tipo = base_sin_tipo.filter(
                usuario_id=int(digitador)
            )

        # Filtro por origen
        if origen in Operacion.Origen.values:
            base_sin_tipo = base_sin_tipo.filter(
                origen=origen
            )

        # Filtro por resultado
        if resultado == "EJECUTADAS":
            base_sin_tipo = base_sin_tipo.filter(
                estado__in=ESTADOS_EJECUTADA
            )

        elif resultado == "NO_EJECUTADAS":
            base_sin_tipo = base_sin_tipo.filter(
                estado__in=ESTADOS_NO_EJECUTADA
            )

        base = (
            base_sin_tipo.filter(tipo_operacion_id=int(tipo))
            if tipo.isdigit()
            else base_sin_tipo
        )

        # Resumen
        resumen = resumen_ejecucion(base, g, anio, mes)

        if resumen:
            agregar_tipos_resumen(
                resumen,
                base,
                anio,
                mes,
            )

        ctx["resumen"] = resumen

        # Filtros de fecha
        def con_fechas(qs_):
            if fecha_dt:
                return qs_.filter(
                    fecha_operacion=fecha_dt
                )

            qs_ = qs_.filter(
                fecha_operacion__year=anio
            )

            if mes:
                qs_ = qs_.filter(
                    fecha_operacion__month=mes
                )

            return qs_

        # Contadores por tipo
        items_tipos, url_todos_tipos, total_tipos = contadores_tipos(
            con_fechas(base_sin_tipo),
            self.request,
        )

        ctx["contadores_tipos"] = items_tipos
        ctx["url_todos_tipos"] = url_todos_tipos
        ctx["total_tipos"] = total_tipos

        # Listado
        qs = (
            con_fechas(base)
            .annotate(
                n_inc=Count(
                    "inconsistencias",
                    filter=Q(
                        inconsistencias__estado="PENDIENTE"
                    ),
                    distinct=True,
                )
            )
            .order_by("-fecha_operacion", "-pk")
        )

        # Migas de navegación
        migas = []

        if anio_param.isdigit() or mes or fecha_dt:
            migas.append({
                "label": f"Año {anio}",
                "quitar": url_con(
                    g,
                    anio=None,
                    mes=None,
                    fecha=None,
                ),
            })

        if mes:
            migas.append({
                "label": dict(MESES)[mes],
                "quitar": url_con(
                    g,
                    mes=None,
                    fecha=None,
                ),
            })

        if fecha_dt:
            migas.append({
                "label": fecha_dt.strftime("%d/%m/%Y"),
                "quitar": url_con(
                    g,
                    fecha=None,
                ),
            })

        if tecnico.isdigit():
            tec = User.objects.filter(
                pk=int(tecnico)
            ).first()

            if tec:
                migas.append({
                    "label": (
                        tec.get_full_name()
                        or tec.username
                    ),
                    "quitar": url_con(
                        g,
                        tecnico=None,
                    ),
                })

        if digitador.isdigit():
            usuario = User.objects.filter(
                pk=int(digitador)
            ).first()

            if usuario:
                migas.append({
                    "label": (
                        f"Digitador: "
                        f"{usuario.get_full_name() or usuario.username}"
                    ),
                    "quitar": url_con(
                        g,
                        digitador=None,
                    ),
                })

        if origen in Operacion.Origen.values:
            etiqueta_origen = dict(
                Operacion.Origen.choices
            ).get(origen, origen)

            migas.append({
                "label": f"Origen: {etiqueta_origen}",
                "quitar": url_con(
                    g,
                    origen=None,
                ),
            })

        if tipo.isdigit():
            migas.append({
                "label": _etiquetas_tipos().get(
                    int(tipo),
                    tipo,
                ),
                "quitar": url_con(
                    g,
                    tipo=None,
                ),
            })

        if resultado:
            migas.append({
                "label": (
                    "Solo ejecutadas"
                    if resultado == "EJECUTADAS"
                    else "Solo no ejecutadas"
                ),
                "quitar": url_con(
                    g,
                    resultado=None,
                ),
            })

                # ---------------- Listado sin paginación ----------------
        params = g.copy()
        params.pop("page", None)
        params.pop("detalle", None)

        total_ordenes = qs.count()

        ctx.update(
            ordenes=qs,
            total_ordenes=total_ordenes,
            migas=migas,
            querystring=params.urlencode(),
        )

        # Órdenes candidatas
        if q and total_ordenes == 0:
            ctx["candidatas"] = (
                Operacion.objects
                .filter(numero_orden__startswith=q[:6])
                .order_by("numero_orden")[:5]
            )

        return ctx

    
class SoporteOperacionView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN   # agregue ROLES_DIGITADOR si ellos también deben verlo

    def get(self, request, pk):
        op = get_object_or_404(Operacion, pk=pk)
        if not op.archivo_soporte:
            raise Http404("Esta operación no tiene soporte.")
        return FileResponse(
            op.archivo_soporte.open("rb"),
            filename=os.path.basename(op.archivo_soporte.name),
        )
        
class ErroresActualesView(QuerystringMixin, RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "operaciones/errores_actuales.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        vista = g.get("vista", "actuales")          # actuales | resueltos | falta_sap
        tipo, sev, q = g.get("tipo_error", ""), g.get("severidad", ""), g.get("q", "").strip()
        ctx.update(vista=vista, tipo_sel=tipo, sev_sel=sev, q=q)

        if vista == "falta_sap":
            qs = services_sap.instalados_sin_sap()
            if q:
                qs = qs.filter(Q(unidad_serializada__numero_serie__icontains=q)
                               | Q(operacion__numero_orden__icontains=q))
            ctx.update(page_obj=Paginator(qs, 50).get_page(g.get("page")),
                       limite=services_sap.limite_gracia(),
                       dias=services_sap.DIAS_GRACIA_SAP)
            return ctx

        base = (
            RegistroSAP.objects
            .select_related("carga", "tecnico", "producto", "resuelto_en")
            .filter(
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES
            )
        )
        if vista == "resueltos":
            qs = base.filter(resuelto=True).order_by("-resuelto_en__fecha", "-pk")
        else:
            qs = base.filter(estado=E.ERROR, vigente=True).order_by("-carga__fecha", "fila")

        resumen = [
            {**services_sap.meta(x["tipo_error"]), "codigo": x["tipo_error"], "n": x["n"]}
            for x in qs.values("tipo_error").annotate(n=Count("id"))
        ]
        resumen.sort(key=lambda r: (services_sap.ORDEN_SEV[r["severidad"]], -r["n"]))

        if tipo:
            qs = qs.filter(tipo_error=tipo)
        if sev in services_sap.ORDEN_SEV:
            qs = qs.filter(tipo_error__in=services_sap.tipos_por_severidad(sev))
        if q:
            qs = qs.filter(Q(numero_serie__icontains=q) | Q(numero_orden__icontains=q)
                           | Q(cuenta_contrato__icontains=q))

        ctx.update(
            resumen=resumen,
            n_alta=sum(r["n"] for r in resumen if r["severidad"] == "ALTA"),
            n_media=sum(r["n"] for r in resumen if r["severidad"] == "MEDIA"),
            n_baja=sum(r["n"] for r in resumen if r["severidad"] == "BAJA"),
            page_obj=Paginator(qs, 50).get_page(g.get("page")),
        )
        return ctx
    



class OperacionUpdateView(
    FormPageMixin,
    RolRequeridoMixin,
    UpdateView,
):
    roles_permitidos = (ADMINISTRADOR, COORDINADOR)

    model = Operacion
    form_class = OperacionEditarForm
    template_name = "almacen/asignacion_instalar.html"

    titulo = "Editar operación"
    boton = "Guardar cambios"
    


    def get_queryset(self):
        return (
            Operacion.objects
            .select_related(
                "tecnico",
                "anomalia",
            )
            .prefetch_related(
                "materiales__producto",
                "materiales__unidad_serializada",
                "materiales__tecnico",
            )
        )

    def form_valid(self, form):
        try:
            # ---- validar payload ----
            try:
                payload = json.loads(self.request.POST.get("payload", "[]"))
            except json.JSONDecodeError:
                raise ValidationError("Los materiales enviados no tienen un formato JSON válido.")
            if not isinstance(payload, list) or not all(isinstance(i, dict) for i in payload):
                raise ValidationError("El formato de materiales no es válido.")

            # Normaliza "producto"/"unidades" -> "producto_id"/"seriales"
            normalizado = []
            for item in payload:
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
            payload = normalizado

            
            with transaction.atomic():
                # Bloquear y obtener los datos anteriores
                antes = (
                    Operacion.objects
                    .select_for_update()
                    .filter(pk=self.get_object().pk)
                    .values(
                        "numero_orden",
                        "estado",
                        "numero_cuenta_contrato",
                        "tipo_operacion__nombre",
                    )
                    .first()
                )

                # Guardar los cambios
                self.object = form.save()

                tipo = self.object.tipo_operacion
                estado = self.object.estado
                instala = tipo.instala(estado)
                pide_ivt = tipo.pide_ivt(estado)

                if not instala:
                    payload = []

                if pide_ivt:
                    services_inventario.vincular_ivt_o_reportar(
                        numero=form.cleaned_data.get("numero_ivt"),
                        operacion=self.object,
                        tecnico=self.object.tecnico,
                        usuario=self.request.user,
                    )
                else:
                    services_inventario.liberar_ivt_operacion(
                        operacion=self.object,
                        usuario=self.request.user,
                        motivo="La orden no requiere IVT con este tipo/estado",
                    )

                services_inventario.sincronizar_materiales_operacion(
                    operacion=self.object,
                    payload=payload,
                    usuario=self.request.user,
                )

            # Fuera de transaction.atomic()
            registrar(
                self.request,
                RegistroActividad.Accion.ORDEN_EDITADA,
                self.object.numero_orden,
                detalle=f"Edición de orden {self.object.numero_orden}",
                tecnico=self.object.tecnico,
                datos={
                    "antes": {
                        "numero_orden": antes["numero_orden"],
                        "estado": antes["estado"],
                        "numero_cuenta_contrato": antes["numero_cuenta_contrato"],
                        "tipo": antes["tipo_operacion__nombre"],
                    },
                    "despues": {
                        "numero_orden": self.object.numero_orden,
                        "estado": self.object.estado,
                        "numero_cuenta_contrato": self.object.numero_cuenta_contrato,
                        "tipo": self.object.tipo_operacion.nombre,
                    },
                    "usuario": self.request.user.username,
                    "ivt": str(form.cleaned_data.get("numero_ivt") or ""),
                    "materiales": len(payload),
                },
            )
            services_sap.reconciliar_ordenes_seguro(antes["numero_orden"], self.object.numero_orden)

            messages.success(
                self.request,
                "La operación y sus materiales fueron actualizados correctamente.",
            )
            return HttpResponseRedirect(self.get_success_url())


        except (ValidationError, ValueError, TypeError,
                services_inventario.ErrorInventario) as exc:
            logging.getLogger(__name__).warning("Error validando operación: %s", exc)
            form.add_error(None, "; ".join(getattr(exc, "messages", [str(exc)])))
            return self.form_invalid(form)

        except Exception as exc:
            logging.getLogger(__name__).exception("Error actualizando operación y materiales.")
            form.add_error(
                None,
                f"No fue posible actualizar la operación ({type(exc).__name__}: {exc}). "
                "No se confirmaron los cambios de inventario.",
            )
            return self.form_invalid(form)

    # --------------------------------------------------------
    # MATERIALES PENDIENTES DEL TÉCNICO
    # --------------------------------------------------------

    def _datos_pendientes(self):

        tecnico = self.object.tecnico

        pendientes = (
            Asignacion.objects
            .filter(
                tecnico=tecnico,
                estado=Asignacion.Estado.ASIGNADA,
            )
            .select_related(
                "producto",
                "unidad_serializada",
                "operacion",
            )
            .order_by(
                "producto__nombre",
                "producto__medida",
                "id",
            )
        )

        cantidades = {}
        seriales = []

        for asignacion in pendientes:

            if asignacion.cantidad_pendiente <= 0:
                continue

            if asignacion.unidad_serializada_id:

                unidad = asignacion.unidad_serializada

                seriales.append({
                    "id": unidad.pk,
                    "serial": (
                        unidad.numero_serie
                        or unidad.codigo
                    ),
                    "codigo": unidad.codigo,
                    "producto": asignacion.producto_id,
                    "nombre": asignacion.producto.nombre_completo,
                })

            else:

                cantidades[asignacion.producto_id] = (
                    cantidades.get(
                        asignacion.producto_id,
                        0,
                    )
                    + asignacion.cantidad_pendiente
                )

        pend_cantidad = [
            {
                "id": producto.pk,
                "codigo": producto.codigo_producto or "",
                "nombre": producto.nombre_completo,
                "pendiente": cantidades.get(producto.pk, 0),
            }
            for producto in Producto.objects.filter(
                estado=True,
                tipo_inventario=Producto.TipoInventario.CANTIDAD,
            ).order_by(
                "nombre",
                "medida",
            )
        ]

        return pend_cantidad, seriales

    # --------------------------------------------------------
    # MATERIALES EXISTENTES
    # --------------------------------------------------------

    def _payload_existente(self):
        agrupados = {}

        def grupo(producto, serializado):
            return agrupados.setdefault(
                (producto.pk, serializado),
                {
                    "producto": producto.pk,
                    "nombre": producto.nombre_completo,
                    "serializado": serializado,
                    "cantidad": 0,
                    "unidades": [],
                },
            )

        # Lo que realmente quedó instalado en la orden
        instalados = (
            self.object.materiales
            .filter(estado=Asignacion.Estado.INSTALADA)
            .select_related("producto", "unidad_serializada")
            .order_by("producto__nombre", "pk")
        )
        for m in instalados:
            if m.unidad_serializada_id:
                u = m.unidad_serializada
                grupo(m.producto, True)["unidades"].append({
                    "id": u.pk,
                    "serial": u.numero_serie or u.codigo,
                })
            else:
                grupo(m.producto, False)["cantidad"] += m.cantidad

        # Lo que se reportó pero no se instaló (inconsistencias abiertas)
        reportadas = (
            Inconsistencia.objects
            .filter(
                operacion=self.object,
                estado=Inconsistencia.Estado.PENDIENTE,
                instalado=False,
                producto__isnull=False,
            )
            .select_related("producto", "unidad_serializada")
        )
        for i in reportadas:
            if i.unidad_serializada_id or i.serial_reportado:
                serial = i.serial_reportado or i.unidad_serializada.codigo
                grupo(i.producto, True)["unidades"].append({
                    "id": i.unidad_serializada_id,
                    "serial": serial,
                    "tipo": i.tipo,
                    "instala": False,
                    "aviso": i.detalle,
                })
            else:
                grupo(i.producto, False)["cantidad"] += i.cantidad

        return list(agrupados.values())

    # --------------------------------------------------------
    # CONTEXTO
    # --------------------------------------------------------

    def get_context_data(self, **kwargs):

        ctx = super().get_context_data(**kwargs)

        operacion = self.object

        pend_cantidad, pend_seriales = self._datos_pendientes()

        ctx.update({
            "operacion": operacion,
            "tecnico": operacion.tecnico,
            "payload_previo": self._payload_existente(),
            "pend_cantidad": pend_cantidad,
            "pend_seriales": pend_seriales,

            "productos_serializados": Producto.objects.filter(
                estado=True,
                tipo_inventario=Producto.TipoInventario.SERIALIZADO,
            ).order_by("nombre", "medida"),

            "estados_instalan": sorted(
                estado.value for estado in Operacion.ESTADOS_QUE_INSTALAN
            ),

            "tipos_inconsistencia": dict(
                Inconsistencia.Tipo.choices
            ),

            "instalaciones": operacion.materiales.select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            ),

            "cancel_url": reverse_lazy("operaciones:consulta_orden"),
            "modo_edicion": True,
        })

        ctx.update(contexto_tipos())

        return ctx

    def get_success_url(self):

        return reverse_lazy(
            "operaciones:consulta_orden"
        )

class OperacionReabrirView(RolRequeridoMixin, View):
    roles_permitidos = (ADMINISTRADOR, COORDINADOR)

    def post(self, request, pk):
        operacion = get_object_or_404(
            Operacion.objects.select_related("usuario", "tecnico", "tipo_operacion"), pk=pk)
        resumen = {"digitada_por": str(operacion.usuario), "origen": operacion.origen,
                   "estado": operacion.estado, "tipo": operacion.tipo_operacion.nombre,
                   "fecha_registro": operacion.fecha_creacion.strftime("%d/%m/%Y %H:%M")}
        tecnico = operacion.tecnico
        try:
            numero = services_inventario.reabrir_operacion(operacion=operacion, usuario=request.user)
            registrar(request, RegistroActividad.Accion.ORDEN_REACTIVADA, numero,
                      detalle=request.POST.get("motivo", "")[:300], tecnico=tecnico, datos=resumen)
            messages.success(request, f"Orden {numero} reabierta: ...")
            services_sap.reconciliar_ordenes_seguro(numero)
        except services_inventario.ErrorInventario as exc:
            messages.error(request, str(exc))
        return redirect("operaciones:consulta_orden")
    
import json
import os

from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_protect


@login_required
@require_POST
@csrf_protect
def validar_password_accion(request):

    datos = json.loads(request.body)

    password = datos.get("password", "")
    accion = datos.get("accion", "")

    if accion not in ["editar", "reactivar"]:
        return JsonResponse({
            "valido": False,
            "error": "Acción no permitida."
        }, status=400)

    password_correcta = settings.PASSWORD_ACCIONES

    if not password_correcta or password != password_correcta:

        registrar(
            request,
            RegistroActividad.Accion.PASSWORD_FALLIDA,
            detalle=f"Intento de «{accion}»"
        )

        return JsonResponse({
            "valido": False,
            "error": "Contraseña incorrecta."
        }, status=403)

    return JsonResponse({
        "valido": True
    })