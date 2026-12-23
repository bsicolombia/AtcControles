from django.conf import settings
from django.db import models
from django.utils import timezone
import os
from django.db.models import Q  

def ruta_remision(instance, filename):
    # Extrae la extensión del archivo original (ej: .jpg, .png, .pdf)
    ext = filename.split('.')[-1]
    # Limpia el número de remisión por seguridad para que no tenga caracteres raros
    nombre_limpio = instance.numero_remision.strip().upper().replace(" ", "_")
    # Retorna la ruta: media/remisiones_ingreso/NUMERO_REMISION.ext
    return os.path.join("remisiones_ingreso", f"{nombre_limpio}.{ext}")

import os

def nombre_comprobante_remision(instance, filename):
    extension = os.path.splitext(filename)[1].lower()
    return f"remisiones/{instance.numero_remision}{extension}"
class RemisionIngreso(models.Model):
    numero_remision = models.CharField(
        "Número de orden / remisión",
        max_length=30,
        unique=True
    )
    
    comprobante_imagen = models.FileField(
        upload_to=nombre_comprobante_remision,
        blank=True,
        null=True,
    )
    
    fecha_recibo_bsi = models.DateField(
        "Fecha en que recibió BSI", null=True, blank=True
    )
    
    recogido_por = models.CharField(
        "Recogido en VANTI por", max_length=100, blank=True
    )
    
    recibido_almacen_por = models.CharField(
        "Recibido en almacén por", max_length=100, blank=True
    )
    
    fecha_registro = models.DateTimeField(auto_now_add=True)
    
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="remisiones_ingreso"
    )

    class Meta:
        verbose_name = "Remisión de ingreso"
        verbose_name_plural = "Remisiones de ingreso"
        ordering = ["-fecha_registro"]

    def __str__(self):
        return self.numero_remision
    

# ============================================================
# CATEGORÍA
# ============================================================

class Categoria(models.Model):
    nombre = models.CharField(max_length=100, unique=True)

    prefijo = models.CharField(
        "Prefijo de código",
        max_length=5,
        blank=True,
        help_text="Solo para categorías serializadas. Ej: DET, REG, VAL."
    )

    estado = models.BooleanField(default=True)

    fecha_creacion = models.DateTimeField(auto_now_add=True)
    
    max_por_orden = models.PositiveSmallIntegerField(
        "Máximo por orden",
        null=True, blank=True,
        help_text="Unidades serializadas de esta categoría permitidas por orden. "
                  "Ej: 1 para medidor, regulador y válvula. Vacío = sin límite.",
    )

    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


# ============================================================
# PRODUCTO
# ============================================================

class Producto(models.Model):

    class TipoInventario(models.TextChoices):
        SERIALIZADO = "SERIALIZADO", "Serializado (una unidad = un código)"
        CANTIDAD = "CANTIDAD", "Por cantidad"

    class UnidadMedida(models.TextChoices):
        UNIDAD = "UNIDAD", "Unidad"
        METRO = "METRO", "Metro"
        KILOGRAMO = "KILOGRAMO", "Kilogramo"
        LITRO = "LITRO", "Litro"
        TARRO = "TARRO", "Tarro"
        ROLLO = "ROLLO", "Rollo"
        CAJA = "CAJA", "Caja"
        PAQUETE = "PAQUETE", "Paquete"

    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name="productos"
    )

    codigo_producto = models.CharField(
        max_length=30,
        unique=True
    )

    nombre = models.CharField(
        max_length=150
    )

    marca = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    referencia = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    medida = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    unidad_medida = models.CharField(
        max_length=20,
        choices=UnidadMedida.choices,
        default=UnidadMedida.UNIDAD
    )

    color = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    presentacion = models.CharField(
        "Presentación (tarro)",
        max_length=50,
        blank=True,
        null=True
    )

    tipo_inventario = models.CharField(
        max_length=20,
        choices=TipoInventario.choices
    )

    requiere_numero_serie = models.BooleanField(
        "Requiere número de serie físico",
        default=False,
        help_text=(
            "Actívelo cuando el producto tenga un número de serie "
            "físico que deba registrarse."
        )
    )

    estado = models.BooleanField(default=True)

    fecha_creacion = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        verbose_name = "Producto"
        verbose_name_plural = "Productos"
        ordering = ["nombre", "medida"]

    def __str__(self):
        return f"{self.codigo_producto} - {self.nombre}"

    @property
    def es_serializado(self):
        return self.tipo_inventario == self.TipoInventario.SERIALIZADO

    @property

    def nombre_completo(self):
        extra = " ".join(
            x for x in (
                self.marca,
                self.medida,
                self.color,
                self.presentacion
            )
            if x
        )
        return f"{self.nombre} {extra}".strip()


