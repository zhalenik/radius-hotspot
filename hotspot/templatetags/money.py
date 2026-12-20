from django import template
register=template.Library()
@register.filter
def rub(value):
    return f'{int(value or 0)//100:,}'.replace(',',' ')+(f',{value%100:02d}' if value and value%100 else '')+' ₽'
