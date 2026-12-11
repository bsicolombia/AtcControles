from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.generic import FormView, TemplateView

from almacen import services
from almacen.context_processors import invalidar_burbuja_sin_ods
from almacen.models import Asignacion, Inconsistencia, IVT, Producto
from almacen.tokens import consumir_token, devolver_token, token_para_render
from almacen.views.mixins import FormPageMixin
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ROLES_DIGITADOR

from .. import services_sap
from ..actividad import registrar
from ..forms import InstalacionForm, InstalacionMasivaForm
from ..helpers_instalacion import (
    _datos_pendientes_tecnico, _fijar_actividad, _fijar_pruebas_minimas,
    _leer_payload, _payload_desde_bd, _previo_desde_post,
)
from ..models import Operacion, RegistroActividad, contexto_tipos

User = get_user_model()

@method_decorator(never_cache, name="dispatch")
class TecnicoAsignacionesView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_DIGITADOR
    template_name = "almacen/asignacion_instalar.html"

    def _cargar(self):
        self.tecnico = get_object_or_404(
            User.objects.select_related("supervisor").filter(rol="TECNICO"),
            pk=self.kwargs["pk"],
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        self._cargar()

        pend_cantidad, pend_seriales = _datos_pendientes_tecnico(self.tecnico)

        # Si el POST falló, se repinta lo que el usuario había agregado
        payload_previo = _previo_desde_post(self.request) or []

        cancelar_url = (
            self.request.GET.get("next")
            or self.request.POST.get("next")
            or self.request.META.get("HTTP_REFERER")
        )
        if not cancelar_url or not url_has_allowed_host_and_scheme(
            cancelar_url,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            cancelar_url = reverse(
                "almacen:tecnico_asignaciones", kwargs={"pk": self.tecnico.pk},
            )

        ctx["materiales_por_ods"] = services.materiales_por_ods_json()
        ctx["reglas_categoria"] = services.reglas_categoria_json()

        ctx["cancelar_url"] = cancelar_url
        ctx["tecnico"] = self.tecnico
        ctx["pend_cantidad"] = pend_cantidad
        ctx["pend_seriales"] = pend_seriales
        ctx["productos_serializados"] = Producto.objects.filter(
            estado=True,
            tipo_inventario=Producto.TipoInventario.SERIALIZADO,
            requiere_numero_serie=True,
        ).select_related("categoria").order_by("nombre", "medida")
        ctx["tipos_inconsistencia"] = dict(Inconsistencia.Tipo.choices)
        ctx["payload_previo"] = payload_previo
        ctx["estados_instalan"] = sorted(e.value for e in Operacion.ESTADOS_QUE_INSTALAN)
        ctx["form"] = kwargs.get("form") or InstalacionMasivaForm(tecnico=self.tecnico)
        ctx["form_token"] = token_para_render(self.request)
        ctx.update(contexto_tipos())                    # config_tipos, estados_ejecutados, estados_ivt
        return ctx

    def post(self, request, *args, **kwargs):
        self._cargar()

        # 1) Validar TODO sin tocar el token
        form = InstalacionMasivaForm(request.POST, request.FILES, tecnico=self.tecnico)
        if not form.is_valid():
            messages.error(request, "Revise los campos señalados.")
            return self.render_to_response(self.get_context_data(form=form))

        d = form.cleaned_data
        tipo, estado = d["tipo_operacion"], d["estado"]
        instala = tipo.instala(estado)
        pide_ivt = tipo.pide_ivt(estado)
        actividad = d.get("actividad")
        pruebas_min = bool(actividad and actividad.sin_material) 

        try:
            lineas = _leer_payload(request)
            if pruebas_min and lineas:
                raise services.ErrorInventario(
                    f"La actividad «{actividad}» no admite material. "
                    "Quite el material o cambie la actividad.")
            if instala and not lineas and not pruebas_min:
                raise services.ErrorInventario(
                    "Agregue al menos un material o serial para instalar, "
                    "o elija una actividad sin material (J12 Pruebas básicas).")
            if not instala and lineas:
                raise services.ErrorInventario(
                    "Este tipo de operación / estado no permite instalar material.")
        except services.ErrorInventario as e:
            messages.error(request, str(e))
            return self.render_to_response(self.get_context_data(form=form))

        # 2) Todo correcto: se reclama el token (bloquea el doble envío)
        if not consumir_token(request):
            messages.warning(
                request, "Este formulario ya fue procesado o expiró. No se registró nada nuevo.")
            return redirect("almacen:tecnico_asignaciones", pk=self.tecnico.pk)

        # 3) Guardar. Si falla por cualquier motivo, el token se devuelve
        novedades, piezas = [], 0
        try:
            with transaction.atomic():
                numero = d["numero_orden"] or services.generar_orden_sin_ods(tipo)
                op = services.obtener_o_crear_operacion(
                    numero_orden=numero,
                    cuenta_contrato=d["numero_cuenta_contrato"],
                    tipo=tipo, tecnico=self.tecnico, usuario=request.user,
                    actividad=form.cleaned_data.get("actividad"),
                    fecha=d["fecha_instalacion"], estado=estado,
                    anomalia=d["anomalia"], observaciones=d["observaciones"],
                    archivo=d.get("archivo_soporte"),
                )
                _fijar_actividad(op, d.get("actividad"))
                _fijar_pruebas_minimas(op, pruebas_min)
                if pide_ivt:
                    n_ivt = services.vincular_ivt_o_reportar(
                        numero=d.get("numero_ivt"), operacion=op,
                        tecnico=self.tecnico, usuario=request.user,
                    )
                    if n_ivt:
                        novedades.append(n_ivt)
                if instala and lineas:
                    novedades += services.sincronizar_materiales_operacion(
                        operacion=op, payload=lineas, usuario=request.user,
                    )
                    piezas = sum(
                        len(l["seriales"] or []) or int(l["cantidad"] or 0) for l in lineas
                    )
        except services.ErrorInventario as e:
            devolver_token(request)
            messages.error(request, str(e))
            return self.render_to_response(self.get_context_data(form=form))
        except Exception:
            devolver_token(request)      # error inesperado: no pierde el formulario
            raise
        invalidar_burbuja_sin_ods()
        services_sap.reconciliar_ordenes_seguro(op.numero_orden)

        registrar(
            request, RegistroActividad.Accion.ORDEN_CREADA, op.numero_orden,
            detalle=d["observaciones"][:300],
            tecnico=self.tecnico,
            datos={
                "tipo": tipo.nombre,
                "estado": estado,
                "piezas": piezas,
                "pruebas_minimas": pruebas_min,
                "ivt": str(d.get("numero_ivt") or ""),
                "inconsistencias": len(novedades),
                "origen": op.origen,
            },
        )

        if op.es_sin_ods:
            messages.info(
                request,
                f"Orden {op.numero_orden} creada SIN ODS. Asígnele la ODS real cuando la tenga "
                "(menú «Órdenes sin ODS»).")
        elif instala:
            messages.success(request, f"Orden {op.numero_orden} registrada ({piezas} pieza(s)).")
        else:
            messages.success(
                request,
                f"Orden {op.numero_orden} registrada como {op.get_estado_display().lower()}.")
        if novedades:
            messages.warning(request, f"⚠ Se registraron {len(novedades)} inconsistencia(s) para revisar.")
        return redirect("almacen:tecnico_asignaciones", pk=self.tecnico.pk)

# ============================================================
# INSTALAR · UNA SOLA ASIGNACIÓN
# ============================================================
@method_decorator(never_cache, name="dispatch")
class AsignacionInstalarView(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_DIGITADOR
    form_class = InstalacionForm
    template_name = "almacen/asignacion_instalar.html"

    titulo = "Registrar instalación"
    boton = "Registrar instalación"

    def dispatch(self, request, *args, **kwargs):
        self.asignacion = get_object_or_404(
            Asignacion.objects.select_related(
                "tecnico", "producto", "producto__categoria",
                "unidad_serializada",
            ),
            pk=kwargs["pk"],
        )

        if self.asignacion.estado != Asignacion.Estado.ASIGNADA:
            messages.error(
                request,
                "Esta asignación ya no está pendiente de instalar.",
            )
            return redirect("almacen:asignaciones")

        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        return reverse(
            "almacen:tecnico_asignaciones", args=[self.asignacion.tecnico_id]
        )

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["asignacion"] = self.asignacion
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        a = self.asignacion

        detalle = (
            a.unidad_serializada.codigo
            if a.unidad_serializada
            else f"{a.cantidad_pendiente} × {a.producto.nombre_completo}"
        )

        ctx["materiales_por_ods"] = {
            ods: sorted(codigos)
            for ods, codigos in services.MATERIALES_POR_ODS.items()
        }
        ctx["reglas_categoria"] = services.reglas_categoria_json()

        ctx["asignacion"] = a
        ctx["subtitulo"] = f"{detalle} · asignado a {a.tecnico}"

        cancelar_url = (
            self.request.GET.get("next")
            or self.request.POST.get("next")
            or self.request.META.get("HTTP_REFERER")
        )

        if not cancelar_url or not url_has_allowed_host_and_scheme(
            cancelar_url,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            cancelar_url = self.get_success_url()

        ctx["cancelar_url"] = cancelar_url
        return ctx

    def form_valid(self, form):
        d = form.cleaned_data
        cantidad = d.get("cantidad")
        tecnico = self.asignacion.tecnico

        try:
            with transaction.atomic():
                op = services.obtener_o_crear_operacion(
                    numero_orden=d["numero_orden"] or services.generar_orden_sin_ods(d["tipo_operacion"]),
                    cuenta_contrato=d["numero_cuenta_contrato"],
                    tipo=d["tipo_operacion"],
                    tecnico=tecnico,
                    usuario=self.request.user,
                    fecha=d["fecha_instalacion"],
                    estado=d.get("estado") or Operacion.Estado.EJECUTADA,
                    anomalia=d.get("anomalia"),
                    observaciones=d.get("observaciones") or "",
                    archivo=d.get("archivo_soporte"),
                )
                _fijar_actividad(op, d.get("actividad"))
                services.instalar(
                    asignacion=self.asignacion,
                    usuario=self.request.user,
                    cantidad=cantidad,
                    fecha_instalacion=d["fecha_instalacion"],
                    operacion=op,
                    observaciones=d.get("observaciones") or "",
                )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)
        invalidar_burbuja_sin_ods()
        services_sap.reconciliar_ordenes_seguro(op.numero_orden)

        if cantidad:
            self.asignacion.refresh_from_db()
            restan = self.asignacion.cantidad_pendiente
            messages.success(
                self.request,
                f"Instaladas {cantidad} × {self.asignacion.producto.nombre_completo}. "
                f"Al técnico le quedan {restan} por instalar.",
            )
        else:
            messages.success(self.request, "Instalación registrada.")

        return super().form_valid(form)

@never_cache
@login_required
def editar_instalacion(request, pk):
    operacion = get_object_or_404(
        Operacion.objects.select_related("tecnico", "tipo_operacion"), pk=pk,
    )
    payload_previo = _payload_desde_bd(operacion)
    form = None

    if request.method == "POST":
        form = InstalacionMasivaForm(
            request.POST, request.FILES,
            tecnico=operacion.tecnico, operacion=operacion,
        )
        previo = _previo_desde_post(request)
        if previo is not None:
            payload_previo = previo

        if form.is_valid():
            d = form.cleaned_data
            tipo, estado = d["tipo_operacion"], d["estado"]
            instala = tipo.instala(estado)
            pide_ivt = tipo.pide_ivt(estado)
            actividad = d.get("actividad")
            pruebas_min = bool(actividad and actividad.sin_material)

            # Capturar los valores originales ANTES de actualizar.
            antes = {
                "orden": operacion.numero_orden,
                "estado": operacion.estado,
                "tipo": operacion.tipo_operacion.nombre,
                "cuenta": operacion.numero_cuenta_contrato,
            }

            try:
                payload = _leer_payload(request) if instala else []
                if instala and not payload and not pruebas_min:     # <-- cambia
                    raise services.ErrorInventario(
                        "Agregue al menos un material o serial para instalar, "
                        "o marque «Pruebas mínimas»."
                    )

                with transaction.atomic():
                    operacion = services.actualizar_operacion(
                        operacion=operacion,
                        numero_orden=d["numero_orden"],
                        cuenta_contrato=d["numero_cuenta_contrato"],
                        tipo=tipo,
                        actividad=form.cleaned_data.get("actividad"),
                        estado=estado,
                        anomalia=d["anomalia"],
                        observaciones=d["observaciones"],
                        fecha=d["fecha_instalacion"],
                        archivo=d.get("archivo_soporte"),
                    )
                    _fijar_actividad(operacion, d.get("actividad"))
                    novedades = services.sincronizar_materiales_operacion(
                        operacion=operacion,
                        payload=payload,
                        usuario=request.user,
                    )
                    _fijar_pruebas_minimas(operacion, pruebas_min)

                    ivt_numero = str(d.get("numero_ivt") or "").strip()
                    if pide_ivt and ivt_numero:
                        n_ivt = services.vincular_ivt_o_reportar(
                            numero=ivt_numero,
                            operacion=operacion,
                            tecnico=operacion.tecnico,
                            usuario=request.user,
                        )
                        if n_ivt:
                            novedades.append(n_ivt)
                    else:
                        services.liberar_ivt_operacion(
                            operacion=operacion,
                            usuario=request.user,
                            motivo="IVT quitado al editar la orden",
                        )

                    services_sap.reconciliar_ordenes_seguro(antes["orden"], operacion.numero_orden)

            except services.ErrorInventario as e:
                operacion.refresh_from_db()
                messages.error(request, str(e))

            else:
                invalidar_burbuja_sin_ods()
                # Se registra siempre que la actualización haya sido exitosa.
                registrar(
                    request,
                    RegistroActividad.Accion.ORDEN_EDITADA,
                    operacion.numero_orden,
                    detalle=d["observaciones"][:300],
                    tecnico=operacion.tecnico,
                    datos={
                        "antes": antes,
                        "despues": {
                            "orden": operacion.numero_orden,
                            "estado": operacion.estado,
                            "tipo": operacion.tipo_operacion.nombre,
                            "cuenta": operacion.numero_cuenta_contrato,
                        },
                        "novedades": len(novedades),
                    },
                )

                if novedades:
                    messages.warning(
                        request,
                        f"Orden actualizada con {len(novedades)} novedad(es) "
                        "pendiente(s) de revisar.",
                    )
                else:
                    messages.success(request, "Orden actualizada.")

                return redirect("operaciones:detalle", pk=operacion.pk)

        else:
            messages.error(request, "Revise los campos señalados.")

    pend_cantidad, pend_seriales = _datos_pendientes_tecnico(
        operacion.tecnico, operacion=operacion
    )
    ivt_actual = operacion.ivts.filter(
        estado=IVT.Estado.INSTALADO
    ).first()

    if form is None:
        form = InstalacionMasivaForm(
            tecnico=operacion.tecnico,
            operacion=operacion,
            initial={
                "numero_orden": operacion.numero_orden,
                "numero_cuenta_contrato": operacion.numero_cuenta_contrato,
                "tipo_operacion": operacion.tipo_operacion_id,
                "actividad": operacion.actividad_id,
                "estado": operacion.estado,
                "anomalia": operacion.anomalia_id,
                "pruebas_minimas": (operacion.datos_origen or {}).get("pruebas_minimas", False),
                "observaciones": operacion.observaciones,
                "fecha_instalacion": (
                    operacion.fecha_ejecucion or operacion.fecha_operacion
                ),
                "numero_ivt": ivt_actual.numero if ivt_actual else "",
            },
        )

    context = {
        "operacion": operacion,
        "tecnico": operacion.tecnico,
        "payload_previo": payload_previo,
        "modo_edicion": True,
        "materiales_por_ods": services.materiales_por_ods_json(),
        "pend_cantidad": pend_cantidad,
        "pend_seriales": pend_seriales,
        "reglas_categoria": services.reglas_categoria_json(),
        "productos_serializados": Producto.objects.filter(
            estado=True,
            tipo_inventario=Producto.TipoInventario.SERIALIZADO,
            requiere_numero_serie=True,
        ).select_related("categoria").order_by("nombre", "medida"),
        "cancelar_url": reverse(
            "operaciones:detalle", kwargs={"pk": operacion.pk}
        ),
        "tipos_inconsistencia": dict(Inconsistencia.Tipo.choices),
        "estados_instalan": sorted(
            e.value for e in Operacion.ESTADOS_QUE_INSTALAN
        ),
        "form": form,
    }
    context.update(contexto_tipos())
    return render(request, "operaciones/registrar_operacion.html", context)