# ============================================================
# UNIDAD SERIALIZADA
# ============================================================

class UnidadSerializada(models.Model):

    class Estado(models.TextChoices):
        DISPONIBLE = "DISPONIBLE", "Disponible"
        ASIGNADO = "ASIGNADO", "Asignado"
        INSTALADO = "INSTALADO", "Instalado"
        DAÑADO = "DANADO", "Dañado"
        BAJA = "BAJA", "Baja"
        PERDIDA = "PERDIDA", "Pérdida"
        DESCUENTO = "DESCUENTO", "Descuento"

    remision = models.ForeignKey(
        RemisionIngreso, 
        on_delete=models.PROTECT, 
        blank=True, 
        null=True, 
        related_name="unidades"
    )
    
    producto = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name="unidades_serializadas"
    )

    codigo = models.CharField(
        max_length=50,
        unique=True
    )

    numero_serie = models.CharField(
        "Número de serie",
        max_length=100,
        blank=True,
        null=True
    )

    marca = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    referencia = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    medida = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    fecha_ingreso = models.DateField()

    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.DISPONIBLE
    )
    
    fecha_cambio_estado = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )

    observaciones = models.TextField(
        blank=True,
        null=True
    )

    class Meta:
        verbose_name = "Unidad serializada"
        verbose_name_plural = "Unidades serializadas"
        ordering = ["-fecha_ingreso", "-codigo"]

    def __str__(self):
        return self.codigo
    
    @property
    def etiqueta(self):
        """Texto para mostrar en selectores: serial primero, código como apoyo."""
        base = self.numero_serie or self.codigo
        if self.numero_serie:
            base = f"{self.numero_serie} · {self.codigo}"
        if self.medida:
            base += f" · {self.medida}"
        return base


# ============================================================
# INVENTARIO
# ============================================================


class Inventario(models.Model):

    producto = models.OneToOneField(
        Producto,
        on_delete=models.PROTECT,
        related_name="inventario"
    )

    cantidad_actual = models.PositiveIntegerField(default=0)

    cantidad_asignada = models.PositiveIntegerField(default=0)

    inventario_almacen = models.PositiveIntegerField(
        "Inventario de almacén",
        default=0
    )

    cantidad_minima = models.PositiveIntegerField(default=0)

    fecha_actualizacion = models.DateTimeField(auto_now=True)
    
    cantidad_danada = models.PositiveIntegerField(
        "Cantidad dañada en almacén",
        default=0
    )
    cantidad_perdida = models.PositiveIntegerField("Cantidad perdida", default=0)
    cantidad_descuento = models.PositiveIntegerField("Cantidad por descuento", default=0)
    

    class Meta:
        verbose_name = "Inventario"
        verbose_name_plural = "Inventario"
        ordering = ["producto__nombre", "producto__medida"]

    def __str__(self):
        return f"{self.producto.nombre} - Stock: {self.cantidad_actual}"

    @property
    def total(self):
        """Total histórico de unidades recibidas mediante entradas."""
        from django.db.models import Sum

        resultado = MovimientoInventario.objects.filter(
            producto_id=self.producto_id,
            tipo_movimiento=MovimientoInventario.TipoMovimiento.ENTRADA,
        ).aggregate(total=Sum("cantidad"))

        return resultado["total"] or 0

    @property
    def bajo_stock(self):
        return (
            self.cantidad_minima > 0
            and self.cantidad_actual <= self.cantidad_minima
        )

    @property
    def total_asignado(self):
        """Total de material actualmente asignado."""
        return sum(
            a.cantidad or 0
            for a in self.producto.asignaciones.all()
            if a.estado == Asignacion.Estado.ASIGNADA
        )

    @property
    def instalado_five(self):
        """Total de material instalado según CICB, excluyendo devueltas."""
        total = 0

        for a in self.producto.asignaciones.all():
            if a.estado == Asignacion.Estado.DEVUELTA:
                continue

            if a.estado == Asignacion.Estado.INSTALADA:
                total += a.cantidad or 0
            else:
                total += a.cantidad_instalada or 0

        return total

    @property
    def en_poder_tecnicos(self):
        """Material asignado que todavía no se ha instalado."""
        total = 0

        for a in self.producto.asignaciones.all():
            if a.estado == Asignacion.Estado.ASIGNADA:
                pendiente = max(
                    (a.cantidad or 0) - (a.cantidad_instalada or 0),
                    0
                )
                total += pendiente

        return total


