import json
import logging
import os

from collections import defaultdict
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Count, Min
from django.http import (
    HttpResponse,
    HttpResponseRedirect,
    FileResponse,
    Http404,
)
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import (
    CreateView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)
from django.contrib.auth.models import User
from openpyxl import Workbook

from .models import MovimientoSAP
from .actividad import registrar
from .resumen import MESES, url_con, resumen_ejecucion
from . import services_sap
from .forms import OperacionEditarForm

from operaciones.models import (
    Anomalia,
    Operacion,
    RegistroSAP,
    Mb51,
    TipoOperacion,
    contexto_tipos,
    RegistroActividad,
)

from almacen import services as services_inventario
from almacen.views import FormPageMixin
from almacen.forms import Mb51Form
from almacen.models import (
    Asignacion,
    Producto,
    Inconsistencia,
    Categoria,
    UnidadSerializada,
)

from usuarios.roles import (
    ADMINISTRADOR,
    ROLES_ALMACEN,
    DIGITADOR,
    COORDINADOR,
    ROLES_DIGITADOR,
)
from usuarios.mixins import RolRequeridoMixin

User = get_user_model()

E = RegistroSAP.Estado

E = RegistroSAP.Estado


from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from django.db.models import Count, Q

from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# Todos los estados "ejecutada" (incluye con fuga / sin fugas) y "no ejecutada"

















# ------------------------------------------------------------------
# CICB vs SAP
# ------------------------------------------------------------------


# ------------------------------------------------------------------
# CICB vs SAP
# ------------------------------------------------------------------

        

    




    
import json
import os

from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_protect





