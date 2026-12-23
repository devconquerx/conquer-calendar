from django.urls import path
from . import views_public as v
from .views_api import BookingAPIView

app_name = 'public_team'
urlpatterns = [
    path('api/reservar/', BookingAPIView.as_view(), name='booking_api'),
    path('', v.TeamBookingPageView.as_view(), name='booking_page'),
    path('reservar/', v.TeamBookingFormView.as_view(), name='booking_submit'),
    path('slots.json', v.SlotsMesJSONTeamView.as_view(), name='slots_mes_json'),
]