# ============================================================
# ASIGNACIÓN
# ============================================================

class Asignacion(models.Model):

    class Estado(models.TextChoices):
        ASIGNADA = "ASIGNADA", "Asignada"
        INSTALADA = "INSTALADA", "Instalada"
        DEVUELTA = "DEVUELTA", "Devuelta"
        
    operacion = models.ForeignKey(
        "operaciones.Operacion",
        on_delete=models.PROTECT,
        related_name="materiales",
        null=True, blank=True,
    )

    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="asignaciones",
        verbose_name="Técnico",
    )

    producto = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name="asignaciones"
    )

    unidad_serializada = models.ForeignKey(
        UnidadSerializada,
        on_delete=models.PROTECT,
        related_name="asignaciones",
        blank=True,
        null=True
    )
    unidad_serializada_activa_id = models.GeneratedField(
        expression=models.Case(
            models.When(
                estado__in=["ASIGNADA", "INSTALADA"],
                then=models.F("unidad_serializada_id"),
            ),
            default=models.Value(None),
            output_field=models.BigIntegerField(),
        ),
        output_field=models.BigIntegerField(),
        db_persist=False,
    )

    cantidad = models.PositiveIntegerField(
        default=1
    )

    cantidad_instalada = models.PositiveIntegerField(
        "Cantidad instalada",
        default=0
    )

    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.ASIGNADA
    )

    fecha_asignacion = models.DateField(
        default=timezone.localdate
    )
    
    fecha_instalacion = models.DateField(null=True, blank=True)
    observaciones_instalacion = models.TextField(null=True, blank=True)

    observaciones = models.TextField(
        blank=True,
        null=True
    )

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="asignaciones_registradas"
    )

    fecha_modificacion = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        verbose_name = "Asignación"
        verbose_name_plural = "Asignaciones"
        ordering = ["-fecha_asignacion", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["unidad_serializada_activa_id"],
                name="uniq_asignacion_activa_por_unidad",
            ),
        ]
    def __str__(self):
        return f"{self.producto.nombre} -> {self.tecnico}"

    @property
    def cantidad_pendiente(self):

        if self.producto.es_serializado:

            return (
                0
                if self.estado in (
                    self.Estado.INSTALADA,
                    self.Estado.DEVUELTA,
                )
                else 1
            )

        return max(
            self.cantidad - self.cantidad_instalada,
            0
        )


# ============================================================
# MOVIMIENTO DE INVENTARIO
# ============================================================

