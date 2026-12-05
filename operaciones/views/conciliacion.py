from django.db.models import Count
from django.db.models import Q
from .. import services_sap
from collections import defaultdict
from .mixins import QuerystringMixin
from usuarios.mixins import RolRequeridoMixin
from django.views.generic import TemplateView
from usuarios.roles import ROLES_ALMACEN
from operaciones.models import Mb51, RegistroSAP
from ..models import MovimientoSAP
from almacen.models import Categoria

class ConciliacionSAPView(
    QuerystringMixin,
    RolRequeridoMixin,
    TemplateView,
):
    roles_permitidos = ROLES_ALMACEN
    template_name = "operaciones/conciliacion_sap.html"

    def get_context_data(self, **kwargs):
        from django.db.models import Min

        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        E = RegistroSAP.Estado

        ultima = Mb51.objects.order_by("-fecha", "-pk").first()
        carga_sel = g.get("carga") or (str(ultima.pk) if ultima else "")
        tipo = g.get("tipo", "").strip()
        estado = g.get("estado", "").strip().upper()
        error = g.get("tipo_error", "").strip()
        q = g.get("q", "").strip()

        # Todos los registros de la carga (sin filtros): sirve para ver la orden completa
        base_carga = RegistroSAP.objects.filter(
            carga_id=int(carga_sel) if carga_sel.isdigit() else 0,
            codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES,
        )
        # Órdenes que tienen al menos un material con error (en toda la carga)
        ordenes_con_error = base_carga.filter(estado=E.ERROR).values("numero_orden")

        # Filtros de búsqueda
        qs = base_carga
        if tipo.isdigit():
            qs = qs.filter(producto__categoria_id=int(tipo))
        if error:
            qs = qs.filter(tipo_error=error)
        if q:
            qs = qs.filter(
                Q(numero_orden__icontains=q)
                | Q(cuenta_contrato__icontains=q)
                | Q(codigo_producto__icontains=q)
            )

        # ---------------- Contadores POR ORDEN ----------------
        n_ordenes = qs.order_by().values("numero_orden").distinct().count()
        n_error = (qs.filter(numero_orden__in=ordenes_con_error)
                   .order_by().values("numero_orden").distinct().count())
        n_ok = n_ordenes - n_error

        # ---------------- Pendientes (CICB sin conciliar) ----------------
        pendientes = list(services_sap.instalados_sin_sap()) if (
            ultima and carga_sel == str(ultima.pk)) else []

        if tipo.isdigit():
            categoria_id = int(tipo)
            pendientes = [a for a in pendientes
                          if a.producto and a.producto.categoria_id == categoria_id]

        if q:
            termino = q.casefold()
            filtrados = []
            for a in pendientes:
                unidad = getattr(a, "unidad_serializada", None)
                operacion = getattr(a, "operacion", None)
                tecnico = getattr(a, "tecnico", None)
                producto = getattr(a, "producto", None)
                valores = [
                    getattr(unidad, "numero_serie", ""),
                    getattr(unidad, "codigo", ""),
                    getattr(producto, "codigo_producto", ""),
                    getattr(producto, "nombre_completo", ""),
                    getattr(operacion, "numero_orden", ""),
                    getattr(operacion, "numero_cuenta_contrato", ""),
                    getattr(tecnico, "first_name", ""),
                    getattr(tecnico, "last_name", ""),
                    getattr(tecnico, "username", ""),
                ]
                if any(termino in str(v or "").casefold() for v in valores):
                    filtrados.append(a)
            pendientes = filtrados

        n_pendientes = len(pendientes)

        # ---------------- Filtro de resultado (a nivel de ORDEN) ----------------
        if estado == "PENDIENTE":
            resultados = qs.none()
        elif estado == E.ERROR:
            resultados = qs.filter(numero_orden__in=ordenes_con_error)
        elif estado == E.OK:
            resultados = qs.exclude(numero_orden__in=ordenes_con_error)
        else:
            resultados = qs

        # ---------------- Una fila por ORDEN, paginada por orden ----------------
        # Una fila por ORDEN
        numeros = (resultados.values("numero_orden")
                .annotate(f=Min("fila"))
                .order_by("f", "numero_orden"))
        lista = [x["numero_orden"] for x in numeros]

        detalle = (base_carga.filter(numero_orden__in=lista)
                   .select_related("producto__categoria", "operacion", "tecnico")
                   .order_by("fila"))
        ordenes = services_sap.agrupar_por_orden(detalle, lista)

        docs = defaultdict(set)
        for orden, material, documento in (
            MovimientoSAP.objects
            .filter(carga_id=int(carga_sel) if carga_sel.isdigit() else 0, orden__in=lista)
            .exclude(documento="")
            .values_list("orden", "material", "documento")
        ):
            docs[(orden, material)].add(documento)

        for o in ordenes:
            for r in o["materiales"]:
                r.documento_material = ", ".join(sorted(docs.get((r.numero_orden, r.codigo_producto), [])))

        ctx.update(
            ordenes=ordenes,
            categorias=Categoria.objects.exclude(prefijo="").order_by("nombre"),
            cargas=Mb51.objects.order_by("-fecha", "-pk")[:30],
            tipos_error=[
                {"codigo": k, "label": v}
                for k, v in services_sap.TIPOS_ERROR.items()
            ],
            carga_sel=carga_sel,
            tipo_sel=tipo,
            estado_sel=estado,
            error_sel=error,
            q=q,
            n_ordenes=n_ordenes,
            n_ok=n_ok,          # órdenes conciliadas
            n_error=n_error,    # órdenes con al menos un material en error
            instalados_pendientes=pendientes,
            n_pendientes=n_pendientes,
            mostrar_pendientes=(estado == "PENDIENTE"),
        )
        return ctx

