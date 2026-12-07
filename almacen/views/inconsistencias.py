from django.db.models import Q
from django.db.models import Count
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect
from django.contrib import messages
from operaciones.models import RegistroActividad
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import TemplateView, View
from usuarios.roles import ROLES_ALMACEN, ADMINISTRADOR, COORDINADOR

ROLES_RESOLVER = (ADMINISTRADOR, COORDINADOR)
from ..models import Inconsistencia, Producto
from ..selectors import tecnicos_queryset
from operaciones.actividad import registrar

class InconsistenciaListView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "almacen/inconsistencia_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        tipo, estado = g.get("tipo", "").strip(), g.get("estado", "").strip()
        tecnico, q = g.get("tecnico", "").strip(), g.get("q", "").strip()
        producto = g.get("producto", "").strip()

        qs = Inconsistencia.objects.select_related(
            "tecnico", "producto", "unidad_serializada", "operacion"
        )
        if tipo:
            qs = qs.filter(tipo=tipo)
        if estado:
            qs = qs.filter(estado=estado)
        if tecnico.isdigit():
            qs = qs.filter(tecnico_id=int(tecnico))
        if producto.isdigit():                             # NUEVO
           qs = qs.filter(producto_id=int(producto))
        if q:
            qs = qs.filter(
                Q(serial_reportado__icontains=q)
                | Q(producto__nombre__icontains=q)
                | Q(operacion__numero_orden__icontains=q)
                | Q(tecnico__first_name__icontains=q)
                | Q(tecnico__last_name__icontains=q)
            )

        conteo = dict(
            Inconsistencia.objects.filter(estado=Inconsistencia.Estado.PENDIENTE)
            .values_list("tipo").annotate(n=Count("id"))
        )
        u = self.request.user
        ctx.update(
            items=qs[:500],
            resumen=[(v, l, conteo.get(v, 0)) for v, l in Inconsistencia.Tipo.choices],
            total_pendientes=sum(conteo.values()),
            tipos=Inconsistencia.Tipo.choices,
            estados=Inconsistencia.Estado.choices,
            tipo_sel=tipo, estado_sel=estado, tecnico_sel=tecnico, q=q,
            producto_sel=producto,
            productos_lista=Producto.objects.filter(estado=True).order_by("nombre", "medida"),
            tecnicos_lista=tecnicos_queryset(),
            puede_resolver=(
                u.is_superuser or getattr(u, "rol", None) in ROLES_RESOLVER
            ),
        )
        return ctx

class InconsistenciaResolverView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_RESOLVER

    def post(self, request, pk):
        i = get_object_or_404(Inconsistencia, pk=pk)

        if i.estado == Inconsistencia.Estado.PENDIENTE:
            i.estado = Inconsistencia.Estado.RESUELTA
            i.resuelto_por = request.user
            i.fecha_resolucion = timezone.now()
            i.nota_resolucion = request.POST.get("nota", "").strip()
            i.save()

            registrar(
                request,
                RegistroActividad.Accion.INCONSISTENCIA,
                i.operacion.numero_orden if i.operacion else "",
                tecnico=i.tecnico,
                detalle=i.nota_resolucion[:300],
                datos={
                    "tipo": i.tipo,
                    "estado": i.estado,
                    "resuelto_por": request.user.username,
                },
            )

            messages.success(
                request,
                "Inconsistencia marcada como resuelta."
            )

        return redirect(
            request.POST.get("next") or "almacen:inconsistencias"
        )