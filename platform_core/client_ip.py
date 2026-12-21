from django.conf import settings


def client_ip(request):
    """The visitor's address, used to count wrong logins.

    In production every request comes through the proxy, which writes the real address
    last. Anything before it was sent by the visitor and cannot be trusted.
    """
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded and not settings.DEBUG:
        return forwarded.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR')
