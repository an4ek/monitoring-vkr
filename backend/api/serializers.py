from rest_framework import serializers

from processing.normalize import webhook_template

from .models import (
    Department, Employee, BusinessService, ConfigurationItem,
    Incident, IncidentTimeline, Event, MonitoringSystem,
    CIIdentifier, UnmatchedEvent, CICheck, CICheckHistory, CIStatusRule,
    CIStability, EventTransition, MaintenanceWindow, MaintenanceWindowScope,
    ServiceAvailability, OnboardingPlan, OnboardingPlanItem,
    BulkOperation, BulkOperationItem, DiscoveryConnector, DiscoveryRun, Hint,
)


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ['id', 'name']


class PersonSerializer(serializers.ModelSerializer):
    # Фронтенд ждет department_id, поэтому делаем source='department.id'
    department_id = serializers.IntegerField(source='department.id', read_only=True)

    class Meta:
        model = Employee
        fields = ['id', 'full_name', 'department_id', 'email', 'mattermost']


class ServiceSerializer(serializers.ModelSerializer):
    department_id = serializers.IntegerField(source='department.id', read_only=True)
    owner_id = serializers.IntegerField(source='owner.id', read_only=True)

    # Фронтенд ждет status, slo_target, availability.
    # В новой схеме поле называется current_status, адаптируем.
    status = serializers.CharField(source='current_status', read_only=True)
    availability = serializers.FloatField(source='slo_target', read_only=True)  # Заглушка для UI

    class Meta:
        model = BusinessService
        fields = [
            'id', 'name', 'department_id', 'owner_id',
            'status', 'slo_target', 'availability', 'status_updated_at',
        ]


class CIIdentifierSerializer(serializers.ModelSerializer):
    monitoring_system_id = serializers.IntegerField(source='monitoring_system.id', read_only=True)
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)

    class Meta:
        model = CIIdentifier
        fields = ['id', 'ci_id', 'monitoring_system_id', 'id_type', 'value', 'created_at']


class CICheckSerializer(serializers.ModelSerializer):
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)

    class Meta:
        model = CICheck
        fields = [
            'id', 'ci_id', 'check_type', 'state', 'changed_at',
            'message', 'last_value',
        ]


class CICheckHistorySerializer(serializers.ModelSerializer):
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)

    class Meta:
        model = CICheckHistory
        fields = ['ci_id', 'check_type', 'state', 'changed_at', 'message']


class CIStatusRuleSerializer(serializers.ModelSerializer):
    ci_class_id = serializers.IntegerField(source='ci_class.id', read_only=True)

    class Meta:
        model = CIStatusRule
        fields = [
            'id', 'name', 'ci_class_id', 'conditions', 'result_status',
            'priority', 'is_active', 'description',
        ]


class CIStabilitySerializer(serializers.ModelSerializer):
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)

    class Meta:
        model = CIStability
        fields = [
            'id', 'ci_id', 'window_minutes', 'window_start', 'window_end',
            'flap_count', 'is_flapping', 'updated_at',
        ]


class ResourceSerializer(serializers.ModelSerializer):
    owner_id = serializers.IntegerField(source='owner.id', read_only=True)
    type = serializers.CharField(source='ci_class.code', read_only=True)

    # Вычисляем сервисы, к которым привязан CI
    service_ids = serializers.SerializerMethodField()
    # Вычисляем зависимости из таблицы CIRelationship
    depends_on = serializers.SerializerMethodField()

    description = serializers.CharField(source='attributes.description', read_only=True, default='')
    identifiers = CIIdentifierSerializer(many=True, read_only=True)
    checks = CICheckSerializer(many=True, read_only=True)

    class Meta:
        model = ConfigurationItem
        fields = [
            'id', 'name', 'type', 'environment', 'description',
            'owner_id', 'service_ids', 'depends_on', 'runbook_url',
            'lifecycle_status', 'current_status', 'status_updated_at',
            'last_seen_at', 'missed_discovery_runs', 'identifiers', 'checks',
        ]

    def get_service_ids(self, obj):
        return list(obj.service_cis.values_list('service_id', flat=True))

    def get_depends_on(self, obj):
        # Ищем связи, где source_ci - это наш ресурс, и тип связи передает сбой
        relations = obj.outgoing_relations.filter(relationship_type__propagates_failure=True)
        return list(relations.values_list('target_ci_id', flat=True))


