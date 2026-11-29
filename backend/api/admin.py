from django.contrib import admin

from .models import (
    CICheck, CIIdentifier, CIStability, CIStatusRule,
    DiscoveryConnector, DiscoveryRun, Hint,
    MaintenanceWindow, MaintenanceWindowScope, MonitoringSystem,
    OnboardingPlan, OnboardingPlanItem, ServiceAvailability,
    UnmatchedEvent,
)


@admin.register(MonitoringSystem)
class MonitoringSystemAdmin(admin.ModelAdmin):
    list_display = ('name', 'system_type', 'ingest_method', 'is_active', 'last_event_at')
    list_filter = ('system_type', 'is_active')
    search_fields = ('name', 'base_url')


@admin.register(CIIdentifier)
class CIIdentifierAdmin(admin.ModelAdmin):
    list_display = ('ci', 'monitoring_system', 'id_type', 'value')
    list_filter = ('monitoring_system', 'id_type')
    search_fields = ('value', 'ci__name')


@admin.register(UnmatchedEvent)
class UnmatchedEventAdmin(admin.ModelAdmin):
    list_display = ('resource_name', 'id_type', 'id_value', 'severity', 'status', 'received_at')
    list_filter = ('status', 'monitoring_system')
    search_fields = ('resource_name', 'id_value', 'title')


@admin.register(CICheck)
class CICheckAdmin(admin.ModelAdmin):
    list_display = ('ci', 'check_type', 'state', 'changed_at')
    list_filter = ('check_type', 'state')
    search_fields = ('ci__name',)


@admin.register(CIStatusRule)
class CIStatusRuleAdmin(admin.ModelAdmin):
    list_display = ('name', 'ci_class', 'result_status', 'priority', 'is_active')
    list_filter = ('result_status', 'is_active')


@admin.register(CIStability)
class CIStabilityAdmin(admin.ModelAdmin):
    list_display = ('ci', 'window_minutes', 'flap_count', 'is_flapping', 'updated_at')
    list_filter = ('is_flapping',)


@admin.register(MaintenanceWindow)
class MaintenanceWindowAdmin(admin.ModelAdmin):
    list_display = ('title', 'starts_at', 'ends_at', 'source', 'is_active')
    list_filter = ('source', 'is_active')


@admin.register(MaintenanceWindowScope)
class MaintenanceWindowScopeAdmin(admin.ModelAdmin):
    list_display = ('window', 'ci', 'service', 'zone', 'ci_class')


@admin.register(ServiceAvailability)
class ServiceAvailabilityAdmin(admin.ModelAdmin):
    list_display = ('service', 'period_start', 'period_end', 'maintenance_seconds')


@admin.register(OnboardingPlan)
class OnboardingPlanAdmin(admin.ModelAdmin):
    list_display = ('title', 'status', 'window_start', 'window_end')
    list_filter = ('status',)


@admin.register(OnboardingPlanItem)
class OnboardingPlanItemAdmin(admin.ModelAdmin):
    list_display = ('expected_name', 'plan', 'status', 'created_ci')
    list_filter = ('status',)


@admin.register(DiscoveryConnector)
class DiscoveryConnectorAdmin(admin.ModelAdmin):
    list_display = ('name', 'type', 'schedule', 'is_active', 'last_run_at')
    list_filter = ('type', 'schedule', 'is_active')


@admin.register(DiscoveryRun)
class DiscoveryRunAdmin(admin.ModelAdmin):
    list_display = ('connector', 'started_at', 'status', 'found_count', 'new_count', 'disappeared_count')
    list_filter = ('status',)


@admin.register(Hint)
class HintAdmin(admin.ModelAdmin):
    list_display = ('title', 'match_ci_class', 'severity_hint', 'is_active')
    list_filter = ('is_active', 'severity_hint')
