from django.urls import path

from operaciones import views as op_views

from . import views

app_name = "almacen"

urlpatterns = [
    path("inicio/", views.DashboardView.as_view(), name="inicio"),

    # --- Catálogo ---
    path("categorias/", views.CategoriaListView.as_view(), name="categorias"),
    path("categorias/nueva/", views.CategoriaCreateView.as_view(), name="categoria_crear"),
    path("categorias/<int:pk>/editar/", views.CategoriaUpdateView.as_view(), name="categoria_editar"),
    path("productos/", views.ProductoListView.as_view(), name="productos"),
    path("productos/nuevo/", views.ProductoCreateView.as_view(), name="producto_crear"),
    path("productos/<int:pk>/editar/", views.ProductoUpdateView.as_view(), name="producto_editar"),

    # --- Inventario ---
    path("inventario/", views.InventarioListView.as_view(), name="inventario"),
    path("inventario/<int:pk>/minimo/", views.MinimoUpdateView.as_view(), name="minimo_editar"),
    path("inventario/<int:pk>/editar-almacen/", views.InventarioAlmacenUpdateView.as_view(), name="inventario_almacen_editar"),
    path("inventario/excel/", views.InventarioExcelView.as_view(), name="inventario_excel"),
    path("inventario/pdf/", views.InventarioPdfView.as_view(), name="inventario_pdf"),
    path("inventario/tecnico/excel/", views.InventarioTecnicoExcelView.as_view(), name="inventario_tecnico_excel"),
    path("inventario/tecnico/pdf/", views.InventarioTecnicoPdfView.as_view(), name="inventario_tecnico_pdf"),

    # --- Ingresos ---
    path("ingresos/nuevo/", views.IngresoView.as_view(), name="ingreso_crear"),
    path("api/remision/", views.RemisionInfoJson.as_view(), name="api_remision"),

    # --- Unidades serializadas ---
    path("unidades/", views.UnidadListView.as_view(), name="unidades"),
    path("unidades/<int:pk>/", views.UnidadDetailView.as_view(), name="unidad_detalle"),
    path("unidades/<int:pk>/editar/", views.UnidadUpdateView.as_view(), name="unidad_editar"),
    path("unidades/<int:pk>/estado/", views.UnidadEstadoView.as_view(), name="unidad_estado"),
    path("api/unidades-disponibles/", views.UnidadesDisponiblesJson.as_view(), name="api_unidades"),
    path("api/validar-serial/", views.ValidarSerialJson.as_view(), name="api_validar_serial"),

    # --- Asignaciones ---
    path("asignaciones/", views.AsignacionListView.as_view(), name="asignaciones"),
    path("asignaciones/nueva/", views.EntregaCreateView.as_view(), name="asignacion_crear"),
    path("tecnicos/<int:pk>/devolver/", views.TecnicoDevolverView.as_view(), name="tecnico_devolver"),

    # --- Entregas (planilla) ---
    path("entregas/", views.EntregaListView.as_view(), name="entregas"),
    path("entregas/nueva/", views.EntregaCreateView.as_view(), name="entrega_nueva"),
    path("entregas/<int:pk>/", views.EntregaDetailView.as_view(), name="entrega_detalle"),
    path("entregas/<int:pk>/pdf/", views.EntregaPdfView.as_view(), name="entrega_pdf"),
    path("entregas/<int:pk>/excel/", views.EntregaExcelView.as_view(), name="entrega_excel"),
    path("entregas/formato/pdf/", views.EntregaPdfView.as_view(), {"pk": 0}, name="formato_asignacion_pdf"),
    path("entregas/formato/excel/", views.EntregaExcelView.as_view(), {"pk": 0}, name="formato_asignacion_excel"),

    # --- Movimientos / inconsistencias ---
    path("movimientos/", views.MovimientoListView.as_view(), name="movimientos"),
    path("inconsistencias/", views.InconsistenciaListView.as_view(), name="inconsistencias"),
    path("inconsistencias/<int:pk>/resolver/", views.InconsistenciaResolverView.as_view(), name="inconsistencia_resolver"),

    # --- IVT ---
    path("ivt/", views.IVTListView.as_view(), name="ivt_lista"),
    path("ivt/ingreso/", views.IngresoIVTView.as_view(), name="ivt_ingreso"),
    path("ivt/asignar/", views.AsignarIVTView.as_view(), name="ivt_asignar"),
    path("ivt/cambiar-estado/", views.IVTCambiarEstadoView.as_view(), name="ivt_cambiar_estado"),

    # ============================================================
    # Vistas que ahora viven en la app operaciones
    # (se dejan aquí las rutas para no romper {% url 'almacen:...' %})
    # ============================================================
    path("asignaciones/<int:pk>/instalar/", op_views.AsignacionInstalarView.as_view(), name="asignacion_instalar"),
    path("tecnicos/<int:pk>/asignaciones/", op_views.TecnicoAsignacionesView.as_view(), name="tecnico_asignaciones"),
    path("api/validar-orden/", op_views.ValidarOrdenJson.as_view(), name="api_validar_orden"),
    path("api/validar-serial-instalacion/", op_views.ValidarSerialInstalacionJson.as_view(), name="api_validar_serial_instalacion"),
    path("api/validar-ivt/", op_views.ValidarIVTJson.as_view(), name="api_validar_ivt"),
    path("ordenes-sin-ods/", op_views.OrdenesSinOdsView.as_view(), name="ordenes_sin_ods"),
    path("ordenes-sin-ods/<int:pk>/asignar/", op_views.AsignarOdsView.as_view(), name="asignar_ods"),
    path("consola/", op_views.ConsolaView.as_view(), name="consola"),

    path("iq09/", op_views.Iq09View.as_view(), name="iq09"),
    path("iq09/historial/", op_views.HistorialIq09View.as_view(), name="iq09_historial"),
    path("iq09/detalle/<int:pk>/", op_views.Iq09DetalleView.as_view(), name="iq09_detalle"),
    path("iq09/plantilla/", op_views.descargar_plantilla_iq09, name="iq09_plantilla"),
    path("mb52/", op_views.MB52View.as_view(), name="mb52"),
    path("mb52/historial/", op_views.HistorialMB52View.as_view(), name="mb52_historial"),
    path("mb52/<int:pk>/", op_views.MB52DetalleView.as_view(), name="mb52_detalle"),

    path("unidades/excel/", views.UnidadExcelView.as_view(), name="unidades_excel"),
    path("unidades/pdf/", views.UnidadPdfView.as_view(), name="unidades_pdf"),
]