from almacen.views.mixins import FormPageMixin
from django.db.models import Min
from django.db.models import Q
from django.db.models import Count
from django.http import HttpResponse
from .mixins import QuerystringMixin
from openpyxl import Workbook
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from operaciones.actividad import registrar
from ..models import RegistroActividad, RegistroSAP, Mb51
from django.contrib import messages
import logging
from django.urls import reverse, reverse_lazy
from django.views.generic import FormView, ListView, DetailView
from usuarios.roles import ROLES_ALMACEN
from usuarios.mixins import RolRequeridoMixin
from collections import defaultdict
from .. import services_sap

from ..forms import Mb51Form

E = RegistroSAP.Estado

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