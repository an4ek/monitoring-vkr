"""API, которое добавляет обработка событий.
"""
import hmac
import json

from django.conf import settings
from django.db import connection, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import exceptions, mixins, serializers, status, viewsets
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts.permissions import HasRole
from api.models import Incident, IncidentTimeline, Employee, ConfigurationItem, BusinessService, MonitoringSystem
from api.serializers import IncidentSerializer, ResourceSerializer, ServiceSerializer

from api.models import Subscription
from .normalize import InvalidEvent, from_alertmanager, from_zabbix

def _token(request):
    token = request.headers.get('X-Webhook-Token', '')
    if not token:
        auth = request.headers.get('Authorization', '')
        if auth.startswith('Bearer '):
            token = auth[len('Bearer '):]
    return token

def _accept(request, normalizer, source):
    if not hmac.compare_digest(_token(request).encode(), settings.WEBHOOK_TOKEN.encode()):
        return Response({'detail': 'Неверный ключ'}, status=status.HTTP_403_FORBIDDEN)

    system = MonitoringSystem.objects.filter(system_type=source, is_active=True).first()
    mapping = system.payload_mapping if system else {}
    try:
        events = normalizer(request.data, mapping)
    except InvalidEvent as error:
        return Response({'detail': str(error)}, status=status.HTTP_400_BAD_REQUEST)

    # Весь запрос пишем одной пачкой: один INSERT и один вызов конвейера.
    # ON CONFLICT ... RETURNING сразу дает точное число принятых строк,
    # поэтому не нужно считать всю таблицу до и после вставки.
    # status, error и attempts передаем явно: в БД у них нет DEFAULT.
    # Если база недоступна, исключение уйдет наружу (500), и мониторинг повторит отправку.
    inserted = 0
    if events:
        placeholders = ', '.join(
            ["(%s, %s, %s, %s, %s, %s, clock_timestamp(), 'new', '', 0, %s::jsonb, "
             "%s, %s, %s, %s::jsonb)"] * len(events)
        )
        params = []
        payload = json.dumps(request.data, ensure_ascii=False, default=str)
        for event in events:
            params.extend([
                event['source'], event['external_id'], event['kind'],
                event['resource_name'], event['title'], event['severity'], payload,
                event.get('identifier_type', 'hostname'),
                event.get('identifier_value', ''),
                event.get('parse_status', 'ok'),
                json.dumps(event.get('parse_missing', []), ensure_ascii=False),
            ])

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO processing_incomingevent '
                '(source, external_id, kind, resource_name, title, severity, received_at, '
                ' status, error, attempts, payload, identifier_type, identifier_value, '
                ' parse_status, parse_missing) '
                f'VALUES {placeholders} '
                'ON CONFLICT (source, external_id, kind) DO NOTHING '
                'RETURNING id',
                params,
            )
            inserted = len(cursor.fetchall())

    return Response(
        {'status': 'Принято', 'events': len(events), 'duplicates': len(events) - inserted},
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def zabbix_webhook(request):
    return _accept(request, from_zabbix, 'zabbix')


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def alertmanager_webhook(request):
    return _accept(request, from_alertmanager, 'prometheus')


# --- Разбор инцидента --------------------------------------------------------

class NoPerson(Exception):
    pass


def _person(request):
    # В Profile поле называется person, но ссылается на Employee
    person = request.user.profile.person
    if person is None:
        raise NoPerson
    return person


def _no_person():
    return Response(
        {'detail': 'К вашей учетной записи не привязан сотрудник. Обратитесь к администратору.'},
        status=status.HTTP_403_FORBIDDEN,
    )


def _history(incident, text, actor=None):
    # Пишем в IncidentTimeline вместо IncidentHistoryItem
    IncidentTimeline.objects.create(incident=incident, entry_type='system', text=text, actor=actor)


@api_view(['POST'])
@permission_classes([HasRole.of('engineer')])
def take_incident(request, pk):
    try:
        person = _person(request)
    except NoPerson:
        return _no_person()
    with transaction.atomic():
        incident = get_object_or_404(Incident.objects.select_for_update(), pk=pk)
        if incident.status != Incident.Status.OPEN:
            return Response({'detail': 'Взять в работу можно только открытый инцидент'}, status=status.HTTP_409_CONFLICT)
        incident.status = Incident.Status.IN_PROGRESS
        incident.assignee = person
        incident.save(update_fields=['status', 'assignee'])
        _history(incident, f'Взят в работу: {person.full_name}', request.user)
    return Response(IncidentSerializer(incident).data)


@api_view(['POST'])
@permission_classes([HasRole.of('engineer')])
def close_incident(request, pk):
    try:
        person = _person(request)
    except NoPerson:
        return _no_person()
    comment = str(request.data.get('comment', '')).strip()[:1000]
    with transaction.atomic():
        incident = get_object_or_404(Incident.objects.select_for_update(), pk=pk)
        if incident.status == Incident.Status.RESOLVED:
            return Response({'detail': 'Инцидент уже закрыт'}, status=status.HTTP_409_CONFLICT)
        incident.status = Incident.Status.RESOLVED
        incident.resolved_at = timezone.now()
        incident.closed_by = person
        if incident.assignee is None:
            incident.assignee = person
        incident.save(update_fields=['status', 'resolved_at', 'closed_by', 'assignee'])
        _history(incident, f'Закрыт вручную: {person.full_name}' + (f'. {comment}' if comment else ''), request.user)
    return Response(IncidentSerializer(incident).data)


# --- Подписки ----------------------------------------------------------------

class SubscriptionSerializer(serializers.ModelSerializer):
    person_id = serializers.PrimaryKeyRelatedField(source='person', read_only=True)
    # Меняем Service на BusinessService
    service_id = serializers.PrimaryKeyRelatedField(source='service', queryset=BusinessService.objects.all())

    class Meta:
        model = Subscription
        fields = ['id', 'person_id', 'service_id', 'created_at']
        read_only_fields = ['created_at']


class SubscriptionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                          mixins.DestroyModelMixin, viewsets.GenericViewSet):
    serializer_class = SubscriptionSerializer

    def get_permissions(self):
        # Подписчик только смотрит свои подписки. Подписываться могут инженер и руководитель.
        if self.request.method in ('GET', 'HEAD', 'OPTIONS'):
            return [HasRole.of('engineer', 'manager', 'subscriber')()]
        return [HasRole.of('engineer', 'manager')()]

    def get_queryset(self):
        return Subscription.objects.filter(person=self.request.user.profile.person)

    def perform_create(self, serializer):
        person = self.request.user.profile.person
        if person is None:
            raise exceptions.PermissionDenied('К вашей учетной записи не привязан сотрудник')
        if Subscription.objects.filter(person=person, service=serializer.validated_data['service']).exists():
            raise exceptions.ValidationError({'service_id': 'Вы уже подписаны на этот сервис'})
        serializer.save(person=person)


# --- Назначение ответственных ------------------------------------------------

def _assign_owner(request, model, serializer_class, pk):
    obj = get_object_or_404(model, pk=pk)
    try:
        person = Employee.objects.filter(id=int(request.data.get('person_id'))).first()
    except (TypeError, ValueError):
        person = None
    if person is None:
        return Response({'detail': 'Выберите сотрудника'}, status=status.HTTP_400_BAD_REQUEST)
    obj.owner = person
    obj.save(update_fields=['owner'])
    return Response(serializer_class(obj).data)


@api_view(['POST'])
@permission_classes([HasRole.of('manager')])
def assign_resource_owner(request, pk):
    return _assign_owner(request, ConfigurationItem, ResourceSerializer, pk)


@api_view(['POST'])
@permission_classes([HasRole.of('manager')])
def assign_service_owner(request, pk):
    return _assign_owner(request, BusinessService, ServiceSerializer, pk)