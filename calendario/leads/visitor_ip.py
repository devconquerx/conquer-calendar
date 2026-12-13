from ipaddress import ip_address


def public_ip(value, *, ipv6_only=False):
    if not isinstance(value, str) or '%' in value or len(value) > 45:
        return ''
    try:
        addr = ip_address(value.strip())
    except ValueError:
        return ''
    if not addr.is_global or addr.is_multicast:
        return ''
    if addr.version == 6:
        # Solo unicast global, nunca una IPv4 disfrazada de IPv6.
        return str(addr) if addr.packed[0] >> 5 == 1 else ''
    return '' if ipv6_only else str(addr)


def request_ip(request):
    meta = request.META
    for candidate in (meta.get('HTTP_CF_CONNECTING_IP'),
                      (meta.get('HTTP_X_FORWARDED_FOR') or '').split(',')[0],
                      meta.get('REMOTE_ADDR')):
        addr = public_ip(candidate)
        if addr:
            return addr
    return ''


def event_ip(request, body):
    return public_ip(body.get('ipv6_address'), ipv6_only=True) or request_ip(request)


def schedule_ip(reserva, lead):
    # La conexión actual puede ser distinta de la usada al registrarse.
    current = public_ip(getattr(reserva, 'visitor_ip', None))
    return current or (lead and (lead.ipv6_address or lead.ip_address))
