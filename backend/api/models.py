import uuid
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class Department(models.Model):
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, unique=True)
    ldap_dn = models.CharField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Location(models.Model):
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, unique=True)
    location_type = models.CharField(max_length=30)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Employee(models.Model):
    ldap_guid = models.UUIDField(null=True, blank=True, unique=True)
    login = models.CharField(max_length=100, unique=True)
    full_name = models.CharField(max_length=200)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=30, blank=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name='employees')
    manager = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='subordinates')
    is_active = models.BooleanField(default=True)
    user = models.OneToOneField(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='employee')
    mattermost = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return self.full_name


class SupportGroup(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class SupportGroupMember(models.Model):
    support_group = models.ForeignKey(SupportGroup, on_delete=models.CASCADE, related_name='members')
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE)
    member_role = models.CharField(max_length=20, default='member')

    class Meta:
        unique_together = ('support_group', 'employee')


class ResponsibilityZone(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.SET_NULL)
    support_group = models.ForeignKey(SupportGroup, on_delete=models.PROTECT)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class CIClass(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    attribute_schema = models.JSONField(null=True, blank=True)

    def __str__(self):
        return self.name


class ConfigurationItem(models.Model):
    """Ресурс каталога.

    lifecycle_status: active, maintenance, archived, pending (карантин до
    подтверждения администратором), stale (пропал из discovery).
    """

    class CurrentStatus(models.TextChoices):
        OK = 'ok', 'Работает'
        DEGRADED = 'degraded', 'С проблемами'
        DOWN = 'down', 'Не работает'
        UNKNOWN = 'unknown', 'Неизвестно'

    name = models.CharField(max_length=200)
    ci_class = models.ForeignKey(CIClass, on_delete=models.PROTECT, related_name='items')
    environment = models.CharField(max_length=10)
    lifecycle_status = models.CharField(max_length=20, default='active')
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    zone = models.ForeignKey(ResponsibilityZone, null=True, blank=True, on_delete=models.SET_NULL)
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.SET_NULL)
    owner = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_items')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    runbook_url = models.URLField(max_length=500, blank=True)
    attributes = models.JSONField(default=dict)
    discovery_source = models.CharField(max_length=20, default='manual')
    discovery_connector = models.ForeignKey(
        'DiscoveryConnector', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='items',
    )
    onboarding_plan = models.ForeignKey(
        'OnboardingPlan', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='created_items',
    )
    current_status = models.CharField(
        max_length=10, choices=CurrentStatus.choices, default=CurrentStatus.UNKNOWN,
    )
    status_updated_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    missed_discovery_runs = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    criticality = models.SmallIntegerField(default=3)

    class Meta:
        unique_together = ('name', 'environment')
        ordering = ['id']

    def save(self, *args, **kwargs):
        """Для discovery/import не даем молча добавить ресурс вне плана.

        Ресурс, который пришел не из плана внедрения, попадает в карантин
        `pending` и не участвует в мониторинге до подтверждения. Такой же
        предохранитель стоит триггером в базе (миграция processing/0007).
        """
        onboarding_item = None
        if (
            self._state.adding
            and self.onboarding_plan_id is None
            and self.discovery_source in ('discovery', 'import')
        ):
            from .onboarding import find_onboarding_item

            onboarding_item = find_onboarding_item(self)
            if onboarding_item is not None:
                self.onboarding_plan = onboarding_item.plan
                if self.lifecycle_status == 'pending':
                    self.lifecycle_status = 'active'
            elif self.lifecycle_status == 'active':
                self.lifecycle_status = 'pending'

        super().save(*args, **kwargs)

        if onboarding_item is not None and onboarding_item.created_ci_id != self.pk:
            onboarding_item.created_ci = self
            onboarding_item.status = OnboardingPlanItem.Status.CREATED
            onboarding_item.save(update_fields=['created_ci', 'status'])

    def __str__(self):
        return self.name


class CIRelationshipType(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    propagates_failure = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class CIRelationship(models.Model):
    source_ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='outgoing_relations')
    target_ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='incoming_relations')
    relationship_type = models.ForeignKey(CIRelationshipType, on_delete=models.PROTECT)

    class Meta:
        unique_together = ('source_ci', 'target_ci', 'relationship_type')


