from django.http import HttpResponse
from openpyxl.styles import Font, Alignment
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment
from almacen.reportes.inventario import (
    COLUMNAS_INVENTARIO, _fila_inventario,
    _fila_recibido_remision, _total_recibido_remision,
)
from ..selectors import _inventarios_para_exportar, _datos_reporte_tecnico
from ..reportes.comunes import (
    _estilo_tabla, _hoja_carta, _respuesta_pdf, _respuesta_excel, formato_fecha,
)
from .inventario import InventarioListView
from ..reportes.comunes import _estilo_tabla, _hoja_carta, _respuesta_pdf, _respuesta_excel

# ============================================================
# INVENTARIO GENERAL - EXCEL
# ============================================================

class InventarioExcelView(InventarioListView):

    def get(self, request, *args, **kwargs):
        inventarios, remisiones = _inventarios_para_exportar(request)
        wb = Workbook()

        # ---- Hoja de remisión (solo si la búsqueda coincide con una) ----
        if remisiones:
            wr = wb.active
            wr.title = "Remisión"
            wr.append(["LO QUE LLEGÓ EN LA REMISIÓN"])
            wr["A1"].font = Font(bold=True, size=12, color="1E3A5F")
            wr.append([])

            for r in remisiones:
                wr.append(["Remisión", r.numero_remision,
                           "Fecha recibo BSI", formato_fecha(r.fecha_recibo_bsi)])
                wr.append(["Recogido por", r.recogido_por or "",
                           "Recibido almacén por", r.recibido_almacen_por or ""])
                wr.append([])
            for fila in wr.iter_rows(min_row=3):
                for c in fila:
                    if c.value in ("Remisión", "Recogido por",
                                   "Fecha recibo BSI", "Recibido almacén por"):
                        c.font = Font(bold=True, size=9)

            fila_enc = wr.max_row + 1
            wr.append(["Código", "Material", "Tipo material",
                       "Recibido en remisión"])
            for inv in inventarios:
                wr.append(_fila_recibido_remision(inv))
            wr.append(["", "", "TOTAL RECIBIDO",
                       _total_recibido_remision(inventarios)])

            _estilo_tabla(wr, fila_enc, [14, 48, 22, 18])
            # cantidades centradas y fila de total en negrita
            for fila in wr.iter_rows(min_row=fila_enc + 1):
                fila[3].alignment = Alignment(
                    horizontal="center", vertical="center")
            for c in wr[wr.max_row]:
                c.font = Font(bold=True, size=9)
            wr.auto_filter.ref = None  # el total no debe filtrarse
            _hoja_carta(wr, vertical=True)
            ws = wb.create_sheet("Inventario general")
        else:
            ws = wb.active
            ws.title = "Inventario general"

        # ---- Inventario general ----
        ws.append(COLUMNAS_INVENTARIO)
        for inv in inventarios:
            ws.append(_fila_inventario(inv, ("Stock bajo", "Normal")))
        _estilo_tabla(ws, 1, [11, 34, 11] + [10] * 10 + [11])
        for fila in ws.iter_rows(min_row=2):
            for c in fila[3:13]:
                c.alignment = Alignment(horizontal="center", vertical="center")
        _hoja_carta(ws, vertical=True)

        response = _respuesta_excel("inventario_general.xlsx")
        wb.save(response)
        return response



# ============================================================
# INVENTARIO GENERAL - PDF
# ============================================================

