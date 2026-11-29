"""Приведение событий от разных мониторингов к единому виду.

Zabbix и Alertmanager присылают данные в разном формате. После этого шага
остальной системе неважно, откуда пришло событие: у всех одни и те же поля.

Единый вид события (словарь):
    source            'zabbix' или 'prometheus'
    external_id       номер события у мониторинга (для отсева повторов)
    kind              'problem' (сбой) или 'recovery' (восстановление)
    resource_name     имя ресурса, как в каталоге (например, web-01)
    title             что случилось
    severity          'critical', 'warning' или 'info'
    identifier_type   тип идентификатора: hostname / instance / ip ...
    identifier_value  значение идентификатора в системе мониторинга
    parse_status      ok / partial / failed — насколько полно разобран вебхук
    parse_missing     список полей, которых не хватило

Разбор намеренно терпимый: событие с неполными полями все равно сохраняется,
получает `parse_status = partial/failed` и список `parse_missing`. Так оператор
видит проблему в очереди, а не теряет событие из-за одного отсутствующего поля.
"""
import hashlib
import json

# Какие поля считаются обязательными для полноценного разбора.
REQUIRED_FIELDS = ('external_id', 'resource_name', 'title')

# Стандартные пути к полям в вебхуках. Администратор может переопределить их
# в MonitoringSystem.payload_mapping, если его Zabbix/Alertmanager настроен иначе.
DEFAULT_MAPPING = {
    'zabbix': {
        'external_id': 'event_id',
        'kind': 'status',
        'resource_name': 'host',
        'title': 'name',
        'severity': 'severity',
        'identifier_type': 'identifier_type',
        'identifier_value': 'host',
    },
    'prometheus': {
        'external_id': 'fingerprint',
        'kind': 'status',
        'resource_name': 'labels.instance',
        'title': 'annotations.summary',
        'severity': 'labels.severity',
        'identifier_type': 'identifier_type',
        'identifier_value': 'labels.instance',
    },
}


def _clip(value, limit):
    """Обрезает слишком длинный текст, чтобы он поместился в базу."""
    return str(value)[:limit]


def _lookup(data, path):
    """Достает значение по пути вида ``labels.instance`` или ``alerts.0``."""
    if not path:
        return None
    current = data
    for part in str(path).split('.'):
        if isinstance(current, dict):
            if part not in current:
                return None
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


def _pick(data, mapping, key, default=None):
    """Берет поле по настроенному пути, затем по имени, затем default."""
    mapped = (mapping or {}).get(key)
    if mapped:
        value = _lookup(data, mapped)
        if value is not None:
            return value
    if isinstance(data, dict) and data.get(key) is not None:
        return data[key]
    return default


def _auto_id(source, payload):
    """Стабильный запасной номер события, если мониторинг его не прислал."""
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return 'auto-' + hashlib.sha1(f'{source}:{body}'.encode('utf-8')).hexdigest()[:32]


def _parse_status(missing):
    if not missing:
        return 'ok'
    if all(field in missing for field in REQUIRED_FIELDS):
        return 'failed'
    return 'partial'


def _common(source, data, mapping, *, default_kind='problem', default_severity='warning'):
    """Собирает общие поля события и отмечает недостающие."""
    missing = []

    external_id = _pick(data, mapping, 'external_id')
    if external_id in (None, ''):
        external_id = _auto_id(source, data)
        missing.append('external_id')

    resource_name = _pick(data, mapping, 'resource_name')
    if resource_name in (None, ''):
        resource_name = ''
        missing.append('resource_name')

    title = _pick(data, mapping, 'title')
    if title in (None, ''):
        title = 'Событие без описания'
        missing.append('title')

    severity = _pick(data, mapping, 'severity', default_severity)
    severity = str(severity).lower()
    if severity not in ('critical', 'warning', 'info'):
        severity = default_severity
        missing.append('severity')

    identifier_type = _pick(data, mapping, 'identifier_type')
    identifier_value = _pick(data, mapping, 'identifier_value')
    if not identifier_type:
        identifier_type = 'hostname' if source == 'zabbix' else 'instance'
    if not identifier_value:
        identifier_value = resource_name

    return {
        'source': source,
        'external_id': _clip(external_id, 200),
        'kind': default_kind,
        'resource_name': _clip(resource_name, 200),
        'title': _clip(title, 300),
        'severity': severity,
        'identifier_type': _clip(identifier_type, 20),
        'identifier_value': _clip(identifier_value, 300),
        'parse_missing': missing,
        'parse_status': _parse_status(missing),
    }


class InvalidEvent(ValueError):
    """Событие нельзя разобрать: это не JSON-объект нужной формы."""


# Важность в Zabbix — число от 0 до 5
ZABBIX_SEVERITY = {
    '5': 'critical', '4': 'critical',  # «Чрезвычайная», «Высокая»
    '3': 'warning', '2': 'warning',    # «Средняя», «Предупреждение»
    '1': 'info', '0': 'info',          # «Информация», «Не классифицировано»
}


def _kind(value):
    """Понимает и числа Zabbix (1/0), и слова PROBLEM/RESOLVED."""
    status = str(value if value is not None else '1').upper()
    return 'recovery' if status in ('0', 'OK', 'RESOLVED', 'RECOVERY') else 'problem'