class BusinessService(models.Model):
    name = models.CharField(max_length=200)
    description = models.CharField(max_length=300, blank=True)
    service_type = models.CharField(max_length=20)
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    owner = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='owned_services')
    slo_target = models.DecimalField(max_digits=6, decimal_places=3, default=99.9)
    current_status = models.CharField(max_length=20, default='unknown')
    status_updated_at = models.DateTimeField(null=True, blank=True)
    is_public = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    criticality = models.SmallIntegerField(default=3)

    def __str__(self):
        return self.name


class ServiceCI(models.Model):
    service = models.ForeignKey(BusinessService, on_delete=models.CASCADE, related_name='service_cis')
    ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='service_cis')
    ci_role = models.CharField(max_length=20, default='core')

    class Meta:
        unique_together = ('service', 'ci')


class MonitoringSystem(models.Model):
    name = models.CharField(max_length=100, unique=True)
    system_type = models.CharField(max_length=30)
    base_url = models.CharField(max_length=300, blank=True)
    ingest_method = models.CharField(max_length=10)
    webhook_secret_hash = models.CharField(max_length=128, blank=True)
    last_event_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    # Пути к полям в JSON вебхука: какие поля считать идентификатором,
    # названием, важностью и статусом. Пусто — используются стандартные.
    payload_mapping = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return self.name


class Event(models.Model):
    class Status(models.TextChoices):
        FIRING = 'firing', 'Сбой'
        RESOLVED = 'resolved', 'Восстановлено'
        SUPPRESSED = 'suppressed', 'Подавлено'

    class ParseStatus(models.TextChoices):
        OK = 'ok', 'Разобрано полностью'
        PARTIAL = 'partial', 'Разобрано частично'
        FAILED = 'failed', 'Не разобрано'

    monitoring_system = models.ForeignKey(MonitoringSystem, on_delete=models.PROTECT)
    ci = models.ForeignKey(ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL)
    incident = models.ForeignKey('Incident', null=True, blank=True, on_delete=models.SET_NULL, related_name='events')
    fingerprint = models.CharField(max_length=64)
    title = models.CharField(max_length=500)
    severity = models.CharField(max_length=10)
    status = models.CharField(max_length=10)
    labels = models.JSONField(null=True, blank=True)
    event_time = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    dedup_count = models.IntegerField(default=1)
    received_at = models.DateTimeField(auto_now_add=True)
    raw_payload = models.JSONField(null=True, blank=True)
    # Качество разбора вебхука: ok / partial / failed и каких полей не хватило.
    parse_status = models.CharField(
        max_length=10, choices=ParseStatus.choices, default=ParseStatus.OK,
    )
    parse_missing = models.JSONField(default=list, blank=True)
    # Событие пришло от «мигающего» источника: храним, но не рассылаем каждое.
    is_flapping = models.BooleanField(default=False)
    suppressed_reason = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ['-received_at']


class Incident(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Открыт'
        IN_PROGRESS = 'in_progress', 'В работе'
        RESOLVED = 'resolved', 'Закрыт'

    class Severity(models.TextChoices):
        CRITICAL = 'critical', 'Критично'
        WARNING = 'warning', 'Предупреждение'
        INFO = 'info', 'Информация'

    number = models.CharField(max_length=20, unique=True, blank=True)
    title = models.CharField(max_length=500)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.OPEN)
    severity = models.CharField(max_length=10, choices=Severity.choices)
    root_cause_ci = models.ForeignKey(ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL, related_name='root_cause_incidents')
    responsible = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_group = models.ForeignKey(SupportGroup, null=True, blank=True, on_delete=models.SET_NULL)
    zone = models.ForeignKey(ResponsibilityZone, null=True, blank=True, on_delete=models.SET_NULL)
    events_count = models.IntegerField(default=1)
    started_at = models.DateTimeField()
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True)
    
    # Для UI и ролей из старой ветки
    assignee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name='assigned_incidents')
    closed_by = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name='closed_incidents')

    class Meta:
        ordering = ['-started_at']

    def save(self, *args, **kwargs):
        if not self.number:
            import uuid
            self.number = f'INC-{uuid.uuid4().hex[:6].upper()}'
        super().save(*args, **kwargs)

    def __str__(self):
        return f'№{self.number}. {self.title}'