class InventarioPdfView(InventarioListView):

    def get(self, request, *args, **kwargs):
        inventarios, remisiones = _inventarios_para_exportar(request)
        elementos = []

        # ---- Bloque de remisión ----
        if remisiones:
            for r in remisiones:
                elementos.append({"titulo": (
                    f"REMISIÓN {r.numero_remision}"
                    f"  |  Recibo BSI: {formato_fecha(r.fecha_recibo_bsi) or '—'}"
                    f"  |  Recogido por: {r.recogido_por or '—'}"
                    f"  |  Recibido en almacén por: {r.recibido_almacen_por or '—'}"
                )})

            tabla_rem = [["Código", "Material", "Tipo", "Recibido en remisión"]]
            for inv in inventarios:
                tabla_rem.append(_fila_recibido_remision(inv))
            tabla_rem.append(
                ["", "", "TOTAL RECIBIDO", _total_recibido_remision(inventarios)]
            )

            elementos.append({"titulo": "LO QUE LLEGÓ EN LA REMISIÓN"})
            elementos.append((tabla_rem, [1.2, 5, 2, 1.6]))
            elementos.append(
                {"titulo": "ESTADO ACTUAL DE ESOS MATERIALES (INVENTARIO GENERAL)"}
            )

        # ---- Inventario general ----
        datos = [COLUMNAS_INVENTARIO]
        for inv in inventarios:
            datos.append(_fila_inventario(inv, ("Bajo", "Normal")))
        #                 Cód  Material Tipo   Recib  Disp.ALM  Disp.VANTI  Dañado  Asign  En poder  Inst.CICB  SAP   Físico  Mínimo  Alerta
        elementos.append((datos, [1.1, 3.0, 0.95, 0.9, 1.0, 1.15, 0.9, 0.9, 0.9, 0.9, 0.8, 0.9, 0.8, 0.9]))

        return _respuesta_pdf(
            "inventario_general.pdf", elementos,
            "REPORTE GENERAL DE INVENTARIO", orientacion="vertical",
        )

