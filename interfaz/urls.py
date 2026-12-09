from django.urls import path

from . import views

app_name = "interfaz"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("ejemplos/<path:nombre>", views.ejemplo, name="ejemplo"),
    path("api/detectar/", views.api_detectar, name="api_detectar"),
    path("api/ejecutar/", views.api_ejecutar, name="api_ejecutar"),
    path("api/trabajos/<str:id_trabajo>/", views.api_trabajo, name="api_trabajo"),
    path("api/motores/", views.api_motores, name="api_motores"),
    path("trabajos/<str:id_trabajo>/sql-corregido/", views.descargar_sql, name="descargar_sql"),
]
