"""Запуски коннекторов discovery и признак «давно не видели».

Ресурсы не удаляются, если пропали из источника: они получают статус
`stale` после N запусков подряд, в которых их не нашли. Так историю,
инциденты и связи не приходится восстанавливать вручную.
"""
from django.utils import timezone

from .models import ConfigurationItem, DiscoveryRun


def start_run(connector):
    return DiscoveryRun.objects.create(connector=connector)


def mark_disappeared(connector, seen_ci_ids):
    """Увеличивает счетчик пропусков у CI коннектора и переводит их в stale."""
    seen = set(seen_ci_ids or ())
    disappeared = 0
    queryset = ConfigurationItem.objects.filter(discovery_connector=connector)
    for ci in queryset:
        if ci.pk in seen:
            if ci.missed_discovery_runs:
                ci.missed_discovery_runs = 0
                ci.save(update_fields=['missed_discovery_runs'])
            continue
        disappeared += 1
        ci.missed_discovery_runs += 1
        fields = ['missed_discovery_runs']
        if ci.missed_discovery_runs >= connector.stale_after_runs and ci.lifecycle_status != 'stale':
            ci.lifecycle_status = 'stale'
            fields.append('lifecycle_status')
        ci.save(update_fields=fields)
    return disappeared


def finish_run(run, *, found=0, new=0, seen_ci_ids=None, status=DiscoveryRun.Status.OK,
               error='', details=None):
    """Закрывает запуск, считает исчезнувшие CI и обновляет last_run_at."""
    disappeared = mark_disappeared(run.connector, seen_ci_ids or ())
    run.found_count = found
    run.new_count = new
    run.disappeared_count = disappeared
    run.status = status
    run.error = error
    run.details = details or {}
    run.finished_at = timezone.now()
    run.save(update_fields=[
        'found_count', 'new_count', 'disappeared_count', 'status',
        'error', 'details', 'finished_at',
    ])
    run.connector.last_run_at = run.finished_at
    run.connector.save(update_fields=['last_run_at'])
    return run
