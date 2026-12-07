import json
from django.utils import timezone
from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import FileExtensionValidator

from almacen import services
from almacen.forms import DateInput, EstiloMixin
from almacen.models import Categoria
from .models import (
    ActividadMtto, Anomalia, EXTENSIONES_SOPORTE, Operacion,
    TipoOperacion, validar_tamano_archivo,
)

class TipoOperacionSelect(forms.Select):
    def create_option(self, name, value, label, selected, index,
                      subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instancia = getattr(value, "instance", None)
        if instancia:
            option["attrs"]["data-ods"] = (instancia.codigo_ods or "").strip().upper()
        return option

class ActividadSelect(forms.Select):
    def create_option(self, name, value, label, selected, index,
                      subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        instancia = getattr(value, "instance", None)
        if instancia:
            option["attrs"]["data-tipo"] = str(instancia.tipo_id)
            option["attrs"]["data-sin-material"] = "1" if instancia.sin_material else "0"
        return option


class AnomaliaSelect(forms.Select):
    """Expone las reglas de aplicación de cada anomalía al JavaScript."""

    def create_option(self, name, value, label, selected, index,
                      subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index,
            subindex=subindex, attrs=attrs,
        )
        instancia = getattr(value, "instance", None)
        if instancia:
            option["attrs"].update({
                "data-ejecutada": "1" if instancia.aplica_ejecutada else "0",
                "data-no-ejecutada": "1" if instancia.aplica_no_ejecutada else "0",
                "data-sin-anomalia": "1" if instancia.es_sin_anomalia else "0",
            })
        return option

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

    def clean_fecha_operacion(self):
        fecha = self.cleaned_data.get("fecha_operacion")

        if fecha and fecha > timezone.localdate():
            raise forms.ValidationError(
                "La fecha de operación no puede ser superior a hoy."
            )

        return fecha


    def clean_fecha_ejecucion(self):
        fecha = self.cleaned_data.get("fecha_ejecucion")

        if fecha and fecha > timezone.localdate():
            raise forms.ValidationError(
                "La fecha de ejecución no puede ser superior a hoy."
            )

        return fecha

class ActividadSelect(forms.Select):
    def create_option(self, name, value, label, selected, index,
                      subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        instancia = getattr(value, "instance", None)
        if instancia:
            option["attrs"]["data-tipo"] = str(instancia.tipo_id)
            option["attrs"]["data-sin-material"] = "1" if instancia.sin_material else "0"
        return option


class AnomaliaSelect(forms.Select):
    """Expone las reglas de aplicación de cada anomalía al JavaScript."""

    def create_option(
        self, name, value, label, selected, index,
        subindex=None, attrs=None
    ):
        option = super().create_option(
            name, value, label, selected, index,
            subindex=subindex,
            attrs=attrs,
        )

        instancia = getattr(value, "instance", None)

        if instancia:
            option["attrs"].update({
                "data-ejecutada": (
                    "1" if instancia.aplica_ejecutada else "0"
                ),
                "data-no-ejecutada": (
                    "1" if instancia.aplica_no_ejecutada else "0"
                ),
                "data-sin-anomalia": (
                    "1" if instancia.es_sin_anomalia else "0"
                ),
            })

        return option

def _estados_orden():
    validos = {
        e.value
        for e in (
            Operacion.ESTADOS_EJECUTADOS |
            Operacion.ESTADOS_NEGATIVOS
        )
    }
    return [(v, l) for v, l in Operacion.Estado.choices if v in validos]

class DatosOperacionForm(EstiloMixin, forms.Form):
    """Datos comunes de una operación."""

    tipo_operacion = forms.ModelChoiceField(
        label="Tipo de operación",
        queryset=TipoOperacion.objects.filter(activo=True),
        empty_label="Seleccione un tipo de operación",
        required=True,
        widget=TipoOperacionSelect(),

    )

    actividad = forms.ModelChoiceField(
        label="Actividad de mantenimiento",
        queryset=ActividadMtto.objects.none(),
        empty_label="Seleccione una actividad",
        required=False,          # la obligatoriedad se valida en clean()
        widget=ActividadSelect(),
    )

    estado = forms.ChoiceField(
        label="Estado de la operación",
        choices=[
            ("", "Seleccione un estado"),
            *_estados_orden(),
        ],
        required=True,
    )

    numero_orden = forms.CharField(
        label="Número de orden",
        max_length=10,
        required=False,      # el servidor decide si es obligatorio
    )

    numero_cuenta_contrato = forms.CharField(
        label="Número de cuenta contrato",
        max_length=10,
        required=True,
        error_messages={
            "required": "Este campo es obligatorio."
        },
        widget=forms.TextInput(attrs={
            "inputmode": "numeric",
            "pattern": "[0-9]*",
            "autocomplete": "off",
        }),
    )

    fecha_instalacion = forms.DateField(
        widget=DateInput(),
        label="Fecha de la operación",
        required=True,
    )

    anomalia = forms.ModelChoiceField(
        queryset=Anomalia.objects.none(),
        label="Anomalía",
        empty_label="Seleccione una anomalía",
        required=True,
        error_messages={
            "required": "Debe seleccionar una anomalía para continuar."
        },
        widget=AnomaliaSelect(),
    )
    archivo_soporte = forms.FileField(
        label="Soporte (PDF o imagen)",
        required=False,
        validators=[
            FileExtensionValidator(EXTENSIONES_SOPORTE),
            validar_tamano_archivo,
        ],
        widget=forms.FileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png"}
        ),
        help_text="PDF, JPG o PNG. Máximo 5 MB.",
    )

    observaciones = forms.CharField(
        label="Observaciones",
        widget=forms.Textarea(attrs={"rows": 3}),
        required=True,
        error_messages={
            "required": "La observación es obligatoria."
        },
    )

    field_order = [
        "tipo_operacion",
        "actividad",
        "estado",
        "numero_orden",
        "numero_cuenta_contrato",
        "fecha_instalacion",
        "anomalia",
        "archivo_soporte",
        "observaciones",
    ]

    def __init__(self, *args, **kwargs):
        self.operacion = kwargs.pop("operacion", None)     # NUEVO
        super().__init__(*args, **kwargs)

        self.fields["anomalia"].queryset = (
            Anomalia.objects
            .filter(activa=True)
            .order_by("codigo")
        )

        self.fields["actividad"].queryset = (
            ActividadMtto.objects
            .filter(activa=True, tipo__activo=True)
            .select_related("tipo")
            .order_by("tipo__orden", "codigo", "descripcion")
        )
        self.fields["actividad"].label_from_instance = (
            lambda a: f"{a.codigo} · {a.descripcion}"
        )

        self.fields["archivo_soporte"].label = "Soporte (PDF o imagen) *"
        if not (self.operacion and self.operacion.archivo_soporte):
            self.fields["archivo_soporte"].widget.attrs["required"] = True

    def clean_numero_orden(self):
        numero = (self.cleaned_data.get("numero_orden") or "").strip()

        if numero and not numero.isdigit():
            raise forms.ValidationError(
                "El número de orden debe contener únicamente números."
            )

        return numero

    def clean_numero_cuenta_contrato(self):
        numero = (
            self.cleaned_data.get("numero_cuenta_contrato") or ""
        ).strip()

        if not numero.isdigit():
            raise forms.ValidationError(
                "El número de cuenta contrato debe contener únicamente números."
            )

        return numero

    def clean_fecha_instalacion(self):
        fecha = self.cleaned_data.get("fecha_instalacion")

        if fecha and fecha > timezone.localdate():
            raise forms.ValidationError(
                "La fecha de instalación no puede ser superior a hoy."
            )

        return fecha

    def clean(self):
        data = super().clean()

        estado = data.get("estado")
        tipo = data.get("tipo_operacion")
        orden = (data.get("numero_orden") or "").strip().upper()
        data["numero_orden"] = orden

        validar_anomalia_por_estado(self, data)

        if tipo and estado and estado not in {e.value for e in tipo.estados_validos()}:
            self.add_error("estado", f"«{tipo.nombre}» no admite este estado.")

        actividad = data.get("actividad")
        if tipo:
            tipo_act = tipo.tipo_actividades
            tiene_actividades = ActividadMtto.objects.filter(
                tipo=tipo_act, activa=True
            ).exists()
            if actividad and actividad.tipo_id != tipo_act.pk:
                self.add_error("actividad", "Esa actividad no corresponde al tipo de operación.")
            elif tiene_actividades and not actividad:
                self.add_error("actividad", "Seleccione la actividad de mantenimiento.")
            elif not tiene_actividades:
                data["actividad"] = None


        previos = (
            Operacion.Estado.CREADA,
            Operacion.Estado.PENDIENTE,
            Operacion.Estado.ASIGNADA,
        )

                # ---- Soporte obligatorio (con o sin número de orden) ----
        existente = self.operacion
        if existente is None and orden:
            existente = Operacion.objects.filter(numero_orden=orden).first()

        if not data.get("archivo_soporte") and not (existente and existente.archivo_soporte):
            self.add_error(
                "archivo_soporte",
                "Adjunte el soporte (PDF o imagen) de la orden.",
            )

        # ---- Sin número de orden ----
        if not orden:
            # Solo se permite vacío al crear, y con un tipo que genere ODS (RSO)
            if self.operacion is not None or (tipo and not tipo.prefijo_sin_ods):
                self.add_error("numero_orden", "Indique el número de orden.")
            return data

        # ---- Con número de orden ----
        ops = Operacion.objects.filter(numero_orden=orden)
        existente = self.operacion

        if self.operacion is not None:                    # edición
            if ops.exclude(pk=self.operacion.pk).exists():
                self.add_error("numero_orden", f"Ya existe otra orden con el número {orden}.")
                return data
        else:                                             # creación
            existente = ops.first()
            if existente and existente.estado not in previos:
                self.add_error(
                    "numero_orden",
                    f"La orden {orden} ya existe (estado: {existente.get_estado_display()}). "
                    "Si necesita corregirla, solicítelo al administrador.",
                )
                return data
        return data

def validar_anomalia_por_estado(form, data):
    estado = data.get("estado")
    anomalia = data.get("anomalia")
    if not estado or not anomalia:
        return

    if estado in {e.value for e in Operacion.ESTADOS_EJECUTADOS}:
        permitida = anomalia.aplica_ejecutada
    elif estado in {e.value for e in Operacion.ESTADOS_NEGATIVOS}:
        permitida = anomalia.aplica_no_ejecutada
    else:
        permitida = False

    if not permitida:
        form.add_error("anomalia",
            "La anomalía seleccionada no corresponde al estado de la operación.")

def configurar_campo_anomalia(form):
    """Carga las anomalías activas."""

    if "anomalia" not in form.fields:
        return

    form.fields["anomalia"].queryset = (
        Anomalia.objects
        .filter(activa=True)
        .order_by("codigo")
    )

    form.fields["anomalia"].widget = AnomaliaSelect()

class InstalacionForm(DatosOperacionForm):
    """Instalación de una asignación."""

    cantidad = forms.IntegerField(
        label="Cantidad instalada",
        min_value=1,
    )

    def __init__(self, *args, asignacion=None, **kwargs):
        self.asignacion = asignacion

        super().__init__(*args, **kwargs)

        self.fields["estado"].choices = [
            (e.value, e.label)
            for e in Operacion.Estado
            if e in Operacion.ESTADOS_QUE_INSTALAN
        ]

        if asignacion is None:
            return

        if asignacion.unidad_serializada_id:
            del self.fields["cantidad"]

        else:
            pendiente = asignacion.cantidad_pendiente

            field = self.fields["cantidad"]
            field.initial = pendiente

            field.widget.attrs.update({
                "min": 1,
                "max": pendiente,
            })

            field.help_text = (
                f"{asignacion.producto.nombre_completo}: "
                f"tiene {pendiente} pendiente(s) por instalar."
            )

    def clean(self):
        data = super().clean()

        tipo = data.get("tipo_operacion")

        if tipo and self.asignacion:
            try:
                services.validar_material_ods(
                    tipo.codigo_ods,                # <- ajusta al nombre real del campo
                    self.asignacion.producto,
                )
            except services.ErrorInventario as e:
                self.add_error("tipo_operacion", str(e))

        return data

    def clean_cantidad(self):
        cantidad = self.cleaned_data["cantidad"]

        if (
            self.asignacion
            and cantidad > self.asignacion.cantidad_pendiente
        ):
            raise forms.ValidationError(
                f"Solo tiene "
                f"{self.asignacion.cantidad_pendiente} "
                "pendiente(s) por instalar."
            )

        return cantidad


class InstalacionMasivaForm(DatosOperacionForm):
    """Operación masiva con validación de IVT."""

    numero_ivt = forms.IntegerField(
        label="N.º de IVT",
        min_value=1,
        required=True,
        error_messages={"required": "Indique el IVT de la visita."},
        help_text="Obligatorio en todas las órdenes.",
    )


    field_order = [
        "tipo_operacion",
        "actividad",
        "estado",
        "numero_orden",
        "numero_cuenta_contrato",
        "numero_ivt",
        "fecha_instalacion",
        "anomalia",
        "archivo_soporte",
        "observaciones",
    ]

    def __init__(self, *args, tecnico=None, **kwargs):
        self.tecnico = tecnico
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        actividad = data.get("actividad")
        data["pruebas_minimas"] = bool(actividad and actividad.sin_material)
        return data

class Mb51Form(forms.Form):
    archivo = forms.FileField(
        label="Archivo Excel de SAP (.xlsx)",
        help_text="Seleccione un archivo Excel con las columnas requeridas.",
    )

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]

        if not archivo.name.lower().endswith(".xlsx"):
            raise forms.ValidationError(
                "El archivo debe tener formato .xlsx."
            )

        return archivo

class Iq09Form(EstiloMixin, forms.Form):
    categoria = forms.ModelChoiceField(
        queryset=Categoria.objects.none(),
        label="Categoría a comparar",
        empty_label="Seleccione la categoría",
        help_text="Solo se comparan las unidades disponibles de esta categoría (ej. Medidores).",
    )
    archivo = forms.FileField(
        label="Archivo Excel (.xlsx)",
        help_text="Máximo 30 MB.",
        widget=forms.FileInput(attrs={"accept": ".xlsx"}),
    )
    observaciones = forms.CharField(
        label="Observaciones", required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Categorías serializadas = las que tienen prefijo
        self.fields["categoria"].queryset = (
            Categoria.objects.filter(estado=True).exclude(prefijo="").order_by("nombre")
        )

    def clean_archivo(self):
        f = self.cleaned_data["archivo"]

        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError(
                "El archivo debe tener formato .xlsx."
            )

        if f.size > 30 * 1024 * 1024:
            raise forms.ValidationError(
                "El archivo no puede superar 30 MB."
            )

        return f

class MB52Form(EstiloMixin, forms.Form):
    archivo = forms.FileField(
        label="Archivo MB52 (.xlsx)",
        widget=forms.FileInput(attrs={"accept": ".xlsx"}),
    )
    observaciones = forms.CharField(
        label="Observaciones", required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean_archivo(self):
        f = self.cleaned_data["archivo"]
        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("El archivo debe tener formato .xlsx.")
        if f.size > 10 * 1024 * 1024:
            raise forms.ValidationError("El archivo no puede superar 10 MB.")
        return f

