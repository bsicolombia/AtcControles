import re
import unicodedata

from datetime import date


FECHA_INICIO_CONCILIACION = None

STATUS_ALMACEN = {"ALMA"}

CODIGOS_EXCLUIDOS_VANTI = {
    "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09", "N10",
    "N11", "N12", "N13", "N14", "N15", "U01", "U02", "UHH1",
    "C1", "C2", "CC1", "CC2", "B1", "AC", "FA", "FM","3000024"
}

MATERIALES_SIN_ALERTA = set()

TIPOS_SIN_ODS = [
    "WM-Reparación sin ods centro de medición"
]

MATERIALES_CONCILIABLES = {
    "2000005", "2000007", "2000009", "2000013", "2000063", "2000064",
    "2000905", "2000906", "2000925", "2000926", "2000927", "2001006",
    "2600017", "2600951", "2600952", "2600953", "2600954", "2600955",
    "2600956", "2600957", "2600958", "2600959", "2600960", "2600961",
    "2600962", "2600963", "2600964",
    "3000072", "3000074", "3000075", "3000076", "3000078",
    "3000009", "3000010", "3000012", "3000013", "3000014",
    "3001513", "3001517", "3000003", "3000004",
    "T81", "T82", "EM01", "EM02", "EM03",
}

DIAS_GRACIA_SAP = 3

# Tipos de movimiento
CONSUMO = "CONSUMO"
CORRECCION = "CORRECCION"
RECEPCION = "RECEPCION"
AJUSTE = "AJUSTE"
OTRO = "OTRO"

TIPOS_CON_ORDEN = (
    CONSUMO,
    CORRECCION,
)

# Únicamente estas clases fijas se reconocen.
_FIJOS = {
    "311": RECEPCION,
    "702": AJUSTE,
    "708": AJUSTE,
}


def tipo_movimiento(clase):
    """
    Clasifica exclusivamente:
    311       = entrega VANTI a BSI
    702/708   = ajustes de auditoría
    Z impar   = instalación
    Z par     = corrección

    Las demás clases quedan como OTRO y deben ignorarse.
    """

    c = str(clase or "").strip().upper()

    if c in _FIJOS:
        return _FIJOS[c]

    m = re.fullmatch(r"Z(\d{2})", c)

    if m:
        numero = int(m.group(1))

        return CONSUMO if numero % 2 else CORRECCION

    return OTRO


def movimiento_permitido(clase):
    """
    Indica si una clase SAP está dentro del alcance.
    """

    return tipo_movimiento(clase) != OTRO


class ErrorConfiguracion(Exception):
    pass


def normalizar(texto):
    s = (
        unicodedata.normalize("NFKD", str(texto or ""))
        .encode("ascii", "ignore")
        .decode()
    )

    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def tipos_sin_ods(estricto=False):
    from operaciones.models import TipoOperacion

    buscados = {
        normalizar(n): n
        for n in TIPOS_SIN_ODS
    }

    todos = list(TipoOperacion.objects.all())

    encontrados = [
        t for t in todos
        if normalizar(t.nombre) in buscados
    ]

    if estricto:
        hallados = {
            normalizar(t.nombre)
            for t in encontrados
        }

        faltan = [
            n for k, n in buscados.items()
            if k not in hallados
        ]

        if faltan:
            parecidos = [
                t.nombre
                for t in todos
                if "sin ods" in normalizar(t.nombre)
            ][:8]

            raise ErrorConfiguracion(
                "No encontré el tipo de operación "
                + "«" + "», «".join(faltan) + "»."
                + (
                    " Tipos parecidos: "
                    + "; ".join(parecidos) + "."
                    if parecidos else ""
                )
                + " Ajuste TIPOS_SIN_ODS en almacen/config_sap.py "
                  "con el nombre exacto."
            )

    return encontrados