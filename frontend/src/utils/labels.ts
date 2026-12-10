// Русские подписи и цвета для значений из модели данных.
import type {
  CIStatus,
  Environment,
  EventSource,
  IncidentStatus,
  LifecycleStatus,
  ParseStatus,
  ResourceType,
  ServiceStatus,
  Severity,
} from '../types.ts'

export const incidentStatusLabels: Record<IncidentStatus, { text: string; color: string }> = {
  open: { text: 'Открыт', color: 'red' },
  in_progress: { text: 'В работе', color: 'orange' },
  resolved: { text: 'Закрыт', color: 'green' },
}

export const severityLabels: Record<Severity, { text: string; color: string }> = {
  critical: { text: 'Критично', color: 'red' },
  warning: { text: 'Предупреждение', color: 'gold' },
  info: { text: 'Информация', color: 'rgba(29, 78, 137, 0.72)' },
}

export const serviceStatusLabels: Record<ServiceStatus, { text: string; color: string }> = {
  ok: { text: 'Работает', color: 'green' },
  degraded: { text: 'С проблемами', color: 'orange' },
  down: { text: 'Не работает', color: 'red' },
}

export const ciStatusLabels: Record<CIStatus, { text: string; color: string }> = {
  ok: { text: 'Работает', color: 'green' },
  degraded: { text: 'С проблемами', color: 'orange' },
  down: { text: 'Не работает', color: 'red' },
  unknown: { text: 'Неизвестно', color: 'default' },
}

export const lifecycleLabels: Record<LifecycleStatus, { text: string; color: string }> = {
  active: { text: 'В работе', color: 'green' },
  maintenance: { text: 'Обслуживание', color: 'blue' },
  archived: { text: 'В архиве', color: 'default' },
  pending: { text: 'В карантине', color: 'gold' },
  stale: { text: 'Пропал из discovery', color: 'volcano' },
}

export const parseStatusLabels: Record<ParseStatus, { text: string; color: string }> = {
  ok: { text: 'Разобрано', color: 'green' },
  partial: { text: 'Частично', color: 'gold' },
  failed: { text: 'Не разобрано', color: 'red' },
}

export const resourceTypeLabels: Record<ResourceType, string> = {
  server: 'Сервер',
  database: 'База данных',
  application: 'Приложение',
  network: 'Сеть',
  queue: 'Очередь',
  cache: 'Кэш',
}

export const environmentLabels: Record<Environment, { text: string; color: string }> = {
  prod: { text: 'prod', color: 'purple' },
  test: { text: 'test', color: 'default' },
}

export const sourceLabels: Record<EventSource, string> = {
  zabbix: 'Zabbix',
  prometheus: 'Prometheus',
}
