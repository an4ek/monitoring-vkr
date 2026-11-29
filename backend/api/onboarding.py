"""План внедрения и карантин новых ресурсов.

Discovery и импорт не должны молча добавлять в каталог все, что нашли.
Ресурс принимается, только если он есть в утвержденном плане и попадает
в окно внедрения. Остальные создаются со статусом `pending` и ждут
подтверждения администратора.
"""
from django.db.models import Q
from django.utils import timezone


def find_onboarding_item(ci, at=None):
    """Возвращает строку плана, которая разрешает добавить этот CI, или None."""
    from .models import OnboardingPlan, OnboardingPlanItem

    at = at or timezone.now()
    match = Q(expected_name=ci.name)
    if ci.ip_address:
        match |= Q(expected_ip=ci.ip_address)

    items = (
        OnboardingPlanItem.objects
        .select_related('plan')
        .filter(
            plan__status__in=[OnboardingPlan.Status.APPROVED, OnboardingPlan.Status.ACTIVE],
            plan__window_start__lte=at,
            plan__window_end__gte=at,
        )
        .filter(match)
    )
    if ci.ci_class_id:
        items = items.filter(Q(ci_class__isnull=True) | Q(ci_class_id=ci.ci_class_id))
    return items.order_by('plan__window_start', 'id').first()
