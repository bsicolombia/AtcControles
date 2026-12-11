import json
from io import BytesIO
from types import SimpleNamespace

from django.contrib import messages
from django.db import transaction
from django.db.models import Min
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView, TemplateView
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from operaciones.actividad import registrar
from operaciones.models import RegistroActividad
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ROLES_ALMACEN

from .. import services
from ..forms import EntregaForm
from ..models import (
    EntregaItem, EntregaMaterial, IVT, Producto, UnidadSerializada,
)
from ..reportes.comunes import _cedula, _nombre
from ..reportes.planilla_entrega import construir_excel, construir_pdf
from ..selectors import COLUMNA_IVT, tecnicos_queryset
from ..selectors import _matriz_entregas as matriz_entregas


class _ItemsVacios:
    def all(self):
        return []


def entrega_o_formato(request, pk):
    """pk == 0 devuelve una planilla en blanco (sin guardar nada)."""
    if pk == 0:
        devolucion = request.GET.get("tipo") == "devolucion"
        return SimpleNamespace(
            codigo="",
            tipo=(EntregaMaterial.Tipo.DEVOLUCION if devolucion
                  else EntregaMaterial.Tipo.ENTREGA),
            tecnico=None,
            entregado_por=None,
            fecha=SimpleNamespace(strftime=lambda formato: ""),
            items=_ItemsVacios(),
        )
    return get_object_or_404(
        EntregaMaterial.objects
        .select_related("tecnico", "entregado_por")
        .prefetch_related("items__producto", "items__unidad"),
        pk=pk,
    )


def _totales_por_columna(filas, cols):
    """Suma por columna de material (el IVT usa la clave "IVT")."""
    return [
        sum(
            fila["cants"].get("IVT" if c is COLUMNA_IVT else c.pk, 0)
            for fila in filas
        )
        for c in cols
    ]


