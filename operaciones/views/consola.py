from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils.dateparse import parse_date
from django.views.generic import ListView

from almacen.selectors import tecnicos_queryset
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ADMINISTRADOR, COORDINADOR

from ..models import RegistroActividad

User = get_user_model()


class ConsolaView(RolRequeridoMixin, ListView):
    """Registro de todo lo que hace cada usuario. Solo administrador y coordinador."""
    roles_permitidos = (ADMINISTRADOR, COORDINADOR)
    model = RegistroActividad
    template_name = "almacen/consola.html"
    context_object_name = "registros"
    paginate_by = 50

    def get_queryset(self):
        g = self.request.GET
        qs = RegistroActividad.objects.select_related("usuario", "tecnico")

        if g.get("usuario", "").isdigit():
            qs = qs.filter(usuario_id=int(g["usuario"]))
        if g.get("tecnico", "").isdigit():
            qs = qs.filter(tecnico_id=int(g["tecnico"]))
        if g.get("accion") in RegistroActividad.Accion.values:
            qs = qs.filter(accion=g["accion"])

        desde, hasta = parse_date(g.get("desde", "") or ""), parse_date(g.get("hasta", "") or "")
        if desde:
            qs = qs.filter(fecha__date__gte=desde)
        if hasta:
            qs = qs.filter(fecha__date__lte=hasta)

        q = g.get("q", "").strip()
        if q:
            qs = qs.filter(Q(referencia__icontains=q) | Q(detalle__icontains=q)
                           | Q(usuario_nombre__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        p = g.copy(); p.pop("page", None)
        ctx.update(
            querystring=p.urlencode(),
            usuarios=User.objects.filter(actividades__isnull=False).distinct()
                         .order_by("first_name", "username"),
            tecnicos_lista=tecnicos_queryset(),
            acciones=RegistroActividad.Accion.choices,
            usuario_sel=g.get("usuario", ""), tecnico_sel=g.get("tecnico", ""),
            accion_sel=g.get("accion", ""), desde=g.get("desde", ""),
            hasta=g.get("hasta", ""), q=g.get("q", ""),
        )
        return ctx