from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import TemplateView

from almacen.context_processors import invalidar_burbuja_sin_ods
from almacen.selectors import tecnicos_queryset
from almacen.sin_ods import con_cantidades, ordenes_sin_ods_qs
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ROLES_DIGITADOR

from .. import services_sap
from ..actividad import registrar
from ..models import Operacion, RegistroActividad


class OrdenesSinOdsView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_DIGITADOR
    template_name = "almacen/ordenes_sin_ods.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        q, tecnico = g.get("q", "").strip(), g.get("tecnico", "").strip()

        qs = (
            con_cantidades(ordenes_sin_ods_qs())
            .select_related("tecnico", "tipo_operacion__tipo_con_ods")
            .order_by("-fecha_operacion", "-id")
        )
        if tecnico.isdigit():
            qs = qs.filter(tecnico_id=int(tecnico))
        if q:
            qs = qs.filter(Q(numero_orden__icontains=q)
                           | Q(numero_cuenta_contrato__icontains=q))

        ordenes = list(qs)      # una sola consulta; los totales se calculan en Python

        por_tecnico = {}
        for o in ordenes:
            t = por_tecnico.setdefault(o.tecnico_id, {
                "id": o.tecnico_id,
                "nombre": o.tecnico.get_full_name() or o.tecnico.username,
                "ordenes": 0, "piezas": 0,
            })
            t["ordenes"] += 1
            t["piezas"] += o.piezas

        ctx.update(
            ordenes=ordenes,
            total=len(ordenes),
            total_piezas=sum(o.piezas for o in ordenes),
            sin_material=sum(1 for o in ordenes if not o.piezas),
            resumen_tecnicos=sorted(por_tecnico.values(),
                                    key=lambda t: (-t["ordenes"], t["nombre"])),
            q=q, tecnico_sel=tecnico, tecnicos_lista=tecnicos_queryset(),
        )
        return ctx


class AsignarOdsView(RolRequeridoMixin, View):
    """Reemplaza RSO0001 por la ODS real y pasa la orden a su tipo definitivo."""
    roles_permitidos = ROLES_DIGITADOR

    def post(self, request, pk):
        op = get_object_or_404(
            Operacion.objects.select_related("tipo_operacion__tipo_con_ods"), pk=pk
        )
        nueva = request.POST.get("numero_orden", "").strip().upper()

        if not op.es_sin_ods:
            messages.error(request, "Esta orden ya tiene ODS real.")
            return redirect("almacen:ordenes_sin_ods")
        if not nueva or len(nueva) > 10:
            messages.error(request, "Escriba la ODS (máximo 10 caracteres).")
            return redirect("almacen:ordenes_sin_ods")
        if Operacion.objects.filter(numero_orden=nueva).exclude(pk=op.pk).exists():
            messages.error(request, f"La ODS {nueva} ya está registrada en otra orden.")
            return redirect("almacen:ordenes_sin_ods")

        anterior = op.numero_orden
        tipo_anterior = op.tipo_operacion
        tipo_nuevo = tipo_anterior.tipo_con_ods
        campos = ["numero_orden", "fecha_modificacion"]

        if tipo_nuevo:
            # El estado actual debe ser válido para el tipo nuevo
            controlados = Operacion.ESTADOS_EJECUTADOS | Operacion.ESTADOS_NEGATIVOS
            validos = {e.value for e in tipo_nuevo.estados_validos()}
            if op.estado in controlados and op.estado not in validos:
                messages.error(
                    request,
                    f"«{tipo_nuevo.nombre}» no admite el estado "
                    f"{op.get_estado_display()}. Edite la orden primero.",
                )
                return redirect("almacen:ordenes_sin_ods")
            op.tipo_operacion = tipo_nuevo
            campos.append("tipo_operacion")

        op.numero_orden = nueva
        op.save(update_fields=campos)
        invalidar_burbuja_sin_ods()
        services_sap.reconciliar_ordenes_seguro(anterior, nueva)

        registrar(
            request, RegistroActividad.Accion.ODS_ASIGNADA, nueva,
            detalle=f"{anterior} → {nueva}",
            tecnico=op.tecnico,
            datos={
                "ods_anterior": anterior,
                "ods_nueva": nueva,
                "tipo_anterior": tipo_anterior.nombre,
                "tipo_nuevo": op.tipo_operacion.nombre,
            },
        )

        msg = f"{anterior} ahora es la ODS {nueva}."
        if tipo_nuevo:
            msg += f" Tipo: {tipo_nuevo.nombre}."
        else:
            messages.warning(
                request,
                f"El tipo «{tipo_anterior.nombre}» no tiene configurado su tipo con ODS; "
                "se dejó igual.",
            )
        messages.success(request, msg)
        return redirect("almacen:ordenes_sin_ods")