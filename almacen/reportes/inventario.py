

# ============================================================
# INVENTARIO GENERAL - ENCABEZADOS (iguales en Excel y PDF)
# ============================================================
COLUMNAS_INVENTARIO = [
    "Código", "Material", "Tipo", "Recibido",
    "Disponible ALM", "Disponible Para VANTI", "Dañado",
    "Asignado", "En poder", "Inst. CICB", "SAP",
    "Inv. Físico", "Mínimo", "Alerta",
]


def _fila_inventario(inv, texto_alerta=("Bajo", "Normal")):
    return [
        inv.producto.codigo_producto or "",
        inv.producto.nombre_completo or "",
        inv.producto.categoria.nombre if inv.producto.categoria else "",
        inv.total or 0,
        inv.cantidad_actual or 0,
        inv.disponible_vanti,
        inv.cantidad_danada or 0,
        inv.asignado_estado,
        inv.en_poder_tecnicos,
        inv.five,
        inv.sap,
        inv.inventario_almacen or 0,
        inv.cantidad_minima or 0,
        texto_alerta[0] if inv.bajo_stock else texto_alerta[1],
    ]

def _fila_recibido_remision(inv):
    return [
        inv.producto.codigo_producto or "",
        inv.producto.nombre_completo or "",
        inv.producto.categoria.nombre if inv.producto.categoria else "",
        inv.rem_recibido,
    ]

def _total_recibido_remision(inventarios):
    return sum((inv.rem_recibido or 0) for inv in inventarios)
