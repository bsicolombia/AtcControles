from io import BytesIO
from django.http import HttpResponse
from django.utils import timezone
from django.db.models import Prefetch
from django.shortcuts import redirect
from operaciones.actividad import registrar
from django.contrib import messages
from operaciones.models import RegistroSAP
from ..selectors import _asignacion_relevante, _unidades_con_sap, tecnicos_queryset
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy, reverse
from django.http import JsonResponse
from django.db.models import Q
from ..models import Inventario, Producto, UnidadSerializada
from usuarios.mixins import RolRequeridoMixin
from almacen.views.mixins import BuscarMixin, FormPageMixin
from django.views.generic import ListView, View, UpdateView, FormView, DetailView
from usuarios.roles import ROLES_ALMACEN
from ..models import Asignacion, Categoria
from .. import services
from almacen.services import (
    asignar,
    devolver,
    usa_codigos_por_cantidad,
)
from operaciones.models import RegistroActividad
from ..forms import CambioEstadoForm, UnidadForm

class UnidadListView(RolRequeridoMixin, BuscarMixin, ListView):
    roles_permitidos = ROLES_ALMACEN
    model = UnidadSerializada
    template_name = "almacen/unidad_list.html"
   
    campos_busqueda = (
        # Unidad serializada
        "codigo",
        "numero_serie",
        "marca",
        "referencia",
        "medida",
        "estado",

        # Producto: usar campos reales del modelo
        "producto__codigo_producto",
        "producto__nombre",
        "producto__marca",
        "producto__referencia",
        "producto__medida",
        "producto__color",
        "producto__presentacion",
        "producto__categoria__nombre",

        # Remisión
        "remision__numero_remision",

        # Técnico
        "asignaciones__tecnico__first_name",
        "asignaciones__tecnico__last_name",
        "asignaciones__tecnico__username",
        "asignaciones__tecnico__cedula",

        # Operación asociada a la asignación
        "asignaciones__operacion__numero_orden",
        "asignaciones__operacion__numero_cuenta_contrato",
    )
    
    
    def aplicar_busqueda_general(self, qs):
        termino = self.request.GET.get("q", "").strip()

        if not termino:
            return qs

        filtros = Q()

        for campo in self.campos_busqueda:
            filtros |= Q(**{f"{campo}__icontains": termino})

        return qs.filter(filtros).distinct()
    
    def get_queryset(self):
        tecnico_id = self.request.GET.get("tecnico", "").strip()
        estado = self.request.GET.get("estado", "").strip()
        producto = self.request.GET.get("producto", "").strip()
        comparacion = self.request.GET.get("comparacion", "").strip()
        categoria = self.request.GET.get("categoria", "").strip()

        asignaciones_qs = (
            Asignacion.objects
            .select_related("tecnico", "operacion", "producto")
            .order_by("-fecha_modificacion", "-id")
        )

        qs = (
            super().get_queryset()
            .select_related("producto", "remision")
        )

        if tecnico_id.isdigit():
            tecnico_pk = int(tecnico_id)

            qs = qs.filter(
                (
                    Q(
                        estado=UnidadSerializada.Estado.ASIGNADO,
                        asignaciones__tecnico_id=tecnico_pk,
                        asignaciones__estado=Asignacion.Estado.ASIGNADA,
                    )
                    | Q(
                        estado=UnidadSerializada.Estado.INSTALADO,
                        asignaciones__tecnico_id=tecnico_pk,
                        asignaciones__estado=Asignacion.Estado.INSTALADA,
                    )
                )
            ).distinct()

            asignaciones_qs = asignaciones_qs.filter(
                tecnico_id=tecnico_pk
            )

        if estado:
            qs = qs.filter(estado=estado)

        if producto.isdigit():
            qs = qs.filter(producto_id=int(producto))

        # FILTRO POR CATEGORÍA
        if categoria.isdigit():
            qs = qs.filter(producto__categoria_id=int(categoria))

        qs = qs.prefetch_related(
            Prefetch(
                "asignaciones",
                queryset=asignaciones_qs,
                to_attr="asignaciones_lista",
            )
        )

        if comparacion in ("coinciden", "diferentes", "pendientes"):
            sap_ok = _unidades_con_sap(qs)
            ids_validos = []

            for u in qs:
                five = 1 if u.estado == UnidadSerializada.Estado.INSTALADO else 0
                sap = 1 if u.pk in sap_ok else 0

                if five and sap:
                    resultado = "coinciden"
                elif five and not sap:
                    resultado = "pendientes"
                else:
                    resultado = "diferentes"

                if resultado == comparacion:
                    ids_validos.append(u.pk)

            qs = qs.filter(pk__in=ids_validos)

        return qs.distinct()


    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx["total_unidades_filtradas"] = self.object_list.count()

        ctx["estados"] = UnidadSerializada.Estado.choices
        ctx["estado_sel"] = self.request.GET.get("estado", "")
        ctx["producto_sel"] = self.request.GET.get("producto", "")
        ctx["tecnico_sel"] = self.request.GET.get("tecnico", "")

        ctx["tecnicos_lista"] = tecnicos_queryset()

        ctx["productos"] = (
            Producto.objects
            .filter(
                tipo_inventario=Producto.TipoInventario.SERIALIZADO,
                estado=True,
            )
            .order_by("codigo_producto", "nombre")
        )

        ctx["categorias"] = (
            Categoria.objects
            .filter(
                productos__tipo_inventario=Producto.TipoInventario.SERIALIZADO,
                productos__estado=True,
            )
            .distinct()
            .order_by("nombre")
        )
        ctx["categoria_sel"] = self.request.GET.get("categoria", "").strip()

        ctx["estados_editables"] = list(services.TRANSICIONES)

        ctx["hay_instaladas"] = self.object_list.filter(
            estado=UnidadSerializada.Estado.INSTALADO
        ).exists()

        unidades = list(ctx["object_list"])

        for unidad in unidades:
            unidad.asignacion_relevante = _asignacion_relevante(unidad)

        sap_ok = _unidades_con_sap(unidades)

        for unidad in unidades:
            unidad.five = 1 if unidad.estado == UnidadSerializada.Estado.INSTALADO else 0
            unidad.sap = 1 if unidad.pk in sap_ok else 0

            if unidad.five and unidad.sap:
                unidad.estado_sap = "ok"
            elif unidad.five or unidad.sap:
                unidad.estado_sap = "error"
            else:
                unidad.estado_sap = "neutro"

        ctx["object_list"] = unidades

        return ctx