class MovimientoInventario(models.Model):

    class TipoMovimiento(models.TextChoices):
        ENTRADA = "ENTRADA", "Entrada"
        SALIDA = "SALIDA", "Salida"
        AJUSTE = "AJUSTE", "Ajuste"
        DEVOLUCION = "DEVOLUCION", "Devolución"
        ASIGNACION = "ASIGNACION", "Asignación"
        DESASIGNACION = "DESASIGNACION", "Desasignación"
        INSTALACION = "INSTALACION", "Instalación"
        
    remision = models.ForeignKey(
        RemisionIngreso,
        on_delete=models.PROTECT,
        related_name="movimientos",
        blank=True,
        null=True
    )

    producto = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name="movimientos"
    )

    unidad_serializada = models.ForeignKey(
        UnidadSerializada,
        on_delete=models.PROTECT,
        related_name="movimientos",
        blank=True,
        null=True
    )

    asignacion = models.ForeignKey(
        Asignacion,
        on_delete=models.PROTECT,
        related_name="movimientos",
        blank=True,
        null=True
    )

    tipo_movimiento = models.CharField(
        max_length=20,
        choices=TipoMovimiento.choices
    )

    cantidad = models.PositiveIntegerField()

    fecha = models.DateTimeField(
        auto_now_add=True
    )

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="movimientos"
    )

    observacion = models.TextField(
        blank=True,
        null=True
    )

    class Meta:
        verbose_name = "Movimiento de inventario"
        verbose_name_plural = "Movimientos de inventario"
        ordering = ["-fecha", "-id"]

    def __str__(self):
        return f"{self.producto.nombre} - {self.tipo_movimiento} ({self.cantidad})"
    
from django.conf import settings
from django.db import models

class EntregaMaterial(models.Model):

    class Tipo(models.TextChoices):
        ENTREGA = "ENTREGA", "Entrega"
        DEVOLUCION = "DEVOLUCION", "Devolución"

    codigo = models.CharField(
        max_length=30,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )

    tipo = models.CharField(
        "Tipo de documento",
        max_length=15,
        choices=Tipo.choices,
        default=Tipo.ENTREGA,
        db_index=True,
    )

    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="entregas_recibidas",
    )

    # Responsable de almacén:
    # entrega el material o recibe la devolución.
    entregado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="entregas_realizadas",
        verbose_name="Responsable de almacén",
    )

    fecha = models.DateField()

    observaciones = models.TextField(blank=True)

    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "Entrega o devolución"
        verbose_name_plural = "Entregas y devoluciones"

    def save(self, *args, **kwargs):
        es_nuevo = self.pk is None

        super().save(*args, **kwargs)

        if not self.codigo:
            prefijo = (
                "DEV"
                if self.tipo == self.Tipo.DEVOLUCION
                else "ENT"
            )

            self.codigo = (
                f"{prefijo}-{self.fecha:%Y%m}-{self.pk:05d}"
            )

            super().save(update_fields=["codigo"])

    def __str__(self):
        return self.codigo or f"Documento {self.pk}"

    @property
    def total_cantidad(self):
        return sum(
            item.cantidad
            for item in self.items.all()
        )

class EntregaItem(models.Model):

    class EstadoRetorno(models.TextChoices):
        DISPONIBLE = "DISPONIBLE", "Disponible"
        DANADO = "DANADO", "Dañado"
        ANULADO = "ANULADO", "Anulado"      # solo IVT
        PERDIDO = "PERDIDO", "Perdido"      # solo IVT
        PERDIDA = "PERDIDA", "Pérdida"
        DESCUENTO = "DESCUENTO", "Descuento"

    entrega = models.ForeignKey(
        EntregaMaterial, on_delete=models.CASCADE, related_name="items",
    )

    # Null cuando la línea es de IVT
    producto = models.ForeignKey(
        "almacen.Producto", null=True, blank=True, on_delete=models.PROTECT,
    )

    # Rango de IVT (solo líneas de IVT)
    ivt_inicial = models.PositiveIntegerField(null=True, blank=True)
    ivt_final = models.PositiveIntegerField(null=True, blank=True)

    unidad = models.ForeignKey(
        "almacen.UnidadSerializada", null=True, blank=True, on_delete=models.PROTECT,
    )
    asignacion = models.ForeignKey(
        "almacen.Asignacion", null=True, blank=True, on_delete=models.PROTECT,
        related_name="items_devolucion",
    )
    serial = models.CharField(max_length=100, blank=True)
    cantidad = models.PositiveIntegerField(default=1)
    estado_retorno = models.CharField(
        max_length=15, choices=EstadoRetorno.choices, null=True, blank=True,
    )
    observacion = models.TextField(blank=True)

    class Meta:
        verbose_name = "Material de entrega o devolución"
        verbose_name_plural = "Materiales de entrega o devolución"

    def __str__(self):
        return f"{self.nombre_material} - {self.cantidad}"

        # ---- helpers para que PDF/Excel/plantillas traten IVT como un material ----
    @property
    def es_ivt(self):
        return self.ivt_inicial is not None

    @property
    def nombre_material(self):
        if self.es_ivt:
            return "Informe de Visita Técnica (IVT)"
        return self.producto.nombre_completo if self.producto_id else "—"

    @property
    def codigo_material(self):
        if self.es_ivt:
            return "IVT"
        return (self.producto.codigo_producto or "") if self.producto_id else ""

    @property
    def rango_ivt(self):
        """'00100 - 00149' (o '00100' si es uno solo)."""
        if not self.es_ivt:
            return ""
        if self.ivt_inicial == self.ivt_final:
            return f"{self.ivt_inicial:05d}"
        return f"{self.ivt_inicial:05d} - {self.ivt_final:05d}"

    @property
    def texto_ivt(self):
        """Rango + estado de retorno si es devolución."""
        if not self.es_ivt:
            return ""
        texto = self.rango_ivt
        if self.estado_retorno:
            texto += f" ({self.get_estado_retorno_display()})"
        return texto
