from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    health, DepartmentViewSet, PersonViewSet, ServiceViewSet,
    ResourceViewSet, IncidentViewSet, MonitoringEventViewSet,
    MonitoringSystemViewSet, CIIdentifierViewSet, UnmatchedEventViewSet,
    CICheckViewSet, CIStatusRuleViewSet, MaintenanceWindowViewSet,
    OnboardingPlanViewSet, DiscoveryConnectorViewSet, HintViewSet,
)

router = DefaultRouter()
router.register('departments', DepartmentViewSet, basename='department')
router.register('people', PersonViewSet, basename='person')
router.register('services', ServiceViewSet, basename='service')
router.register('resources', ResourceViewSet, basename='resource')
router.register('incidents', IncidentViewSet, basename='incident')
router.register('events', MonitoringEventViewSet, basename='event')
router.register('monitoring-systems', MonitoringSystemViewSet, basename='monitoring-system')
router.register('identifiers', CIIdentifierViewSet, basename='identifier')
router.register('unmatched-events', UnmatchedEventViewSet, basename='unmatched-event')
router.register('checks', CICheckViewSet, basename='check')
router.register('status-rules', CIStatusRuleViewSet, basename='status-rule')
router.register('maintenance-windows', MaintenanceWindowViewSet, basename='maintenance-window')
router.register('onboarding-plans', OnboardingPlanViewSet, basename='onboarding-plan')
router.register('discovery-connectors', DiscoveryConnectorViewSet, basename='discovery-connector')
router.register('hints', HintViewSet, basename='hint')

urlpatterns = [
    path('health/', health, name='health'),
    path('', include(router.urls)),
]
