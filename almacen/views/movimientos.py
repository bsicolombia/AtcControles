from django.contrib.auth import get_user_model

from usuarios.roles import (
    ADMINISTRADOR,
    COORDINADOR,
    ROLES_ALMACEN,
    tiene_rol,
)
from usuarios.mixins import RolRequeridoMixin
from almacen.views.mixins import BuscarMixin
from django.views.generic import ListView
from ..models import MovimientoInventario


User = get_user_model()
# ============================================================
# MOVIMIENTOS / KARDEX
# ============================================================
class MovimientoListView(RolRequeridoMixin, BuscarMixin, ListView):
    roles_permitidos = ROLES_ALMACEN
    model = MovimientoInventario
    template_name = "almacen/movimiento_list.html"

    campos_busqueda = (
        "producto__nombre",
        "producto__codigo_producto",
        "unidad_serializada__codigo",
        "usuario__username",
        "observacion",
    )

    def get_queryset(self):
        qs = super().get_queryset().select_related(
            "producto",
            "unidad_serializada",
            "usuario",
        )

        tipo = self.request.GET.get("tipo", "").strip()
        fecha = self.request.GET.get("fecha", "").strip()
        responsable = self.request.GET.get("responsable", "").strip()

        if tipo:
            qs = qs.filter(tipo_movimiento=tipo)

        if fecha:
            qs = qs.filter(fecha__date=fecha)

        if responsable.isdigit():
            qs = qs.filter(usuario_id=int(responsable))

        return qs.order_by("-fecha", "-pk")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx["tipos"] = MovimientoInventario.TipoMovimiento.choices
        ctx["tipo_sel"] = self.request.GET.get("tipo", "")
        ctx["fecha_sel"] = self.request.GET.get("fecha", "")

        ctx["responsables"] = (
            User.objects.filter(
                movimientos__isnull=False
            )
            .distinct()
            .order_by("first_name", "username")
        )

        ctx["responsable_sel"] = self.request.GET.get("responsable", "")
        u = self.request.user
        ctx["puede_consola"] = (u.is_superuser or tiene_rol(u, ADMINISTRADOR)
                                or tiene_rol(u, COORDINADOR))

        return ctx