class IncidentService(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name='incident_services')
    service = models.ForeignKey(BusinessService, on_delete=models.CASCADE)
    impact_level = models.CharField(max_length=10)

    class Meta:
        unique_together = ('incident', 'service')


class IncidentTimeline(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name='timeline')
    entry_type = models.CharField(max_length=25)
    text = models.TextField()
    actor = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

class ResourceState(models.Model):
    """Работает ресурс сейчас или нет — по последнему событию от мониторинга."""
    resource = models.OneToOneField(ConfigurationItem, on_delete=models.CASCADE, related_name='state')
    is_failing = models.BooleanField(default=False)
    severity = models.CharField(max_length=20, blank=True)
    since = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.resource.name}: {"сбой" if self.is_failing else "работает"}'


class Subscription(models.Model):
    """Сотрудник просит сообщать ему о сбоях сервиса."""
    person = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='subscriptions')
    service = models.ForeignKey(BusinessService, on_delete=models.CASCADE, related_name='subscriptions')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['person', 'service'], name='unique_subscription'),
        ]


class Notification(models.Model):
    """Одно отправленное (или не отправленное) оповещение."""
    class Kind(models.TextChoices):
        FIX = 'fix', 'Устранить'
        INFO = 'info', 'К сведению'

    class Channel(models.TextChoices):
        EMAIL = 'email', 'почта'
        MATTERMOST = 'mattermost', 'Mattermost'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Отправляется'
        SENT = 'sent', 'Отправлено'
        FAILED = 'failed', 'Не отправлено'

    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.CASCADE, related_name='notifications')
    person = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL)
    address = models.CharField(max_length=200)
    channel = models.CharField(max_length=20, choices=Channel.choices)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    subject = models.CharField(max_length=300)
    text = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class IncidentNotifyState(models.Model):
    """С какой первопричиной и какими сервисами по инциденту уже рассылали оповещения."""
    incident = models.OneToOneField(Incident, on_delete=models.CASCADE, related_name='notify_state')
    root_cause = models.ForeignKey(ConfigurationItem, null=True, on_delete=models.SET_NULL)
    service_ids = models.JSONField(default=list)


# --- Склейка нескольких систем мониторинга -----------------------------------

class CIIdentifier(models.Model):
    """Идентификатор ресурса в конкретной системе мониторинга.

    Один и тот же сервер в Zabbix называется host, в Prometheus — instance,
    в системе инвентаризации — serial. Уникальность (система, тип, значение)
    не дает двум CI претендовать на один и тот же хост.
    """

    class IdType(models.TextChoices):
        HOSTNAME = 'hostname', 'Имя хоста'
        IP = 'ip', 'IP-адрес'
        MAC = 'mac', 'MAC-адрес'
        SERIAL = 'serial', 'Серийный номер'
        EXTERNAL = 'external', 'Внешний идентификатор'
        INSTANCE = 'instance', 'Instance (Prometheus)'

    ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='identifiers')
    monitoring_system = models.ForeignKey(MonitoringSystem, on_delete=models.CASCADE, related_name='identifiers')
    id_type = models.CharField(max_length=20, choices=IdType.choices, default=IdType.HOSTNAME)
    value = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('monitoring_system', 'id_type', 'value')
        ordering = ['ci_id', 'id_type', 'value']
        indexes = [models.Index(fields=['id_type', 'value'])]

    def __str__(self):
        return f'{self.id_type}={self.value} ({self.monitoring_system})'


