"""Подбор подсказок к инциденту по классу CI и тексту событий."""
import re

from django.db.models import Q


def hints_for_incident(incident):
    from .models import Hint

    root = incident.root_cause_ci
    text = ' '.join(
        filter(None, incident.events.values_list('title', flat=True))
    )
    queryset = Hint.objects.filter(is_active=True)
    if root is not None:
        queryset = queryset.filter(
            Q(match_ci_class__isnull=True) | Q(match_ci_class_id=root.ci_class_id)
        )
    else:
        queryset = queryset.filter(match_ci_class__isnull=True)

    result = []
    for hint in queryset:
        pattern = (hint.match_pattern or '').strip()
        if pattern:
            try:
                if not re.search(pattern, text, re.IGNORECASE):
                    continue
            except re.error:
                if pattern.lower() not in text.lower():
                    continue
        result.append(hint)
    return result[:5]
