from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import api_view, action, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import (
    Department, Employee, BusinessService, ConfigurationItem,
    Incident, Event, MonitoringSystem, CIIdentifier, UnmatchedEvent,
    CICheck, CIStatusRule, MaintenanceWindow, OnboardingPlan,
    DiscoveryConnector, Hint,
)
from .serializers import (
    DepartmentSerializer, PersonSerializer, ServiceSerializer,
    ResourceSerializer, IncidentSerializer, MonitoringEventSerializer,
    MonitoringSystemSerializer, CIIdentifierSerializer, UnmatchedEventSerializer,
    CICheckSerializer, CIStatusRuleSerializer, MaintenanceWindowSerializer,
    OnboardingPlanSerializer, DiscoveryConnectorSerializer, HintSerializer,
)


@api_view(['GET'])
@permission_classes([AllowAny])
def health(request):
    return Response({'status': 'ok'})


class DepartmentViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer


class PersonViewSet(viewsets.ReadOnlyModelViewSet):
    # Меняем Person на Employee
    queryset = Employee.objects.select_related('department').all()
    serializer_class = PersonSerializer


class ServiceViewSet(viewsets.ReadOnlyModelViewSet):
    # Меняем Service на BusinessService
    queryset = BusinessService.objects.select_related('department', 'owner').all()
    serializer_class = ServiceSerializer


class ResourceViewSet(viewsets.ReadOnlyModelViewSet):
    # Меняем Resource на ConfigurationItem, а services -> service_cis
    queryset = (
        ConfigurationItem.objects
        .select_related('owner', 'ci_class')
        .prefetch_related('service_cis', 'outgoing_relations', 'identifiers', 'checks')
    )
    serializer_class = ResourceSerializer


class IncidentViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = (
        Incident.objects
        .select_related('root_cause_ci', 'responsible', 'assignee', 'closed_by')
        .prefetch_related('incident_services', 'timeline', 'events')
    )
    serializer_class = IncidentSerializer

    @action(detail=True, methods=['get'])
    def events(self, request, pk=None):
        incident = self.get_object()
        # Связь теперь называется events (Event), а ресурс - ci
        events = incident.events.select_related('ci', 'monitoring_system').all()
        serializer = MonitoringEventSerializer(events, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def hints(self, request, pk=None):
        from .hints import hints_for_incident

        incident = self.get_object()
        return Response(HintSerializer(hints_for_incident(incident), many=True).data)


class MonitoringEventViewSet(viewsets.ReadOnlyModelViewSet):
    # Меняем MonitoringEvent на Event
    queryset = Event.objects.select_related('incident', 'ci', 'monitoring_system').all()
    serializer_class = MonitoringEventSerializer
    filter_backends = []


class MonitoringSystemViewSet(viewsets.ReadOnlyModelViewSet):
    """Системы мониторинга и готовый шаблон вебхука для копирования."""

    queryset = MonitoringSystem.objects.all()
    serializer_class = MonitoringSystemSerializer

    @action(detail=True, methods=['get'])
    def webhook_template(self, request, pk=None):
        system = self.get_object()
        return Response(system_webhook_template(system))


def system_webhook_template(system):
    from processing.normalize import webhook_template

    return webhook_template(system.system_type, system.payload_mapping)


class CIIdentifierViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = CIIdentifier.objects.select_related('ci', 'monitoring_system').all()
    serializer_class = CIIdentifierSerializer


class UnmatchedEventViewSet(viewsets.ReadOnlyModelViewSet):
    """Очередь событий без CI. Привязка создает идентификатор для будущих событий."""

    queryset = UnmatchedEvent.objects.select_related('ci', 'monitoring_system').all()
    serializer_class = UnmatchedEventSerializer

    @action(detail=True, methods=['post'])
    def bind(self, request, pk=None):
        event = self.get_object()
        if event.status != UnmatchedEvent.Status.OPEN:
            return Response({'detail': 'Событие уже обработано'}, status=409)

        ci = get_object_or_404(ConfigurationItem, pk=request.data.get('ci_id'))
        id_type = (request.data.get('id_type') or event.id_type or 'hostname')[:20]
        value = (request.data.get('id_value') or event.id_value or event.resource_name)[:300]
        if not value:
            return Response({'detail': 'У события нет идентификатора для привязки'}, status=400)

        try:
            identifier, created = CIIdentifier.objects.get_or_create(
                monitoring_system=event.monitoring_system,
                id_type=id_type,
                value=value,
                defaults={'ci': ci},
            )
        except IntegrityError:
            return Response({'detail': 'Такой идентификатор уже занят другим ресурсом'}, status=409)
        if not created and identifier.ci_id != ci.id:
            return Response({'detail': 'Такой идентификатор уже занят другим ресурсом'}, status=409)

        event.ci = ci
        event.status = UnmatchedEvent.Status.BOUND
        event.resolved_at = timezone.now()
        event.resolved_by = request.user if request.user.is_authenticated else None
        event.resolution_note = str(request.data.get('note', ''))[:1000]
        event.save(update_fields=[
            'ci', 'status', 'resolved_at', 'resolved_by', 'resolution_note',
        ])
        return Response(UnmatchedEventSerializer(event).data)


class CICheckViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = CICheck.objects.select_related('ci').all()
    serializer_class = CICheckSerializer


class CIStatusRuleViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = CIStatusRule.objects.select_related('ci_class').all()
    serializer_class = CIStatusRuleSerializer


class MaintenanceWindowViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = MaintenanceWindow.objects.select_related(
        'created_by', 'monitoring_system',
    ).prefetch_related('scopes')
    serializer_class = MaintenanceWindowSerializer


class OnboardingPlanViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = OnboardingPlan.objects.select_related(
        'approved_by', 'created_by',
    ).prefetch_related('items')
    serializer_class = OnboardingPlanSerializer


class DiscoveryConnectorViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = DiscoveryConnector.objects.prefetch_related('runs')
    serializer_class = DiscoveryConnectorSerializer

    @action(detail=True, methods=['get'])
    def runs(self, request, pk=None):
        connector = self.get_object()
        from .serializers import DiscoveryRunSerializer

        return Response(DiscoveryRunSerializer(connector.runs.all(), many=True).data)


class HintViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Hint.objects.select_related('match_ci_class').all()
    serializer_class = HintSerializer
