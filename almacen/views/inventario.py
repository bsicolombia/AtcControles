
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

    
    def get_queryset(self):
        # Obtener el inventario sin aplicar primero el filtro de BuscarMixin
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

        bajo = self.request.GET.get("bajo") == "1"

        if bajo:
            qs = qs.filter(
                cantidad_minima__gt=0,
                cantidad_actual__lte=F("cantidad_minima"),
            )

        comparacion = self.request.GET.get(
            "comparacion", ""
        ).strip()

        if comparacion in ("coinciden", "diferentes"):
            five = _five_total_por_producto()
            sap = _sap_total_por_producto()

            inventarios = list(qs)

            if comparacion == "coinciden":
                inventarios = [
                    inv for inv in inventarios
                    if five.get(inv.producto_id, 0)
                    == sap.get(inv.producto_id, 0)
                ]
            else:
                inventarios = [
                    inv for inv in inventarios
                    if five.get(inv.producto_id, 0)
                    != sap.get(inv.producto_id, 0)
                ]

            return inventarios

        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        request = self.request

        ctx["comparacion_sel"] = request.GET.get(
            "comparacion", ""
        ).strip()

        tecnico_sel = request.GET.get("tecnico", "").strip()

        ctx["tecnicos_lista"] = tecnicos_queryset()
        ctx["tecnico_sel"] = tecnico_sel

        if tecnico_sel.isdigit():

            ctx.update(
                _obtener_contexto_asignaciones(request)
            )

        else:

            five = _five_total_por_producto()
            sap = _sap_total_por_producto()
            asignado = _asignado_total_por_producto()

            # Obtener los inventarios que ya vienen filtrados
            inventarios = list(ctx["inventarios"])

            # Agregar datos de comparación a cada inventario
            for inventario in inventarios:

                producto_id = inventario.producto_id

                inventario.five = five.get(producto_id, 0)
                inventario.sap = sap.get(producto_id, 0)

                inventario.asignado_estado = asignado.get(
                    producto_id, 0
                )

                # NUEVO: Disponible CICB + En poder de técnicos
                inventario.disponible_vanti = (
                    (inventario.cantidad_actual or 0)
                    + (inventario.en_poder_tecnicos or 0)
                )

            CODIGOS_EXCLUIDOS_VANTI = {
                "N01", "N02", "N03", "N04", "N05",
                "N06", "N07", "N08", "N09", "N10",
                "N11", "N12", "N13", "N14", "N15",
                "N16", "U01", "U02", "UHH1",
                "C1", "C2", "CC1", "CC2",
                "B1", "AC", "FA", "FM",
            }

            inventarios_vanti = [
                inv for inv in inventarios
                if (
                    inv.producto.codigo_producto or ""
                ).strip().upper() not in CODIGOS_EXCLUIDOS_VANTI
            ]

            remisiones = _anotar_remision(inventarios, request.GET.get("q", ""))
            ctx["remisiones_busqueda"] = remisiones
            ctx["total_recibido_remision"] = sum(
                inv.rem_recibido for inv in inventarios
            )

            # ---------- TODOS LOS MATERIALES (como antes) ----------
            ctx["total_productos"] = len(inventarios)
            ctx["total_recibido"] = sum(inv.total or 0 for inv in inventarios)
            ctx["total_existencias"] = sum(inv.cantidad_actual or 0 for inv in inventarios)
            ctx["total_danado"] = sum(inv.cantidad_danada or 0 for inv in inventarios)
            ctx["total_asignado"] = sum(inv.asignado_estado or 0 for inv in inventarios)

            # ---------- SOLO VANTI (excluye los códigos de la lista) ----------
            ctx["total_productos_vanti"] = len(inventarios_vanti)
            ctx["total_disponible_vanti"] = sum(
                inv.disponible_vanti for inv in inventarios_vanti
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