# ============================================================
# REPORTE DEL TECNICO - EXCEL
# ============================================================
class InventarioTecnicoExcelView(InventarioListView):

    def get(self, request, *args, **kwargs):
        datos = _datos_reporte_tecnico(request)
        if not datos:
            return HttpResponse("Seleccione un técnico válido.", status=400)

        tecnico = datos["tecnico"]
        wb = Workbook()

        # ---------- Resumen ----------
        ws = wb.active
        ws.title = "Resumen"
        filas = [
            ("Técnico", tecnico.get_full_name() or tecnico.username),
            ("Cédula", getattr(tecnico, "cedula", "") or ""),
            ("Supervisor", datos["supervisor"]),
            ("Total asignado", datos["total_asignado"]),
            ("Instalado según CICB", datos["total_instalado"]),
            ("Instalado según SAP", datos["total_sap"]),
            ("Pendiente por instalar", datos["total_pendiente"]),
            ("Diferencia CICB / SAP", datos["diferencia"]),
            ("Seriales en poder (sin instalar)", len(datos["seriales_en_poder"])),
            ("Seriales instalados", len(datos["seriales_instalados"])),
            ("Inconsistencias pendientes", len(datos["inconsistencias"])),
        ]
        ws.append(["REPORTE DE MATERIALES POR TÉCNICO"])
        ws["A1"].font = Font(bold=True, size=12)
        ws.append([])
        for k, v in filas:
            ws.append([k, v])
            ws.cell(ws.max_row, 1).font = Font(bold=True, size=9)
        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 34
        _hoja_carta(ws)

        # ---------- Material por cantidad ----------
        wm = wb.create_sheet("Material")
        wm.append(["Código", "Material", "Asignado", "Instalado CICB",
                   "Instalado SAP", "Diferencia", "Debe tener"])
        for p in datos["material_cantidad"]:
            wm.append([
                p["producto"].codigo_producto or "",
                p["producto"].nombre_completo or "",
                p["asignados"], p["five"], p["sap"],
                p["diferencia"], p["debe_tener"],
            ])
        _estilo_tabla(wm, 1, [12, 42, 11, 13, 13, 11, 11])
        _hoja_carta(wm)

        # ---------- Serializados ----------
        wsr = wb.create_sheet("Seriales")
        wsr.append(["Situación", "Material", "Código unidad", "Serial",
                    "Orden", "Cuenta contrato", "F. asignación", "F. instalación"])
        for situacion, lista in (
            ("EN PODER (sin instalar)", datos["seriales_en_poder"]),
            ("INSTALADO", datos["seriales_instalados"]),
        ):
            for a in lista:
                u, op = a.unidad_serializada, a.operacion
                wsr.append([
                    situacion,
                    a.producto.nombre_completo or "",
                    u.codigo if u else "",
                    (u.numero_serie if u else "") or "",
                    op.numero_orden if op else "",
                    op.numero_cuenta_contrato if op else "",
                    formato_fecha(a.fecha_asignacion),
                    formato_fecha(a.fecha_instalacion),
                ])
        _estilo_tabla(wsr, 1, [20, 34, 15, 17, 12, 15, 12, 12])
        _hoja_carta(wsr)

        # ---------- IVT ----------
        wi = wb.create_sheet("IVT")
        wi.append(["Número IVT", "Estado", "Orden", "Remisión",
                   "F. asignación", "F. instalación", "Físico perdido"])
        for ivt in datos["ivts"]:
            wi.append([
                ivt.codigo, ivt.get_estado_display(),
                ivt.operacion.numero_orden if ivt.operacion else "",
                ivt.caja.remision.numero_remision
                if ivt.caja and ivt.caja.remision else "",
                formato_fecha(ivt.fecha_asignacion), formato_fecha(ivt.fecha_instalacion),
                "Sí" if ivt.fisico_perdido else "No",
            ])
        _estilo_tabla(wi, 1, [13, 14, 14, 16, 13, 13, 12])
        _hoja_carta(wi)

        # ---------- Inconsistencias ----------
        wc = wb.create_sheet("Inconsistencias")
        wc.append(["Tipo", "Material", "Serial reportado", "Cantidad",
                   "Orden", "Detalle"])
        for n in datos["inconsistencias"]:
            wc.append([
                n.get_tipo_display(),
                n.producto.nombre_completo if n.producto else "",
                n.serial_reportado or "",
                n.cantidad or "",
                n.operacion.numero_orden if n.operacion else "",
                n.detalle or "",
            ])
        _estilo_tabla(wc, 1, [26, 32, 16, 9, 12, 44])
        _hoja_carta(wc)

        response = _respuesta_excel(f"reporte_tecnico_{tecnico.pk}.xlsx")
        wb.save(response)
        return response