class UnmatchedEvent(models.Model):
    """Очередь событий, для которых не нашлось CI.

    Администратор/инженер привязывает событие к ресурсу одним действием:
    создается CIIdentifier, и следующие события с тем же идентификатором
    автоматически попадают в этот CI.
    """

    class Status(models.TextChoices):
        OPEN = 'open', 'Ждет привязки'
        BOUND = 'bound', 'Привязано'
        IGNORED = 'ignored', 'Игнорируется'

    incoming_event_id = models.BigIntegerField(unique=True, null=True, blank=True)
    monitoring_system = models.ForeignKey(
        MonitoringSystem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='unmatched_events',
    )
    ci = models.ForeignKey(
        ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='unmatched_events',
    )
    id_type = models.CharField(max_length=20, blank=True)
    id_value = models.CharField(max_length=300, blank=True)
    resource_name = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=20, default='problem')
    title = models.CharField(max_length=300, blank=True)
    severity = models.CharField(max_length=20, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='resolved_unmatched_events',
    )
    resolution_note = models.TextField(blank=True)

    class Meta:
        ordering = ['-received_at']
        indexes = [models.Index(fields=['status', 'received_at'])]

    def __str__(self):
        return self.resource_name or self.id_value or f'#{self.pk}'


# --- Статус CI из нескольких сигналов ----------------------------------------

class CICheck(models.Model):
    """Текущее состояние одной проверки ресурса (ping, порт, http, agent...)."""

    class CheckType(models.TextChoices):
        PING = 'ping', 'Ping'
        PORT = 'port', 'Порт'
        HTTP = 'http', 'HTTP'
        AGENT = 'agent', 'Агент'
        METRIC = 'metric', 'Метрика'
        OTHER = 'other', 'Другое'

    class State(models.TextChoices):
        OK = 'ok', 'Работает'
        DEGRADED = 'degraded', 'С проблемами'
        DOWN = 'down', 'Не работает'
        UNKNOWN = 'unknown', 'Неизвестно'

    ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='checks')
    check_type = models.CharField(max_length=20, choices=CheckType.choices)
    state = models.CharField(max_length=10, choices=State.choices, default=State.UNKNOWN)
    changed_at = models.DateTimeField(default=timezone.now)
    monitoring_system = models.ForeignKey(
        MonitoringSystem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='checks',
    )
    message = models.TextField(blank=True)
    last_value = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ('ci', 'check_type')
        ordering = ['ci_id', 'check_type']

    def __str__(self):
        return f'{self.ci}: {self.check_type}={self.state}'


class CICheckHistory(models.Model):
    """История смен состояний проверок. Hypertable TimescaleDB по changed_at."""

    pk = models.CompositePrimaryKey('ci', 'check_type', 'changed_at')
    ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='check_history')
    check_type = models.CharField(max_length=20)
    state = models.CharField(max_length=10)
    changed_at = models.DateTimeField()
    monitoring_system = models.ForeignKey(
        MonitoringSystem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='check_history',
    )
    message = models.TextField(blank=True)

    class Meta:
        ordering = ['-changed_at']
        indexes = [models.Index(fields=['ci', 'changed_at'])]


class CIStatusRule(models.Model):
    """Правило вывода статуса CI из набора проверок.

    conditions — список условий, которые должны выполниться одновременно:
        [{"check_type": "ping", "state": "down"},
         {"check_type": "agent", "state": "ok"}]
    Правила перебираются по убыванию priority. Если ни одно не подошло,
    действует встроенное правило: любой down → down, degraded → degraded,
    все ok → ok.
    """

    name = models.CharField(max_length=150)
    ci_class = models.ForeignKey(
        CIClass, null=True, blank=True, on_delete=models.CASCADE,
        related_name='status_rules',
    )
    conditions = models.JSONField(default=list)
    result_status = models.CharField(max_length=10, choices=ConfigurationItem.CurrentStatus.choices)
    priority = models.IntegerField(default=100)
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ['-priority', 'id']

    def __str__(self):
        return f'{self.name} → {self.result_status}'


class CIStability(models.Model):
    """Сколько раз состояние CI менялось за окно и не «мигает» ли он."""

    ci = models.ForeignKey(ConfigurationItem, on_delete=models.CASCADE, related_name='stability_windows')
    window_minutes = models.PositiveIntegerField(default=60)
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    flap_count = models.PositiveIntegerField(default=0)
    is_flapping = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('ci', 'window_minutes')
        ordering = ['-is_flapping', '-flap_count']

    def __str__(self):
        return f'{self.ci}: {self.flap_count} переходов за {self.window_minutes} мин'


