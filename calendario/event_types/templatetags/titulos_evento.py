from django import template

register = template.Library()


@register.filter
def titulo_evento(event_type, user=None):
    return event_type.titulo_para(user) if event_type else ''
