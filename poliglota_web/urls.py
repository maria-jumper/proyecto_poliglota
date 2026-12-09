from django.urls import include, path

urlpatterns = [
    path("", include("interfaz.urls")),
]
