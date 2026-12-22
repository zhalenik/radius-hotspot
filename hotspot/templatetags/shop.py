from django import template
register=template.Library()

@register.filter
def cash(value):
    return f'{int(value):,}'.replace(',', '\u00a0')+'\u00a0₽'
