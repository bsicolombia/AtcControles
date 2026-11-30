from django import forms
from almacen import services
from .models import Operacion, Anomalia, ActividadMtto
from django import forms 
from almacen.forms import DateInput, ActividadSelect, AnomaliaSelect, validar_anomalia_por_estado
from django.contrib.auth import get_user_model
import json
# Importe también donde los tenga definidos (los mismos de DatosOperacionForm):
# DateInput, ActividadSelect, AnomaliaSelect, validar_anomalia_por_estado


class OperacionEditarForm(forms.ModelForm):
    numero_ivt = forms.IntegerField(
        label="N.º de IVT", min_value=1, required=False,
        help_text="Obligatorio cuando la orden instala material.",
    )

    class Meta:
        model = Operacion
        fields = [
            "tipo_operacion", "actividad", "estado",
            "numero_orden", "numero_cuenta_contrato", "tecnico",
            "fecha_operacion", "fecha_ejecucion",
            "anomalia", "archivo_soporte", "observaciones",
        ]
        widgets = {
            "fecha_operacion": DateInput(),
            "fecha_ejecucion": DateInput(),
            "actividad": ActividadSelect(),
            "anomalia": AnomaliaSelect(),
            "observaciones": forms.Textarea(attrs={"rows": 3}),
            "archivo_soporte": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
        }
        labels = {
            "fecha_operacion": "Fecha de la operación",
            "fecha_ejecucion": "Fecha de ejecución",
            "anomalia": "Anomalía",
            "actividad": "Actividad de mantenimiento",
            "archivo_soporte": "Soporte (PDF o imagen)",
        }

    # IVT justo después de la cuenta contrato
    field_order = [
        "tipo_operacion", "actividad", "estado",
        "numero_orden", "numero_cuenta_contrato", "tecnico", "numero_ivt",
        "fecha_operacion", "fecha_ejecucion",
        "anomalia", "archivo_soporte", "observaciones",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        op = self.instance

        # Anomalías y actividades activas (más la actual aunque ya esté inactiva)
        self.fields["anomalia"].queryset = Anomalia.objects.filter(
            activa=True).order_by("codigo")
        self.fields["anomalia"].required = True
        self.fields["anomalia"].empty_label = "Seleccione una anomalía"

        qs_act = ActividadMtto.objects.filter(activa=True, tipo__activo=True)
        if op.pk and op.actividad_id:
            qs_act = ActividadMtto.objects.filter(
                pk=op.actividad_id) | qs_act
        self.fields["actividad"].queryset = (
            qs_act.select_related("tipo").distinct()
            .order_by("tipo__orden", "codigo", "descripcion")
        )
        self.fields["actividad"].required = False   # se valida en clean()
        self.fields["actividad"].empty_label = "Seleccione una actividad"
        self.fields["actividad"].label_from_instance = (
            lambda a: f"{a.codigo} · {a.descripcion}"
        )

        self.fields["observaciones"].required = True
        self.fields["fecha_ejecucion"].required = False

        # Soporte: obligatorio solo si la orden todavía no tiene uno
        if not (op.pk and op.archivo_soporte):
            self.fields["archivo_soporte"].required = True
            self.fields["archivo_soporte"].widget.attrs["required"] = True

        if op.pk:
            ivt = op.ivts.filter(estado="INSTALADO").first()
            if ivt:
                self.fields["numero_ivt"].initial = ivt.numero

    def clean(self):
        data = super().clean()
        estado = data.get("estado")
        tipo = data.get("tipo_operacion")

        # Anomalía acorde al estado
        validar_anomalia_por_estado(self, data)

        # Fecha de ejecución obligatoria en estados ejecutados
        if estado in Operacion.ESTADOS_EJECUTADOS and not data.get("fecha_ejecucion"):
            self.add_error("fecha_ejecucion", "Indique la fecha de ejecución.")

        # Estado válido para el tipo
        if tipo and estado and estado not in {e.value for e in tipo.estados_validos()}:
            self.add_error("estado", f"«{tipo.nombre}» no admite este estado.")

        # Actividad según el tipo
        actividad = data.get("actividad")
        if tipo:
            tipo_act = tipo.tipo_actividades
            tiene = ActividadMtto.objects.filter(tipo=tipo_act, activa=True).exists()
            if actividad and actividad.tipo_id != tipo_act.pk:
                self.add_error("actividad", "Esa actividad no corresponde al tipo de operación.")
            elif tiene and not actividad:
                self.add_error("actividad", "Seleccione la actividad de mantenimiento.")
            elif not tiene:
                data["actividad"] = None

        # IVT
        if estado in Operacion.ESTADOS_QUE_REQUIEREN_IVT:
            numero = data.get("numero_ivt")
            if not numero:
                self.add_error("numero_ivt", "Este campo es obligatorio: indique el IVT de la visita.")
            else:
                tecnico = data.get("tecnico") or self.instance.tecnico
                try:
                    services.validar_ivt_para_operacion(
                        numero=numero, tecnico=tecnico, operacion=self.instance)
                except services.ErrorInventario as e:
                    self.add_error("numero_ivt", str(e))
        return data