from django.db.models import Q, Count, Min
from ..selectors import tecnicos_queryset
from operaciones.actividad import registrar
from operaciones.models import RegistroActividad
from .. import services
from django.shortcuts import  redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from usuarios.mixins import RolRequeridoMixin
from django.views.decorators.cache import never_cache
from django.utils.decorators import method_decorator
from django.views.generic import FormView, TemplateView, View
from usuarios.roles import ROLES_ALMACEN
from ..forms import AsignarIVTForm
from django.urls import reverse, reverse_lazy
from ..models import IVT

@method_decorator(never_cache, name="dispatch")
class AsignarIVTView(RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = AsignarIVTForm
    template_name = "almacen/ivt_asignar_form.html"
    success_url = reverse_lazy("almacen:ivt_lista")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        disp = IVT.objects.filter(estado=IVT.Estado.DISPONIBLE)
        ctx["disponibles"] = disp.count()
        ctx["primer_disponible"] = disp.aggregate(m=Min("numero"))["m"]
        return ctx

    def form_valid(self, form):
        d = form.cleaned_data

        try:
            n = services.asignar_ivt_rango(
                tecnico=d["tecnico"],
                inicial=d["consecutivo_inicial"],
                final=d["consecutivo_final"],
                usuario=self.request.user,
                fecha=d["fecha"],
                observacion=d["observaciones"],
            )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)

        registrar(
            self.request,
            RegistroActividad.Accion.IVT,
            str(d["tecnico"]),
            tecnico=d["tecnico"],
            detalle=d["observaciones"][:300],
            datos={
                "desde": d["consecutivo_inicial"],
                "hasta": d["consecutivo_final"],
                "total": n,
            },
        )

        messages.success(
            self.request,
            f"{n} IVT asignados a {d['tecnico']}."
        )
        return super().form_valid(form)


class IVTListView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "almacen/ivt_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET

        estado = g.get("estado", "").strip()
        tecnico = g.get("tecnico", "").strip()
        desde = g.get("desde", "").strip()
        hasta = g.get("hasta", "").strip()
        q = g.get("q", "").strip()
        fisico = g.get("fisico", "").strip()

        # =====================================================
        # TODOS LOS IVT: SIN PAGINACIÓN
        # =====================================================
        qs = (
            IVT.objects
            .select_related(
                "tecnico",
                "operacion",
                "caja__remision"
            )
            .order_by("numero")
        )

        # =====================================================
        # FILTRO POR ESTADO
        # Si no selecciona estado, muestra TODOS.
        # Incluye DISPONIBLE, ASIGNADO, INSTALADO,
        # ANULADO y PERDIDO.
        # =====================================================
        if estado in IVT.Estado.values:
            qs = qs.filter(estado=estado)

        # =====================================================
        # FILTRO POR TÉCNICO
        # =====================================================
        if tecnico.isdigit():
            qs = qs.filter(tecnico_id=int(tecnico))

        # =====================================================
        # FILTRO POR RANGO IVT
        # =====================================================
        if desde.isdigit():
            qs = qs.filter(numero__gte=int(desde))

        if hasta.isdigit():
            qs = qs.filter(numero__lte=int(hasta))

        # =====================================================
        # FILTRO FÍSICO PERDIDO
        # =====================================================
        if fisico == "1":
            qs = qs.filter(fisico_perdido=True)

        # =====================================================
        # BÚSQUEDA POR ORDEN O REMISIÓN
        # =====================================================
        if q:
            qs = qs.filter(
                Q(operacion__numero_orden__icontains=q) |
                Q(caja__remision__numero_remision__icontains=q)
            )

        # =====================================================
        # CONTADORES POR ESTADO (SIN FILTROS)
        # =====================================================
        conteo = dict(
            IVT.objects
            .values_list("estado")
            .annotate(n=Count("id"))
        )

        resumen = [
            (v, l, conteo.get(v, 0))
            for v, l in IVT.Estado.choices
        ]

        # =====================================================
        # RESUMEN IVT POR TÉCNICO
        # Cuenta todos los estados de cada técnico
        # =====================================================
        por_tecnico = (
            IVT.objects
            .filter(tecnico__isnull=False)
            .values(
                "tecnico_id",
                "tecnico__first_name",
                "tecnico__last_name",
                "tecnico__username",
            )
            .annotate(
                asignados=Count("id", filter=Q(estado=IVT.Estado.ASIGNADO)),
                instalados=Count("id", filter=Q(estado=IVT.Estado.INSTALADO)),
                perdidos=Count("id", filter=Q(estado=IVT.Estado.PERDIDO)),
                anulados=Count("id", filter=Q(estado=IVT.Estado.ANULADO)),
                total=Count("id"),
            )
            .order_by("tecnico__first_name", "tecnico__username")
        )

        # =====================================================
        # QUERYSTRING PARA CONSERVAR FILTROS
        # =====================================================
        params = g.copy()
        params.pop("page", None)

        # =====================================================
        # CONTEXTO
        # page_obj AHORA ES EL QUERYSET COMPLETO
        # NO UTILIZAMOS PAGINATOR
        # =====================================================
        ctx.update({
            "page_obj": qs,

            "resumen": resumen,
            "por_tecnico": por_tecnico,

            "estados": IVT.Estado.choices,
            "tecnicos_lista": tecnicos_queryset(),

            "estado_sel": estado,
            "tecnico_sel": tecnico,
            "desde": desde,
            "hasta": hasta,
            "q": q,
            "fisico_sel": fisico,

            "querystring": params.urlencode(),
        })

        return ctx



class IVTCambiarEstadoView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN

    def post(self, request):
        ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]

        accion = request.POST.get("accion", "")
        motivo = request.POST.get("motivo", "")

        try:
            if accion == "FISICO_PERDIDO":
                n = services.marcar_ivt_fisico_perdido(
                    ids=ids,
                    usuario=request.user,
                    motivo=motivo,
                )
            else:
                n = services.cambiar_estado_ivt(
                    ids=ids,
                    nuevo_estado=accion,
                    usuario=request.user,
                    motivo=motivo,
                )

            registrar(
                request,
                RegistroActividad.Accion.IVT,
                accion,
                detalle=motivo[:300],
                datos={
                    "cantidad": n,
                    "accion": accion,
                    "ids": ids,
                },
            )

            messages.success(request, f"{n} IVT actualizados.")

        except services.ErrorInventario as e:
            messages.error(request, str(e))

        siguiente = request.POST.get("next", "")
        if siguiente and url_has_allowed_host_and_scheme(
            siguiente, allowed_hosts={request.get_host()}
        ):
            return redirect(siguiente)

        return redirect("almacen:ivt_lista")