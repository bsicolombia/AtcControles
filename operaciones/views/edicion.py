from django.db import transaction
import json
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
import logging
from .. import services_sap
from . import registrar
from django.core.exceptions import ValidationError
from django.http import HttpResponseRedirect
from almacen import services as services_inventario
from django.urls import reverse, reverse_lazy
from almacen.views.mixins import FormPageMixin
from almacen.models import Asignacion,Inconsistencia, Producto
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import UpdateView, View
from usuarios.roles import COORDINADOR, ADMINISTRADOR
from ..models import Operacion, contexto_tipos, RegistroActividad
from ..forms import OperacionEditarForm

class OperacionUpdateView(
    FormPageMixin,
    RolRequeridoMixin,
    UpdateView,
):
    roles_permitidos = (ADMINISTRADOR, COORDINADOR)

    model = Operacion
    form_class = OperacionEditarForm
    template_name = "almacen/asignacion_instalar.html"

    titulo = "Editar operación"
    boton = "Guardar cambios"
    


    def get_queryset(self):
        return (
            Operacion.objects
            .select_related(
                "tecnico",
                "anomalia",
            )
            .prefetch_related(
                "materiales__producto",
                "materiales__unidad_serializada",
                "materiales__tecnico",
            )
        )

    def form_valid(self, form):
        try:
            # ---- validar payload ----
            try:
                payload = json.loads(self.request.POST.get("payload", "[]"))
            except json.JSONDecodeError:
                raise ValidationError("Los materiales enviados no tienen un formato JSON válido.")
            if not isinstance(payload, list) or not all(isinstance(i, dict) for i in payload):
                raise ValidationError("El formato de materiales no es válido.")

            # Normaliza "producto"/"unidades" -> "producto_id"/"seriales"
            normalizado = []
            for item in payload:
                seriales = item.get("seriales")
                if seriales is None:
                    seriales = [
                        (u.get("serial") if isinstance(u, dict) else u)
                        for u in (item.get("unidades") or [])
                    ]
                normalizado.append({
                    "producto_id": item.get("producto_id", item.get("producto")),
                    "seriales": seriales,
                    "cantidad": item.get("cantidad") or 0,
                })
            payload = normalizado

            
            with transaction.atomic():
                # Bloquear y obtener los datos anteriores
                antes = (
                    Operacion.objects
                    .select_for_update()
                    .filter(pk=self.get_object().pk)
                    .values(
                        "numero_orden",
                        "estado",
                        "numero_cuenta_contrato",
                        "tipo_operacion__nombre",
                    )
                    .first()
                )

                # Guardar los cambios
                self.object = form.save()

                tipo = self.object.tipo_operacion
                estado = self.object.estado
                instala = tipo.instala(estado)
                pide_ivt = tipo.pide_ivt(estado)

                if not instala:
                    payload = []

                if pide_ivt:
                    services_inventario.vincular_ivt_o_reportar(
                        numero=form.cleaned_data.get("numero_ivt"),
                        operacion=self.object,
                        tecnico=self.object.tecnico,
                        usuario=self.request.user,
                    )
                else:
                    services_inventario.liberar_ivt_operacion(
                        operacion=self.object,
                        usuario=self.request.user,
                        motivo="La orden no requiere IVT con este tipo/estado",
                    )

                services_inventario.sincronizar_materiales_operacion(
                    operacion=self.object,
                    payload=payload,
                    usuario=self.request.user,
                )

            # Fuera de transaction.atomic()
            registrar(
                self.request,
                RegistroActividad.Accion.ORDEN_EDITADA,
                self.object.numero_orden,
                detalle=f"Edición de orden {self.object.numero_orden}",
                tecnico=self.object.tecnico,
                datos={
                    "antes": {
                        "numero_orden": antes["numero_orden"],
                        "estado": antes["estado"],
                        "numero_cuenta_contrato": antes["numero_cuenta_contrato"],
                        "tipo": antes["tipo_operacion__nombre"],
                    },
                    "despues": {
                        "numero_orden": self.object.numero_orden,
                        "estado": self.object.estado,
                        "numero_cuenta_contrato": self.object.numero_cuenta_contrato,
                        "tipo": self.object.tipo_operacion.nombre,
                    },
                    "usuario": self.request.user.username,
                    "ivt": str(form.cleaned_data.get("numero_ivt") or ""),
                    "materiales": len(payload),
                },
            )

            payload = normalizado
            logging.getLogger(__name__).warning("PAYLOAD orden %s: %s", self.get_object().numero_orden, payload)
            novedades = services_inventario.sincronizar_materiales_operacion(
                    operacion=self.object, payload=payload, usuario=self.request.user,
                )
            logging.getLogger(__name__).warning("NOVEDADES creadas: %s", len(novedades or []))
            services_sap.reconciliar_ordenes_seguro(antes["numero_orden"], self.object.numero_orden)

            messages.success(
                self.request,
                "La operación y sus materiales fueron actualizados correctamente.",
            )
            return HttpResponseRedirect(self.get_success_url())


        except (ValidationError, ValueError, TypeError,
                services_inventario.ErrorInventario) as exc:
            logging.getLogger(__name__).warning("Error validando operación: %s", exc)
            form.add_error(None, "; ".join(getattr(exc, "messages", [str(exc)])))
            return self.form_invalid(form)

        except Exception as exc:
            logging.getLogger(__name__).exception("Error actualizando operación y materiales.")
            form.add_error(
                None,
                f"No fue posible actualizar la operación ({type(exc).__name__}: {exc}). "
                "No se confirmaron los cambios de inventario.",
            )
            return self.form_invalid(form)

    # --------------------------------------------------------
    # MATERIALES PENDIENTES DEL TÉCNICO
    # --------------------------------------------------------

    def _datos_pendientes(self):

        tecnico = self.object.tecnico

        pendientes = (
            Asignacion.objects
            .filter(
                tecnico=tecnico,
                estado=Asignacion.Estado.ASIGNADA,
            )
            .select_related(
                "producto",
                "unidad_serializada",
                "operacion",
            )
            .order_by(
                "producto__nombre",
                "producto__medida",
                "id",
            )
        )

        cantidades = {}
        seriales = []

        for asignacion in pendientes:

            if asignacion.cantidad_pendiente <= 0:
                continue

            if asignacion.unidad_serializada_id:

                unidad = asignacion.unidad_serializada

                seriales.append({
                    "id": unidad.pk,
                    "serial": (
                        unidad.numero_serie
                        or unidad.codigo
                    ),
                    "codigo": unidad.codigo,
                    "producto": asignacion.producto_id,
                    "nombre": asignacion.producto.nombre_completo,
                })

            else:

                cantidades[asignacion.producto_id] = (
                    cantidades.get(
                        asignacion.producto_id,
                        0,
                    )
                    + asignacion.cantidad_pendiente
                )

        # Al editar: lo ya instalado en ESTA orden cuenta como disponible,
        # si no, el JS lo marca como "sin asignación previa".
        if self.object and self.object.pk:
            ya_instalado = (
                self.object.materiales
                .filter(
                    estado=Asignacion.Estado.INSTALADA,
                    unidad_serializada__isnull=True,
                )
            )
            for m in ya_instalado:
                cantidades[m.producto_id] = (
                    cantidades.get(m.producto_id, 0) + m.cantidad
                )

        pend_cantidad = [
            {
                "id": producto.pk,
                "codigo": producto.codigo_producto or "",
                "nombre": producto.nombre_completo,
                "pendiente": cantidades.get(producto.pk, 0),
            }
            for producto in Producto.objects.filter(
                estado=True,
                tipo_inventario=Producto.TipoInventario.CANTIDAD,
            ).order_by(
                "nombre",
                "medida",
            )
        ]
        

        return pend_cantidad, seriales

    # --------------------------------------------------------
    # MATERIALES EXISTENTES
    # --------------------------------------------------------

    def _payload_existente(self):
        agrupados = {}

        def grupo(producto, serializado):
            return agrupados.setdefault(
                (producto.pk, serializado),
                {
                    "producto": producto.pk,
                    "nombre": producto.nombre_completo,
                    "serializado": serializado,
                    "cantidad": 0,
                    "unidades": [],
                },
            )

        # Lo que realmente quedó instalado en la orden
        instalados = (
            self.object.materiales
            .filter(estado=Asignacion.Estado.INSTALADA)
            .select_related("producto", "unidad_serializada")
            .order_by("producto__nombre", "pk")
        )
        for m in instalados:
            if m.unidad_serializada_id:
                u = m.unidad_serializada
                grupo(m.producto, True)["unidades"].append({
                    "id": u.pk,
                    "serial": u.numero_serie or u.codigo,
                })
            else:
                grupo(m.producto, False)["cantidad"] += m.cantidad

        # Lo que se reportó pero no se instaló (inconsistencias abiertas)
        reportadas = (
            Inconsistencia.objects
            .filter(
                operacion=self.object,
                estado=Inconsistencia.Estado.PENDIENTE,
                instalado=False,
                producto__isnull=False,
            )
            .select_related("producto", "unidad_serializada")
        )
        for i in reportadas:
            if i.unidad_serializada_id or i.serial_reportado:
                serial = i.serial_reportado or i.unidad_serializada.codigo
                grupo(i.producto, True)["unidades"].append({
                    "id": i.unidad_serializada_id,
                    "serial": serial,
                    "tipo": i.tipo,
                    "instala": False,
                    "aviso": i.detalle,
                })
            else:
                grupo(i.producto, False)["cantidad"] += i.cantidad

        return list(agrupados.values())

    # --------------------------------------------------------
    # CONTEXTO
    # --------------------------------------------------------

    def get_context_data(self, **kwargs):

        ctx = super().get_context_data(**kwargs)

        operacion = self.object

        pend_cantidad, pend_seriales = self._datos_pendientes()

        ctx.update({
            "operacion": operacion,
            "tecnico": operacion.tecnico,
            "payload_previo": self._payload_existente(),
            "pend_cantidad": pend_cantidad,
            "pend_seriales": pend_seriales,

            "productos_serializados": Producto.objects.filter(
                estado=True,
                tipo_inventario=Producto.TipoInventario.SERIALIZADO,
            ).order_by("nombre", "medida"),

            "estados_instalan": sorted(
                estado.value for estado in Operacion.ESTADOS_QUE_INSTALAN
            ),

            "tipos_inconsistencia": dict(
                Inconsistencia.Tipo.choices
            ),

            "instalaciones": operacion.materiales.select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            ),

            "cancel_url": reverse_lazy("operaciones:consulta_orden"),
            "modo_edicion": True,
        })

        ctx.update(contexto_tipos())

        return ctx

    def get_success_url(self):

        return reverse_lazy(
            "operaciones:consulta_orden"
        )

class OperacionReabrirView(RolRequeridoMixin, View):
    roles_permitidos = (ADMINISTRADOR, COORDINADOR)

    def post(self, request, pk):
        operacion = get_object_or_404(
            Operacion.objects.select_related("usuario", "tecnico", "tipo_operacion"), pk=pk)
        resumen = {"digitada_por": str(operacion.usuario), "origen": operacion.origen,
                   "estado": operacion.estado, "tipo": operacion.tipo_operacion.nombre,
                   "fecha_registro": operacion.fecha_creacion.strftime("%d/%m/%Y %H:%M")}
        tecnico = operacion.tecnico
        try:
            numero = services_inventario.reabrir_operacion(operacion=operacion, usuario=request.user)
            registrar(request, RegistroActividad.Accion.ORDEN_REACTIVADA, numero,
                      detalle=request.POST.get("motivo", "")[:300], tecnico=tecnico, datos=resumen)
            messages.success(request, f"Orden {numero} reabierta: ...")
            services_sap.reconciliar_ordenes_seguro(numero)
        except services_inventario.ErrorInventario as exc:
            messages.error(request, str(exc))
        return redirect("operaciones:consulta_orden")