class ErroresActualesView(QuerystringMixin, RolRequeridoMixin, TemplateView):
    roles_permitidos = ROLES_ALMACEN
    template_name = "operaciones/errores_actuales.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        g = self.request.GET
        E = RegistroSAP.Estado
        vista = g.get("vista", "actuales")
        tipo, sev, q = g.get("tipo_error", ""), g.get("severidad", ""), g.get("q", "").strip()
        ctx.update(vista=vista, tipo_sel=tipo, sev_sel=sev, q=q)

        if vista == "falta_sap":
            qs = services_sap.instalados_sin_sap()
            if q:
                qs = qs.filter(Q(unidad_serializada__numero_serie__icontains=q)
                            | Q(operacion__numero_orden__icontains=q))
            ctx.update(registros=qs,
                    limite=services_sap.limite_gracia(),
                    dias=services_sap.DIAS_GRACIA_SAP)
            return ctx

        base = (
            RegistroSAP.objects
            .select_related("carga", "tecnico", "producto", "resuelto_en")
            .filter(
                codigo_producto__in=services_sap.cfg.MATERIALES_CONCILIABLES
            )
        )
        if vista == "resueltos":
            qs = base.filter(resuelto=True).order_by("-resuelto_en__fecha", "-pk")
        else:
            qs = base.filter(estado=E.ERROR, vigente=True).order_by("-carga__fecha", "fila")

        resumen = [
            {**services_sap.meta(x["tipo_error"]), "codigo": x["tipo_error"], "n": x["n"]}
            for x in qs.values("tipo_error").annotate(n=Count("id"))
        ]
        resumen.sort(key=lambda r: (services_sap.ORDEN_SEV[r["severidad"]], -r["n"]))

        if tipo:
            qs = qs.filter(tipo_error=tipo)
        if sev in services_sap.ORDEN_SEV:
            qs = qs.filter(tipo_error__in=services_sap.tipos_por_severidad(sev))
        if q:
            qs = qs.filter(Q(numero_serie__icontains=q) | Q(numero_orden__icontains=q)
                           | Q(cuenta_contrato__icontains=q))

        ctx.update(
            resumen=resumen,
            n_alta=sum(r["n"] for r in resumen if r["severidad"] == "ALTA"),
            n_media=sum(r["n"] for r in resumen if r["severidad"] == "MEDIA"),
            n_baja=sum(r["n"] for r in resumen if r["severidad"] == "BAJA"),
            registros=qs,
        )
        return ctx