# --- Переходы событий и мигание ----------------------------------------------

class EventTransition(models.Model):
    """Переход firing ↔ resolved. Hypertable TimescaleDB по at."""

    pk = models.CompositePrimaryKey('event', 'at')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='transitions')
    ci = models.ForeignKey(
        ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='event_transitions',
    )
    monitoring_system = models.ForeignKey(
        MonitoringSystem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='event_transitions',
    )
    from_status = models.CharField(max_length=15)
    to_status = models.CharField(max_length=15)
    at = models.DateTimeField()

    class Meta:
        ordering = ['-at']
        indexes = [models.Index(fields=['ci', 'at'])]


# --- Ремонтные работы --------------------------------------------------------

class MaintenanceWindow(models.Model):
    class Source(models.TextChoices):
        SITE = 'site', 'Сайт'
        MONITORING = 'monitoring', 'Система мониторинга'

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='maintenance_windows',
    )
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.SITE)
    monitoring_system = models.ForeignKey(
        MonitoringSystem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='maintenance_windows',
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-starts_at']
        indexes = [models.Index(fields=['starts_at', 'ends_at'])]

    def __str__(self):
        return self.title


class MaintenanceWindowScope(models.Model):
    """Область действия окна: ресурс, сервис, зона или класс CI."""

    window = models.ForeignKey(MaintenanceWindow, on_delete=models.CASCADE, related_name='scopes')
    ci = models.ForeignKey(
        ConfigurationItem, null=True, blank=True, on_delete=models.CASCADE,
        related_name='maintenance_scopes',
    )
    service = models.ForeignKey(
        BusinessService, null=True, blank=True, on_delete=models.CASCADE,
        related_name='maintenance_scopes',
    )
    zone = models.ForeignKey(
        ResponsibilityZone, null=True, blank=True, on_delete=models.CASCADE,
        related_name='maintenance_scopes',
    )
    ci_class = models.ForeignKey(
        CIClass, null=True, blank=True, on_delete=models.CASCADE,
        related_name='maintenance_scopes',
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(ci__isnull=False)
                    | models.Q(service__isnull=False)
                    | models.Q(zone__isnull=False)
                    | models.Q(ci_class__isnull=False)
                ),
                name='maintenance_scope_has_target',
            ),
        ]

    def __str__(self):
        target = self.ci or self.service or self.zone or self.ci_class
        return f'{self.window}: {target}'


class ServiceAvailability(models.Model):
    """Доступность сервиса за период, включая честные maintenance_seconds."""

    service = models.ForeignKey(BusinessService, on_delete=models.CASCADE, related_name='availability_periods')
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    uptime_seconds = models.PositiveIntegerField(default=0)
    downtime_seconds = models.PositiveIntegerField(default=0)
    maintenance_seconds = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('service', 'period_start', 'period_end')
        ordering = ['-period_start']

    def __str__(self):
        return f'{self.service}: {self.period_start:%Y-%m-%d}'


# --- Безопасное добавление по плану -----------------------------------------

class OnboardingPlan(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        APPROVED = 'approved', 'Утвержден'
        ACTIVE = 'active', 'Действует'
        COMPLETED = 'completed', 'Завершен'
        CANCELLED = 'cancelled', 'Отменен'

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    approved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='approved_onboarding_plans',
    )
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='created_onboarding_plans',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-window_start']
        indexes = [models.Index(fields=['status', 'window_start', 'window_end'])]

    def __str__(self):
        return self.title