# ---------- crear entrega ----------
@method_decorator(never_cache, name="dispatch")
class EntregaCreateView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "almacen/entrega_form.html"

    def get_context_data(self, **kwargs):
        super_ctx = super().get_context_data(**kwargs)

        super_ctx["form"] = kwargs.get("form") or EntregaForm()
        super_ctx["productos"] = Producto.objects.filter(
            estado=True
        ).order_by("nombre", "medida")

        super_ctx["payload_previo"] = kwargs.get("payload", [])
        super_ctx["payload_ivt_previo"] = kwargs.get("payload_ivt", [])

        disp = IVT.objects.filter(estado=IVT.Estado.DISPONIBLE)

        super_ctx["ivt_disponibles"] = disp.count()
        super_ctx["ivt_primero"] = disp.aggregate(m=Min("numero"))["m"] or ""
        super_ctx["ivt_rangos_disp"] = services.rangos_ivt_disponibles()

        super_ctx["seleccionar_ivt"] = (
            self.request.GET.get("tipo") == "ivt"
        )

        return super_ctx

    def _resolver_ivt(self, rangos):
        resueltos, errores = [], []
        for r in rangos:
            try:
                ini, fin = int(r["inicial"]), int(r["final"])
            except (KeyError, ValueError, TypeError):
                errores.append("Hay un rango de IVT inválido en la lista.")
                continue
            if ini < 1 or fin < ini:
                errores.append(f"IVT {ini}-{fin}: el final debe ser mayor o igual al inicial.")
                continue
            resueltos.append((ini, fin))

        ordenados = sorted(resueltos)
        for (_, f1), (i2, _) in zip(ordenados, ordenados[1:]):
            if i2 <= f1:
                errores.append("Hay rangos de IVT que se cruzan entre sí.")
                break
        return resueltos, errores

    def _es_material_por_cantidad(self, producto):
        nombre = (producto.nombre_completo or "").strip().upper()

        return (
            nombre.startswith("REG ")
            or nombre.startswith("REGULADOR")
            or nombre.startswith("VALV")
            or nombre.startswith("VÁLV")
        )

    def _resolver(self, items):
        """Valida el JSON del navegador contra la BD."""

        resueltos, errores = [], []

        for it in items:
            try:
                p = Producto.objects.get(
                    pk=int(it["producto"]),
                    estado=True
                )
            except (Producto.DoesNotExist, KeyError, ValueError, TypeError):
                errores.append("Hay un material inválido en la lista.")
                continue

            # REG y VAL se manejan por cantidad, aunque estén
            # clasificados como serializados en la base de datos.
            por_cantidad = self._es_material_por_cantidad(p)

            if p.es_serializado and not por_cantidad:

                ids = []

                try:
                    ids = [int(u["id"]) for u in it.get("unidades", [])]
                except (ValueError, TypeError, KeyError):
                    errores.append(f"{p.nombre_completo}: seriales inválidos.")
                    continue

                unidades = list(
                    UnidadSerializada.objects.filter(
                        pk__in=ids,
                        producto=p
                    )
                )

                if not ids or len(unidades) != len(set(ids)):
                    errores.append(f"{p.nombre_completo}: seriales inválidos.")
                    continue

                resueltos.append((p, len(unidades), unidades))

            else:
                try:
                    cant = int(it.get("cantidad", 0))
                except (ValueError, TypeError):
                    cant = 0

                if cant <= 0:
                    errores.append(f"{p.nombre_completo}: cantidad inválida.")
                    continue

                resueltos.append((p, cant, []))

        return resueltos, errores

    def post(self, request, *args, **kwargs):
        form = EntregaForm(request.POST)
        try:
            items = json.loads(request.POST.get("payload", "[]"))
        except ValueError:
            items = []
        try:
            ivt_items = json.loads(request.POST.get("payload_ivt", "[]"))
            if not isinstance(ivt_items, list):
                ivt_items = []
        except ValueError:
            ivt_items = []

        def volver():
            return self.render_to_response(
                self.get_context_data(form=form, payload=items, payload_ivt=ivt_items)
            )

        if not form.is_valid():
            return volver()
        if not items and not ivt_items:
            messages.error(request, "Agregue al menos un material o un rango de IVT.")
            return volver()

        resueltos, errores = self._resolver(items)
        ivt_resueltos, errores_ivt = self._resolver_ivt(ivt_items)
        errores += errores_ivt
        if errores:
            for e in errores:
                messages.error(request, e)
            return volver()

        d = form.cleaned_data
        try:
            with transaction.atomic():
                entrega = EntregaMaterial.objects.create(
                    tipo=EntregaMaterial.Tipo.ENTREGA,
                    tecnico=d["tecnico"],
                    entregado_por=request.user,
                    fecha=d["fecha"],
                    observaciones=d["observaciones"],
                )
                for producto, cantidad, unidades in resueltos:

                    por_cantidad = self._es_material_por_cantidad(producto)

                    # MEDIDORES y demás serializados: conservar validación individual.
                    if producto.es_serializado and not por_cantidad:

                        for u in unidades:
                            services.asignar(
                                producto=producto,
                                tecnico=d["tecnico"],
                                usuario=request.user,
                                cantidad=1,
                                unidad=u,
                                fecha=d["fecha"],
                                observaciones=d["observaciones"],
                            )

                            EntregaItem.objects.create(
                                entrega=entrega,
                                producto=producto,
                                unidad=u,
                                serial=u.numero_serie or u.codigo,
                                cantidad=1,
                            )

                    # REG, VAL y materiales por cantidad.
                    else:

                        services.asignar(
                            producto=producto,
                            tecnico=d["tecnico"],
                            usuario=request.user,
                            cantidad=cantidad,
                            unidad=None,
                            fecha=d["fecha"],
                            observaciones=d["observaciones"],
                        )

                        EntregaItem.objects.create(
                            entrega=entrega,
                            producto=producto,
                            cantidad=cantidad,
                        )

                # ---- IVT: cada rango es una línea más del documento ----
                for ini, fin in ivt_resueltos:
                    total = services.asignar_ivt_rango(
                        tecnico=d["tecnico"], inicial=ini, final=fin,
                        usuario=request.user, fecha=d["fecha"],
                        observacion=d["observaciones"],
                    )
                    EntregaItem.objects.create(
                        entrega=entrega, producto=None,
                        ivt_inicial=ini, ivt_final=fin,
                        serial=f"{ini:05d}-{fin:05d}", cantidad=total,
                    )
        except services.ErrorInventario as e:
            messages.error(request, str(e))
            return volver()

        rangos_txt = ", ".join(f"{i:05d}-{f:05d}" for i, f in ivt_resueltos)

        registrar(
            request,
            RegistroActividad.Accion.ENTREGA,
            entrega.codigo,
            tecnico=d["tecnico"],
            detalle=d["observaciones"][:300],
            datos={
                "piezas": entrega.total_cantidad,
                "ivt": rangos_txt,
            },
        )

        messages.success(
            request,
            f"Entrega {entrega.codigo} registrada."
            + (f" IVT asignados: {rangos_txt}." if rangos_txt else ""),
        )

        return redirect("almacen:entrega_detalle", pk=entrega.pk)


# ---------- detalle ----------
class EntregaDetailView(RolRequeridoMixin, DetailView):
    roles_permitidos = ROLES_ALMACEN
    model = EntregaMaterial
    template_name = "almacen/entrega_detail.html"

    def get_queryset(self):
        return (
            super().get_queryset()
            .select_related("tecnico", "entregado_por")
            .prefetch_related(
                "items__producto",
                "items__unidad",
                "items__asignacion",
            )
        )