class UnidadDetailView(RolRequeridoMixin, DetailView):
    roles_permitidos = ROLES_ALMACEN
    model = UnidadSerializada
    template_name = "almacen/unidad_detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["asignaciones"] = self.object.asignaciones.select_related("tecnico", "operacion")
        ctx["movimientos"] = self.object.movimientos.select_related("usuario")
        ctx["registros_sap"] = (
            RegistroSAP.objects
            .filter(unidad_serializada=self.object)
            .select_related("carga")
            .order_by("-pk")
        )
        return ctx


class UnidadEstadoView(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = CambioEstadoForm
    cancel_url = reverse_lazy("almacen:unidades")
    success_url = reverse_lazy("almacen:unidades")

    titulo = "Cambiar estado"
    boton = "Guardar estado"

    def dispatch(self, request, *args, **kwargs):
        self.unidad = get_object_or_404(
            UnidadSerializada.objects.select_related("producto"),
            pk=kwargs["pk"],
        )

        if self.unidad.estado not in services.TRANSICIONES:
            messages.error(
                request,
                f"La unidad {self.unidad.codigo} "
                f"está en «{self.unidad.get_estado_display()}» "
                "y su estado no se cambia desde aquí.",
            )
            return redirect("almacen:unidades")

        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["unidad"] = self.unidad
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["subtitulo"] = (
            f"{self.unidad.codigo} · "
            f"estado actual: {self.unidad.get_estado_display()}"
        )
        return ctx

    def form_valid(self, form):
        try:
            services.cambiar_estado(
                unidad=self.unidad,
                nuevo_estado=form.cleaned_data["estado"],
                usuario=self.request.user,
                motivo=form.cleaned_data["motivo"],
            )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)

        registrar(
            self.request,
            RegistroActividad.Accion.ESTADO_UNIDAD,
            self.unidad.codigo,
            detalle=form.cleaned_data["motivo"][:300],
            datos={
                "estado_anterior": self.unidad.get_estado_display(),
                "nuevo_estado": form.cleaned_data["estado"],
            },
        )

        messages.success(
            self.request,
            f"Estado de {self.unidad.codigo} actualizado."
        )
        return super().form_valid(form)


