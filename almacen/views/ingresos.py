from django.shortcuts import  redirect
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.db.models import Max
from django.utils.decorators import method_decorator
from almacen.views.mixins import FormPageMixin
from django.contrib import messages
from django.db import transaction
from django.urls import reverse, reverse_lazy
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import  FormView, View
from usuarios.roles import ROLES_ALMACEN
from django.http import JsonResponse
from ..models import RemisionIngreso, IVT
from operaciones.models import RegistroActividad
from django.views.decorators.cache import never_cache
from ..forms import IngresoForm,IngresoIVTForm
from operaciones.actividad import registrar
from .. import services

class RemisionInfoJson(RolRequeridoMixin, View):
    """Dice si un número de remisión ya está registrado."""
    roles_permitidos = ROLES_ALMACEN

    def get(self, request):
        numero = request.GET.get("numero", "").strip().upper()
        if not numero:
            return JsonResponse({"vacio": True})

        r = RemisionIngreso.objects.filter(numero_remision=numero).first()
        if not r:
            return JsonResponse({"vacio": False, "existe": False})

        return JsonResponse({
            "vacio": False,
            "existe": True,
            "fecha": r.fecha_recibo_bsi.strftime("%d/%m/%Y") if r.fecha_recibo_bsi else "",
            "recogido_por": r.recogido_por,
            "recibido_almacen_por": r.recibido_almacen_por,
        })
# ============================================================
# INGRESOS
# ============================================================
@method_decorator(never_cache, name="dispatch")
class IngresoView(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = IngresoForm
    template_name = "almacen/ingreso_form.html"
    success_url = reverse_lazy("almacen:unidades")
    cancel_url = reverse_lazy("almacen:inventario")

    titulo = "Registrar ingreso"
    boton = "Registrar ingreso"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["remisiones_existentes"] = RemisionIngreso.objects.all().order_by("-fecha_registro")[:50]
        ctx["siguiente_ivt"] = (IVT.objects.aggregate(m=Max("numero"))["m"] or 0) + 1
        return ctx

    def post(self, request, *args, **kwargs):
        if request.POST.get("tipo_ingreso") == "IVT":
            return self._post_ivt(request)

        form = self.form_class(request.POST, request.FILES)
        if form.is_valid():
            return self.form_valid(form)
        return self.render_to_response(self.get_context_data(form=form))

    def _post_ivt(self, request):
        p = request.POST
        numero = p.get("numero_orden", "").strip().upper()

        def volver():
            form = self.form_class(initial={"numero_orden": numero})
            return self.render_to_response(
                self.get_context_data(form=form, tipo_ingreso="IVT")
            )

        if not numero:
            messages.error(request, "Escriba el número de orden / remisión.")
            return volver()

        cajas = []
        try:
            for ini, cant in zip(p.getlist("ivt_inicial"), p.getlist("ivt_cantidad")):
                if not ini.strip() and not cant.strip():
                    continue
                cajas.append((int(ini), int(cant)))
        except ValueError:
            messages.error(request, "Hay una caja con consecutivo o cantidad inválidos.")
            return volver()

        if not cajas:
            messages.error(request, "Agregue al menos una caja de IVT.")
            return volver()

        try:
            with transaction.atomic():
                remision = services.obtener_o_crear_remision(
                    numero=numero,
                    usuario=request.user,
                    imagen=request.FILES.get("comprobante_imagen"),
                    fecha_recibo_bsi=parse_date(p.get("fecha_recibo_bsi") or ""),
                    recogido_por=p.get("recogido_por", "").strip(),
                    recibido_almacen_por=p.get("recibido_almacen_por", "").strip(),
                )
                creadas = services.registrar_ingreso_ivt(
                    cajas=cajas, remision=remision, usuario=request.user,
                    fecha_ingreso=timezone.localdate(),
                    observacion=p.get("observacion", "").strip(),
                )
        except services.ErrorInventario as e:
            messages.error(request, str(e))
            return volver()

        total = sum(c.cantidad for c in creadas)

        registrar(
            request,
            RegistroActividad.Accion.INGRESO,
            numero,
            detalle="Ingreso de IVT",
            datos={
                "cajas": len(creadas),
                "total_ivt": total,
                "remision": numero,
            },
        )

        messages.success(
            request,
            f"Ingresaron {total} IVT en {len(creadas)} caja(s) con la remisión {numero}.",
        )

        return redirect(f"{reverse('almacen:ivt_lista')}?q={numero}")

    def form_valid(self, form):
        d = form.cleaned_data
        producto = d["producto"]
        num_orden = d["numero_orden"]

        try:
            with transaction.atomic():
                remision = services.obtener_o_crear_remision(
                    numero=num_orden,
                    usuario=self.request.user,
                    imagen=d.get("comprobante_imagen"),
                    fecha_recibo_bsi=d.get("fecha_recibo_bsi"),
                    recogido_por=d.get("recogido_por", ""),
                    recibido_almacen_por=d.get("recibido_almacen_por", ""),
                )

                unidades = services.registrar_ingreso(
                    producto=producto,
                    cantidad=d["cantidad"],
                    usuario=self.request.user,
                    fecha_ingreso=timezone.localdate(),
                    remision=remision,
                    seriales=d.get("seriales", []),
                    observacion=d["observacion"],
                )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)

        if unidades:
            mensaje = (
                f"Ingresaron {len(unidades)} unidad(es) de "
                f"{producto.nombre_completo} con la remisión {num_orden}."
            )
            if not producto.requiere_numero_serie:
                mensaje += " Los códigos internos fueron generados automáticamente."

            self.success_url = reverse("almacen:unidades")
        else:
            mensaje = (
                f"Ingresaron {d['cantidad']} {producto.nombre_completo} "
                f"con la remisión {num_orden}."
            )
            self.success_url = reverse("almacen:inventario")

            

        registrar(
            self.request, RegistroActividad.Accion.INGRESO, num_orden,
            detalle=d["observacion"][:300],
            datos={
                "producto": producto.nombre_completo,
                "cantidad": d["cantidad"],
                "remision": num_orden,
            },
        )

        messages.success(self.request, mensaje)
        return super().form_valid(form)

 
