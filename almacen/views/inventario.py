from django.contrib import messages
from django.urls import reverse_lazy, reverse
from django.views.generic import ListView, UpdateView
from django.db.models import Q, F
from django.shortcuts import redirect
from ..models import Inventario
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ROLES_ALMACEN, ADMINISTRADOR, DIGITADOR, tiene_rol
from almacen.views.mixins import BuscarMixin, FormPageMixin
from ..forms import InventarioAlmacenForm, MinimoForm
from  ..selectors import (_remisiones_busqueda,
                          _recibido_por_remision,
                          _five_total_por_producto,
                          _sap_total_por_producto,
                          tecnicos_queryset,
                          _obtener_contexto_asignaciones,
                          _asignado_total_por_producto,
                          _anotar_remision
                          )


class InventarioListView(RolRequeridoMixin, BuscarMixin, ListView,):
    roles_permitidos = ROLES_ALMACEN

    model = Inventario
    template_name = "almacen/inventario_list.html"
    context_object_name = "inventarios"
    CODIGOS_EXCLUIDOS_VANTI = {
        "N01", "N02", "N03", "N04", "N05",
        "N06", "N07", "N08", "N09", "N10",
        "N11", "N12", "N13", "N14", "N15",
        "N16", "U01", "U02", "UHH1",
        "C1", "C2", "CC1", "CC2",
        "B1", "AC", "FA", "FM",
    }

    campos_busqueda = (
        "producto__nombre",
        "producto__codigo_producto",
        "producto__medida",
        "producto__categoria__nombre",
    )

    def dispatch(self, request, *args, **kwargs):
        usuario = request.user

        if (
            usuario.is_authenticated
            and not usuario.is_superuser
            and not tiene_rol(usuario, ADMINISTRADOR)
            and tiene_rol(usuario, DIGITADOR)
        ):
            return redirect("almacen:asignaciones")

        return super().dispatch(request, *args, **kwargs)

    def _get_queryset_base(self):
        qs = (
            ListView.get_queryset(self)
            .select_related("producto", "producto__categoria")
        )

        q = self.request.GET.get("q", "").strip()

        if q:
            remisiones = _remisiones_busqueda(q)

            if remisiones:
                ids_prod = list(_recibido_por_remision(remisiones).keys())
                qs = qs.filter(producto_id__in=ids_prod)
            else:
                qs = qs.filter(
                    Q(producto__nombre__icontains=q)
                    | Q(producto__codigo_producto__icontains=q)
                    | Q(producto__medida__icontains=q)
                    | Q(producto__categoria__nombre__icontains=q)
                )

        if self.request.GET.get("bajo") == "1":
            qs = qs.filter(
                cantidad_minima__gt=0,
                cantidad_actual__lte=F("cantidad_minima"),
            )

        comparacion = self.request.GET.get("comparacion", "").strip()

        if comparacion in ("coinciden", "diferentes"):
            five = _five_total_por_producto()
            sap = _sap_total_por_producto()

            inventarios = list(qs)

            if comparacion == "coinciden":
                return [
                    inv for inv in inventarios
                    if five.get(inv.producto_id, 0)
                    == sap.get(inv.producto_id, 0)
                ]

            return [
                inv for inv in inventarios
                if five.get(inv.producto_id, 0)
                != sap.get(inv.producto_id, 0)
            ]

        return qs

    
    def get_queryset(self):
        qs = self._get_queryset_base()

        grupo = self.request.GET.get("grupo", "todos").strip().lower()

        if grupo == "vanti":
            return [
                inv for inv in qs
                if (inv.producto.codigo_producto or "").strip().upper()
                not in self.CODIGOS_EXCLUIDOS_VANTI
            ]

        if grupo == "bsi":
            return [
                inv for inv in qs
                if (inv.producto.codigo_producto or "").strip().upper()
                in self.CODIGOS_EXCLUIDOS_VANTI
            ]

        return qs
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        request = self.request

        ctx["comparacion_sel"] = request.GET.get(
            "comparacion", ""
        ).strip()

        ctx["grupo_sel"] = (
            request.GET.get("grupo", "todos").strip().lower() or "todos"
        )

        tecnico_sel = request.GET.get("tecnico", "").strip()

        ctx["tecnicos_lista"] = tecnicos_queryset()
        ctx["tecnico_sel"] = tecnico_sel

        if tecnico_sel.isdigit():
            ctx.update(_obtener_contexto_asignaciones(request))

        else:
            five = _five_total_por_producto()
            sap = _sap_total_por_producto()
            asignado = _asignado_total_por_producto()

            # Inventarios que se muestran según el grupo seleccionado
            inventarios = list(ctx["inventarios"])

            # Inventarios base: búsqueda, stock bajo y comparación,
            # pero sin aplicar el filtro de grupo.
            inventarios_base = list(self._get_queryset_base())

            # Separar VANTI y BSI
            inventarios_vanti = [
                inv for inv in inventarios_base
                if (inv.producto.codigo_producto or "").strip().upper()
                not in self.CODIGOS_EXCLUIDOS_VANTI
            ]

            inventarios_bsi = [
                inv for inv in inventarios_base
                if (inv.producto.codigo_producto or "").strip().upper()
                in self.CODIGOS_EXCLUIDOS_VANTI
            ]

            # Contadores de los tres grupos
            ctx["total_productos_todos"] = len(inventarios_base)
            ctx["total_productos_vanti"] = len(inventarios_vanti)
            ctx["total_productos_bsi"] = len(inventarios_bsi)

            ctx["total_disponible_vanti"] = sum(
                (inv.cantidad_actual or 0)
                + (inv.en_poder_tecnicos or 0)
                for inv in inventarios_vanti
            )

            # Agregar datos de comparación y asignación
            for inventario in inventarios:
                producto_id = inventario.producto_id

                inventario.five = five.get(producto_id, 0)
                inventario.sap = sap.get(producto_id, 0)

                inventario.asignado_estado = asignado.get(
                    producto_id, 0
                )

                inventario.disponible_vanti = (
                    (inventario.cantidad_actual or 0)
                    + (inventario.en_poder_tecnicos or 0)
                )

            # Contadores generales: corresponden al grupo seleccionado
            ctx["total_recibido"] = sum(
                inv.total or 0 for inv in inventarios
            )

            ctx["total_existencias"] = sum(
                inv.cantidad_actual or 0 for inv in inventarios
            )

            ctx["total_danado"] = sum(
                inv.cantidad_danada or 0 for inv in inventarios
            )

            ctx["total_perdida"] = sum(inv.cantidad_perdida or 0 for inv in inventarios)
            ctx["total_descuento"] = sum(inv.cantidad_descuento or 0 for inv in inventarios)

            ctx["total_asignado"] = sum(
                inv.asignado_estado or 0 for inv in inventarios
            )

        return ctx


class InventarioAlmacenUpdateView(RolRequeridoMixin, UpdateView):
    roles_permitidos = ROLES_ALMACEN
    """Edición manual del inventario de almacén (antes era una función sin rol)."""

    model = Inventario
    form_class = InventarioAlmacenForm
    template_name = "almacen/inventario_almacen_editar.html"
    context_object_name = "inventario"
    success_url = reverse_lazy("almacen:inventario")

    def get_queryset(self):
        return super().get_queryset().select_related("producto")

    def form_valid(self, form):
        messages.success(
            self.request,
            f"Inventario de almacén de {form.instance.producto.nombre_completo} "
            "actualizado correctamente.",
        )
        return super().form_valid(form)


class MinimoUpdateView(FormPageMixin, RolRequeridoMixin, UpdateView):
    roles_permitidos = ROLES_ALMACEN
    model = Inventario
    form_class = MinimoForm
    success_url = reverse_lazy("almacen:inventario")
    cancel_url = reverse_lazy("almacen:inventario")

    titulo = "Stock mínimo"
    boton = "Guardar mínimo"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["subtitulo"] = self.object.producto.nombre_completo
        return ctx