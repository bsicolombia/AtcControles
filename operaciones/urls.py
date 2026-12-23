from django.urls import path
from .exportar_excel import exportar_ordenes_excel
from . import views

app_name = "operaciones"

urlpatterns = [
    path("mb51/", views.Mb51View.as_view(), name="mb51"),
    path("mb51/detalle/<int:pk>/", views.Mb51DetalleView.as_view(), name="mb51_detalle"),
    path("mb51/plantilla/",views.descargar_plantilla_sap,name="descargar_plantilla_mb51",),
    path("mb51/historial/", views.HistorialMb51View.as_view(), name="mb51_historial"),

    path("conciliacion-sap/", views.ConciliacionSAPView.as_view(), name="conciliacion_sap"),
    path("consulta-orden/", views.ConsultaOrdenView.as_view(), name="consulta_orden"),
    path("errores/", views.ErroresActualesView.as_view(), name="errores_actuales"),
    path("soporte/<int:pk>/", views.SoporteOperacionView.as_view(), name="soporte"),
    path("operacion/<int:pk>/editar/", views.OperacionUpdateView.as_view(), name="editar_instalacion"),
    path("operacion/<int:pk>/reabrir/", views.OperacionReabrirView.as_view(), name="operacion_reabrir"),
    path("validar-password-accion/", views.validar_password_accion, name="validar_password_accion"),
    path("exportar/excel/", exportar_ordenes_excel, name="exportar_ordenes_excel"),
]
