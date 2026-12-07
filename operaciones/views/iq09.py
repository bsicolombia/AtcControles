from almacen import conciliacion_iq09
from ..actividad import registrar
from django.db.models import Q
from urllib.parse import urlencode
from openpyxl.styles import Font, PatternFill
from django.shortcuts import  redirect
from django.db.models import Count
from ..models import Iq09, RegistroInventario
from django.http import HttpResponse
from openpyxl import Workbook
from django.contrib.auth.decorators import login_required
from django.contrib import messages
import logging
from almacen.views.mixins import FormPageMixin
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import  FormView, ListView, DetailView
from usuarios.roles import ROLES_ALMACEN
from django.urls import reverse_lazy
from almacen.context_processors import invalidar_burbujas_conciliacion
from almacen.models import Categoria, UnidadSerializada
from ..models import RegistroActividad
from ..forms import Iq09Form

class Iq09View(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = Iq09Form
    template_name = "almacen/iq09_form.html"
    titulo = "Carga IQ09 · medidores"
    subtitulo = "Compara el IQ09 (todos los medidores, en cualquier estado) contra el sistema."
    boton = "Cargar y comparar"
    cancel_url = reverse_lazy("almacen:inventario")

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            carga = conciliacion_iq09.procesar_carga(
                archivo=d["archivo"], categoria=d["categoria"],
                usuario=self.request.user, observaciones=d["observaciones"],
            )
        except conciliacion_iq09.ErrorArchivo as exc:
            form.add_error("archivo", str(exc))
            return self.form_invalid(form)
        except Exception:
            logging.getLogger(__name__).exception("Error procesando carga de inventario")
            form.add_error("archivo", "No fue posible procesar el archivo. "
                                      "Verifique su contenido e inténtelo nuevamente.")
            return self.form_invalid(form)

        if carga.archivo_repetido:
            messages.warning(self.request, "Este mismo archivo ya se había cargado antes.")

        resumen = (f"Carga #{carga.pk}: {carga.filas_ok} coinciden, {carga.filas_error} con error "
                   f"y {carga.faltantes_archivo} disponibles en sistema que no vinieron en el archivo.")
        (messages.success if carga.coincide_todo else messages.warning)(self.request, resumen)

        registrar(self.request, RegistroActividad.Accion.CARGA_INVENTARIO, f"Carga inv. #{carga.pk}",
                  detalle=resumen,
                  datos={"categoria": str(carga.categoria), "archivo": carga.nombre_original,
                         "ok": carga.filas_ok, "error": carga.filas_error,
                         "faltantes": carga.faltantes_archivo})
        
        invalidar_burbujas_conciliacion()
        return redirect("almacen:iq09_detalle", pk=carga.pk)

@login_required
def descargar_plantilla_iq09(request):
    wb = Workbook()
    ws = wb.active
    ws.title = "Inventario"
    ws.append(["numero_serie", "codigo_producto", "codigo_unidad"])
    ws.append(["A1234567", "MEDf-G4", ""])
    ws.append(["A1234568", "MED-G4", "DET-00012"])
    resp = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="plantilla_iq09.xlsx"'
    wb.save(resp)
    return resp


class HistorialIq09View(RolRequeridoMixin, ListView):
    roles_permitidos = ROLES_ALMACEN
    model = Iq09
    template_name = "almacen/iq09_historial.html"
    context_object_name = "cargas"
    paginate_by = 25

    def get_queryset(self):
        qs = Iq09.objects.select_related("usuario", "categoria")
        g = self.request.GET
        if g.get("categoria", "").isdigit():
            qs = qs.filter(categoria_id=int(g["categoria"]))
        if g.get("desde"):
            qs = qs.filter(fecha__date__gte=g["desde"])
        if g.get("hasta"):
            qs = qs.filter(fecha__date__lte=g["hasta"])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        p = g.copy(); p.pop("page", None)
        ctx.update(querystring=p.urlencode(), categorias=Categoria.objects.exclude(prefijo=""),
                   categoria_sel=g.get("categoria", ""), desde=g.get("desde", ""), hasta=g.get("hasta", ""))
        return ctx


class Iq09DetalleView(RolRequeridoMixin, DetailView):
    roles_permitidos = ROLES_ALMACEN
    model = Iq09
    template_name = "almacen/iq09_detalle.html"
    context_object_name = "carga"

    MAPA_VER = {
        "ok": RegistroInventario.Resultado.OK,
        "errores": RegistroInventario.Resultado.ERROR,
        "faltantes": RegistroInventario.Resultado.FALTANTE,
    }

    def _ver(self):
        ver = self.request.GET.get("ver", "")
        if ver in self.MAPA_VER:
            return ver
        c = self.object
        if c.filas_error:
            return "errores"
        if c.faltantes_archivo:
            return "faltantes"
        return "ok"

    def _registros(self, ver=None):
        g = self.request.GET
        qs = self.object.registros.select_related("producto", "unidad__producto")
        if ver in self.MAPA_VER:
            qs = qs.filter(resultado=self.MAPA_VER[ver])
        tipo = g.get("tipo_error", "").strip()
        if tipo:
            qs = qs.filter(tipo_error=tipo)
        q = g.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(numero_serie__icontains=q) | Q(codigo_producto__icontains=q)
                | Q(descripcion__icontains=q) | Q(detalle__icontains=q)
                | Q(orden_sap__icontains=q)
            )
        return qs

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if request.GET.get("export") == "xlsx":
            return self._excel()
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        ver = self._ver()

        # Obtener TODOS los registros, sin paginación
        filas = list(self._registros(ver))

        for r in filas:
            r.accion = conciliacion_iq09.ACCIONES.get(
                r.tipo_error, ""
            )

        etiquetas = dict(RegistroInventario.TipoError.choices)

        resumen_errores = [
            {
                "codigo": x["tipo_error"],
                "label": etiquetas.get(
                    x["tipo_error"],
                    x["tipo_error"]
                ),
                "n": x["n"],
            }
            for x in (
                self.object.registros
                .filter(resultado=RegistroInventario.Resultado.ERROR)
                .values("tipo_error")
                .annotate(n=Count("id"))
                .order_by("-n")
            )
        ]

        tipo_error = g.get("tipo_error", "").strip()
        q = g.get("q", "").strip()

        qs_base = urlencode({
            k: v
            for k, v in (
                ("ver", ver),
                ("tipo_error", tipo_error),
                ("q", q),
            )
            if v
        })

        en_archivo = self.object.registros.exclude(resultado=RegistroInventario.Resultado.FALTANTE)
        nombres_estado = dict(UnidadSerializada.Estado.choices)

        resumen_estados = [
            {"label": nombres_estado.get(x["estado_sistema"], x["estado_sistema"] or "No existe en CICB"),
             "n": x["n"]}
            for x in en_archivo.values("estado_sistema").annotate(n=Count("id")).order_by("-n")
        ]
        resumen_status = [
            {"status": x["status_sap"] or "(vacío)", "n": x["n"]}
            for x in en_archivo.values("status_sap").annotate(n=Count("id")).order_by("-n")
        ]

        ctx.update(
            ver=ver,
            filas=filas,
            total_filtrado=len(filas),
            resumen_errores=resumen_errores,
            tipo_error_sel=tipo_error,
            q=q,
            qs_base=qs_base,
        )

        return ctx

    def _excel(self):
        c = self.object
        ver = self.request.GET.get("ver", "")
        wb = Workbook()
        ws = wb.active
        ws.title = "Comparación"
        ws.append(["Fila", "Resultado", "Problema", "Serie", "Material", "Descripción",
                   "Status SAP", "Orden SAP", "Estado en sistema", "Detalle", "Qué hacer"])
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A5F")
        for r in self._registros(ver):
            ws.append([
                r.fila, r.get_resultado_display(),
                r.get_tipo_error_display() if r.tipo_error else "",
                r.numero_serie, r.codigo_producto, r.descripcion, r.status_sap, r.orden_sap,
                r.unidad.get_estado_display() if r.unidad else "",
                r.detalle, conciliacion_iq09.ACCIONES.get(r.tipo_error, ""),
            ])
        ws.freeze_panes = "A2"
        for col, ancho in zip("ABCDEFGHIJK", (7, 14, 34, 16, 12, 34, 11, 14, 18, 50, 50)):
            ws.column_dimensions[col].width = ancho
        resp = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="comparacion_inventario_{c.pk}.xlsx"'
        wb.save(resp)
        return resp