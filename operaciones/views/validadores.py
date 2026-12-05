import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from ..actividad import registrar
from operaciones.models import RegistroActividad
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django.views import View
from almacen import services
from almacen.models import Asignacion, IVT
from usuarios.mixins import RolRequeridoMixin
from usuarios.roles import ROLES_DIGITADOR

from ..models import Operacion

User = get_user_model()

class ValidarOrdenJson(RolRequeridoMixin, View):
    """Dice si una orden ya está registrada (se consulta al salir del campo)."""
    roles_permitidos = ROLES_DIGITADOR

    def get(self, request):
        numero = (request.GET.get("numero") or "").strip().upper()
        if not numero:
            return JsonResponse({"vacio": True})

        op = (Operacion.objects
              .select_related("tecnico", "tipo_operacion")
              .filter(numero_orden=numero).first())
        if not op:
            return JsonResponse({"existe": False, "bloquea": False,
                                 "mensaje": ""})

        previos = (Operacion.Estado.CREADA, Operacion.Estado.PENDIENTE,
                   Operacion.Estado.ASIGNADA)
        registrada = (
            op.estado not in previos
            or op.materiales.filter(estado=Asignacion.Estado.INSTALADA).exists()
            or op.ivts.filter(estado=IVT.Estado.INSTALADO).exists()
        )
        if registrada:
            return JsonResponse({
                "existe": True, "bloquea": True,
                "mensaje": (f"⚠ La orden {numero} ya está registrada "
                            f"({op.get_estado_display()}, técnico {op.tecnico}). "
                            "Si necesita corregirla, solicítelo al administrador."),
            })
        return JsonResponse({
            "existe": True, "bloquea": False,
            "mensaje": f"La orden {numero} existe pero aún está pendiente: se puede registrar.",
        })

class ValidarSerialInstalacionJson(RolRequeridoMixin, View):
    """Dice si un serial lo tiene el técnico o qué inconsistencia sería."""
    roles_permitidos = ROLES_DIGITADOR

    def get(self, request):
        tecnico = get_object_or_404(User, pk=request.GET.get("tecnico"), rol="TECNICO")
        serial = request.GET.get("serial", "").strip()
        if not serial:
            return JsonResponse({"tipo": "VACIO", "mensaje": "Escriba el serial."})

        tipo, unidad, _a, detalle = services.clasificar_serial(serial=serial, tecnico=tecnico)

        # Solo se instala si está todo bien, o si se regulariza automáticamente.
        instala = tipo is None or (
            services.REGULARIZAR_AUTOMATICO
            and tipo not in services.TIPOS_SOLO_REPORTE
        )

        return JsonResponse({
            "tipo": tipo or "OK",
            "mensaje": detalle or "Lo tiene asignado.",
            "instala": instala,
            "id": unidad.pk if unidad else None,
            "serial": (unidad.numero_serie or unidad.codigo) if unidad else serial,
            "producto": unidad.producto_id if unidad else None,
            "categoria": unidad.producto.categoria_id if unidad else None,
            "nombre": unidad.producto.nombre_completo if unidad else "",
        })

class ValidarIVTJson(RolRequeridoMixin, View):
    roles_permitidos = ROLES_DIGITADOR

    def get(self, request):
        tecnico = get_object_or_404(User, pk=request.GET.get("tecnico"), rol="TECNICO")

        numero = (request.GET.get("numero") or "").strip()
        if not numero:
            return JsonResponse({"ok": False, "mensaje": "Escriba el número del IVT."})

        op_id = request.GET.get("operacion") or ""
        op = Operacion.objects.filter(pk=op_id).first() if op_id.isdigit() else None

        tipo, ivt, detalle = services.clasificar_ivt(
            numero=numero, tecnico=tecnico, operacion=op,
        )

        if tipo is None:
            return JsonResponse({
                "ok": True,
                "mensaje": f"✓ IVT {ivt.codigo} asignado a este técnico.",
            })

        return JsonResponse({
            "ok": False,
            "inconsistencia": True,
            "tipo": tipo,
            "mensaje": f"⚠ {detalle} La orden se registrará con una inconsistencia.",
        })

@login_required
@require_POST
@csrf_protect
def validar_password_accion(request):

    datos = json.loads(request.body)

    password = datos.get("password", "")
    accion = datos.get("accion", "")

    if accion not in ["editar", "reactivar"]:
        return JsonResponse({
            "valido": False,
            "error": "Acción no permitida."
        }, status=400)

    password_correcta = settings.PASSWORD_ACCIONES

    if not password_correcta or password != password_correcta:

        registrar(
            request,
            RegistroActividad.Accion.PASSWORD_FALLIDA,
            detalle=f"Intento de «{accion}»"
        )

        return JsonResponse({
            "valido": False,
            "error": "Contraseña incorrecta."
        }, status=403)

    return JsonResponse({
        "valido": True
    })