class Inconsistencia(models.Model):

    class Tipo(models.TextChoices):
        NO_ASIGNADO = "NO_ASIGNADO", "No estaba asignado (figura disponible en almacén)"
        OTRO_TECNICO = "OTRO_TECNICO", "Estaba asignado a otro técnico"
        NO_REGISTRADO = "NO_REGISTRADO", "Serial inexistente (BSI no lo ingresó al sistema)"
        YA_INSTALADO = "YA_INSTALADO", "Ya figuraba instalado"
        NO_UTILIZABLE = "NO_UTILIZABLE", "Figura dañado o dado de baja"
        EXCEDE_CANTIDAD = "EXCEDE_CANTIDAD", "Instaló más de lo asignado"
        SIN_STOCK = "SIN_STOCK", "No asignado y sin existencias en el sistema"
        IVT_NO_REGISTRADO = "IVT_NO_REGISTRADO", "IVT inexistente (no está registrado en el sistema)"
        IVT_NO_ASIGNADO = "IVT_NO_ASIGNADO", "IVT no asignado al técnico (figura en almacén)"
        IVT_OTRO_TECNICO = "IVT_OTRO_TECNICO", "IVT asignado a otro técnico"
        IVT_YA_USADO = "IVT_YA_USADO", "IVT ya usado en otra orden"
        IVT_NO_UTILIZABLE = "IVT_NO_UTILIZABLE", "IVT anulado o perdido"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de revisar"
        RESUELTA = "RESUELTA", "Resuelta"

    tipo = models.CharField(max_length=20, choices=Tipo.choices, db_index=True)
    estado = models.CharField(max_length=10, choices=Estado.choices,
                              default=Estado.PENDIENTE, db_index=True)

    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name="inconsistencias")
    producto = models.ForeignKey(Producto, null=True, blank=True,
                                 on_delete=models.PROTECT, related_name="inconsistencias")
    unidad_serializada = models.ForeignKey(UnidadSerializada, null=True, blank=True,
                                           on_delete=models.PROTECT,
                                           related_name="inconsistencias")
    serial_reportado = models.CharField(max_length=100, blank=True)
    cantidad = models.PositiveIntegerField(default=1)

    # True = el sistema corrigió el inventario y sí instaló.
    # False = solo se reportó, el inventario no se tocó.
    instalado = models.BooleanField(default=False)

    detalle = models.TextField(blank=True)
    operacion = models.ForeignKey("operaciones.Operacion", null=True, blank=True,
                                  on_delete=models.PROTECT, related_name="inconsistencias")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name="inconsistencias_registradas")
    fecha = models.DateTimeField(auto_now_add=True)

    resuelto_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.PROTECT,
                                     related_name="inconsistencias_resueltas")
    fecha_resolucion = models.DateTimeField(null=True, blank=True)
    nota_resolucion = models.TextField(blank=True)
    
    asignacion_anterior = models.ForeignKey(
        "almacen.Asignacion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inconsistencias_origen",
    )

    estado_anterior = models.CharField(
        max_length=20,
        blank=True,
        null=True,
    )

    tecnico_anterior = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inconsistencias_asignacion_anterior",
    )
    asignacion_regularizada = models.ForeignKey(
        "almacen.Asignacion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inconsistencias_regularizacion",
    )

    class Meta:
        verbose_name = "Inconsistencia"
        verbose_name_plural = "Inconsistencias"
        ordering = ["-fecha", "-id"]

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.serial_reportado or self.producto}"
    