class IngresoIVTView(RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = IngresoIVTForm
    template_name = "almacen/ingreso_ivt_form.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["remisiones_existentes"] = RemisionIngreso.objects.order_by("-fecha_registro")[:50]
        ctx["siguiente_ivt"] = (IVT.objects.aggregate(m=Max("numero"))["m"] or 0) + 1
        return ctx

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            with transaction.atomic():
                remision = services.obtener_o_crear_remision(
                    numero=d["numero_orden"], usuario=self.request.user,
                    imagen=d.get("comprobante_imagen"),
                    fecha_recibo_bsi=d.get("fecha_recibo_bsi"),
                    recogido_por=d.get("recogido_por", ""),
                    recibido_almacen_por=d.get("recibido_almacen_por", ""),
                )
                cajas = services.registrar_ingreso_ivt(
                    cajas=d["cajas"], remision=remision, usuario=self.request.user,
                    fecha_ingreso=timezone.localdate(), observacion=d["observacion"],
                )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)

        total = sum(c.cantidad for c in cajas)

        registrar(
            self.request,
            RegistroActividad.Accion.INGRESO,
            d["numero_orden"],
            detalle="Ingreso de IVT",
            datos={
                "cajas": len(cajas),
                "total_ivt": total,
                "remision": d["numero_orden"],
            },
        )

        messages.success(
            self.request,
            f"Ingresaron {total} IVT en {len(cajas)} caja(s) con la remisión {d['numero_orden']}.",
        )

        return redirect(
            f"{reverse('almacen:ivt_lista')}?q={d['numero_orden']}"
        )
