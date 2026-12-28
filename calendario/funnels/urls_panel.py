from django.urls import path

from . import editor_landing, views_panel

app_name = 'panel_contenido'

urlpatterns = [
    path('', views_panel.ListaDePaginasView.as_view(), name='lista'),
    path('funnel/<slug:slug>/<str:variante>/', editor_landing.Editor.as_view(), name='landing'),
    path('funnel/<slug:slug>/<str:variante>/preview/', editor_landing.preview, name='preview'),
    path('funnel/<slug:slug>/<str:variante>/<slug:accion>/', editor_landing.modificar, name='modificar'),
    path('<slug:clave>/', views_panel.EditorView.as_view(), name='editor'),
    path('<slug:clave>/guardar/', views_panel.guardar_borrador, name='guardar'),
    path('<slug:clave>/publicar/', views_panel.publicar, name='publicar'),
    path('<slug:clave>/subir-imagen/', views_panel.subir_imagen, name='subir_imagen'),
    path('<slug:clave>/descartar/', views_panel.descartar_borrador, name='descartar'),
]