class UnidadUpdateView(FormPageMixin, RolRequeridoMixin, UpdateView):
    roles_permitidos = ROLES_ALMACEN
    model = UnidadSerializada
    form_class = UnidadForm

    titulo = "Editar unidad"
    boton = "Guardar cambios"

    def get_success_url(self):
        return reverse("almacen:unidad_detalle", args=[self.object.pk])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["cancel_url"] = self.get_success_url()
        ctx["subtitulo"] = self.object.codigo
        return ctx

# ============================================================
# UNIDADES DISPONIBLES · JSON
# ============================================================
class UnidadesDisponiblesJson(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN

    def get(self, request):
        producto_id = request.GET.get("producto")

        data = {
            "serializado": False,
            "por_cantidad": False,
            "seleccion_individual": False,
            "stock": 0,
            "unidades": [],
        }

        if producto_id:
            p = get_object_or_404(
                Producto,
                pk=producto_id
            )

            # Clasificación real del producto.
            data["serializado"] = p.es_serializado

            # REG / VAL: tienen códigos, pero se entregan por cantidad.
            data["por_cantidad"] = usa_codigos_por_cantidad(p)

            # Solo los medidores requieren selección manual.
            data["seleccion_individual"] = (
                p.es_serializado
                and not data["por_cantidad"]
            )

            if data["seleccion_individual"]:

                unidades = (
                    UnidadSerializada.objects
                    .filter(
                        producto=p,
                        estado=UnidadSerializada.Estado.DISPONIBLE,
                    )
                    .order_by("numero_serie", "codigo")
                )

                data["unidades"] = [
                    {
                        "id": u.id,
                        "texto": u.etiqueta,
                        "serial": u.numero_serie or u.codigo,
                    }
                    for u in unidades
                ]

                data["stock"] = len(data["unidades"])

            else:

                inv = Inventario.objects.filter(
                    producto=p
                ).first()

                data["stock"] = (
                    inv.cantidad_actual if inv else 0
                )

        return JsonResponse(data)

# ---------- validar serial (JSON) ----------
class ValidarSerialJson(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN

    def get(self, request):
        producto = request.GET.get("producto", "").strip()
        serial = request.GET.get("serial", "").strip()

        if not serial:
            return JsonResponse({"ok": False, "mensaje": "Escriba el serial."})

        u = (
            UnidadSerializada.objects
            .select_related("producto")
            .filter(Q(numero_serie__iexact=serial) | Q(codigo__iexact=serial))
            .first()
        )
        if not u:
            return JsonResponse({"ok": False, "mensaje": "El serial no existe en el sistema."})

        if producto.isdigit() and u.producto_id != int(producto):
            return JsonResponse({
                "ok": False,
                "mensaje": f"Ese serial pertenece a otro material: {u.producto.nombre_completo}.",
            })

        if u.estado != UnidadSerializada.Estado.DISPONIBLE:
            return JsonResponse({
                "ok": False,
                "mensaje": f"No está disponible (estado: {u.get_estado_display()}).",
            })

        return JsonResponse({
            "ok": True,
            "id": u.pk,
            "serial": u.numero_serie or u.codigo,
            "mensaje": "Serial correcto y disponible.",
        })

# ============================================================
# EXPORTAR UNIDADES · EXCEL Y PDF
# ============================================================
ENCABEZADOS_UNIDADES = [
    "Remisión", "Fecha ingreso", "Código material", "Material",
    "Código unidad", "Serial", "Marca", "Medida",
    "Ubicación / Responsable", "Estado", "CICB", "SAP",
    "Último cambio", "Orden", "Cuenta contrato",
]


class _UnidadExportBase(UnidadListView):
    """Reutiliza los filtros de la lista, pero sin paginar ni renderizar."""
    def _responsable(self, u):
        a = u.asignacion_relevante
        tecnico = a.tecnico if a and a.tecnico_id else None

        nombre = (
            (tecnico.get_full_name() or tecnico.username).upper()
            if tecnico else ""
        )

        E = UnidadSerializada.Estado

        if u.estado == E.DISPONIBLE:
            return "Almacén"

        if u.estado == E.ASIGNADO:
            return nombre or "Sin técnico registrado"

        if u.estado == E.INSTALADO:
            return (
                f"{nombre} (técnico de la instalación)"
                if nombre
                else "Instalado - técnico no registrado"
            )

        if u.estado == E.DAÑADO:
            return "Almacén"

        if u.estado == E.BAJA:
            return "Devuelto / Fuera de servicio"

        if u.estado in (E.PERDIDA, E.DESCUENTO):
            return (
                f"{nombre} (último responsable)"
                if nombre
                else "Sin responsable registrado"
            )

        return "—"

    def filas(self):
        unidades = list(self.get_queryset())

        for u in unidades:
            u.asignacion_relevante = _asignacion_relevante(u)

        sap_ok = _unidades_con_sap(unidades)
        instalado = UnidadSerializada.Estado.INSTALADO
        filas = []

        for u in unidades:
            a = u.asignacion_relevante
            op = a.operacion if (a and u.estado == instalado) else None

            filas.append([
                u.remision.numero_remision if u.remision else "—",
                u.fecha_ingreso.strftime("%d/%m/%Y") if u.fecha_ingreso else "—",
                u.producto.codigo_producto or "—",
                (u.producto.nombre or "").upper(),
                u.codigo,
                u.numero_serie or "—",
                u.marca or "—",
                u.medida or "—",
                self._responsable(u),
                u.get_estado_display(),
                1 if u.estado == instalado else 0,
                1 if u.pk in sap_ok else 0,
                (
                    timezone.localtime(u.fecha_cambio_estado).strftime("%d/%m/%Y %H:%M")
                    if u.fecha_cambio_estado else "—"
                ),
                op.numero_orden if op else "—",
                op.numero_cuenta_contrato if op else "—",
            ])
        return filas

    def nombre_archivo(self, ext):
        return f"unidades_{timezone.localdate():%Y%m%d}.{ext}"


class UnidadExcelView(_UnidadExportBase):
    def get(self, request, *args, **kwargs):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        ws.title = "Unidades"
        ws.append(ENCABEZADOS_UNIDADES)

        relleno = PatternFill("solid", fgColor="1F3A5F")
        for celda in ws[1]:
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = relleno
            celda.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        filas = self.filas()
        for fila in filas:
            ws.append(fila)

        # Seriales y códigos como texto: Excel no debe pasarlos a notación científica
        for row in ws.iter_rows(min_row=2):
            for idx in (5, 6):   # Código unidad, Serial
                row[idx - 1].number_format = "@"
                row[idx - 1].value = str(row[idx - 1].value)

        for i, titulo in enumerate(ENCABEZADOS_UNIDADES, 1):
            ancho = max(
                len(titulo),
                *(len(str(f[i - 1])) for f in filas[:300]),
            ) if filas else len(titulo)
            ws.column_dimensions[get_column_letter(i)].width = min(ancho + 3, 45)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        buf = BytesIO()
        wb.save(buf)
        resp = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="{self.nombre_archivo("xlsx")}"'
        return resp


class UnidadPdfView(_UnidadExportBase):
    def get(self, request, *args, **kwargs):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        filas = self.filas()
        buf = BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=landscape(A4),
            leftMargin=8 * mm, rightMargin=8 * mm,
            topMargin=10 * mm, bottomMargin=10 * mm,
            title="Unidades con código",
        )

        estilos = getSampleStyleSheet()
        celda = ParagraphStyle("celda", parent=estilos["Normal"], fontSize=6, leading=7)
        cab = ParagraphStyle("cab", parent=celda, textColor=colors.white, fontName="Helvetica-Bold")

        datos = [[Paragraph(h, cab) for h in ENCABEZADOS_UNIDADES]]
        for f in filas:
            datos.append([Paragraph(str(v), celda) for v in f])

        total_ancho = landscape(A4)[0] - 16 * mm
        pesos = [9, 8, 7, 14, 8, 11, 6, 6, 14, 8, 4, 4, 9, 8, 9]
        anchos = [total_ancho * p / sum(pesos) for p in pesos]

        tabla = Table(datos, colWidths=anchos, repeatRows=1)
        tabla.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B8C2CC")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F8F6")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ]))

        doc.build([
            Paragraph("Unidades con código", estilos["Title"]),
            Paragraph(
                f"Generado el {timezone.localtime():%d/%m/%Y %H:%M} · "
                f"{len(filas)} unidad(es)",
                estilos["Normal"],
            ),
            Spacer(1, 4 * mm),
            tabla,
        ])

        resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{self.nombre_archivo("pdf")}"'
        return resp