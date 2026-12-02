# operaciones/signals.py
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from almacen.models import Asignacion
from operaciones.models import Operacion
from operaciones import services_sap

@receiver([post_save, post_delete], sender=Asignacion)
def _asignacion_cambio(sender, instance, **kwargs):
    if instance.operacion_id:
        services_sap.reconciliar_ordenes_seguro(instance.operacion.numero_orden)

@receiver(post_save, sender=Operacion)
def _operacion_cambio(sender, instance, **kwargs):
    services_sap.reconciliar_ordenes_seguro(instance.numero_orden)