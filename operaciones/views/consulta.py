from django.utils import timezone
from django.utils.dateparse import parse_date
import os
from django.http import FileResponse
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.db.models import Count
from .resumen_tipos import agregar_tipos_resumen, ESTADOS_EJECUTADA, contadores_tipos, ESTADOS_NO_EJECUTADA, _etiquetas_tipos
from ..resumen import url_con, resumen_ejecucion, MESES
from django.urls import reverse, reverse_lazy
from .. import services_sap
from operaciones.models import RegistroSAP, Operacion, TipoOperacion, Anomalia, RegistroActividad
from almacen.models import UnidadSerializada, Inconsistencia, Asignacion
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import TemplateView, View
from usuarios.roles import ROLES_ALMACEN, ROLES_DIGITADOR, ADMINISTRADOR, COORDINADOR
from django.db.models import Q
from django.contrib.auth import get_user_model


User = get_user_model()

class ConsultaOrdenView(RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_DIGITADOR
    template_name = "operaciones/consulta_orden.html"

    @staticmethod
    def _n(valor):
        return str(valor or "").strip().upper()

    @staticmethod
    def _filtrar(qs, q, estado, tipo, tecnico, anomalia):
        """Búsqueda, estado, tipo, técnico y anomalía. NO toca fechas."""
        if q:
            qs = qs.filter(
                Q(numero_orden__icontains=q)
                | Q(numero_cuenta_contrato__icontains=q)
            )

        if estado:
            qs = qs.filter(estado=estado)

        if tipo.isdigit():
            qs = qs.filter(tipo_operacion_id=int(tipo))

        if tecnico.isdigit():
            qs = qs.filter(tecnico_id=int(tecnico))

        if anomalia.isdigit():
            qs = qs.filter(anomalia_id=int(anomalia))

        return qs

    # ---------- detalle de una orden ----------
    def _detalle(self, ctx, operacion):
        OK = RegistroSAP.Estado.OK
        IGN = RegistroSAP.Estado.IGNORADO

        registros = list(
            RegistroSAP.objects
            .filter(
                Q(numero_orden=operacion.numero_orden)
                | Q(operacion=operacion),
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
            )
            .exclude(estado=IGN)
            .select_related(
                "carga",
                "producto",
                "operacion",
                "tecnico",
                "unidad_serializada",
            )
            .order_by("-carga__fecha", "-fila", "-pk")
            .distinct()
        )

        por_serie, por_unidad, por_producto = {}, {}, {}

        def guardar(indice, clave, r):
            """Un OK siempre gana; entre iguales gana el más reciente."""
            actual = indice.get(clave)

            if actual is None or (
                actual.estado != OK and r.estado == OK
            ):
                indice[clave] = r

        for r in registros:
            if r.numero_serie:
                guardar(por_serie, self._n(r.numero_serie), r)

            if r.codigo_unidad:
                guardar(por_unidad, self._n(r.codigo_unidad), r)

            if r.codigo_producto:
                guardar(por_producto, self._n(r.codigo_producto), r)

        materiales = list(
            operacion.materiales
            .exclude(estado=Asignacion.Estado.DEVUELTA)
            .select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            )
            .order_by("producto__nombre", "pk")
        )

        for m in materiales:
            u = (
                m.unidad_serializada
                if m.unidad_serializada_id
                else None
            )
            cod_prod = self._n(m.producto.codigo_producto)

            if u and u.numero_serie:
                # Medidor
                m.identificador_consulta = (
                    f"{u.numero_serie} / {m.producto.codigo_producto}"
                )
                m.tipo_identificador = "Serie / código de Material"

                m.sap = (
                    por_serie.get(self._n(u.numero_serie))
                    or por_unidad.get(self._n(u.codigo))
                    or por_producto.get(cod_prod)      # MB51 solo trae orden + material
                )

            elif u:
                # Regulador, válvula
                m.identificador_consulta = (
                    f"{u.codigo} / {m.producto.codigo_producto}"
                )
                m.tipo_identificador = "Código de unidad / Código de Material"

                m.sap = (
                    por_unidad.get(self._n(u.codigo))
                    or por_producto.get(cod_prod)      # MB51 solo trae orden + material
                )

            else:
                # Material por cantidad
                m.identificador_consulta = f"{m.producto.codigo_producto}"
                m.tipo_identificador = "Código de producto"

                m.sap = por_producto.get(cod_prod)

        inconsistencias = (
            Inconsistencia.objects
            .filter(operacion=operacion)
            .select_related(
                "producto",
                "unidad_serializada",
                "tecnico",
            )
            .order_by("estado", "-fecha")
        )

        # Historial de actividad de la orden
        historial = (
            RegistroActividad.objects
            .filter(
                referencia=operacion.numero_orden,
                accion__in=RegistroActividad.ACCIONES_ORDEN,
            )
            .select_related("usuario")
            .order_by("-fecha")
        )

        ctx.update(
            operacion=operacion,
            materiales=materiales,
            registros=registros,
            inconsistencias=inconsistencias,
            historial=historial,
        )

    # ---------- consulta por serie o código de unidad ----------
    def _bloques(self, q):
        bloques = []

        for u in (
            UnidadSerializada.objects
            .filter(
                Q(numero_serie__iexact=q)
                | Q(codigo__iexact=q)
            )
            .select_related("producto")
        ):
            filtro = Q(codigo_unidad=u.codigo)

            if u.numero_serie:
                filtro |= Q(numero_serie=u.numero_serie)

            bloques.append({
                "unidad": u,

                "asignaciones": (
                    u.asignaciones
                    .select_related("operacion", "tecnico")
                    .order_by("-id")
                ),

                "registros": (
                    RegistroSAP.objects
                    .filter(
                        filtro,
                        codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
                    )
                    .select_related("carga")
                    .order_by("-carga__fecha")
                ),
            })

        return bloques

    # ---------- contexto principal ----------
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        user = self.request.user
        ctx["puede_gestionar"] = (
            user.is_superuser
            or getattr(user, "rol", None) in (ADMINISTRADOR, COORDINADOR)
        )

        g = self.request.GET
        hoy = timezone.localdate()

        # Parámetros de búsqueda
        q = g.get("q", "").strip()
        estado = g.get("estado", "").strip()
        tipo = g.get("tipo", "").strip()
        tecnico = g.get("tecnico", "").strip()
        anomalia = g.get("anomalia", "").strip()
        detalle = g.get("detalle", "").strip()
        resultado = g.get("resultado", "").strip()

        # Nuevos filtros
        digitador = g.get("digitador", "").strip()
        origen = g.get("origen", "").strip()

        # Fechas
        anio_param = g.get("anio", "").strip()
        mes_param = g.get("mes", "").strip()
        fecha_param = g.get("fecha", "").strip()

        try:
            fecha_dt = (
                parse_date(fecha_param)
                if fecha_param
                else None
            )
        except ValueError:
            fecha_dt = None

        anio = (
            int(anio_param)
            if anio_param.isdigit()
            and 1900 <= int(anio_param) <= 2100
            else hoy.year
        )

        mes = (
            int(mes_param)
            if mes_param.isdigit()
            and 1 <= int(mes_param) <= 12
            else None
        )

        if fecha_dt:
            anio = fecha_dt.year
            mes = fecha_dt.month

        # Años disponibles
        anios_db = sorted(
            {
                d.year
                for d in Operacion.objects.dates(
                    "fecha_operacion",
                    "year",
                )
            },
            reverse=True,
        )

        if anio not in anios_db:
            anios_db.insert(0, anio)

        anios = [
            {
                "valor": a,
                "activo": a == anio,
                "url": url_con(
                    g,
                    anio=a,
                    mes=None,
                    fecha=None,
                ),
            }
            for a in anios_db
        ]

        # Contexto inicial
        ctx.update(
            q=q,
            estado_sel=estado,
            tipo_sel=tipo,
            tecnico_sel=tecnico,
            anomalia_sel=anomalia,
            resultado_sel=resultado,

            # Nuevos filtros
            digitador_sel=digitador,
            origen_sel=origen,

            anio_sel=anio_param,
            mes_sel=str(mes) if mes else "",
            fecha_sel=(
                fecha_dt.isoformat()
                if fecha_dt
                else ""
            ),

            anios=anios,
            meses=MESES,

            anomalias=Anomalia.objects.filter(activa=True),
            estados_orden=Operacion.Estado.choices,
            tipos_operacion=TipoOperacion.objects.all(),

            tecnicos=(
                User.objects
                .filter(is_active=True, rol="TECNICO")
                .order_by(
                    "first_name",
                    "last_name",
                    "username",
                )
            ),

            # Digitadores
            digitadores=(
                User.objects
                .filter(operaciones_creadas__isnull=False)
                .distinct()
                .order_by("first_name", "username")
            ),

            # Orígenes disponibles
            origenes=Operacion.Origen.choices,

            mostrar_listado=True,
        )


        # ---------------- Detalle de una orden ----------------
        if detalle:
            ctx["mostrar_listado"] = False

            op = (
                Operacion.objects
                .select_related(
                    "tecnico",
                    "anomalia",
                    "tipo_operacion",
                    "usuario",
                )
                .filter(numero_orden=detalle)
                .first()
            )

            if op:
                self._detalle(ctx, op)
            else:
                ctx["error_detalle"] = (
                    f"No se encontró la orden {detalle}."
                )

            return ctx

        # ---------------- Serie o código de unidad exactos ----------------
        if q:
            bloques = self._bloques(q)

            if bloques:
                ctx.update(
                    bloques=bloques,
                    mostrar_listado=False,
                )
                return ctx

        # ---------------- Resumen + listado ----------------

        base_sin_tipo = self._filtrar(
            Operacion.objects.select_related(
                "tecnico",
                "anomalia",
                "tipo_operacion",
                "usuario",
            ),
            q,
            estado,
            "",
            tecnico,
            anomalia,
        )

        # Filtro por digitador
        if digitador.isdigit():
            base_sin_tipo = base_sin_tipo.filter(
                usuario_id=int(digitador)
            )

        # Filtro por origen
        if origen in Operacion.Origen.values:
            base_sin_tipo = base_sin_tipo.filter(
                origen=origen
            )

        # Filtro por resultado
        if resultado == "EJECUTADAS":
            base_sin_tipo = base_sin_tipo.filter(
                estado__in=ESTADOS_EJECUTADA
            )

        elif resultado == "NO_EJECUTADAS":
            base_sin_tipo = base_sin_tipo.filter(
                estado__in=ESTADOS_NO_EJECUTADA
            )

        base = (
            base_sin_tipo.filter(tipo_operacion_id=int(tipo))
            if tipo.isdigit()
            else base_sin_tipo
        )

        # Resumen
        resumen = resumen_ejecucion(base, g, anio, mes)

        if resumen:
            agregar_tipos_resumen(
                resumen,
                base,
                anio,
                mes,
            )

        ctx["resumen"] = resumen

        # Filtros de fecha
        def con_fechas(qs_):
            if fecha_dt:
                return qs_.filter(
                    fecha_operacion=fecha_dt
                )

            qs_ = qs_.filter(
                fecha_operacion__year=anio
            )

            if mes:
                qs_ = qs_.filter(
                    fecha_operacion__month=mes
                )

            return qs_

        # Contadores por tipo
        items_tipos, url_todos_tipos, total_tipos = contadores_tipos(
            con_fechas(base_sin_tipo),
            self.request,
        )

        ctx["contadores_tipos"] = items_tipos
        ctx["url_todos_tipos"] = url_todos_tipos
        ctx["total_tipos"] = total_tipos

        # Listado
        qs = (
            con_fechas(base)
            .annotate(
                n_inc=Count(
                    "inconsistencias",
                    filter=Q(
                        inconsistencias__estado="PENDIENTE"
                    ),
                    distinct=True,
                )
            )
            .order_by("-fecha_operacion", "-pk")
        )

        # Migas de navegación
        migas = []

        if anio_param.isdigit() or mes or fecha_dt:
            migas.append({
                "label": f"Año {anio}",
                "quitar": url_con(
                    g,
                    anio=None,
                    mes=None,
                    fecha=None,
                ),
            })

        if mes:
            migas.append({
                "label": dict(MESES)[mes],
                "quitar": url_con(
                    g,
                    mes=None,
                    fecha=None,
                ),
            })

        if fecha_dt:
            migas.append({
                "label": fecha_dt.strftime("%d/%m/%Y"),
                "quitar": url_con(
                    g,
                    fecha=None,
                ),
            })

        if tecnico.isdigit():
            tec = User.objects.filter(
                pk=int(tecnico)
            ).first()

            if tec:
                migas.append({
                    "label": (
                        tec.get_full_name()
                        or tec.username
                    ),
                    "quitar": url_con(
                        g,
                        tecnico=None,
                    ),
                })

        if digitador.isdigit():
            usuario = User.objects.filter(
                pk=int(digitador)
            ).first()

            if usuario:
                migas.append({
                    "label": (
                        f"Digitador: "
                        f"{usuario.get_full_name() or usuario.username}"
                    ),
                    "quitar": url_con(
                        g,
                        digitador=None,
                    ),
                })

        if origen in Operacion.Origen.values:
            etiqueta_origen = dict(
                Operacion.Origen.choices
            ).get(origen, origen)

            migas.append({
                "label": f"Origen: {etiqueta_origen}",
                "quitar": url_con(
                    g,
                    origen=None,
                ),
            })

        if tipo.isdigit():
            migas.append({
                "label": _etiquetas_tipos().get(
                    int(tipo),
                    tipo,
                ),
                "quitar": url_con(
                    g,
                    tipo=None,
                ),
            })

        if resultado:
            migas.append({
                "label": (
                    "Solo ejecutadas"
                    if resultado == "EJECUTADAS"
                    else "Solo no ejecutadas"
                ),
                "quitar": url_con(
                    g,
                    resultado=None,
                ),
            })

                # ---------------- Listado sin paginación ----------------
        params = g.copy()
        params.pop("page", None)
        params.pop("detalle", None)

        total_ordenes = qs.count()

        ctx.update(
            ordenes=qs,
            total_ordenes=total_ordenes,
            migas=migas,
            querystring=params.urlencode(),
        )

        # Órdenes candidatas
        if q and total_ordenes == 0:
            ctx["candidatas"] = (
                Operacion.objects
                .filter(numero_orden__startswith=q[:6])
                .order_by("numero_orden")[:5]
            )

        return ctx

    
class SoporteOperacionView(RolRequeridoMixin, View):
    roles_permitidos = ROLES_ALMACEN   # agregue ROLES_DIGITADOR si ellos también deben verlo

    def get(self, request, pk):
        op = get_object_or_404(Operacion, pk=pk)
        if not op.archivo_soporte:
            raise Http404("Esta operación no tiene soporte.")
        return FileResponse(
            op.archivo_soporte.open("rb"),
            filename=os.path.basename(op.archivo_soporte.name),
        )