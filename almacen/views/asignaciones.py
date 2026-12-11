from django.urls import reverse_lazy
from django.contrib.auth import get_user_model
from collections import OrderedDict
from django.shortcuts import get_object_or_404, redirect
from operaciones.models import UnidadSerializada, RegistroActividad
from django.utils import timezone
from django.db import transaction
from operaciones.actividad import registrar
from django.contrib import messages
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import TemplateView, FormView, UpdateView
from usuarios.roles import ROLES_DIGITADOR, ROLES_ALMACEN
from ..selectors import _obtener_contexto_asignaciones, tecnicos_queryset
from .mixins import FormPageMixin
from ..forms import AsignacionForm
from .. import services
from ..models import EntregaItem, EntregaMaterial, Asignacion

User = get_user_model()

class AsignacionListView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_DIGITADOR
    template_name = "almacen/asignacion_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx.update(_obtener_contexto_asignaciones(self.request))

        ctx["tecnicos_lista"] = tecnicos_queryset()
        return ctx

# ============================================================
# ASIGNACIONES · CREAR
# ============================================================
@method_decorator(never_cache, name="dispatch")
class AsignacionCreateView(FormPageMixin, RolRequeridoMixin, FormView):
    roles_permitidos = ROLES_ALMACEN
    form_class = AsignacionForm
    template_name = "almacen/asignacion_form.html"

    success_url = reverse_lazy("almacen:asignaciones")
    cancel_url = reverse_lazy("almacen:asignaciones")

    titulo = "Nueva asignación"
    boton = "Entregar al técnico"
    subtitulo = (
        "Entrega de material o de una unidad serializada a un técnico."
    )

    def form_valid(self, form):
        d = form.cleaned_data

        try:
            services.asignar(
                producto=d["producto"],
                tecnico=d["tecnico"],
                usuario=self.request.user,
                cantidad=d["cantidad"],
                unidad=d.get("unidad"),
                fecha=d["fecha_asignacion"],
                observaciones=d["observaciones"],
            )
        except services.ErrorInventario as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)

        registrar(
            self.request,
            RegistroActividad.Accion.ENTREGA,
            d["producto"].nombre_completo,
            tecnico=d["tecnico"],
            detalle=d["observaciones"][:300],
            datos={
                "cantidad": d["cantidad"],
                "unidad": (
                    d["unidad"].numero_serie or d["unidad"].codigo
                    if d.get("unidad") else None
                ),
            },
        )

        messages.success(self.request, "Asignación registrada.")
        return super().form_valid(form)

# ============================================================
# ASIGNACIONES · EDITAR
# ============================================================

class AsignacionUpdateView(
    FormPageMixin,
    RolRequeridoMixin,
    UpdateView
):
    roles_permitidos = ROLES_ALMACEN

    model = Asignacion
    form_class = AsignacionForm
    template_name = "almacen/asignacion_form.html"

    titulo = "Editar asignación"
    boton = "Guardar cambios"

    def get_queryset(self):
        return Asignacion.objects.select_related(
            "tecnico",
            "producto",
            "unidad_serializada",
        )

    def get_success_url(self):
        return reverse_lazy("almacen:asignaciones")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx["subtitulo"] = (
            f"Modificar asignación de {self.object.tecnico}"
        )

        ctx["cancel_url"] = self.get_success_url()

        return ctx

    def form_valid(self, form):
        messages.success(
            self.request,
            "Asignación actualizada correctamente."
        )
        return super().form_valid(form)