def from_zabbix(data: dict, mapping: dict | None = None) -> list[dict]:
    """Событие от Zabbix.

    В Zabbix настраивается способ оповещения «Webhook», который при сбое и при
    восстановлении присылает JSON:
        {"event_id": "{EVENT.ID}", "status": "{EVENT.VALUE}",
         "host": "{HOST.HOST}", "name": "{EVENT.NAME}", "severity": "{EVENT.NSEVERITY}"}
    status: 1 — сбой, 0 — восстановление (можно и словами PROBLEM / RESOLVED).

    ``mapping`` — пути к полям из MonitoringSystem.payload_mapping. Если путь
    не задан, используются стандартные имена выше.
    """
    if not isinstance(data, dict):
        raise InvalidEvent('Ожидается JSON-объект')

    mapping = {**DEFAULT_MAPPING['zabbix'], **(mapping or {})}
    event = _common('zabbix', data, mapping)
    event['kind'] = _kind(_pick(data, mapping, 'kind', '1'))

    severity = _pick(data, mapping, 'severity')
    if severity is not None:
        # Zabbix присылает число 0..5; поддерживаем и готовые слова.
        normalized = ZABBIX_SEVERITY.get(str(severity))
        if normalized:
            event['severity'] = normalized
            if 'severity' in event['parse_missing']:
                event['parse_missing'].remove('severity')
                event['parse_status'] = _parse_status(event['parse_missing'])
        elif str(severity).lower() in ('critical', 'warning', 'info'):
            event['severity'] = str(severity).lower()

    return [event]


def from_alertmanager(data: dict, mapping: dict | None = None) -> list[dict]:
    """Событие от Prometheus через Alertmanager (стандартный формат его вебхука).

    В одном запросе может быть несколько алертов. Ресурс берется из метки
    resource, а если ее нет — из метки instance без номера порта.

    Каждый алерт разбирается отдельно: один битый алерт не отменяет остальные.
    """
    if not isinstance(data, dict):
        raise InvalidEvent('Ожидается JSON-объект')
    alerts = data.get('alerts')
    if not isinstance(alerts, list):
        raise InvalidEvent('В событии Alertmanager нет списка alerts')

    mapping = {**DEFAULT_MAPPING['prometheus'], **(mapping or {})}
    result = []
    for alert in alerts:
        if not isinstance(alert, dict):
            # Не роняем всю пачку: отмечаем битую запись как неразобранную.
            event = _common('prometheus', {'raw': alert}, mapping)
            event['parse_status'] = 'failed'
            event['parse_missing'] = list(REQUIRED_FIELDS)
            result.append(event)
            continue

        labels = alert.get('labels') if isinstance(alert.get('labels'), dict) else {}
        annotations = alert.get('annotations') if isinstance(alert.get('annotations'), dict) else {}

        # resource и instance живут в labels, поэтому подставляем их в копию
        # алерта, чтобы общий разборщик видел их по стандартным путям.
        flat_labels = dict(labels)
        resource = labels.get('resource') or labels.get('instance', '').split(':')[0]
        if resource:
            # В каталоге имя ресурса без порта: instance = db-01:9187 → db-01.
            flat_labels['instance'] = resource

        flat = dict(alert)
        flat['labels'] = flat_labels
        flat['annotations'] = annotations
        # fingerprint одинаков у сбоя и его восстановления, startsAt отличает
        # повторные сбои. Если мониторинг не прислал fingerprint, собираем id сами.
        if not flat.get('fingerprint'):
            flat['fingerprint'] = f"{labels.get('alertname', '')}:{alert.get('startsAt', '')}"

        event = _common('prometheus', flat, mapping)
        event['kind'] = 'recovery' if str(alert.get('status', '')).lower() == 'resolved' else 'problem'

        result.append(event)
    return result


def webhook_template(source, mapping=None):
    """Готовый JSON, который можно скопировать в настройки мониторинга.

    Возвращает пример тела запроса, карту путей ``mapping`` и список
    обязательных полей. Администратор видит, какие имена ожидает система,
    и может сверить их с настройками своего Zabbix/Alertmanager.
    """
    mapping = {**DEFAULT_MAPPING.get(source, {}), **(mapping or {})}

    if source == 'prometheus':
        alert = {
            'status': 'firing',
            'labels': {
                'alertname': 'HighCPU',
                'instance': 'db-01:9100',
                'resource': 'db-01',
                'severity': 'warning',
            },
            'annotations': {'summary': 'Высокая загрузка CPU'},
            'fingerprint': 'abc123',
            'startsAt': '2026-01-01T00:00:00Z',
        }
        sample = {'version': '4', 'status': 'firing', 'alerts': [alert]}
    else:
        sample = {
            'event_id': '{EVENT.ID}',
            'status': '{EVENT.VALUE}',
            'host': '{HOST.HOST}',
            'name': '{EVENT.NAME}',
            'severity': '{EVENT.NSEVERITY}',
        }

    return {
        'source': source,
        'mapping': mapping,
        'sample': sample,
        'required_fields': list(REQUIRED_FIELDS),
    }