# ============================================================
# REPORTE DEL TECNICO - PDF
# ============================================================
class InventarioTecnicoPdfView(InventarioListView):

    def get(self, request, *args, **kwargs):
        datos = _datos_reporte_tecnico(request)
        if not datos:
            return HttpResponse("Seleccione un técnico válido.", status=400)

        tecnico = datos["tecnico"]
        elementos = [
            {"titulo": (
                f"Técnico: {tecnico.get_full_name() or tecnico.username}"
                f"  |  Cédula: {getattr(tecnico, 'cedula', '') or '—'}"
                f"  |  Supervisor: {datos['supervisor']}"
            )},
            {"titulo": "RESUMEN"},
            ([
                ["Concepto", "Cantidad"],
                ["Total asignado", datos["total_asignado"]],
                ["Instalado según CICB", datos["total_instalado"]],
                ["Instalado según SAP", datos["total_sap"]],
                ["Pendiente por instalar", datos["total_pendiente"]],
                ["Diferencia CICB / SAP", datos["diferencia"]],
                ["Seriales en poder (sin instalar)", len(datos["seriales_en_poder"])],
                ["Seriales instalados", len(datos["seriales_instalados"])],
            ], [4, 1]),
        ]

        # ---- Material por cantidad ----
        if datos["material_cantidad"]:
            tabla = [["Código", "Material", "Asignado", "Inst. CICB",
                      "Inst. SAP", "Dif.", "Debe tener"]]
            for p in datos["material_cantidad"]:
                tabla.append([
                    p["producto"].codigo_producto or "",
                    p["producto"].nombre_completo or "",
                    p["asignados"], p["five"], p["sap"],
                    p["diferencia"], p["debe_tener"],
                ])
            elementos += [
                {"titulo": "MATERIAL POR CANTIDAD (qué tiene, qué instaló, qué debe tener)"},
                (tabla, [1.2, 4, 1, 1, 1, 0.8, 1]),
            ]

        # ---- Serializados: resumen CICB vs SAP ----
        if datos["serializados_resumen"]:
            tabla = [["Código", "Material", "Asignado", "Inst. CICB",
                      "Inst. SAP", "Dif.", "Debe tener"]]
            for p in datos["serializados_resumen"]:
                tabla.append([
                    p["producto"].codigo_producto or "",
                    p["producto"].nombre_completo or "",
                    p["asignados"], p["five"], p["sap"],
                    p["diferencia"], p["debe_tener"],
                ])
            elementos += [
                {"titulo": "SERIALIZADOS · RESUMEN POR MATERIAL"},
                (tabla, [1.2, 4, 1, 1, 1, 0.8, 1]),
            ]

        def tabla_seriales(lista, instalado):
            cab = ["Material", "Código unidad", "Serial", "Orden", "Cuenta",
                   "F. instalación" if instalado else "F. asignación"]
            filas = [cab]
            for a in lista:
                u, op = a.unidad_serializada, a.operacion
                filas.append([
                    a.producto.nombre_completo or "",
                    u.codigo if u else "",
                    (u.numero_serie if u else "") or "",
                    op.numero_orden if op else "",
                    op.numero_cuenta_contrato if op else "",
                    formato_fecha(a.fecha_instalacion if instalado else a.fecha_asignacion),
                ])
            return filas, [3.2, 1.4, 1.6, 1.2, 1.3, 1.1]

        if datos["seriales_en_poder"]:
            elementos += [
                {"titulo": "SERIALES EN PODER DEL TÉCNICO (sin instalar)"},
                tabla_seriales(datos["seriales_en_poder"], False),
            ]
        if datos["seriales_instalados"]:
            elementos += [
                {"titulo": "SERIALES INSTALADOS"},
                tabla_seriales(datos["seriales_instalados"], True),
            ]

        # ---- IVT ----
        if datos["ivts"]:
            tabla = [["IVT", "Estado", "Orden", "Remisión", "F. asig.", "F. inst."]]
            for ivt in datos["ivts"]:
                tabla.append([
                    ivt.codigo, ivt.get_estado_display(),
                    ivt.operacion.numero_orden if ivt.operacion else "",
                    ivt.caja.remision.numero_remision
                    if ivt.caja and ivt.caja.remision else "",
                    formato_fecha(ivt.fecha_asignacion), formato_fecha(ivt.fecha_instalacion),
                ])
            elementos += [{"titulo": "IVT"}, (tabla, [1, 1.2, 1.2, 1.5, 1.1, 1.1])]

        # ---- Inconsistencias ----
        if datos["inconsistencias"]:
            tabla = [["Tipo", "Material", "Serial", "Cant.", "Orden", "Detalle"]]
            for n in datos["inconsistencias"]:
                tabla.append([
                    n.get_tipo_display(),
                    n.producto.nombre_completo if n.producto else "",
                    n.serial_reportado or "",
                    n.cantidad or "",
                    n.operacion.numero_orden if n.operacion else "",
                    n.detalle or "",
                ])
            elementos += [
                {"titulo": "INCONSISTENCIAS PENDIENTES"},
                (tabla, [1.8, 2.4, 1.3, 0.6, 1.1, 3]),
            ]

        return _respuesta_pdf(
            f"reporte_tecnico_{tecnico.pk}.pdf", elementos,
            "REPORTE INDIVIDUAL DE TÉCNICO", orientacion="vertical",
        )