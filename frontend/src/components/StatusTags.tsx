import { Tag, Tooltip } from 'antd'
import type { CIStatus, IncidentStatus, ParseStatus, ServiceStatus, Severity } from '../types.ts'
import {
  ciStatusLabels,
  incidentStatusLabels,
  parseStatusLabels,
  serviceStatusLabels,
  severityLabels,
} from '../utils/labels.ts'

const statusHint: Record<IncidentStatus, string> = {
  open: 'Сбой есть, инженер ещё не взял его',
  in_progress: 'Инженер уже разбирает этот сбой',
  resolved: 'Сбой устранён',
}

const severityHint: Record<Severity, string> = {
  critical: 'Сервис не работает, чинить нужно сразу',
  warning: 'Проблема есть, сервис ещё работает',
  info: 'Низкая важность, срочно чинить не нужно',
}

const serviceHint: Record<ServiceStatus, string> = {
  ok: 'Сервис работает',
  degraded: 'Сервис работает с проблемами',
  down: 'Сервис не работает',
}

const ciHint: Record<CIStatus, string> = {
  ok: 'Ресурс работает',
  degraded: 'Ресурс работает с проблемами',
  down: 'Ресурс не отвечает',
  unknown: 'Состояние ещё неизвестно',
}

const parseHint: Record<ParseStatus, string> = {
  ok: 'Событие разобрано полностью',
  partial: 'Часть полей в событии пустая',
  failed: 'Событие не удалось разобрать',
}

function HintTag({ title, color, text }: { title: string; color: string; text: string }) {
  return (
    <Tooltip title={title}>
      <Tag color={color}>{text}</Tag>
    </Tooltip>
  )
}

export function IncidentStatusTag({ status }: { status: IncidentStatus }) {
  const label = incidentStatusLabels[status]
  return <HintTag title={statusHint[status]} color={label.color} text={label.text} />
}

export function SeverityTag({ severity }: { severity: Severity }) {
  const label = severityLabels[severity]
  return <HintTag title={severityHint[severity]} color={label.color} text={label.text} />
}

export function ServiceStatusTag({ status }: { status: ServiceStatus }) {
  const label = serviceStatusLabels[status]
  return <HintTag title={serviceHint[status]} color={label.color} text={label.text} />
}

export function CIStatusTag({ status }: { status: CIStatus }) {
  const label = ciStatusLabels[status]
  return <HintTag title={ciHint[status]} color={label.color} text={label.text} />
}

export function ParseStatusTag({ status }: { status: ParseStatus }) {
  const label = parseStatusLabels[status]
  return <HintTag title={parseHint[status]} color={label.color} text={label.text} />
}