# ============================================================
# DEVOLVER ASIGNACIÓN
# ============================================================
@method_decorator(never_cache, name="dispatch")
class TecnicoDevolverView(RolRequeridoMixin, TemplateView):

    roles_permitidos = ROLES_ALMACEN
    template_name = "almacen/tecnico_devolver.html"

    # ==========================================================
    # CARGAR ASIGNACIONES PENDIENTES DEL TÉCNICO
    # ==========================================================

    def _cargar(self):

        self.tecnico = get_object_or_404(
            User,
            pk=self.kwargs["pk"],
            rol="TECNICO"
        )

        pend = (
            Asignacion.objects
            .filter(
                tecnico=self.tecnico,
                estado=Asignacion.Estado.ASIGNADA
            )
            .select_related("producto", "unidad_serializada")
            .order_by("producto__nombre", "producto__medida", "id")
        )

        self.grupos = OrderedDict()
        self.seriales = []

        for a in pend:

            if a.cantidad_pendiente <= 0:
                continue

            # SOLAMENTE PRODUCTOS SERIALIZADOS (MEDIDORES)
            if (
                a.producto.tipo_inventario
                == a.producto.TipoInventario.SERIALIZADO
            ):

                self.seriales.append(a)

            # REGULADORES, VÁLVULAS Y DEMÁS PRODUCTOS POR CANTIDAD
            else:

                g = self.grupos.setdefault(
                    a.producto_id,
                    {
                        "producto": a.producto,
                        "pendiente": 0,
                    }
                )

                g["pendiente"] += a.cantidad_pendiente

    # ==========================================================
    # CONSTRUIR CONTEXTO
    # ==========================================================

    def get_context_data(self, **kwargs):

        ctx = super().get_context_data(**kwargs)

        errores_celdas = kwargs.get("errores_celdas", {})
        valores_post = kwargs.get("valores_post", {})

        self._cargar()

        grupos = list(self.grupos.values())

        # ------------------------------------------------------
        # MATERIALES POR CANTIDAD
        # ------------------------------------------------------

        for g in grupos:

            pid = g["producto"].pk

            g["error_disponible"] = errores_celdas.get(
                f"disp_{pid}", []
            )

            g["error_danado"] = errores_celdas.get(
                f"dan_{pid}", []
            )

            g["valor_disponible"] = valores_post.get(
                f"disp_{pid}", "0"
            )

            g["valor_danado"] = valores_post.get(
                f"dan_{pid}", "0"
            )

        # ------------------------------------------------------
        # UNIDADES SERIALIZADAS
        # ------------------------------------------------------

        for a in self.seriales:

            a.error_estado = errores_celdas.get(
                f"estado_ser_{a.pk}", []
            )

            a.valor_estado = valores_post.get(
                f"estado_ser_{a.pk}", "DISPONIBLE"
            )

            a.seleccionado = (
                valores_post.get(f"ser_{a.pk}") == "1"
            )

        # ------------------------------------------------------
        # CONTEXTO GENERAL
        # ------------------------------------------------------

        ctx.update(
            tecnico=self.tecnico,
            grupos=grupos,
            seriales=self.seriales,

            error_observacion=errores_celdas.get(
                "observacion", []
            ),

            valor_observacion=valores_post.get(
                "observacion", ""
            ),

            valores_post=valores_post,
            ivt_rangos=getattr(self, "ivt_rangos", []),
            ivt_filas=kwargs.get("ivt_filas", []),
            error_ivt=errores_celdas.get("ivt", []),
        )

        return ctx

    # ==========================================================
    # PROCESAR DEVOLUCIÓN
    # ==========================================================

    def post(self, request, *args, **kwargs):

        self._cargar()

        # IMPORTANTE:
        # Los grupos deben definirse dentro de POST.
        grupos = list(self.grupos.values())

        obs = request.POST.get(
            "observacion", ""
        ).strip()

        errores = []
        errores_celdas = {}

        por_serial = []
        por_cantidad = []

        valores_post = request.POST.dict()

        # ------------------------------------------------------
        # FUNCIÓN PARA REGISTRAR ERRORES POR CAMPO
        # ------------------------------------------------------

        def error_celda(campo, mensaje):

            errores_celdas.setdefault(
                campo, []
            ).append(mensaje)

        # ======================================================
        # 1. VALIDAR OBSERVACIÓN
        # ======================================================

        if not obs:

            error_celda(
                "observacion",
                "La observación es obligatoria."
            )

        elif len(obs) < 5:

            error_celda(
                "observacion",
                "La observación debe contener al menos 5 caracteres."
            )

        # ======================================================
        # 2. VALIDAR UNIDADES CON CÓDIGO INDIVIDUAL
        # ======================================================

        for a in self.seriales:

            if request.POST.get(f"ser_{a.pk}") != "1":
                continue

            campo_estado = f"estado_ser_{a.pk}"

            estado = request.POST.get(
                campo_estado, ""
            )

            if estado not in (
                UnidadSerializada.Estado.DISPONIBLE,
                UnidadSerializada.Estado.DAÑADO,
            ):

                codigo = (
                    a.unidad_serializada.codigo
                    if a.unidad_serializada
                    else f"Asignación {a.pk}"
                )

                error_celda(
                    campo_estado,
                    f"Selecciona un estado válido para {codigo}."
                )

                continue

            por_serial.append((a, estado))

        # ======================================================
        # 3. VALIDAR MATERIALES POR CANTIDAD
        # ======================================================

        materiales_sin_cantidad = []

        for g in grupos:

            producto = g["producto"]
            pendiente = int(g["pendiente"] or 0)

            nombre = getattr(
                producto,
                "nombre_completo",
                str(producto)
            )

            campo_disponible = f"disp_{producto.pk}"
            campo_danado = f"dan_{producto.pk}"

            # --------------------------------------------------
            # LEER VALORES DEL FORMULARIO
            # --------------------------------------------------

            raw_disponible = request.POST.get(
                campo_disponible, "0"
            ).strip()

            raw_danado = request.POST.get(
                campo_danado, "0"
            ).strip()

            # --------------------------------------------------
            # VALIDAR DISPONIBLE
            # --------------------------------------------------

            try:

                disponible = int(raw_disponible or 0)

            except (TypeError, ValueError):

                error_celda(
                    campo_disponible,
                    f'{nombre}: "{raw_disponible}" no es una cantidad válida. '
                    "Ingresa un número entero, por ejemplo: 0, 1, 2 o 3."
                )

                continue

            # --------------------------------------------------
            # VALIDAR DAÑADO
            # --------------------------------------------------

            try:

                danado = int(raw_danado or 0)

            except (TypeError, ValueError):

                error_celda(
                    campo_danado,
                    f'{nombre}: "{raw_danado}" no es una cantidad válida. '
                    "Ingresa un número entero, por ejemplo: 0, 1, 2 o 3."
                )

                continue

            # --------------------------------------------------
            # VALIDAR NÚMEROS NEGATIVOS
            # --------------------------------------------------

            cantidad_negativa = False

            if disponible < 0:

                error_celda(
                    campo_disponible,
                    f"{nombre}: la cantidad disponible no puede ser negativa."
                )

                cantidad_negativa = True

            if danado < 0:

                error_celda(
                    campo_danado,
                    f"{nombre}: la cantidad dañada no puede ser negativa."
                )

                cantidad_negativa = True

            if cantidad_negativa:
                continue

            # --------------------------------------------------
            # VALIDAR CANTIDAD MÁXIMA PENDIENTE
            # --------------------------------------------------

            total_producto = disponible + danado

            if total_producto > pendiente:

                mensaje = (
                    f"{nombre}: ingresaste {total_producto} unidades "
                    f"({disponible} disponibles y {danado} dañadas), "
                    f"pero solamente tienes {pendiente} pendientes. "
                    f"Debes ingresar una cantidad igual o inferior a "
                    f"{pendiente}."
                )

                # Mostrar el error en los campos que tienen cantidad.
                if disponible > 0:
                    error_celda(
                        campo_disponible,
                        mensaje
                    )

                if danado > 0:
                    error_celda(
                        campo_danado,
                        mensaje
                    )

                continue

            # --------------------------------------------------
            # IDENTIFICAR MATERIALES SIN CANTIDAD
            # --------------------------------------------------

            if total_producto == 0:

                materiales_sin_cantidad.append(
                    f"{nombre} (pendiente: {pendiente})"
                )

                continue

            # --------------------------------------------------
            # AGREGAR CANTIDADES VÁLIDAS
            # --------------------------------------------------

            if disponible > 0:

                por_cantidad.append((
                    producto,
                    disponible,
                    UnidadSerializada.Estado.DISPONIBLE,
                ))

            if danado > 0:

                por_cantidad.append((
                    producto,
                    danado,
                    UnidadSerializada.Estado.DAÑADO,
                ))
    
        # ======================================================
        # 3b. VALIDAR RANGOS DE IVT
        # ======================================================

        filas_ivt = []   # lo escrito, para repintar si hay error
        por_ivt = []     # (inicial, final, estado) válidos

        for ini_raw, fin_raw, est in zip(
            request.POST.getlist("ivt_ini"),
            request.POST.getlist("ivt_fin"),
            request.POST.getlist("ivt_estado"),
        ):
            ini_raw, fin_raw = ini_raw.strip(), fin_raw.strip()
            if not ini_raw and not fin_raw:
                continue

            filas_ivt.append({"ini": ini_raw, "fin": fin_raw, "estado": est})

            try:
                ini = int(ini_raw)
                fin = int(fin_raw or ini_raw)   # solo "desde" = un único IVT
            except ValueError:
                error_celda("ivt", f'IVT "{ini_raw}" - "{fin_raw}": no es un rango válido.')
                continue

            if ini < 1 or fin < ini:
                error_celda("ivt", f"IVT {ini_raw}-{fin_raw}: el final debe ser mayor o igual al inicial.")
                continue

            if est not in ("DISPONIBLE", "ANULADO", "PERDIDO"):
                error_celda("ivt", f"IVT {ini:05d}-{fin:05d}: seleccione cómo regresa.")
                continue

            por_ivt.append((ini, fin, est))

        ordenados = sorted(por_ivt)
        for (_, f1, _), (i2, _, _) in zip(ordenados, ordenados[1:]):
            if i2 <= f1:
                error_celda("ivt", "Hay rangos de IVT que se cruzan entre sí.")
                break

        # ======================================================
        # 4. CALCULAR TOTAL SOLICITADO
        # ======================================================

        total_solicitado = (
            len(por_serial)
            + sum(
                cantidad
                for producto, cantidad, estado in por_cantidad
            )
        )

        # ======================================================
        # 5. VALIDAR QUE SE HAYA SELECCIONADO ALGÚN MATERIAL
        # ======================================================

        if total_solicitado == 0 and not errores_celdas:

            if materiales_sin_cantidad:

                detalle = "; ".join(
                    materiales_sin_cantidad
                )

                mensaje = (
                    "No has indicado cantidades para devolver. "
                    f"Los materiales pendientes son: {detalle}. "
                    "Ingresa una cantidad mayor que cero en Disponible "
                    "o Dañado, o selecciona una unidad con código individual."
                )

                errores.append(mensaje)

                # También señalar los campos que debe completar.
                for g in grupos:

                    pid = g["producto"].pk

                    error_celda(
                        f"disp_{pid}",
                        "Ingresa una cantidad mayor que cero en Disponible "
                        "o Dañado para devolver este material."
                    )

            else:

                errores.append(
                    "No has seleccionado ninguna unidad para devolver. "
                    "Selecciona una unidad con código individual "
                    "o ingresa una cantidad mayor que cero."
                )

        # ======================================================
        # 6. IMPEDIR DEVOLUCIONES SI EXISTEN ERRORES
        # ======================================================

        if errores_celdas or errores:

            for mensaje in errores:
                messages.error(request, mensaje)

            if errores_celdas:

                messages.error(
                    request,
                    "No se registró ninguna devolución. "
                    "Revisa los campos señalados y corrige los errores."
                )

            return self.render_to_response(
                self.get_context_data(
                    errores_celdas=errores_celdas,
                    valores_post=valores_post,
                    ivt_filas=filas_ivt,
                )
            )

        
        # ======================================================
        # 7. REGISTRAR DEVOLUCIÓN Y GENERAR COMPROBANTE
        # ======================================================

        try:
            with transaction.atomic():

                # Crear el documento de devolución.
                documento = EntregaMaterial.objects.create(
                    tipo=EntregaMaterial.Tipo.DEVOLUCION,
                    tecnico=self.tecnico,
                    entregado_por=request.user,
                    fecha=timezone.localdate(),
                    observaciones=obs,
                )

                # ----------------------------------------------
                # UNIDADES CON CÓDIGO INDIVIDUAL
                # ----------------------------------------------

                for a, estado in por_serial:

                    devuelta = services.devolver(
                        asignacion=a,
                        usuario=request.user,
                        observacion=obs,
                        estado_retorno=estado,
                    )

                    unidad = devuelta.unidad_serializada

                    EntregaItem.objects.create(
                        entrega=documento,
                        producto=devuelta.producto,
                        unidad=unidad,
                        asignacion=devuelta,
                        serial=(
                            getattr(unidad, "numero_serie", "") or unidad.codigo
                        ),
                        cantidad=1,
                        estado_retorno=estado,
                        observacion=obs,
                    )

                # ----------------------------------------------
                # MATERIALES POR CANTIDAD
                # ----------------------------------------------

                for producto, cantidad, estado in por_cantidad:

                    detalles = []

                    services.devolver_cantidad(
                        tecnico=self.tecnico,
                        producto=producto,
                        cantidad=cantidad,
                        usuario=request.user,
                        observacion=obs,
                        estado_retorno=estado,
                        detalle_devoluciones=detalles,
                    )

                    # Cada bloque devuelto queda registrado
                    # con su asignación correspondiente.
                    for detalle in detalles:

                        EntregaItem.objects.create(
                            entrega=documento,
                            producto=detalle["producto"],
                            asignacion=detalle["asignacion"],
                            cantidad=detalle["cantidad"],
                            estado_retorno=estado,
                            observacion=obs,
                        )
                        
                                # ----------------------------------------------
                # IVT POR RANGO
                # ----------------------------------------------

                for ini, fin, estado in por_ivt:

                    total = services.devolver_ivt_rango(
                        tecnico=self.tecnico,
                        inicial=ini,
                        final=fin,
                        usuario=request.user,
                        estado_retorno=estado,
                        observacion=obs,
                    )

                    EntregaItem.objects.create(
                        entrega=documento,
                        producto=None,
                        ivt_inicial=ini,
                        ivt_final=fin,
                        serial=f"{ini:05d}-{fin:05d}",
                        cantidad=total,
                        estado_retorno=estado,
                        observacion=obs,
                    )

        except services.ErrorInventario as e:

            messages.error(
                request,
                f"No se pudo registrar la devolución: {e}"
            )

            return self.render_to_response(
                self.get_context_data(
                    errores_celdas=errores_celdas,
                    valores_post=valores_post,
                )
            )

        total_devuelto = total_solicitado

        registrar(
            request, RegistroActividad.Accion.DEVOLUCION, documento.codigo,
            tecnico=self.tecnico,
            detalle=obs[:300],
            datos={"piezas": total_devuelto},
        )

        messages.success(
            request,
            f"Devolución registrada correctamente: "
            f"{total_devuelto} pieza(s)."
        )

        return redirect("almacen:entrega_detalle", documento.pk)
