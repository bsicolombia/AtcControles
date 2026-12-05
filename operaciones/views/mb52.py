from urllib.parse import urlencode
from openpyxl import Workbook
from django.http import HttpResponse
from openpyxl.styles import Font, PatternFill
from django.db.models.functions import Trim,Abs
from django.db.models.functions import Upper
from django.db.models import Q
from django.db.models import Count
from django.shortcuts import  redirect
from almacen.context_processors import invalidar_burbujas_conciliacion
from ..models import RegistroActividad, MB52, RegistroStock
from ..actividad import registrar
import logging
from django.contrib import messages
from almacen.views.mixins import FormPageMixin
from usuarios.mixins import RolRequeridoMixin
from ..forms import MB52Form
from usuarios.roles import ROLES_ALMACEN
from django.views.generic import  FormView, DetailView, ListView
from django.urls import reverse_lazy
from almacen import conciliacion_mb52
from almacen.config_sap import CODIGOS_EXCLUIDOS_VANTI

class MB52View(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = MB52Form
    template_name = "almacen/mb52_form.html"
    titulo = "Carga MB52 · stock por material"
    subtitulo = "Compara el stock que SAP tiene en el almacén contra lo que CICB espera tener."
    boton = "Cargar y comparar"
    cancel_url = reverse_lazy("almacen:inventario")

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            carga = conciliacion_mb52.procesar_stock(
                archivo=d["archivo"], usuario=self.request.user,
                observaciones=d["observaciones"],
            )
        except conciliacion_mb52.ErrorArchivo as exc:
            form.add_error("archivo", str(exc))
            return self.form_invalid(form)
        except Exception:
            logging.getLogger(__name__).exception("Error procesando MB52")
            form.add_error("archivo", "No fue posible procesar el archivo. "
                                      "Verifique su contenido e inténtelo nuevamente.")
            return self.form_invalid(form)

        if carga.archivo_repetido:
            messages.warning(self.request, "Este mismo archivo ya se había cargado antes.")

        resumen = (f"MB52 #{carga.pk}: {carga.coinciden} materiales coinciden y "
                   f"{carga.con_diferencia} con diferencia.")
        (messages.success if carga.coincide_todo else messages.warning)(self.request, resumen)

        registrar(self.request, RegistroActividad.Accion.CARGA_INVENTARIO, f"MB52 #{carga.pk}",
                  detalle=resumen,
                  datos={"archivo": carga.nombre_original, "ok": carga.coinciden,
                         "diferencias": carga.con_diferencia})
        invalidar_burbujas_conciliacion()
        return redirect("almacen:mb52_detalle", pk=carga.pk)
_REGEX_EXCLUIDOS = r"^\s*(" + "|".join(sorted(CODIGOS_EXCLUIDOS_VANTI)) + r")\s*$"

class HistorialMB52View(RolRequeridoMixin, ListView):
    roles_permitidos = ROLES_ALMACEN
    model = MB52
    template_name = "almacen/mb52_historial.html"
    context_object_name = "cargas"
    paginate_by = 25

    def get_queryset(self):
        R = RegistroStock
        # Mismos criterios que MB52DetalleView._base()
        vanti = ~Q(_cod__in=CODIGOS_EXCLUIDOS_VANTI)

        return (
            MB52.objects
            .select_related("usuario")
            .annotate(
                total_vanti=Count(
                    "registros",
                    filter=~Q(registros__codigo_producto__iregex=r"^\s*(" + "|".join(sorted(CODIGOS_EXCLUIDOS_VANTI)) + r")\s*$"),
                ),
                ok_vanti=Count(
                    "registros",
                    filter=Q(registros__resultado=R.Resultado.OK)
                    & ~Q(registros__codigo_producto__iregex=r"^\s*(" + "|".join(sorted(CODIGOS_EXCLUIDOS_VANTI)) + r")\s*$"),
                ),
                dif_vanti=Count(
                    "registros",
                    filter=Q(registros__resultado=R.Resultado.ERROR)
                    & ~Q(registros__tipo_error=R.TipoError.NO_EN_MB52)
                    & ~Q(registros__codigo_producto__iregex=_REGEX_EXCLUIDOS),
                ),
                faltan_vanti=Count(
                    "registros",
                    filter=Q(registros__tipo_error=R.TipoError.NO_EN_MB52)
                    & ~Q(registros__codigo_producto__iregex=_REGEX_EXCLUIDOS),
                ),
            )
            .order_by("-fecha", "-pk")
        )
class MB52DetalleView(RolRequeridoMixin, DetailView):
    roles_permitidos = ROLES_ALMACEN
    model = MB52
    template_name = "almacen/mb52_detalle.html"
    context_object_name = "carga"

    FALTANTE = RegistroStock.TipoError.NO_EN_MB52

    def _base(self):
        """Registros de la carga SIN los códigos excluidos (solo se compara VANTI)."""
        return (
            self.object.registros
            .annotate(_cod=Upper(Trim("codigo_producto")))
            .exclude(_cod__in=CODIGOS_EXCLUIDOS_VANTI)
        )

    def _ver(self):
        ver = self.request.GET.get("ver", "")
        if ver in ("ok", "errores", "faltantes", "todos"):
            return ver
        regs = self._base()
        if (regs.filter(resultado=RegistroStock.Resultado.ERROR)
                .exclude(tipo_error=self.FALTANTE).exists()):
            return "errores"
        if regs.filter(tipo_error=self.FALTANTE).exists():
            return "faltantes"
        return "ok"

    def _registros(self, ver):
        g = self.request.GET
        qs = self._base().select_related("producto")
        if ver == "ok":
            qs = qs.filter(resultado=RegistroStock.Resultado.OK)
        elif ver == "errores":
            qs = (qs.filter(resultado=RegistroStock.Resultado.ERROR)
                    .exclude(tipo_error=self.FALTANTE))
        elif ver == "faltantes":
            qs = qs.filter(tipo_error=self.FALTANTE)
        if g.get("tipo_error", "").strip():
            qs = qs.filter(tipo_error=g["tipo_error"].strip())
        q = g.get("q", "").strip()
        if q:
            qs = qs.filter(Q(codigo_producto__icontains=q) | Q(descripcion__icontains=q))
        return qs.annotate(_abs=Abs("diferencia")).order_by("-_abs", "codigo_producto")

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if request.GET.get("export") == "xlsx":
            return self._excel()
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        ver = self._ver()

        filas = list(self._registros(ver))
        for r in filas:
            r.accion = conciliacion_mb52.ACCIONES.get(r.tipo_error, "")

        base = self._base()
        etiquetas = dict(RegistroStock.TipoError.choices)
        resumen_errores = [
            {"codigo": x["tipo_error"],
             "label": etiquetas.get(x["tipo_error"], x["tipo_error"]),
             "n": x["n"]}
            for x in (base
                      .filter(resultado=RegistroStock.Resultado.ERROR)
                      .exclude(tipo_error=self.FALTANTE)
                      .values("tipo_error").annotate(n=Count("id")).order_by("-n"))
        ]

        # Contadores recalculados SOLO con materiales VANTI
        n_ok = base.filter(resultado=RegistroStock.Resultado.OK).count()
        n_faltantes = base.filter(tipo_error=self.FALTANTE).count()
        n_errores = (base.filter(resultado=RegistroStock.Resultado.ERROR)
                         .exclude(tipo_error=self.FALTANTE).count())
        n_total = base.count()

        tipo_error, q = g.get("tipo_error", "").strip(), g.get("q", "").strip()

        ctx.update(
            ver=ver, filas=filas, total_filtrado=len(filas),
            resumen_errores=resumen_errores, tipo_error_sel=tipo_error, q=q,
            n_ok=n_ok, n_errores=n_errores, n_faltantes=n_faltantes,
            n_total=n_total,
            todo_coincide=(n_errores == 0 and n_faltantes == 0),
            qs_base=urlencode({k: v for k, v in (
                ("ver", ver), ("tipo_error", tipo_error), ("q", q)) if v}),
        )
        return ctx


    def _excel(self):
        c = self.object
        ver = self._ver()                      # respeta la pestaña activa
        wb = Workbook()
        ws = wb.active
        ws.title = "MB52 vs CICB"
        ws.append(["Material", "Descripción", "SAP libre", "CICB disponible", "CICB asignado",
                   "CICB instalado sin ODS", "CICB total", "Diferencia (SAP - CICB)",
                   "SAP calidad", "SAP bloqueado", "SAP tránsito", "Problema", "Qué hacer"])
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A5F")
        for r in self._registros(ver):
            ws.append([
                r.codigo_producto, r.descripcion, r.sap_libre, r.five_disponible, r.five_asignado,
                r.five_sin_ods, r.five_total, r.diferencia, r.sap_calidad, r.sap_bloqueado,
                r.sap_transito,
                r.get_tipo_error_display() if r.tipo_error else "Coincide",
                conciliacion_mb52.ACCIONES.get(r.tipo_error, ""),
            ])
        ws.freeze_panes = "A2"
        for col, ancho in zip("ABCDEFGHIJKLM", (14, 40, 11, 14, 13, 18, 11, 18, 11, 12, 12, 38, 60)):
            ws.column_dimensions[col].width = ancho
        resp = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="mb52_vs_cicb_{c.pk}_{ver}.xlsx"'
        wb.save(resp)
        return resp