class CajaIVT(models.Model):
    remision = models.ForeignKey(
        RemisionIngreso, null=True, blank=True,
        on_delete=models.PROTECT, related_name="cajas_ivt",
    )
    numero_caja = models.PositiveSmallIntegerField(default=1)
    consecutivo_inicial = models.PositiveIntegerField()
    consecutivo_final = models.PositiveIntegerField()
    cantidad = models.PositiveIntegerField()
    fecha_ingreso = models.DateField()
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name="cajas_ivt_registradas")
    observacion = models.TextField(blank=True)

    class Meta:
        ordering = ["consecutivo_inicial"]

    def __str__(self):
        return f"Caja {self.numero_caja} · {self.consecutivo_inicial:05d}-{self.consecutivo_final:05d}"


class IVT(models.Model):

    class Estado(models.TextChoices):
        DISPONIBLE = "DISPONIBLE", "Disponible (almacén)"
        ASIGNADO = "ASIGNADO", "Asignado (pendiente)"
        INSTALADO = "INSTALADO", "Instalado"
        ANULADO = "ANULADO", "Anulado"
        PERDIDO = "PERDIDO", "Perdido"

    numero = models.PositiveIntegerField(unique=True)
    caja = models.ForeignKey(CajaIVT, on_delete=models.PROTECT, related_name="ivts")
    estado = models.CharField(max_length=12, choices=Estado.choices,
                              default=Estado.DISPONIBLE, db_index=True)
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.PROTECT, related_name="ivts")
    operacion = models.ForeignKey("operaciones.Operacion", null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name="ivts")
    operacion_instalada_id = models.GeneratedField(
        expression=models.Case(
            models.When(
                estado="INSTALADO",
                then=models.F("operacion_id"),
            ),
            default=models.Value(None),
            output_field=models.BigIntegerField(),
        ),
        output_field=models.BigIntegerField(),
        db_persist=False,
    )
    fecha_asignacion = models.DateField(null=True, blank=True)
    fecha_instalacion = models.DateField(null=True, blank=True)
    # Instalado, pero el técnico perdió el papel físico
    fisico_perdido = models.BooleanField(default=False)
    fecha_cambio_estado = models.DateTimeField(null=True, blank=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "IVT"
        verbose_name_plural = "IVT"
        indexes = [models.Index(fields=["estado", "tecnico"])]
        constraints = [
            models.UniqueConstraint(
                fields=["operacion_instalada_id"],
                name="uniq_ivt_instalado_por_operacion",
            ),
        ]

    def __str__(self):
        return self.codigo

    @property
    def codigo(self):
        return f"{self.numero:05d}"


class MovimientoIVT(models.Model):
    ivt = models.ForeignKey(IVT, on_delete=models.CASCADE, related_name="movimientos")
    estado_anterior = models.CharField(max_length=12, blank=True)
    estado_nuevo = models.CharField(max_length=12)
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="+")
    operacion = models.ForeignKey("operaciones.Operacion", null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name="+")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name="+")
    fecha = models.DateTimeField(auto_now_add=True)
    observacion = models.TextField(blank=True)

    class Meta:
        ordering = ["-fecha", "-id"]

class NumeroProducto(models.Model):
    producto_id = models.PositiveBigIntegerField(unique=True)
    valor = models.PositiveIntegerField()