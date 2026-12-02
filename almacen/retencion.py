# almacen/retencion.py
"""
Retención de cargas: se conservan como máximo MAX_CARGAS por tipo de carga
(MB51, IQ09, MB52). Al subir una nueva y superar el límite, se borra la más
antigua: el registro (y todo lo que cuelga de él por CASCADE) y el archivo físico.
"""
import logging

from django.db import transaction

MAX_CARGAS = 10


def podar_cargas(modelo, maximo=MAX_CARGAS, **filtros):
    """
    Deja las `maximo` cargas más recientes de `modelo` y borra las demás.

    - Ordena por pk descendente (la carga nueva siempre tiene el pk más alto).
    - La carga recién creada NUNCA se borra: está dentro de las más recientes.
    - El archivo físico se borra solo si la transacción se confirma (on_commit).
    - `filtros` permite podar por subconjunto, p. ej. podar_cargas(Carga, tipo="IQ09").

    Devuelve cuántas cargas se eliminaron.
    """
    conservar = list(
        modelo.objects.filter(**filtros)
        .order_by("-pk")
        .values_list("pk", flat=True)[:maximo]
    )
    if len(conservar) < maximo:
        return 0

    sobrantes = list(
        modelo.objects.filter(**filtros).exclude(pk__in=conservar)
    )
    if not sobrantes:
        return 0

    archivos = []
    for carga in sobrantes:
        campo = getattr(carga, "archivo", None)
        if campo and getattr(campo, "name", ""):
            archivos.append((campo.storage, campo.name))
        carga.delete()

    def _borrar_archivos():
        for storage, nombre in archivos:
            try:
                storage.delete(nombre)
            except Exception:
                logging.getLogger(__name__).exception(
                    "No se pudo borrar el archivo antiguo %s", nombre
                )

    transaction.on_commit(_borrar_archivos)
    return len(sobrantes)