class IncidentTimelineSerializer(serializers.ModelSerializer):
    at = serializers.DateTimeField(source='created_at', read_only=True)

    class Meta:
        model = IncidentTimeline
        fields = ['at', 'text']


class HintSerializer(serializers.ModelSerializer):
    match_ci_class_id = serializers.IntegerField(source='match_ci_class.id', read_only=True)

    class Meta:
        model = Hint
        fields = [
            'id', 'match_ci_class_id', 'match_pattern', 'title', 'steps',
            'severity_hint', 'is_active', 'created_at',
        ]


class IncidentSerializer(serializers.ModelSerializer):
    root_cause_id = serializers.IntegerField(source='root_cause_ci.id', read_only=True)
    responsible_id = serializers.IntegerField(source='responsible.id', read_only=True)

    assignee_id = serializers.PrimaryKeyRelatedField(source='assignee', read_only=True)
    closed_by_id = serializers.PrimaryKeyRelatedField(source='closed_by', read_only=True)

    # Затронутые сервисы
    affected_service_ids = serializers.SerializerMethodField()
    # Подсказки по действиям: по классу CI и тексту событий
    hints = serializers.SerializerMethodField()

    # История теперь называется timeline, но фронт ждет history
    history = IncidentTimelineSerializer(source='timeline', many=True, read_only=True)

    class Meta:
        model = Incident
        fields = [
            'id', 'title', 'status', 'severity',
            'root_cause_id', 'affected_service_ids', 'responsible_id',
            'assignee_id', 'closed_by_id', 'started_at', 'resolved_at',
            'history', 'hints',
        ]

    def get_affected_service_ids(self, obj):
        return list(obj.incident_services.values_list('service_id', flat=True))

    def get_hints(self, obj):
        from .hints import hints_for_incident

        return HintSerializer(hints_for_incident(obj), many=True).data


class MonitoringEventSerializer(serializers.ModelSerializer):
    incident_id = serializers.IntegerField(source='incident.id', read_only=True)
    resource_id = serializers.IntegerField(source='ci.id', read_only=True)
    source = serializers.CharField(source='monitoring_system.system_type', read_only=True)

    class Meta:
        model = Event
        fields = [
            'id', 'incident_id', 'resource_id', 'source', 'fingerprint',
            'title', 'severity', 'status', 'event_time', 'resolved_at',
            'parse_status', 'parse_missing', 'is_flapping', 'suppressed_reason',
        ]


class MonitoringSystemSerializer(serializers.ModelSerializer):
    webhook_template = serializers.SerializerMethodField()

    class Meta:
        model = MonitoringSystem
        fields = [
            'id', 'name', 'system_type', 'base_url', 'ingest_method',
            'is_active', 'last_event_at', 'payload_mapping', 'webhook_template',
        ]

    def get_webhook_template(self, obj):
        return webhook_template(obj.system_type, obj.payload_mapping)


class MaintenanceWindowScopeSerializer(serializers.ModelSerializer):
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)
    service_id = serializers.IntegerField(source='service.id', read_only=True)
    zone_id = serializers.IntegerField(source='zone.id', read_only=True)
    ci_class_id = serializers.IntegerField(source='ci_class.id', read_only=True)

    class Meta:
        model = MaintenanceWindowScope
        fields = ['id', 'ci_id', 'service_id', 'zone_id', 'ci_class_id']


class MaintenanceWindowSerializer(serializers.ModelSerializer):
    created_by_id = serializers.IntegerField(source='created_by.id', read_only=True)
    monitoring_system_id = serializers.IntegerField(source='monitoring_system.id', read_only=True)
    scopes = MaintenanceWindowScopeSerializer(many=True, read_only=True)

    class Meta:
        model = MaintenanceWindow
        fields = [
            'id', 'title', 'description', 'starts_at', 'ends_at',
            'created_by_id', 'source', 'monitoring_system_id',
            'is_active', 'created_at', 'scopes',
        ]


