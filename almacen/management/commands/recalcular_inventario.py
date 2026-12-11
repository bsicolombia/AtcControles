from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Sum

from almacen.models import (
    Asignacion, Inventario, MovimientoInventario, UnidadSerializada,
)

E = UnidadSerializada.Estado
EA = Asignacion.Estado
Mov = MovimientoInventario.TipoMovimiento


class Command(BaseCommand):
    help = (
        "Serializados: recalcula los contadores desde las unidades. "
        "Por cantidad: solo informa diferencias. Sin --aplicar no guarda nada."
    )

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true")

    @transaction.atomic
    def handle(self, *args, **opts):
        aplicar = opts["aplicar"]

        for inv in (
            Inventario.objects.select_for_update().select_related("producto")
        ):
            p = inv.producto

            if p.es_serializado:
                conteo = dict(
                    UnidadSerializada.objects.filter(producto=p)
                    .values_list("estado")
                    .annotate(n=Count("id"))
                )
                nuevo = {
                    "cantidad_actual": conteo.get(E.DISPONIBLE, 0),
                    "cantidad_asignada": conteo.get(E.ASIGNADO, 0),
                    "cantidad_danada": conteo.get(E.DAÑADO, 0),
                }
                cambios = {
                    c: (getattr(inv, c), v)
                    for c, v in nuevo.items() if getattr(inv, c) != v
                }
                if not cambios:
                    continue

                detalle = ", ".join(f"{c}: {a} -> {n}" for c, (a, n) in cambios.items())
                self.stdout.write(f"[SERIALIZADO] {p.codigo_producto}  {detalle}")

                if aplicar:
                    for c, (_, n) in cambios.items():
                        setattr(inv, c, n)
                    inv.save(update_fields=[*cambios, "fecha_actualizacion"])

            else:
                # Por cantidad no hay una fuente única de verdad: solo se informa.
                entradas = (
                    MovimientoInventario.objects
                    .filter(producto=p, tipo_movimiento=Mov.ENTRADA)
                    .aggregate(t=Sum("cantidad"))["t"] or 0
                )
                asigs = Asignacion.objects.filter(
                    producto=p, unidad_serializada__isnull=True
                )
                pendiente = sum(
                    a.cantidad_pendiente for a in asigs.filter(estado=EA.ASIGNADA)
                )
                instalado = (
                    asigs.filter(estado=EA.INSTALADA)
                    .aggregate(t=Sum("cantidad"))["t"] or 0
                )
                esperado = entradas - pendiente - instalado - (inv.cantidad_danada or 0)

                if esperado != inv.cantidad_actual or pendiente != inv.cantidad_asignada:
                    self.stdout.write(
                        f"[CANTIDAD] {p.codigo_producto}  "
                        f"disponible guardado={inv.cantidad_actual} esperado={esperado} | "
                        f"asignado guardado={inv.cantidad_asignada} esperado={pendiente} "
                        f"(entradas={entradas}, instalado={instalado})"
                    )

        self.stdout.write(
            self.style.SUCCESS("Cambios aplicados.") if aplicar
            else "Simulación: no se guardó nada. Use --aplicar para corregir."
        )