class OnboardingPlanItem(models.Model):
    class Status(models.TextChoices):
        EXPECTED = 'expected', 'Ожидается'
        CREATED = 'created', 'Создан'
        QUARANTINED = 'quarantined', 'В карантине'

    plan = models.ForeignKey(OnboardingPlan, on_delete=models.CASCADE, related_name='items')
    expected_name = models.CharField(max_length=200)
    expected_ip = models.GenericIPAddressField(null=True, blank=True)
    ci_class = models.ForeignKey(
        CIClass, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='onboarding_items',
    )
    created_ci = models.ForeignKey(
        ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='onboarding_items',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EXPECTED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('plan', 'expected_name')
        ordering = ['plan_id', 'id']

    def __str__(self):
        return self.expected_name


class BulkOperation(models.Model):
    """Массовый импорт/изменение каталога. Может быть привязан к плану внедрения."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        RUNNING = 'running', 'Выполняется'
        DONE = 'done', 'Готово'
        FAILED = 'failed', 'Ошибка'

    title = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='bulk_operations',
    )
    plan = models.ForeignKey(
        OnboardingPlan, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='bulk_operations',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class BulkOperationItem(models.Model):
    """Строка массовой операции. CI может еще не существовать — тогда ci пуст."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает'
        CREATED = 'created', 'Создано'
        UPDATED = 'updated', 'Обновлено'
        QUARANTINED = 'quarantined', 'В карантине'
        FAILED = 'failed', 'Ошибка'

    operation = models.ForeignKey(BulkOperation, on_delete=models.CASCADE, related_name='items')
    ci = models.ForeignKey(
        ConfigurationItem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='bulk_items',
    )
    target_name = models.CharField(max_length=200)
    expected_ip = models.GenericIPAddressField(null=True, blank=True)
    ci_class = models.ForeignKey(
        CIClass, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='bulk_items',
    )
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['operation_id', 'id']

    def __str__(self):
        return self.target_name


# --- Коннекторы каталога (discovery) ----------------------------------------

class DiscoveryConnector(models.Model):
    class Type(models.TextChoices):
        ZABBIX = 'zabbix', 'Zabbix'
        PROMETHEUS = 'prometheus', 'Prometheus'
        VMWARE = 'vmware', 'VMware'
        LDAP = 'ldap', 'LDAP'
        NETBOX = 'netbox', 'NetBox'
        MANUAL = 'manual', 'Ручной импорт'
        CUSTOM = 'custom', 'Другое'

    class Schedule(models.TextChoices):
        MANUAL = 'manual', 'Вручную'
        HOURLY = 'hourly', 'Каждый час'
        DAILY = 'daily', 'Каждый день'
        WEEKLY = 'weekly', 'Каждую неделю'

    name = models.CharField(max_length=150)
    type = models.CharField(max_length=30, choices=Type.choices)
    base_url = models.CharField(max_length=300, blank=True)
    secret_ref = models.CharField(max_length=200, blank=True)
    schedule = models.CharField(max_length=20, choices=Schedule.choices, default=Schedule.MANUAL)
    last_run_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    # Сколько запусков подряд ресурс может не находиться, прежде чем станет stale.
    stale_after_runs = models.PositiveIntegerField(default=3)
    config = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        unique_together = ('name', 'type')

    def __str__(self):
        return self.name


class DiscoveryRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = 'running', 'Выполняется'
        OK = 'ok', 'Успешно'
        FAILED = 'failed', 'Ошибка'

    connector = models.ForeignKey(DiscoveryConnector, on_delete=models.CASCADE, related_name='runs')
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    found_count = models.PositiveIntegerField(default=0)
    new_count = models.PositiveIntegerField(default=0)
    disappeared_count = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-started_at']
        indexes = [models.Index(fields=['connector', 'started_at'])]

    def __str__(self):
        return f'{self.connector} @ {self.started_at:%Y-%m-%d %H:%M}'


# --- Подсказки по действиям --------------------------------------------------

class Hint(models.Model):
    """Подсказка на карточке инцидента: по классу CI и тексту события."""

    match_ci_class = models.ForeignKey(
        CIClass, null=True, blank=True, on_delete=models.CASCADE,
        related_name='hints',
    )
    match_pattern = models.CharField(max_length=300, blank=True)
    title = models.CharField(max_length=200)
    steps = models.TextField()
    severity_hint = models.CharField(
        max_length=10, choices=Incident.Severity.choices, blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']

    def __str__(self):
        return self.title