class OnboardingPlanItemSerializer(serializers.ModelSerializer):
    ci_class_id = serializers.IntegerField(source='ci_class.id', read_only=True)
    created_ci_id = serializers.IntegerField(source='created_ci.id', read_only=True)

    class Meta:
        model = OnboardingPlanItem
        fields = [
            'id', 'expected_name', 'expected_ip', 'ci_class_id',
            'created_ci_id', 'status', 'created_at',
        ]


class OnboardingPlanSerializer(serializers.ModelSerializer):
    approved_by_id = serializers.IntegerField(source='approved_by.id', read_only=True)
    created_by_id = serializers.IntegerField(source='created_by.id', read_only=True)
    items = OnboardingPlanItemSerializer(many=True, read_only=True)

    class Meta:
        model = OnboardingPlan
        fields = [
            'id', 'title', 'description', 'window_start', 'window_end',
            'approved_by_id', 'created_by_id', 'status', 'created_at', 'items',
        ]


class BulkOperationItemSerializer(serializers.ModelSerializer):
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)
    ci_class_id = serializers.IntegerField(source='ci_class.id', read_only=True)

    class Meta:
        model = BulkOperationItem
        fields = [
            'id', 'ci_id', 'target_name', 'expected_ip', 'ci_class_id',
            'payload', 'status', 'error', 'created_at',
        ]


class BulkOperationSerializer(serializers.ModelSerializer):
    created_by_id = serializers.IntegerField(source='created_by.id', read_only=True)
    plan_id = serializers.IntegerField(source='plan.id', read_only=True)
    items = BulkOperationItemSerializer(many=True, read_only=True)

    class Meta:
        model = BulkOperation
        fields = [
            'id', 'title', 'status', 'created_by_id', 'plan_id',
            'created_at', 'completed_at', 'error', 'items',
        ]


class DiscoveryRunSerializer(serializers.ModelSerializer):
    connector_id = serializers.IntegerField(source='connector.id', read_only=True)

    class Meta:
        model = DiscoveryRun
        fields = [
            'id', 'connector_id', 'started_at', 'finished_at', 'status',
            'found_count', 'new_count', 'disappeared_count', 'error', 'details',
        ]


class DiscoveryConnectorSerializer(serializers.ModelSerializer):
    runs = DiscoveryRunSerializer(many=True, read_only=True)

    class Meta:
        model = DiscoveryConnector
        fields = [
            'id', 'name', 'type', 'base_url', 'secret_ref', 'schedule',
            'last_run_at', 'is_active', 'stale_after_runs', 'config',
            'created_at', 'runs',
        ]


class UnmatchedEventSerializer(serializers.ModelSerializer):
    monitoring_system_id = serializers.IntegerField(source='monitoring_system.id', read_only=True)
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)
    resolved_by_id = serializers.IntegerField(source='resolved_by.id', read_only=True)

    class Meta:
        model = UnmatchedEvent
        fields = [
            'id', 'incoming_event_id', 'monitoring_system_id', 'ci_id',
            'id_type', 'id_value', 'resource_name', 'kind', 'title',
            'severity', 'payload', 'received_at', 'status', 'resolved_at',
            'resolved_by_id', 'resolution_note',
        ]


class ServiceAvailabilitySerializer(serializers.ModelSerializer):
    service_id = serializers.IntegerField(source='service.id', read_only=True)

    class Meta:
        model = ServiceAvailability
        fields = [
            'id', 'service_id', 'period_start', 'period_end',
            'uptime_seconds', 'downtime_seconds', 'maintenance_seconds',
            'updated_at',
        ]


class EventTransitionSerializer(serializers.ModelSerializer):
    event_id = serializers.IntegerField(source='event.id', read_only=True)
    ci_id = serializers.IntegerField(source='ci.id', read_only=True)

    class Meta:
        model = EventTransition
        fields = ['event_id', 'ci_id', 'from_status', 'to_status', 'at']
