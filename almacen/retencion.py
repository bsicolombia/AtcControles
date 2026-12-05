# almacen/retencion.py

import logging

from django.db import transaction

MAX_CARGAS = 10

logger = logging.getLogger(__name__)


def podar_cargas(modelo, maximo=MAX_CARGAS, **filtros):
    """
    Conserva las últimas `maximo` cargas del modelo y filtros indicados.

    Ejemplo:
        podar_cargas(Carga, tipo="MB51")
        podar_cargas(Carga, tipo="MB52")
        podar_cargas(Carga, tipo="IQ09")
    """

    if maximo < 1:
        raise ValueError("El máximo de cargas debe ser mayor que cero.")

    with transaction.atomic():

        # Identificar las cargas más recientes que se conservarán.
        conservar = list(
            modelo.objects
            .filter(**filtros)
            .order_by("-pk")
            .values_list("pk", flat=True)[:maximo]
        )

        # Obtener las cargas antiguas que deben eliminarse.
        sobrantes = list(
            modelo.objects
            .filter(**filtros)
            .exclude(pk__in=conservar)
        )

        if not sobrantes:
            return 0

        archivos = []

        for carga in sobrantes:
            campo = getattr(carga, "archivo", None)

            if campo and getattr(campo, "name", ""):
                archivos.append((campo.storage, campo.name))

            # Elimina la carga y sus relaciones CASCADE.
            carga.delete()

        # Los archivos físicos solo se eliminan si se confirma
        # la transacción de base de datos.
        def borrar_archivos():
            for storage, nombre in archivos:
                try:
                    storage.delete(nombre)
                except Exception:
                    logger.exception(
                        "No se pudo borrar el archivo antiguo: %s",
                        nombre,
                    )

        transaction.on_commit(borrar_archivos)

        return len(sobrantes)