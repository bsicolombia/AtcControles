from django import forms
from django.utils import timezone
from django.contrib.auth import get_user_model
import json
User = get_user_model()
from operaciones.models import Mb51, Operacion, contexto_tipos
from . import services
from .models import Categoria, Inventario, Producto, UnidadSerializada
from django.core.validators import FileExtensionValidator
from operaciones.models import (
    Anomalia, Operacion, SIN_ANOMALIA,
    EXTENSIONES_SOPORTE, validar_tamano_archivo, TipoOperacion
)
from operaciones.models import (
    Anomalia, Operacion, SIN_ANOMALIA, ActividadMtto,
    EXTENSIONES_SOPORTE, validar_tamano_archivo, TipoOperacion
)

class EstiloMixin:
    """Aplica las clases CSS del diseño a todos los campos."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            widget = field.widget

            if isinstance(widget, forms.CheckboxInput):
                widget.attrs["class"] = "check"
            else:
                widget.attrs["class"] = "input"


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


# ---------------------------------------------------------
# CATEGORÍAS
# ---------------------------------------------------------
class CategoriaForm(EstiloMixin, forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nombre", "prefijo", "estado"]
        labels = {
            "estado": "Material activo",
        }

    def clean_prefijo(self):
        return self.cleaned_data["prefijo"].strip().upper()


# ---------------------------------------------------------
# PRODUCTOS
# ---------------------------------------------------------
class ProductoForm(EstiloMixin, forms.ModelForm):

    class Meta:
        model = Producto
        fields = [
            "categoria",
            "nombre",
            "codigo_producto",
            "tipo_inventario",
            "requiere_numero_serie",
            "marca",
            "medida",
            "referencia",
            "unidad_medida",
            "color",
            "presentacion",
            "estado",
        ]

        labels = {
            "categoria": "Material",
            "nombre": "Nombre del producto",
            "codigo_producto": "Código del producto",
            "tipo_inventario": "Tipo de inventario",
            "requiere_numero_serie": "Requiere número de serie físico",
            "medida": "Medida",
            "marca": "Marca",
            "referencia": "Referencia",
            "unidad_medida": "Unidad de medida",
            "color": "Color",
            "presentacion": "Presentación (tarro)",
            "estado": "Producto activo",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["categoria"].queryset = Categoria.objects.filter(
            estado=True
        )

    def clean_codigo_producto(self):
        codigo = (self.cleaned_data.get("codigo_producto") or "").strip().upper()

        if codigo:
            existe = Producto.objects.filter(
                codigo_producto=codigo
            ).exclude(pk=self.instance.pk)

            if existe.exists():
                raise forms.ValidationError(
                    "Ya existe un producto con este código."
                )

        return codigo

    def clean(self):
        cleaned_data = super().clean()

        tipo = cleaned_data.get("tipo_inventario")
        requiere_serial = cleaned_data.get("requiere_numero_serie")

        if tipo == Producto.TipoInventario.CANTIDAD and requiere_serial:
            self.add_error(
                "requiere_numero_serie",
                "Un producto manejado por cantidad "
                "no puede requerir número de serie físico.",
            )

        return cleaned_data

    def save(self, commit=True):
        obj = super().save(commit=False)

        if commit:
            obj.save()
            self.save_m2m()

        return obj


class ProductoSelect(forms.Select):
    """Select que expone los datos del producto como atributos data-*."""

    def __init__(self, *args, **kwargs):
        self.productos = {}
        super().__init__(*args, **kwargs)

    def create_option(
        self,
        name,
        value,
        label,
        selected,
        index,
        subindex=None,
        attrs=None,
    ):
        option = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )

        # Opción vacía: "Seleccione un producto"
        if not value:
            return option

        # Django puede entregar ModelChoiceIteratorValue
        producto_id = getattr(value, "value", value)

        try:
            producto_id = int(producto_id)
        except (TypeError, ValueError):
            return option

        producto = self.productos.get(producto_id)

        if not producto:
            return option

        option["attrs"].update({
            "data-codigo": producto.codigo_producto or "",
            "data-nombre": producto.nombre or "",
            "data-marca": producto.marca or "",
            "data-referencia": producto.referencia or "",
            "data-medida": producto.medida or "",
            "data-unidad-medida": producto.get_unidad_medida_display() or "",
            "data-presentacion": producto.presentacion or "",
            "data-serializado": "true" if producto.es_serializado else "false",
            "data-requiere-serial": (
                "true" if producto.requiere_numero_serie else "false"
            ),
        })

        return option


# ---------------------------------------------------------
# INGRESOS
# ---------------------------------------------------------
from django import forms
from django.utils import timezone
from .models import Producto, UnidadSerializada, RemisionIngreso  # <-- Asegúrate de importar RemisionIngreso aquí

class IngresoForm(EstiloMixin, forms.Form):
    # Campo para seleccionar o escribir la remisión
    numero_orden = forms.CharField(
        label="Número de orden",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={
            "inputmode": "numeric",
            "pattern": "[0-9]*",
            "autocomplete": "off",
        }),
    )
    
    comprobante_imagen = forms.FileField(
        label="Comprobante de remisión / orden",
        required=False,
        help_text="Adjunte una imagen (JPG, PNG) o un PDF. "
                "Obligatorio solo si el número de remisión es nuevo.",
        widget=forms.ClearableFileInput(attrs={
            "accept": ".jpg,.jpeg,.png,.pdf",
        }),
    )
    
    fecha_recibo_bsi = forms.DateField(
        label="Fecha en que recibió BSI",
        required=False,
        widget=DateInput(),
        initial=timezone.localdate,
    )

    recogido_por = forms.CharField(
        label="Recogido en VANTI por",
        max_length=100,
        required=False,
    )

    recibido_almacen_por = forms.CharField(
        label="Recibido en almacén por",
        max_length=100,
        required=False,
    )

    producto = forms.ModelChoiceField(
        queryset=Producto.objects.none(),
        label="Producto",
        empty_label="Seleccione un producto",
        widget=ProductoSelect(),
    )

    fecha_ingreso = forms.DateField(
        label="Fecha de ingreso",
        required=False,
        disabled=True,
        initial=timezone.localdate,
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "type": "date",
                "class": "input campo-automatico",
            },
        ),
    )

    cantidad = forms.IntegerField(
        label="Cantidad",
        min_value=1,
        help_text="Cantidad que ingresa al almacén.",
    )

    marca = forms.CharField(required=False, disabled=True)
    referencia = forms.CharField(required=False, disabled=True)
    medida = forms.CharField(required=False, disabled=True)

    numeros_serie = forms.CharField(
        required=False,
        label="Números de serie físicos",
        widget=forms.Textarea(
            attrs={
                "rows": 5,
                "placeholder": "Un número de serie físico por línea",
            }
        ),
    )

    observacion = forms.CharField(
        required=False,
        label="Observaciones",
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        productos = (
            Producto.objects
            .filter(estado=True, categoria__estado=True)
            .select_related("categoria")
            .order_by("nombre", "medida")
        )

        self.fields["producto"].queryset = productos

        self.fields["producto"].widget.productos = {
            producto.pk: producto for producto in productos
        }

        self.fields["producto"].label_from_instance = (
            lambda producto: (
                f"{producto.nombre_completo} · {producto.codigo_producto}"
            )
        )

        # La fecha siempre será la fecha actual.
        self.fields["fecha_ingreso"].initial = timezone.localdate()
        
    def clean_numero_orden(self):
        return self.cleaned_data["numero_orden"].strip().upper()

    def clean_comprobante_imagen(self):
        archivo = self.cleaned_data.get("comprobante_imagen")

        if archivo:
            extensiones_permitidas = (".jpg", ".jpeg", ".png", ".pdf")
            nombre = archivo.name.lower()

            if not nombre.endswith(extensiones_permitidas):
                raise forms.ValidationError(
                    "Formato no permitido. Adjunte JPG, PNG o PDF."
                )

            # Límite de 10 MB
            if archivo.size > 10 * 1024 * 1024:
                raise forms.ValidationError(
                    "El archivo no puede superar los 10 MB."
                )

        return archivo

    def clean(self):
        cleaned_data = super().clean()
        
        num_orden = cleaned_data.get("numero_orden")
        imagen = cleaned_data.get("comprobante_imagen")
        producto = cleaned_data.get("producto")
        cantidad = cleaned_data.get("cantidad")
        texto_seriales = cleaned_data.get("numeros_serie", "")
        
        if num_orden:
            num_orden = num_orden.strip().upper()
            cleaned_data["numero_orden"] = num_orden

            existe = RemisionIngreso.objects.filter(
                numero_remision=num_orden
            ).exists()

            # Remisión nueva: se exigen la foto y los datos de recepción.
            if not existe:
                if not imagen:
                    self.add_error(
                        "comprobante_imagen",
                        "Este número de remisión es nuevo. "
                        "Debe adjuntar la foto del comprobante.",
                    )

                obligatorios = {
                    "fecha_recibo_bsi": "Indique la fecha en que recibió BSI.",
                    "recogido_por": "Indique quién recogió el material en VANI.",
                    "recibido_almacen_por": "Indique quién lo recibió en almacén.",
                }
                for campo, mensaje in obligatorios.items():
                    if not cleaned_data.get(campo):
                        self.add_error(campo, mensaje)

            for campo in ("recogido_por", "recibido_almacen_por"):
                if cleaned_data.get(campo):
                    cleaned_data[campo] = cleaned_data[campo].strip().upper()

        if not producto or not cantidad:
            return cleaned_data

        seriales = [
            linea.strip().upper()
            for linea in texto_seriales.splitlines()
            if linea.strip()
        ]

        if producto.requiere_numero_serie:

            if len(seriales) != cantidad:
                self.add_error(
                    "numeros_serie",
                    f"Debe registrar exactamente {cantidad} "
                    "número(s) de serie físico(s).",
                )
                return cleaned_data

            if len(seriales) != len(set(seriales)):
                self.add_error(
                    "numeros_serie",
                    "No puede repetir números de serie.",
                )
                return cleaned_data

            existentes = set(
                UnidadSerializada.objects
                .filter(numero_serie__in=seriales)
                .values_list("numero_serie", flat=True)
            )

            if existentes:
                self.add_error(
                    "numeros_serie",
                    "Los siguientes números de serie ya existen: "
                    + ", ".join(sorted(existentes)),
                )
                return cleaned_data

            cleaned_data["seriales"] = seriales

        else:

            if seriales:
                self.add_error(
                    "numeros_serie",
                    "Este producto no requiere números de serie físicos.",
                )
                return cleaned_data

            cleaned_data["seriales"] = []

        return cleaned_data  # <-- Corregido aquí


# ---------------------------------------------------------
# UNIDADES CON CÓDIGO
# ---------------------------------------------------------
class UnidadForm(EstiloMixin, forms.ModelForm):
    class Meta:
        model = UnidadSerializada
        fields = [
            "numero_serie",
            "marca",
            "referencia",
            "medida",
            "observaciones",
        ]
        widgets = {
            "observaciones": forms.Textarea(attrs={"rows": 3}),
        }


class CambioEstadoForm(EstiloMixin, forms.Form):
    """Cambio manual de estado de una unidad."""

    estado = forms.ChoiceField(label="Nuevo estado")

    motivo = forms.CharField(
        label="Motivo",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Quedará en el historial de la unidad.",
    )

    def __init__(self, *args, unidad, **kwargs):
        self.unidad = unidad
        super().__init__(*args, **kwargs)

        permitidos = services.TRANSICIONES.get(unidad.estado, ())

        self.fields["estado"].choices = [
            (e.value, e.label) for e in permitidos
        ]


# ---------------------------------------------------------
# ASIGNACIONES
# ---------------------------------------------------------

class AsignacionForm(EstiloMixin, forms.Form):
    tecnico = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Técnico",
    )

    producto = forms.ModelChoiceField(
        queryset=Producto.objects.none(),
        label="Producto",
    )

    unidad = forms.ModelChoiceField(
        queryset=UnidadSerializada.objects.none(),
        required=False,
        label="Unidad (código)",
        help_text=(
            "Solo para productos serializados: "
            "elija el código que se entrega."
        ),
    )

    cantidad = forms.IntegerField(
        min_value=1,
        initial=1,
        label="Cantidad",
    )

    fecha_asignacion = forms.DateField(
        widget=DateInput(),
        initial=timezone.localdate,
        label="Fecha de asignación",
    )

    observaciones = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        required=False,
        label="Observaciones",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Ajusta "rol" y "TECNICO" a los nombres reales de tu modelo.
        qs = User.objects.filter(is_active=True)

        if any(f.name == "rol" for f in User._meta.get_fields()):
            qs = qs.filter(rol="TECNICO")

        self.fields["tecnico"].queryset = qs.order_by(
            "last_name", "first_name", "username"
        )

        self.fields["tecnico"].label_from_instance = (
            lambda u: (
                f"{(u.get_full_name() or u.username).upper()} · "
                f"{u.username.upper()}"
            )
        )

        self.fields["producto"].queryset = Producto.objects.filter(
            estado=True
        ).select_related("categoria")

        def etiqueta_producto(producto):
            # Código primero: "2000009 · Medidor Elster G10 ..."
            return f"{producto.codigo_producto} · {producto.nombre_completo}"

        self.fields["producto"].label_from_instance = etiqueta_producto

        self.fields["producto"].label_from_instance = etiqueta_producto

        self.fields["unidad"].queryset = (
            UnidadSerializada.objects
            .filter(estado=UnidadSerializada.Estado.DISPONIBLE)
            .select_related("producto")
        )

        self.fields["unidad"].label_from_instance = lambda u: u.etiqueta

    def clean(self):
        data = super().clean()

        producto = data.get("producto")
        unidad = data.get("unidad")
        cantidad = data.get("cantidad")

        if producto and producto.es_serializado:
            if not unidad:
                self.add_error(
                    "unidad",
                    "Seleccione la unidad que se entrega.",
                )
            elif unidad.producto_id != producto.pk:
                self.add_error(
                    "unidad",
                    "Esa unidad no pertenece al producto elegido.",
                )

            data["cantidad"] = 1

        elif producto and cantidad:
            inv = Inventario.objects.filter(
                producto=producto
            ).first()

            disponible = inv.cantidad_actual if inv else 0

            if cantidad > disponible:
                self.add_error(
                    "cantidad",
                    f"Solo hay {disponible} disponible(s) de "
                    f"{producto.nombre_completo} y está intentando "
                    f"asignar {cantidad}.",
                )

        return data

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
    validos = {e.value for e in (Operacion.ESTADOS_EJECUTADOS | Operacion.ESTADOS_NEGATIVOS)}
    return [(v, l) for v, l in Operacion.Estado.choices if v in validos]

class DatosOperacionForm(EstiloMixin, forms.Form):
    """Datos comunes de una operación."""

    tipo_operacion = forms.ModelChoiceField(
        label="Tipo de operación",
        queryset=TipoOperacion.objects.filter(activo=True),
        empty_label="Seleccione un tipo de operación",
        required=True,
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

# ---------------------------------------------------------
# IVT
# ---------------------------------------------------------
class IngresoIVTForm(forms.Form):
    numero_orden = forms.CharField(
        label="Número de orden / remisión", max_length=30,
        widget=forms.TextInput(attrs={"list": "lista_remisiones", "autocomplete": "off"}),
    )
    comprobante_imagen = forms.ImageField(label="Foto de la remisión / orden", required=False)
    fecha_recibo_bsi = forms.DateField(
        label="Fecha en que recibió BSI", required=False, widget=DateInput(),
        initial=timezone.localdate)
    recogido_por = forms.CharField(label="Recogido en VANTI por", max_length=100, required=False)
    recibido_almacen_por = forms.CharField(label="Recibido en almacén por", max_length=100, required=False)
    cajas = forms.CharField(widget=forms.HiddenInput)
    observacion = forms.CharField(
        label="Observaciones", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            if not isinstance(f.widget, forms.HiddenInput):
                f.widget.attrs["class"] = "form-control"

    def clean_numero_orden(self):
        return self.cleaned_data["numero_orden"].strip().upper()

    def clean_cajas(self):
        try:
            crudo = json.loads(self.cleaned_data["cajas"])
        except ValueError:
            raise forms.ValidationError("Formato de cajas inválido.")
        if not isinstance(crudo, list) or not crudo:
            raise forms.ValidationError("Agregue al menos una caja.")
        cajas = []
        for i, c in enumerate(crudo, 1):
            try:
                ini, cant = int(c["inicial"]), int(c["cantidad"])
            except (KeyError, TypeError, ValueError):
                raise forms.ValidationError(f"Caja {i}: datos inválidos.")
            if ini < 1 or cant < 1:
                raise forms.ValidationError(f"Caja {i}: inicial y cantidad deben ser mayores que cero.")
            cajas.append((ini, cant))
        return cajas

    def clean(self):
        data = super().clean()
        num = data.get("numero_orden")
        if num and not RemisionIngreso.objects.filter(numero_remision=num).exists():
            if not data.get("comprobante_imagen"):
                self.add_error("comprobante_imagen",
                               "Remisión nueva: debe adjuntar la foto del comprobante.")
            for campo, msg in {
                "fecha_recibo_bsi": "Indique la fecha en que recibió BSI.",
                "recogido_por": "Indique quién recogió el material en VANTI.",
                "recibido_almacen_por": "Indique quién lo recibió en almacén.",
            }.items():
                if not data.get(campo):
                    self.add_error(campo, msg)
        for campo in ("recogido_por", "recibido_almacen_por"):
            if data.get(campo):
                data[campo] = data[campo].strip().upper()
        return data


class AsignarIVTForm(forms.Form):
    tecnico = forms.ModelChoiceField(queryset=User.objects.none(), label="Técnico")
    consecutivo_inicial = forms.IntegerField(label="Consecutivo inicial", min_value=1)
    consecutivo_final = forms.IntegerField(label="Consecutivo final", min_value=1)
    fecha = forms.DateField(label="Fecha", widget=DateInput(), initial=timezone.localdate)
    observaciones = forms.CharField(label="Observaciones", required=False,
                                    widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tecnico"].queryset = User.objects.filter(
            rol="TECNICO", is_active=True).order_by("first_name", "last_name")
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-control"

    def clean(self):
        data = super().clean()
        ini, fin = data.get("consecutivo_inicial"), data.get("consecutivo_final")
        if ini and fin and fin < ini:
            self.add_error("consecutivo_final", "El final debe ser mayor o igual al inicial.")
        return data
# ---------------------------------------------------------
# INVENTARIO
# ---------------------------------------------------------
class InventarioAlmacenForm(EstiloMixin, forms.ModelForm):
    class Meta:
        model = Inventario
        fields = ["inventario_almacen"]
        labels = {
            "inventario_almacen": "Inventario de almacén",
        }
        widgets = {
            "inventario_almacen": forms.NumberInput(
                attrs={"min": "0", "placeholder": "Cantidad"}
            )
        }


class MinimoForm(EstiloMixin, forms.ModelForm):
    class Meta:
        model = Inventario
        fields = ["cantidad_minima"]
        labels = {
            "cantidad_minima": "Cantidad mínima",
        }
        widgets = {
            "cantidad_minima": forms.NumberInput(
                attrs={"min": "0", "placeholder": "Cantidad mínima"}
            )
        }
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
    
from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

class EntregaForm(forms.Form):
    tecnico = forms.ModelChoiceField(
        queryset=get_user_model().objects.filter(rol="TECNICO").order_by("first_name", "last_name"),
        label="Técnico",
    )
    fecha = forms.DateField(
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    observaciones = forms.CharField(
        required=False, label="Observaciones",
        widget=forms.TextInput(attrs={"placeholder": "Opcional"}),
    )

class Iq09Form(EstiloMixin, forms.Form):
    categoria = forms.ModelChoiceField(
        queryset=Categoria.objects.none(),
        label="Categoría a comparar",
        empty_label="Seleccione la categoría",
        help_text="Solo se comparan las unidades disponibles de esta categoría (ej. Medidores).",
    )
    archivo = forms.FileField(
        label="Archivo Excel (.xlsx)",
        help_text="Máximo 5 MB.",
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
            raise forms.ValidationError("El archivo debe tener formato .xlsx.")
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("El archivo no puede superar 5 MB.")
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