# ---------- planilla en PDF / Excel ----------
class EntregaPdfView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN

    def get(self, request, pk):
        e = entrega_o_formato(request, pk)
        response = HttpResponse(construir_pdf(e), content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="{e.codigo or "formato_asignacion"}.pdf"'
        )
        return response


class EntregaExcelView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN

    def get(self, request, pk):
        e = entrega_o_formato(request, pk)
        response = HttpResponse(
            construir_excel(e),
            content_type=("application/vnd.openxmlformats-officedocument."
                          "spreadsheetml.sheet"),
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{e.codigo or "formato_asignacion"}.xlsx"'
        )
        return response


# ---------- listado (matriz de entregas y devoluciones) ----------
class EntregaListView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "almacen/entrega_list.html"

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return self._excel(request)

        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        matriz = matriz_entregas(self.request)
        cols = matriz["cols"]

        filas_entregas = [
            f for f in matriz["filas"]
            if f["entrega"].tipo == EntregaMaterial.Tipo.ENTREGA
        ]
        filas_devoluciones = [
            f for f in matriz["filas"]
            if f["entrega"].tipo == EntregaMaterial.Tipo.DEVOLUCION
        ]

        totales_entregas = _totales_por_columna(filas_entregas, cols)
        totales_devoluciones = _totales_por_columna(filas_devoluciones, cols)

        ctx.update(matriz)
        ctx.update({
            "filas_entregas": filas_entregas,
            "filas_devoluciones": filas_devoluciones,
            "totales_entregas": totales_entregas,
            "total_general_entregas": sum(totales_entregas),
            "totales_devoluciones": totales_devoluciones,
            "total_general_devoluciones": sum(totales_devoluciones),
            "tecnicos_lista": tecnicos_queryset(),
        })

        return ctx

    def _excel(self, request):
        m = matriz_entregas(request)

        wb = Workbook()
        negrita = Font(bold=True)

        columnas = (
            ["Código", "Fecha", "Técnico", "C.C.", "Responsable almacén"]
            + [p.nombre_completo for p in m["cols"]]
            + ["Total"]
        )

        def crear_hoja(nombre, filas, color):
            ws = wb.create_sheet(nombre)

            encabezado_local = PatternFill("solid", fgColor=color)

            for c, texto in enumerate(columnas, 1):
                celda = ws.cell(1, c, texto)
                celda.font = Font(bold=True, color="FFFFFF")
                celda.fill = encabezado_local
                celda.alignment = Alignment(
                    horizontal="center",
                    vertical="center",
                    wrap_text=True,
                )

            for r, fila in enumerate(filas, 2):
                e = fila["entrega"]

                valores = [
                    e.codigo,
                    e.fecha.strftime("%d/%m/%Y"),
                    _nombre(e.tecnico),
                    _cedula(e.tecnico),
                    _nombre(e.entregado_por),
                ]

                valores += [v or None for v in fila["celdas"]]
                valores.append(fila["total"])

                for c, valor in enumerate(valores, 1):
                    ws.cell(r, c, valor)

            fila_total = len(filas) + 2

            ws.cell(fila_total, 5, "TOTALES").font = negrita

            totales = _totales_por_columna(filas, m["cols"])

            for c, valor in enumerate(totales + [sum(totales)], 6):
                celda = ws.cell(fila_total, c, valor)
                celda.font = negrita

            ws.freeze_panes = "F2"
            ws.sheet_view.showGridLines = False

            for c in range(1, len(columnas) + 1):
                ws.column_dimensions[
                    get_column_letter(c)
                ].width = 14 if c > 5 else 22

            ws.auto_filter.ref = (
                f"A1:{get_column_letter(len(columnas))}{max(1, len(filas) + 1)}"
            )

            return ws

        # Eliminar hoja inicial vacía
        wb.remove(wb.active)

        filas_entregas = [
            f for f in m["filas"]
            if f["entrega"].tipo == EntregaMaterial.Tipo.ENTREGA
        ]
        filas_devoluciones = [
            f for f in m["filas"]
            if f["entrega"].tipo == EntregaMaterial.Tipo.DEVOLUCION
        ]

        crear_hoja("Entregas", filas_entregas, "1F3A5F")
        crear_hoja("Devoluciones", filas_devoluciones, "8B4513")

        buf = BytesIO()
        wb.save(buf)

        response = HttpResponse(
            buf.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            'attachment; filename="informe_entregas_devoluciones.xlsx"'
        )

        return response